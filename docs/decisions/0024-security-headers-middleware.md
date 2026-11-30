# ADR 0024 — Security headers middleware

**Date:** 2026-11-28  
**Status:** Accepted

## Context

The API had no browser-protection headers. OWASP recommends `X-Frame-Options`, `X-Content-Type-Options`, `X-XSS-Protection`, and `Referrer-Policy` on every response to defend against clickjacking, MIME sniffing, and reflected XSS.

## Decision

A `_SecurityHeadersMiddleware` (Starlette `BaseHTTPMiddleware`) adds four headers to every response:

```
X-Frame-Options: DENY
X-Content-Type-Options: nosniff
X-XSS-Protection: 1; mode=block
Referrer-Policy: strict-origin-when-cross-origin
```

`setdefault` is used so an upstream proxy that needs to override a header can do so without conflict.

The middleware is registered after `CORSMiddleware` so CORS preflight responses also receive the security headers.

## Consequences

- Every endpoint, including `/health`, `/metrics`, `/static/*`, gets the headers automatically.
- Tests in `tests/test_security.py` assert all four headers on three representative endpoints.
- The implementation is 10 lines and adds no dependencies.

## Alternatives considered

**Reverse-proxy headers (nginx/Caddy):** correct for a full production stack. For a single-service Render deploy without a managed proxy, middleware is the right layer.

**FastAPI middleware factory:** functionally identical. Starlette's `BaseHTTPMiddleware` is simpler for read-only response mutation.
