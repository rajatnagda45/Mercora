# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

---

## [Unreleased] — Phase 7: Quality gaps closed

### Added
- `app/agents/product_prefs.py` (203 lines): `ProductSearch` schema, `merge_preferences`, `ground_product`, filter logic extracted from `product_agent.py`
- `app/agents/product_rank.py` (222 lines): `Ranking` schema, `score`, RRF dedup, `format_recommendations` extracted from `product_agent.py`
- `product_agent.py` reduced from 666 → 304 lines; re-exports both modules for backwards compatibility
- `check_jwt_secret()`: raises `RuntimeError` on missing/placeholder/short JWT secret in production; `tests/test_security.py` covers all 5 paths
- Concurrent rate-limit bypass test: `threading.Barrier` synchronises 5 threads hitting a limit-1 window; asserts exactly 1 passes
- 8 indirect prompt-injection resistance tests (`tests/test_prompt_injection.py`): injected product names, safety-floor override, order-mutation guard
- Sync-DB-in-async audit: `demo_shopper` converted to sync handler (ADR 0026)
- `eval/label_queries.py`: `--unreviewed` and `--mark-reviewed` flags for human label review
- Trivy container scan in CI after Docker build (non-blocking, reports HIGH/CRITICAL CVEs as SARIF)
- ADR 0027: staging environment is out of scope for the free-tier single-instance deploy
- pip-audit in CI lint stage: scans `requirements.txt` for known CVEs

### Changed
- `app/api/auth.py`: `demo_shopper` from `async def` → `def` (no awaitables in that path)
- auth.py coverage: 65% → 96%; redact.py: 65% → 81%
- `hybrid.py` coverage: 97%; `order_tools.py`: 100%
- Unit test count: 430 → 492; overall coverage: 89% → 94%
- README and CASE_STUDY updated with current numbers

---

## [Unreleased] — Phase 6: What the judge found

### In progress
- Honest reply headers (no false "don't match" claims)
- Orders sent as structured data to the UI
- Complete order answer (all fields shown on lookup)
- Owner check on every session ID

---

## [5.0.0] — 2026-11-26 — Ship and showcase

### Added
- One-click demo shoppers: `POST /auth/demo-shopper` creates a fresh shopper with five pre-loaded orders; 5 per IP per hour
- Product Q&A via a read-only `ToolNode` loop (`app/agents/product_qa.py`): "which of these is the most powerful?" answers from the products currently on screen
- `/health` now responds to `HEAD` (fixes UptimeRobot's availability check)
- `/ready` readiness probe: checks DB liveness and the number of ready LLM models
- UptimeRobot external monitor keeps the free Render service awake
- Showcase README, case study with measured numbers, Grafana dashboard panels
- CI on GitHub Actions: lint → unit tests → replay evals → Docker build → push to GHCR → Helm lint
- Machine-independent replays: `eval/cassettes/query_vectors.json` caches embedding vectors so CI never recomputes them (ADR 0018)

### Fixed
- Router sometimes named its tool `functions.RouteDecision` — broke 18% of calls on some afternoons; fixed with an explicit `tool_choice` name
- Groq SDK retry sleeps blocked the fallback chain from trying the next model quickly
- A rejected API key returned HTTP 500; now returns a structured "busy" message
- Neon closes idle connections after 5 minutes; added `pool_pre_ping=True`
- GitHub scheduled pings ran every 6–10 h, not every 10 min; replaced with UptimeRobot

---

## [4.0.0] — 2026-11-23 — Demo never breaks

### Added
- Model fallback chain: gpt-oss-20b → gpt-oss-120b → qwen3.8-27b (ADR 0015)
- Answer cache: identical LLM calls within 30 minutes return the cached result
- Per-user rate limits: 20 turns/minute, 150 turns/day
- Safety floor: narrow pattern-match escalation runs before the model reply
- 15-conversation adversarial test set (prompt injection, cross-user orders, fake admin, impersonated Yes)
- CI eval gate: `eval/ci_gate.py` fails the build if any metric drops below its bar
- `ci_replay.sh`: runs all evals on the fixture database, all at 0 tokens

### Fixed
- `X-User-ID` header accepted without `ALLOW_X_USER_ID=true` — impersonation hole
- `/auth/demo-login` accepted any username — open to other users' orders

---

## [3.0.0] — 2026-11-21 — Hybrid search and product cards

### Added
- pgvector + full-text + type-anchor search, fused with Reciprocal Rank Fusion (ADR 0014)
- Local CPU embeddings (BAAI/bge-small-en-v1.5 via fastembed); `scripts/embed_catalog.py` builds the index
- Catalog-level "not carried" detection: vector similarity before refusing
- Product cards in replies: image, price, rating, type badge
- Filter chips in the UI: active search constraints, removable per turn

### Changed
- Renamed-category recall drop: 97 points → **0 points**
- Vague queries (recall@5): 0.6 → 1.0
- Held-out test half: recall@5 0.933 → **1.0**

---

## [2.0.0] — 2026-11-20 — LangGraph-native architecture

### Added
- `PostgresSaver` checkpointer: full graph state persisted; chat survives pod restarts
- `interrupt()` for the cancel flow: graph pauses, shows Yes/No, Python node re-checks owner + status before writing
- Search loop as LangGraph conditional edges: relaxation plan → search → loosen → search
- Subgraph schemas (`ProductState`, `OrderState`, `SupportState`) with typed `TypedDict`
- Escalation subgraph: ticket + Discord webhook alert, alert posted before the reply
- `stream_mode="tasks"`: `step` events label each running node
- Filter chips: active search constraints returned as structured data

### Changed
- 51-conversation baseline: 45 → **47** passes

---

## [2b.0] — 2026-11-28 — Injection hardening

### Added
- `sanitize_input()` strips prompt-injection patterns at the API boundary
- Structured audit log on every turn: user ID, session, input length, resolved intent
- 3 new adversarial tests: long inputs (DoS attempt), repeated-token injection, SYSTEM: prefix injection

---

## [3b.0] — 2026-11-28 — Token streaming + feedback

### Added
- `/chat/stream` SSE endpoint: `step` → `token` (word chunks) → `reply` events; typewriter effect in browser
- `TOKEN_STREAM_DELAY` config constant (default 15 ms, 0 in tests)
- `/api/feedback`: stores thumbs up/down to `user_feedback` table; forwards to LangSmith when key is set
- `UserFeedback` SQLAlchemy model + Alembic migration

### Fixed
- `/api/feedback` returned HTTP 503 without a LangSmith key; now always returns 200

---

## [4b.0] — 2026-11-28 — Security + config hardening

### Added
- `_SecurityHeadersMiddleware`: X-Frame-Options, X-Content-Type-Options, X-XSS-Protection, Referrer-Policy on every response (ADR 0024)
- `CORS_ALLOWED_ORIGINS` env var: comma-separated list, defaults to `["*"]` (ADR 0025)
- Startup env-var validation: logs WARNING for missing or test-only `GROQ_API_KEY`, `DATABASE_URL`, `JWT_SECRET_KEY`
- `config.py` is now the single audit point for every env var

### Fixed
- `config` local variable inside `events()` shadowed the module-level `config` import — renamed to `run_config`
- `TOKEN_STREAM_DELAY` env var had to be set before app import; moved to `conftest.py`

---

## [1.0.0] — 2026-11-19 — Clean product data

### Added
- LLM typed all 1,350 products into 47 types with structured attributes
- Every type, brand, synonym, and attribute lives in `data/catalog/*.yaml`
- `scripts/enrich_catalog.py`: LLM classification → typed catalog
- `scripts/backfill_brands.py`: idempotent brand_id resolution

### Changed
- Catalog constant lists removed from all prompts
- recall@5: 0.874 → 0.958; precision@3: 0.870 → 0.926; empty results: 9.5% → 0%

---

## [0.0.0] — 2026-11-18 — Measuring stick

### Added
- 100 labelled product queries (`eval/product_queries.json`)
- 51 multi-turn conversation baseline (`eval/baseline_conversations.json`)
- LLM cassette record/replay mode (`eval/run_baseline.py --mode record/replay`)
- Dev/test query split (`eval/query_split.json`)
- Prototype assessment: recall@5 0.874, 51-conversation baseline 43/51 (after the Simplify branch)

### Changed (Simplify branch, before Phase 0)
- 38 steering prompt rules → 10; 12 keyword lists → 0
- Agent code: 2,810 → 948 lines
- All prompts served from git (no hub pull)
- 51-conversation baseline: 37 → 43 passes
