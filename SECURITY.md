# Security policy

## Supported versions

The `main` branch is the supported version. Render deploys every push to `main`; there are no maintained older releases.

## Reporting a vulnerability

Email **ashwiniku2003@gmail.com** with the subject line `[Mercora] Security vulnerability`. Expect an acknowledgement within 48 hours and a fix or decision within 7 days.

Please do **not** open a public GitHub issue for a security vulnerability until it has been assessed.

Include:
- A description of the issue and its potential impact
- Steps to reproduce (curl commands, payloads, etc.)
- The URL or endpoint affected

## Security controls in this project

| Control | Where | Detail |
|---|---|---|
| Guardrails in Python | `app/main.py`, order agent | Sign-in, order ownership, cancel-after-Yes, escalation never go through the model (ADR 0002) |
| Input sanitization | `sanitize_input()` in `app/main.py` | Strips prompt-injection patterns at the API boundary before the message reaches any agent |
| JWT authentication | `app/core/auth.py` | HS256, expiry enforced; `JWT_SECRET_KEY` required in production |
| `X-User-ID` gated | `app/main.py` | Only accepted when `ALLOW_X_USER_ID=true`; never enable in a deployed app |
| Rate limits | `app/core/limits.py` | Per-user: 20 turns/minute, 150 turns/day |
| Security headers | `_SecurityHeadersMiddleware` | X-Frame-Options: DENY, X-Content-Type-Options: nosniff, X-XSS-Protection, Referrer-Policy |
| CORS | `CORS_ALLOWED_ORIGINS` env var | Defaults to `["*"]` in dev; set to your domain in production |
| PII masking | `app/core/redact.py` | Emails and phone numbers scrubbed from logs and LangSmith traces |
| Startup validation | `lifespan()` in `app/main.py` | Logs a WARNING for missing or test-only `GROQ_API_KEY`, `DATABASE_URL`, `JWT_SECRET_KEY` |
| Adversarial tests | `eval/adversarial_conversations.json` | 18 attack scenarios: prompt injection, cross-user orders, fake admin, impersonated Yes, repeated-token DoS |
| No secrets in git | `.gitignore` | `.env`, `.env.deploy`, `.env.eval`, `helm/templates/secret.yaml` are all git-ignored |

## Known scope limitations

- **Single instance:** rate limits are process-local; they can be bypassed by running multiple parallel sessions from different IPs.
- **Demo data only:** no real user PII is stored. The catalog is a cleaned public Amazon India dataset; orders and users are synthetic.
- **Free-tier LLM:** Groq's free tier has no guaranteed SLA. The fallback chain and answer cache mitigate outages but do not eliminate them.

## Out of scope

- Denial-of-service at the infrastructure level (Render/Neon)
- Social engineering
- Physical attacks
