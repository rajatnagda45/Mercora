# ADR 0027 — Staging environment

**Status:** Accepted (out of scope for free-tier single-instance deployment)
**Date:** 2026-12-01

## Context

A staging environment sits between CI and production: merged code is deployed there first,
smoke-tested, then promoted to the live site.

The standard benefits:
- catches config or migration errors before they hit users
- lets QA and stakeholders verify before go-live
- allows load tests against production-like infra

## Why staging is out of scope here

This project uses Render's free tier (one instance) and Neon's free tier (one Postgres branch).
Spinning up a parallel environment has real constraints:

| Constraint | Details |
|---|---|
| Render free tier | One web service; a second service requires a paid plan |
| Neon free tier | One compute endpoint per project; a staging branch would share it |
| Database migrations | Alembic `upgrade head` runs at app start; staging would need a separate Neon branch URL to avoid migrating the production schema |
| CI already gates the build | Replay evals and unit tests run against a scrubbed Postgres fixture on every PR; the Docker image is only pushed after all three stages pass |

## Decision

No staging environment. The CI pipeline is the safety net:

1. `pytest` (492 tests, 94% coverage) on every PR — catches regressions without a running server.
2. Replay evals (100 retrieval queries + 51 conversations) against the scrubbed fixture — catch search regressions at 0 token cost.
3. `helm lint` + `helm template` dry-run on every PR — catches chart errors before they reach the cluster.
4. Trivy container scan after every Docker build (ADR, 2026-12-01) — reports new upstream CVEs.
5. PRs require green CI before merging to `main` (ADR 0019).

If this project moves to a paid tier, the right path is a Neon branch per PR (Neon's branch feature),
a Render preview environment, and a one-click promotion flow.

## Consequences

- Merged code goes straight to the live site after CI passes (ADR 0019).
- The risk is accepted: synthetic data means no PII or financial exposure from a bad deploy.
- A bad migration can be undone with Alembic `downgrade` and a Render redeploy.
