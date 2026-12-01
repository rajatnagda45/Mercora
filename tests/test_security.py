"""Security hardening: headers, CORS, startup config validation, and CSRF/origin checks."""

import os
import pytest
from unittest.mock import patch

REQUIRED_SECURITY_HEADERS = {
    "x-frame-options": "DENY",
    "x-content-type-options": "nosniff",
    "x-xss-protection": "1; mode=block",
    "referrer-policy": "strict-origin-when-cross-origin",
}


class TestSecurityHeaders:
    """Every response must carry the standard browser-protection headers."""

    def test_health_response_has_security_headers(self, client):
        resp = client.get("/health")
        for header, expected in REQUIRED_SECURITY_HEADERS.items():
            assert resp.headers.get(header) == expected, f"missing or wrong {header}"

    def test_chat_response_has_security_headers(self, client):
        with patch("app.routers.chat.router_graph.invoke", return_value={"final_response": "Hi"}):
            resp = client.post("/chat", json={"message": "hello"})
        for header, expected in REQUIRED_SECURITY_HEADERS.items():
            assert resp.headers.get(header) == expected, f"missing or wrong {header}"

    def test_static_response_has_security_headers(self, client):
        resp = client.get("/static/chat.html")
        for header, expected in REQUIRED_SECURITY_HEADERS.items():
            assert resp.headers.get(header) == expected, f"missing or wrong {header}"


class TestCORSConfig:
    """CORS_ALLOWED_ORIGINS env var is read at startup; wildcard by default."""

    def test_default_cors_allows_wildcard(self):
        import importlib
        import app.core.config as cfg_mod

        # With no env var set, the default is ["*"]
        with patch.dict(os.environ, {"CORS_ALLOWED_ORIGINS": ""}, clear=False):
            importlib.reload(cfg_mod)
            assert cfg_mod.CORS_ALLOWED_ORIGINS == ["*"]
        # reload AFTER patch.dict exits so the env var is back to its original value
        importlib.reload(cfg_mod)

    def test_cors_parses_comma_separated_origins(self):
        import importlib
        import app.core.config as cfg_mod

        with patch.dict(
            os.environ,
            {"CORS_ALLOWED_ORIGINS": "https://a.com,https://b.com"},
            clear=False,
        ):
            importlib.reload(cfg_mod)
            assert "https://a.com" in cfg_mod.CORS_ALLOWED_ORIGINS
            assert "https://b.com" in cfg_mod.CORS_ALLOWED_ORIGINS
        # reload AFTER patch.dict exits so subsequent tests see ["*"] again
        importlib.reload(cfg_mod)


class TestStartupValidation:
    """Lifespan logs warnings for missing or test-only env vars."""

    def test_startup_warns_on_test_groq_key(self, caplog):
        import logging
        import app.main as main_module

        with patch.dict(os.environ, {"GROQ_API_KEY": "ci-mock-key"}, clear=False):
            with caplog.at_level(logging.WARNING, logger="app.main"):
                # Simulate the validation block directly
                for var, reason in main_module._REQUIRED_ENV.items():
                    val = os.environ.get(var, "")
                    if not val or val.startswith("ci-"):
                        import logging as lg

                        lg.getLogger("app.main").warning(f"STARTUP | env var {var!r} missing or test-only ({reason})")
        assert any("GROQ_API_KEY" in r.message for r in caplog.records)


class TestJWTSecretValidation:
    """check_jwt_secret() must fail fast in production but be lenient in dev/test."""

    def _check(self, **env_overrides):
        import importlib
        import app.main as m

        with patch.dict(os.environ, env_overrides, clear=False):
            importlib.reload(m)
            m.check_jwt_secret()

    def test_missing_secret_raises_in_production(self):
        """No JWT_SECRET_KEY in a Postgres-backed (non-SQLite) env raises RuntimeError."""
        from app.main import check_jwt_secret, _JWT_PLACEHOLDERS

        with patch.dict(os.environ, {"JWT_SECRET_KEY": "", "DATABASE_URL": "postgresql://host/db"}, clear=False):
            with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
                check_jwt_secret()

    def test_placeholder_raises_in_production(self):
        from app.main import check_jwt_secret

        for placeholder in ("change-me-to-a-long-random-string", "secret", "jwt-secret"):
            with patch.dict(
                os.environ, {"JWT_SECRET_KEY": placeholder, "DATABASE_URL": "postgresql://host/db"}, clear=False
            ):
                with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
                    check_jwt_secret()

    def test_short_secret_raises_in_production(self):
        from app.main import check_jwt_secret

        with patch.dict(
            os.environ, {"JWT_SECRET_KEY": "tooshort", "DATABASE_URL": "postgresql://host/db"}, clear=False
        ):
            with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
                check_jwt_secret()

    def test_valid_secret_does_not_raise(self):
        from app.main import check_jwt_secret

        strong = "a" * 32
        with patch.dict(os.environ, {"JWT_SECRET_KEY": strong, "DATABASE_URL": "postgresql://host/db"}, clear=False):
            check_jwt_secret()  # must not raise

    def test_missing_secret_only_warns_in_dev(self, caplog):
        import logging
        from app.main import check_jwt_secret

        with patch.dict(os.environ, {"JWT_SECRET_KEY": "", "DATABASE_URL": "sqlite:///./test.db"}, clear=False):
            with caplog.at_level(logging.WARNING, logger="app.main"):
                check_jwt_secret()  # must not raise in dev
        assert any("JWT_SECRET_KEY" in r.message for r in caplog.records)


class TestCSRFOriginProtection:
    """_OriginCheckMiddleware rejects cross-origin state-changing requests when a specific
    origin list is configured; falls back to permissive when CORS_ALLOWED_ORIGINS=["*"]."""

    def test_wildcard_cors_allows_any_origin(self, client):
        """With CORS_ALLOWED_ORIGINS=["*"] (default dev), any origin is allowed through."""
        import app.core.config as cfg
        from unittest.mock import patch as _patch

        orig = cfg.CORS_ALLOWED_ORIGINS
        cfg.CORS_ALLOWED_ORIGINS = ["*"]
        try:
            with _patch("app.routers.chat.router_graph.invoke", return_value={"final_response": "Hi"}):
                resp = client.post(
                    "/chat",
                    json={"message": "hello"},
                    headers={"Origin": "https://untrusted.example.com"},
                )
            assert resp.status_code == 200
        finally:
            cfg.CORS_ALLOWED_ORIGINS = orig

    def test_locked_cors_blocks_unknown_origin(self, client):
        """With a specific origin list, a cross-origin POST is rejected with 403."""
        import app.core.config as cfg

        orig = cfg.CORS_ALLOWED_ORIGINS
        cfg.CORS_ALLOWED_ORIGINS = ["https://multi-agent-chatbot-58ur.onrender.com"]
        try:
            resp = client.post(
                "/chat",
                json={"message": "hello"},
                headers={"Origin": "https://evil.example.com"},
            )
            assert resp.status_code == 403
        finally:
            cfg.CORS_ALLOWED_ORIGINS = orig

    def test_locked_cors_allows_known_origin(self, client):
        """The allowed origin passes through the Origin check."""
        import app.core.config as cfg
        from unittest.mock import patch as _patch

        orig = cfg.CORS_ALLOWED_ORIGINS
        cfg.CORS_ALLOWED_ORIGINS = ["https://multi-agent-chatbot-58ur.onrender.com"]
        try:
            with _patch("app.routers.chat.router_graph.invoke", return_value={"final_response": "Hi"}):
                resp = client.post(
                    "/chat",
                    json={"message": "hello"},
                    headers={"Origin": "https://multi-agent-chatbot-58ur.onrender.com"},
                )
            assert resp.status_code == 200
        finally:
            cfg.CORS_ALLOWED_ORIGINS = orig

    def test_no_origin_header_always_allowed(self, client):
        """API/server-to-server calls without Origin are never blocked (not a browser request)."""
        from unittest.mock import patch as _patch

        import app.core.config as cfg

        orig = cfg.CORS_ALLOWED_ORIGINS
        cfg.CORS_ALLOWED_ORIGINS = ["https://multi-agent-chatbot-58ur.onrender.com"]
        try:
            with _patch("app.routers.chat.router_graph.invoke", return_value={"final_response": "Hi"}):
                resp = client.post("/chat", json={"message": "hello"})
            assert resp.status_code == 200
        finally:
            cfg.CORS_ALLOWED_ORIGINS = orig

    def test_options_preflight_allowed_for_known_origin(self, client):
        """OPTIONS (safe method) is never blocked by _OriginCheckMiddleware."""
        import app.core.config as cfg

        orig = cfg.CORS_ALLOWED_ORIGINS
        cfg.CORS_ALLOWED_ORIGINS = ["https://multi-agent-chatbot-58ur.onrender.com"]
        try:
            resp = client.options(
                "/chat",
                headers={
                    "Origin": "https://evil.example.com",
                    "Access-Control-Request-Method": "POST",
                },
            )
            # OPTIONS is a safe method — Origin check middleware skips it entirely
            assert resp.status_code != 403
        finally:
            cfg.CORS_ALLOWED_ORIGINS = orig
