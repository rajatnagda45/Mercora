"""Health and readiness probes, root redirect, and Prometheus metrics."""

from fastapi import APIRouter, Response
from fastapi.responses import RedirectResponse
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST

from app.core.logger import get_logger
from app.db.database import SessionLocal

logger = get_logger("app.main")
router = APIRouter()


@router.get("/")
def root():
    return RedirectResponse(url="/static/chat.html")


@router.api_route("/health", methods=["GET", "HEAD"])
def health():
    return {"status": "ok"}


@router.get("/ready")
def ready():
    """Kubernetes / load-balancer readiness probe: DB reachable and at least one LLM model available."""
    from sqlalchemy import text as sa_text
    from app.core.llm import _chain

    checks: dict = {}
    db = SessionLocal()
    try:
        db.execute(sa_text("SELECT 1"))
        checks["db"] = "ok"
    except Exception as exc:
        checks["db"] = f"error: {type(exc).__name__}"
    finally:
        db.close()

    try:
        chain = _chain()
        checks["llm_models_ready"] = len(chain)
    except Exception as exc:
        checks["llm_models_ready"] = f"error: {type(exc).__name__}"

    all_ok = checks["db"] == "ok" and isinstance(checks["llm_models_ready"], int)
    if not all_ok:
        from fastapi.responses import JSONResponse

        return JSONResponse(status_code=503, content={"status": "not ready", **checks})
    return {"status": "ready", **checks}


@router.get("/metrics", include_in_schema=False)
def metrics_endpoint():
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
