# ADR 0023 — DB-backed feedback, resilient LangSmith forwarding

**Date:** 2026-11-28  
**Status:** Accepted

## Context

The original `/api/feedback` endpoint returned HTTP 503 when the `LANGSMITH_API_KEY` env var was not set. This made the feedback button non-functional for anyone running the app locally without a LangSmith account, and made the live site fragile to LangSmith outages.

## Decision

Feedback is stored to the local Postgres `user_feedback` table first, always. LangSmith forwarding is attempted after the DB write; if it fails (missing key, network error, quota) the exception is caught and logged at WARNING level. The endpoint always returns `{"ok": true}`.

The `UserFeedback` model (SQLAlchemy) stores `run_id`, `user_id`, `score` (+1 / −1), and `created_at`. A migration adds the table to the same Alembic chain as the rest of the schema.

## Consequences

- The feedback button works in local dev without any LangSmith configuration.
- Feedback is never silently dropped — a DB write failure is logged at ERROR.
- LangSmith retains its role as the analysis layer, but is no longer on the critical path for the endpoint's availability.
- The DB table gives an independent source of truth if LangSmith's data is later needed for a comparison.

## Alternatives considered

**Fail fast without LangSmith:** original behaviour. Rejected because it breaks the demo for anyone without a paid LangSmith account.

**Queue and retry:** adds infrastructure (Redis or Postgres queue). Overkill for a portfolio demo where the total feedback volume is small.
