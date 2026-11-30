# ADR 0025 — CORS config via env var + startup env-var validation

**Date:** 2026-11-28  
**Status:** Accepted

## Context

Two related gaps existed in the original config:

1. **CORS was hardcoded to `["*"]`**, making it impossible to tighten allowed origins in production without a code change.
2. **Missing required env vars caused cryptic runtime errors** (database connection refused, LLM 401) rather than a clear startup message pointing to the missing variable.

## Decision

**CORS:** `CORS_ALLOWED_ORIGINS` is a comma-separated env var, defaulting to `["*"]` when unset (permissive for local dev). `app/core/config.py` parses it once at import time.

**Startup validation:** `lifespan()` iterates `_REQUIRED_ENV` — a dict mapping variable name to a one-line reason — and logs a `WARNING` for any variable that is missing or set to a test-only placeholder (prefix `ci-`). This is a warning, not a startup failure, because: (a) tests set `ci-mock-key` deliberately, (b) some variables are optional in read-only or partial deployments.

Both changes are covered in `tests/test_security.py`.

## Consequences

- Setting `CORS_ALLOWED_ORIGINS=https://multi-agent-chatbot-58ur.onrender.com` in the Render dashboard tightens origins for the live site without touching code.
- An operator who forgets `GROQ_API_KEY` sees `STARTUP | env var 'GROQ_API_KEY' missing or test-only (LLM calls will fail without it)` in the logs immediately, instead of a confusing 500 on the first chat message.
- `config.py` is now the single place to audit all env vars; nothing reads `os.getenv()` outside it except `conftest.py`.

## Alternatives considered

**Fail on missing vars:** would break CI and partial-stack dev runs. Warning is the right level for a portfolio project where the trade-off is discoverability over strict enforcement.
