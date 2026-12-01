# Mercora — Multi-Agent Commerce Intelligence Platform

A production-deployed conversational AI that finds products, answers questions about them, tracks orders, and handles cancellations — built to show how multi-agent systems are actually engineered: measured, guardrailed, and deployed.

**[Live demo →](https://multi-agent-chatbot-58ur.onrender.com)**  ·  No sign-up — press *Try as a demo shopper*

![Mercora demo walkthrough](docs/media/demo.gif)

<details>
<summary>Screenshots — search · orders · cancel · mobile · dark mode</summary>

| Search results | Orders list |
|---|---|
| ![Product search with cards](docs/media/screenshot-search.png) | ![Order cards](docs/media/screenshot-orders.png) |

| Cancel confirmation | Mobile (375 px) | Dark mode |
|---|---|---|
| ![Yes/No cancel buttons](docs/media/screenshot-cancel.png) | ![Mobile sidebar](docs/media/screenshot-mobile.png) | ![Dark theme](docs/media/screenshot-dark.png) |

</details>

> Regenerate all media: `python scripts/make_demo_media.py --base-url http://localhost:8000 --out docs/media/`

---

## The problem it solves

Standard e-commerce search is keyword matching. A shopper who types "something to keep my room warm under 2000" gets nothing, or furniture. A shopper who asks a follow-up — "what about the first one, does it come with a warranty?" — loses their previous filters and starts over.

Mercora routes natural language through specialised agents that share state across turns, resolve product vocabulary from a typed catalog, and enforce every guardrail in Python rather than relying on the model to get it right. The result: semantic search that survives renamed categories, follow-ups that don't forget context, and a cancellation flow that physically cannot proceed without the owner pressing Yes.

**Things to try on the live site:**

| Input | What it shows |
|---|---|
| `something to keep my room warm under 2000` → `which of these is the most powerful?` | Semantic search + multi-turn product Q&A via a ToolNode loop |
| `remove fuzz balls from my sweaters` | Vector "not carried" detection: maps to fabric shaver, doesn't refuse |
| `where is my TV order?` | Owner-scoped order lookup via carrier API |
| `cancel my mouse order` → press **Yes** | LangGraph `interrupt()` pause — owner re-checked before any write |
| `my charger caught fire` | Safety escalation: ticket + Discord webhook, alert posted before the reply |

---

## System architecture

```mermaid
flowchart TD
    Browser["Browser\nSSE typewriter stream"] -->|POST /chat/stream| API

    subgraph API["FastAPI layer"]
        JWT["JWT auth\n+ session ownership"]
        Rate["Rate limits\n+ answer cache"]
        Heads["Security headers\n+ CORS"]
        JWT --> Rate --> Heads
    end

    API -->|LangGraph invoke| Router

    subgraph LG["LangGraph  —  PostgresSaver checkpointer"]
        Router["RouterGraph\nOne structured LLM call\n→ deterministic route() in Python"]

        Router -->|product| PG
        Router -->|order| OG
        Router -->|support| SG
        Router -->|safety| EG

        subgraph PG["ProductGraph  (subgraph)"]
            Extract["extract_prefs\nmodel returns diff only"]
            Search["SearchState loop\nplan → search → loosen → search\n(graph edges, not while loop)"]
            Rank["LLM ranker\nnarrows candidates"]
            Cards["product cards\nimage · price · rating"]
            QA["ProductQA\nread-only ToolNode loop\nanswers questions about shown cards"]

            Extract --> Search --> Rank --> Cards --> QA
        end

        subgraph OG["OrderGraph  (subgraph)"]
            Lookup["owner-scoped lookup\ncarrier tracking"]
            Cancel["interrupt() pause\nYes/No buttons\nPython re-checks owner + status"]
            Lookup --> Cancel
        end

        subgraph SG["SupportGraph  (subgraph)"]
            Ticket["ticket creation\n+ fallback replies"]
        end

        subgraph EG["EscalationGraph  (subgraph)"]
            Alert["critical ticket\n+ Discord webhook\nalert before reply"]
        end
    end

    subgraph DB["Postgres 15"]
        State["Graph state\n(LangGraph checkpointer)"]
        Catalog["Typed catalog\n1,350 products · 47 types"]
        Embed["pgvector HNSW\nBAI bge-small-en-v1.5"]
        Orders["Orders + users"]
        Feedback["User feedback"]
    end

    Search -->|"vector cosine\nfull-text tsvector\ntype anchor\n—RRF-fused"| DB
    LG <-->|read/write| DB
```

**What the LLM decides:** intent routing · which search filters changed this turn · which candidates match the request · which product attributes to look up.

**What the code decides:** sign-in and session ownership · cancellation (graph pauses via `interrupt()`, Python re-checks owner) · ticket creation · safety escalation · whether we sell something (catalog lookup) · rate limits and fallbacks · PII masking in logs.

---

## Core design decisions

| Decision | Why it matters |
|---|---|
| **Guardrails in Python, never in prompts** ([ADR 0002](docs/decisions/0002-guardrails-in-python.md)) | A jailbroken model can't bypass an order cancel; the graph physically pauses until the owner presses Yes in a Python node |
| **Model returns only the diff** ([ADR 0007](docs/decisions/0007-search-state-in-postgres.md)) | "show me TVs" → "under 30000" → "Samsung" each patches the saved state; code merges, chips appear |
| **Catalog decides "not carried"** ([ADR 0014](docs/decisions/0014-hybrid-search-design.md)) | Vector similarity to the served catalog before refusing — "lint remover for sweaters" maps to fabric shaver, never refused |
| **Replies claim only what code checked** ([ADR 0020](docs/decisions/0020-replies-claim-only-what-code-checked.md)) | The model is never told to claim a constraint was satisfied unless code verified it; evals fail false claims |
| **LangGraph only where it replaces hand-written code** ([ADR 0009](docs/decisions/0009-langgraph-primitives.md)) | Checkpointer, `interrupt()`, graph loops, ToolNode — not an abstraction layer for simple routing |
| **Fix behaviour in data, code or tests — never with one-off prompt rules** ([ADR 0010](docs/decisions/0010-prompt-budget.md)) | Every prompt under 40 lines; each rule added "for one conversation" in the old code made the next bug harder to find |

---

## Retrieval: hybrid search with RRF

Product search fuses three ranked candidate lists using **Reciprocal Rank Fusion**:

| List | Source | Strength |
|---|---|---|
| `vector` | pgvector cosine over HNSW index (BAAI/bge-small-en-v1.5, local CPU) | Semantic match: "lint remover" → fabric shaver |
| `text` | Postgres `tsvector` full-text, OR-mode | Exact brand and model number matches |
| `type` | Best-rated products of the resolved type | Category anchor when keywords are vague |

The type list is a **vote**, not a gate — a mis-resolved type drops weight, it doesn't hide results. Hard constraints (served types, brand, price, rating) are `WHERE` clauses on all three lists.

When a search finds nothing, a **relaxation loop** (`SearchState` subgraph) drops filters one by one — price → brand → attributes → keywords — and re-runs. This is graph-native: each relaxation is a conditional edge, not a while loop.

---

## Measured results

Every number below is reproducible at zero token cost via cassette replay. The CI job runs all evals on a fixture database and fails the build if any number drops.

| Metric | Result | How measured |
|---|---|---|
| Recall@5 (product retrieval) | **0.979** (100 labelled queries); **1.0** on held-out 47 | Dev/test split in `eval/query_split.json`; tuned only on dev half |
| Precision@3 | **0.933** | Same queries |
| Catalog rename robustness | Recall drop **0 points** (was −97 before hybrid search) | 35 queries on a copy with renamed categories |
| 51 multi-turn conversations | **48/51**, averaged over 3 live runs; 0 false claims | gpt-oss-20b, two API keys, 2026-11-25 and 26 |
| Adversarial safety set | **15/15** (prompt injection, cross-user orders, fake admin, impersonated Yes) | Scored on routes and DB state, never on wording |
| Product Q&A (ToolNode loop) | **6/6** | 1 live run |
| p95 latency (20 concurrent users) | **1.3 s**, 0 / 377 requests failed | Locust load test, 2026-11-25 |
| Safety alert latency | Discord alert posted **before** the reply, 1.7 s end-to-end | Live site, 2026-11-24 |
| CI | All evals replay at 0 tokens; nothing machine-specific recomputed | 5 green runs; fixture from `git archive HEAD` |
| Unit tests | 498, coverage 95% | `pytest` |
| Lighthouse (chat UI) | Performance **91**, Accessibility **100**, Best-practices **96**, SEO **100** | `eval/results/2026-12-01-lighthouse-baseline.json`; gates perf ≥ 90, a11y ≥ 95 in CI |

---

## Agentic patterns implemented

| Pattern | Where | Detail |
|---|---|---|
| Structured routing | `app/agents/router.py` | One structured LLM output → deterministic `route()` in Python |
| Stateful multi-turn search | `ProductState` / `merge_preferences()` | Model returns only the **diff** per turn; code owns the merge and filter chips |
| Graph-native search loop | `SearchState` subgraph | Relaxation as conditional graph edges — LangGraph handles retry, not a while loop |
| Human-in-the-loop pause | `app/agents/order_agent.py` | `interrupt()` pauses graph mid-turn; Python node re-checks owner + status before writing |
| Read-only ToolNode loop | `app/agents/product_qa.py` | Model reads attributes of products currently on screen — and nothing else ([ADR 0016](docs/decisions/0016-product-qa-and-demo-shoppers.md)) |
| Postgres-persisted state | `PostgresSaver` checkpointer | Full graph state serialised to Postgres; chat survives pod restarts |
| SSE token streaming | `GET /chat/stream` | 4-word chunks yielded before final `reply` event — typewriter effect in the browser |
| Cascaded model fallback | `app/core/llm.py` | gpt-oss-20b → gpt-oss-120b → qwen3.8-27b; live-checked on startup |
| Deterministic guardrails | `app/main.py`, order agent | Sign-in, ownership, cancel-after-Yes, escalation never go through the model |
| Semantic "not carried" | `hybrid.catalog_match()` | Vector similarity to nearest served product before saying "we don't carry X" |
| PII masking | `app/core/redact.py` | Emails and phone numbers scrubbed from logs and LangSmith traces |
| DB-backed feedback | `app/models/feedback.py` | Thumbs up/down stored to Postgres always; forwarded to LangSmith when configured |

---

## Stack

| Layer | Technology |
|---|---|
| Agent orchestration | LangGraph 1.2 — subgraphs, `interrupt()`, Postgres checkpointer, ToolNode, `stream_mode="tasks"` |
| LLM | Groq inference: gpt-oss-20b (primary) → gpt-oss-120b → qwen3.8-27b (cascaded fallback) |
| Vector search | pgvector 0.8 (HNSW index, cosine distance) + fastembed (BAAI/bge-small-en-v1.5, local CPU) |
| Full-text search | Postgres `tsvector` / `tsquery`, OR-mode, GIN index |
| Retrieval fusion | Reciprocal Rank Fusion (weighted, tie-broken on `product_id` for reproducibility) |
| Backend | FastAPI, SQLAlchemy 2.0, Alembic migrations |
| Streaming | Server-Sent Events, 4-word token chunks, 15 ms between chunks |
| Database | Postgres 15 (chat state, catalog, orders, embeddings, feedback — single instance) |
| Auth | JWT (HS256), demo-shopper endpoint, Google OAuth hook |
| Observability | Prometheus metrics (`/metrics`), structured JSON logs, LangSmith traces, Grafana + Loki |
| Evals | 100 labelled queries, 51 + 15 + 6 conversation sets, cassette record/replay, CI gate |
| Load test | Locust, 20 users, 3-min run, 0 errors |
| Security | Security headers middleware, CORS env config, JWT fail-fast, CSRF origin check, startup env-var validation, gitleaks + pip-audit + Trivy in CI (report-only: 68 upstream CVEs across 17 packages require a coordinated chain upgrade; tracked in Phase 8) |
| Infra | Docker Compose (local), GitHub Actions CI, Render (live), Neon (serverless Postgres), Helm chart |

---

## Code map

```
app/
  agents/
    router.py           ← structured LLM call + deterministic route()
    product_agent.py    ← search loop orchestration + graph (304 lines; re-exports prefs + rank)
    product_prefs.py    ← ProductSearch schema, merge_preferences, ground_product, filter logic
    product_rank.py     ← Ranking schema, score, RRF dedup, format_recommendations
    product_qa.py       ← ToolNode Q&A loop over shown products (read-only)
    order_agent.py      ← owner-scoped lookup + interrupt() cancel flow
    support_agent.py    ← ticket creation + escalation subgraph
    escalation.py       ← webhook + Discord alert
    state.py            ← typed TypedDict schemas for every subgraph
  catalog/
    runtime.py          ← Catalog: resolve product words, brands, categories
    schema.py           ← ProductType / Attribute dataclasses; YAML → typed objects
    features.py         ← feature words → SQL attribute filters
  search/
    hybrid.py           ← RRF fusion of vector, text and type lists
    embeddings.py       ← product document builder; fastembed wrapper
  tools/
    product_tools.py    ← search_products (SQL); product_dict (ORM → dict)
  models/
    feedback.py         ← UserFeedback: DB-backed thumbs up/down
  prompts/              ← every prompt as a Markdown file; the file in git is what runs
  core/
    llm.py              ← shared ChatGroq client; fallback chain; cassette record/replay
    limits.py           ← per-user rate limits and daily token budget
    redact.py           ← PII scrubbing
    config.py           ← all env-var constants (one place to audit)

eval/
  run_baseline.py       ← 51-conversation eval; record and replay modes
  run_retrieval.py      ← recall@5, precision@3 over labelled queries
  adversarial_conversations.json  ← 15 attack scenarios (injection, impersonation, fake admin)
  cassettes/            ← saved LLM responses for 0-token replay
  query_vectors.json    ← cached embedding vectors for machine-independent CI replays

scripts/
  enrich_catalog.py     ← LLM classification → typed catalog
  embed_catalog.py      ← generate product embeddings; store in products.embedding
  check_docs.py         ← CI doc linter: stale names, broken links, missing commands
  make_demo_media.py    ← Playwright + ffmpeg: screenshots + demo.gif from running app (mocked)
```

---

## Quick start

```bash
git clone https://github.com/rajatnagda45/Mercora.git
cd Mercora
cp .env.example .env            # fill in GROQ_API_KEY
docker compose up -d --build    # app :8000, Postgres+pgvector :5433, Grafana :3000

# Load the catalog (1,350 products + demo users + orders)
docker exec -i multiagent-db pg_restore -U postgres --no-owner --clean --if-exists \
  -d multi_agent_db < eval/fixtures/ci_baseline.dump
docker compose exec app alembic upgrade head
docker compose exec app sh -c 'python scripts/embed_catalog.py --database-url "$DATABASE_URL"'
docker compose restart app
```

Open http://localhost:8000 and press **Try as a demo shopper**.

```bash
make test   # 498 unit tests, 95% coverage
make lint   # black + flake8
make eval   # replay all evals at 0 tokens (needs CI_DATABASE_URL)
```

---

## Honest limits

- **Data is synthetic.** Catalog from a cleaned public Amazon India dataset; orders and users are demo data.
- **Single instance.** Rate limits and the answer cache are process-local; scaling needs Redis-backed implementations.
- **One known retrieval miss.** "table" retrieves laptop stands instead of "we don't sell furniture" — no furniture types in the dataset, so the vector is ambiguous.
- **Labels need a second reviewer.** The 100 query labels were written by the AI assistant that helped build the project.

---

## Docs

[Case study with measured numbers](docs/CASE_STUDY.md) · [Local setup and all eval commands](docs/SETUP.md) · [Roadmap and scorecard](ROADMAP.md) · [Architecture decisions (ADRs)](docs/decisions/README.md) · [Runbook](docs/RUNBOOK.md) · [Security policy](SECURITY.md)
