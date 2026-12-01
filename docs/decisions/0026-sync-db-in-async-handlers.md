# ADR 0026 — Sync DB calls in async handlers

**Status:** Accepted  
**Date:** 2026-12-01

## Context

FastAPI allows both sync and async route handlers:
- **Sync handlers** (`def f(...)`) run in Uvicorn's thread pool — blocking DB calls are safe.
- **Async handlers** (`async def f(...)`) run on the event loop — a blocking call stalls every concurrent request.

## Audit result (2026-12-01)

| Handler | File | Verdict |
|---|---|---|
| `def chat(...)` | `routers/chat.py` | Sync — thread pool. **OK.** |
| `def chat_stream(...)` | `routers/chat.py` | Sync — thread pool. **OK.** |
| `def submit_feedback(...)` | `routers/messages.py` | Sync — thread pool. **OK.** |
| `def get_session_messages(...)` | `routers/messages.py` | Sync — thread pool. **OK.** |
| `def health(...)` | `routers/health.py` | Sync — thread pool. **OK.** |
| `async def login(...)` | `api/auth.py` | No DB call. **OK.** |
| `async def callback(...)` | `api/auth.py` | Sync DB in async. Called once per user login; OAuth I/O dominates. **Acceptable at this scale.** |
| `def demo_shopper(...)` | `api/auth.py` | Converted from async → sync (this ADR). **Fixed.** |
| `async def demo_login(...)` | `api/auth.py` | Sync DB in async; `await request.json()` forces async. Called rarely. **Acceptable.** |

## Decision

Convert `demo_shopper` from async to sync (no awaitable operations in that path).

Leave `callback` and `demo_login` as async: they require async I/O (`oauth.authorize_access_token`, `request.json()`). Their sync DB sections are short (< 5 ms) and called rarely enough that event-loop contention is immaterial at this scale.

A proper fix for a high-traffic service would wrap the DB calls in `run_in_executor`, or switch to an async ORM (SQLAlchemy 2.x async API or Databases). That is out of scope for the free-tier single-instance demo.

## Consequences

- `demo_shopper` no longer holds the event loop during DB operations.
- No behaviour change; the endpoint contract is unchanged.
