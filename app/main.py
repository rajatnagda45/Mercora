import os
import secrets
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.sessions import SessionMiddleware

from app.api.auth import router as auth_router
from app.core import cache as _cache_module
from app.core import config
from app.core.langsmith import _get_langsmith_client, _submit_turn_feedback  # noqa: F401 — re-exported
from app.core.logger import get_logger, set_request_id
from app.core.metrics import http_request_duration_seconds, http_requests_total
from app.core.redact import install_trace_anonymizer
from app.core.turn import (  # noqa: F401 — re-exported for tests
    BUSY_REPLY,
    CARD_FIELDS,
    Turn,
    _busy,
    _observe,
    _refused,
    _store_reply,
    check_resume,
    finish_turn,
    product_cards,
    start_turn,
)
from app.core.users import (  # noqa: F401 — re-exported for tests
    claim_session,
    get_current_user_id,
    get_or_create_session,
    get_or_create_user,
    is_guest,
    load_conversation_history,
    owner_refusal,
)
from app.db.database import Base, engine
from app.db.migrate_schema import (
    ensure_message_payload_column,
    ensure_order_date_columns,
    ensure_product_variant_group_column,
    ensure_support_ticket_priority_column,
)
from app.db.seed import seed_demo_data
from app.agents.router import router_graph  # noqa: F401 — re-exported for eval harness
from app.routers import chat as chat_router
from app.routers import health as health_router
from app.routers import messages as messages_router

Base.metadata.create_all(bind=engine)
ensure_support_ticket_priority_column()
ensure_order_date_columns()
ensure_product_variant_group_column()
ensure_message_payload_column()
seed_demo_data()


def _warm_search() -> None:
    """Load the embedding model in the background, so the first shopper doesn't wait for it."""
    from app.core.config import PRODUCT_SEARCH
    from app.search import hybrid

    if PRODUCT_SEARCH == "hybrid" and hybrid.hybrid_available():
        try:
            hybrid._query_vector("warm up")
            logger.info("hybrid search ready")
        except Exception as exc:
            logger.warning(f"hybrid search warm-up failed: {type(exc).__name__}")


_REQUIRED_ENV = {
    "GROQ_API_KEY": "LLM calls will fail without it",
    "DATABASE_URL": "DB calls will fail without it; SQLite is used in tests",
    "JWT_SECRET_KEY": "sessions reset on every restart when this is not set",
}

_JWT_PLACEHOLDERS = {
    "change-me-to-a-long-random-string",
    "secret",
    "jwt-secret",
    "jwt_secret",
}


def _is_dev_env() -> bool:
    """SQLite DATABASE_URL means a local dev or test run; loosen startup checks."""
    return os.getenv("DATABASE_URL", "").startswith("sqlite:")


def check_jwt_secret() -> None:
    """Fail fast in production when JWT_SECRET_KEY is missing or a known placeholder.

    Tokens signed with a placeholder are insecure — any process that knows the
    placeholder can forge them. In dev/test (SQLite DB) this is just a warning
    because the key is irrelevant to what the tests exercise.
    """
    val = os.getenv("JWT_SECRET_KEY", "")
    if _is_dev_env() or val.startswith("ci-"):
        if not val:
            logger.warning("STARTUP | JWT_SECRET_KEY not set (dev/test mode)")
        return
    if not val or val.lower() in _JWT_PLACEHOLDERS or len(val) < 32:
        raise RuntimeError(
            "JWT_SECRET_KEY must be set to a strong random secret in production "
            "(≥ 32 chars, not a placeholder). "
            "Generate one with: python -c \"import secrets; print(secrets.token_hex(32))\""
        )


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Application startup")
    _cache_module.set_backend(_cache_module.build_backend())
    check_jwt_secret()
    for var, reason in _REQUIRED_ENV.items():
        val = os.getenv(var, "")
        if not val or val.startswith("ci-"):
            logger.warning(f"STARTUP | env var {var!r} missing or test-only ({reason})")
    threading.Thread(target=_warm_search, daemon=True).start()
    yield
    logger.info("Application shutdown")


install_trace_anonymizer()

app = FastAPI(title="Multi-Agent E-commerce System", version="1.0.0", lifespan=lifespan)

from mock_services.carrier_api import app as carrier_app  # noqa: E402

app.mount("/carrier", carrier_app)

app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(SessionMiddleware, secret_key=os.getenv("JWT_SECRET_KEY", secrets.token_urlsafe(32)))
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.CORS_ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Session-ID", "X-User-ID"],
)

_SECURITY_HEADERS = {
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "X-XSS-Protection": "1; mode=block",
    "Referrer-Policy": "strict-origin-when-cross-origin",
}


class _SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        for name, value in _SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response


# CSRF / Origin enforcement (ADR 0025): when CORS_ALLOWED_ORIGINS is a specific list (not "*"),
# reject state-changing browser requests whose Origin header doesn't match any allowed origin.
# GET/HEAD/OPTIONS are safe methods — not checked. Requests with no Origin header are API or
# server-to-server calls that are immune to CSRF. OAuth paths are exempt because OAuth redirects
# arrive from accounts.google.com, not the app origin.
_CSRF_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_CSRF_EXEMPT_PATHS = frozenset({"/auth/callback", "/auth/login", "/health", "/metrics", "/ready"})


class _OriginCheckMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        allowed = config.CORS_ALLOWED_ORIGINS
        if request.method not in _CSRF_SAFE_METHODS and allowed != ["*"] and request.url.path not in _CSRF_EXEMPT_PATHS:
            origin = request.headers.get("origin")
            if origin and origin not in allowed:
                return Response(
                    "Cross-origin request blocked: Origin not in CORS_ALLOWED_ORIGINS",
                    status_code=403,
                )
        return await call_next(request)


app.add_middleware(_OriginCheckMiddleware)
app.add_middleware(_SecurityHeadersMiddleware)

app.include_router(auth_router)
app.include_router(health_router.router)
app.include_router(chat_router.router)
app.include_router(messages_router.router)

app.mount("/static", StaticFiles(directory="app/static"), name="static")

logger = get_logger("app.main")

_enable_request_logging = os.getenv("CI", "").lower() not in {"1", "true", "yes"}

if _enable_request_logging:

    @app.middleware("http")
    async def request_logging_middleware(request: Request, call_next):
        import time as _time

        request_id = set_request_id()
        _t0 = _time.perf_counter()

        if request.url.path != "/metrics":
            logger.info(
                f"request_id={request_id} | method={request.method} | path={request.url.path} | REQUEST RECEIVED"
            )

        response = await call_next(request)
        _duration = _time.perf_counter() - _t0

        if request.url.path != "/metrics":
            logger.info(f"request_id={request_id} | status={response.status_code} | RESPONSE RETURNED")
            http_requests_total.labels(
                method=request.method,
                endpoint=request.url.path,
                status_code=str(response.status_code),
            ).inc()
            http_request_duration_seconds.labels(
                method=request.method,
                endpoint=request.url.path,
            ).observe(_duration)

        response.headers["X-Request-ID"] = request_id
        return response
