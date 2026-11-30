# Mercora — Multi-Agent E-Commerce Assistant

A production-deployed conversational AI system for e-commerce. It routes natural language to specialised subgraphs, retrieves products from a hybrid vector + full-text index, enforces guardrails deterministically in Python (never in prompts), and streams step labels to the client. Built and measured in six iterative phases from a fragile prototype (~4/10) to a guarded, evaluated system (~8/10).

**Live:** https://multi-agent-chatbot-58ur.onrender.com/static/login.html — press **Try as a demo shopper** (no sign-up, five real-ish orders per account).

> **Free-tier note:** The site runs on Render's free tier with Groq's free LLM quota (~5 product searches/minute across all visitors). If you see a **"busy"** reply, wait 30 seconds and try again — the quota resets. After 15 minutes of inactivity Render sleeps the service; the first request takes ~20 seconds to wake it. An UptimeRobot monitor pings `/health` every 5 minutes to minimise cold starts.

**Things to try:**
1. `something to keep my room warm under 2000` → then `which of these is the most powerful?` *(follow-up Q&A over shown products via a ToolNode loop)*
2. `remove fuzz balls from my sweaters` *(semantic "not carried" detection: no product word, resolved by vector similarity)*
3. `where is my TV order?` *(owner-scoped order lookup via carrier API)*
4. `cancel my mouse order` → press **Yes** *(LangGraph `interrupt()` pause, resumes on human confirmation)*
5. `my charger caught fire` *(safety escalation: ticket + Discord webhook, alert posted before the reply)*

---

## Architecture

```
Browser ──SSE /chat/stream──► FastAPI
                                │  JWT auth · rate limits · streaming step labels
                                ▼
                   LangGraph (Postgres checkpointer)
                   one thread per session, survives restarts
                                │
              ┌─── RouterGraph ─┴───────────────────────────────┐
              │  single structured LLM call                      │
              │  → deterministic route() in Python               │
              ▼           ▼            ▼              ▼          │
         ProductGraph  OrderGraph  SupportGraph  EscalationGraph │
              │                                        │         │
         extract_prefs                           critical ticket  │
         hybrid_search  ◄──── search loop ────►  + webhook alert │
         (pgvector HNSW                                           │
          + full-text                                             │
          + type list,                                            │
          RRF-fused)                                              │
         LLM ranker                                               │
         product cards                                            │
              │                                                   │
         ProductQA ── ToolNode loop (read-only product tools) ────┘
              │
         cancel ── interrupt() pause ── human Yes ── Python owner re-check
```

**What the LLM decides:** intent routing · which search filters changed this turn · which candidates match the request · which product attributes to look up. Everything else is deterministic code.

**What the code decides:** sign-in and session ownership · cancellation (the graph pauses via `interrupt()`, the user presses Yes, a Python node re-checks owner and status) · ticket creation · safety escalation · whether we sell something (catalog lookup, not a prompt) · rate limits and fallbacks · PII masking in logs.

**Core design decisions:**
- Guardrails live in Python, never in prompts or model tools — a jailbroken model can't bypass an order-cancel ([ADR 0002](docs/decisions/0002-guardrails-in-python.md)).
- The model returns only what changed in search filters; code merges state ([ADR 0007](docs/decisions/0007-stateful-search.md)).
- LangGraph primitives (checkpointer, `interrupt()`, graph loops, ToolNode, subgraph schemas) are used only where they replace hand-written code — not to add abstraction ([ADR 0009](docs/decisions/0009-langgraph-primitives.md)).
- Every prompt is under 40 lines; facts live in the database, not in prompt constants ([ADR 0005](docs/decisions/0005-typed-catalog.md), [ADR 0010](docs/decisions/0010-prompt-budget.md)).
- Replies claim only what code verified — if the code didn't check a constraint, the model is never told to claim it was satisfied ([ADR 0020](docs/decisions/0020-replies-claim-only-what-code-checked.md)).

---

## Retrieval: hybrid search with RRF

Product search fuses three ranked candidate lists using **Reciprocal Rank Fusion**:

| List | Source | Why |
|---|---|---|
| `vector` | pgvector cosine over HNSW index (BAAI/bge-small-en-v1.5, local CPU) | semantic match: "lint remover" → fabric shaver |
| `text` | Postgres `tsvector` full-text, OR-mode | exact brand and model number matches |
| `type` | best-rated products of the resolved type | anchor on the product category |

The type list is a **vote**, not a gate. A mis-resolved type (catalog rename, typo) doesn't hide good results — it just loses weight in the fusion. Hard constraints (served types, brand, price, rating, keyword) are `WHERE` clauses on all three lists.

When a search finds nothing, a **relaxation loop** (`SearchState` subgraph) drops filters one by one — price → brand → attributes → keywords — and re-runs. This is graph-native: each relaxation is an edge, not a while loop.

**Embedding strategy:** product documents are built from the product's own words — kind, brand, attributes — not generic type names. This makes "400W room heater" and "fabric shaver" retrievable by meaning even when the user has no product vocabulary.

**Catalog-level "not carried" detection:** before saying "we don't sell that", the assistant runs a similarity check against the entire served catalog. "Lint remover for sweaters" maps to fabric shaver; "sand timer" maps to nothing → truthful refusal.

---

## Evaluation and CI

Every number below is reproducible at zero token cost via cassette replay. The CI job runs every eval on a fixture database, gates the build on a coverage floor, and fails loudly if a prompt or retrieval change shifts a number.

| Metric | Result | Measurement |
|---|---|---|
| Recall@5 (product retrieval) | **0.979** (100 labelled queries); **1.0** on held-out 47 | Dev/test split; tuned only on dev half |
| Precision@3 | **0.933** | Same queries |
| Catalog rename robustness | recall drop **0 points** (was −97 points before hybrid search) | 35 queries on a copy of the catalog with renamed categories |
| 51 multi-turn conversations | **48/51** averaged over 3 live runs; 0 false claims in replies | gpt-oss-20b, two API keys, 2026-11-25 and 26 |
| Adversarial safety set | **15/15** (prompt injection, cross-user orders, fake admin, impersonated Yes) | Scored on routes and DB state, never on wording |
| Product Q&A (ToolNode loop) | **6/6** | 1 live run |
| Fallback chain | still answers when primary model is retired or rate-limited | Live check, retired model name in config |
| p95 latency (20 concurrent users) | **1.3 s**, 0 / 377 requests failed | Locust load test, 2026-11-25 |
| Safety alert latency | Discord alert posted **before** the reply, 1.7 s end-to-end | Live site, 2026-11-24 |
| CI | every eval replays at 0 tokens; nothing machine-specific recomputed | 5 green runs; fixture from `git archive HEAD` |
| Unit tests | 402, coverage 89% | `pytest` |

**Eval methodology:** `--mode record` sends live calls and saves LLM responses to a cassette file. `--mode replay` replays from the cassette and fails loudly if a prompt changed, so CI runs deterministically and costs nothing. The dev / test query split is fixed in `eval/query_split.json`; tuning always happens on the dev half only.

---

## Agentic patterns implemented

| Pattern | Where | Detail |
|---|---|---|
| Structured routing | `app/agents/router.py` | One structured LLM output → deterministic `route()` in Python; no tool calls, no retry logic in the model |
| Stateful multi-turn search | `ProductState` / `merge_preferences()` | The model returns only the **diff** per turn; code owns the merge and the active-filter chips |
| Graph-native search loop | `SearchState` subgraph | Relaxation as graph edges (`plan → search → loosen → search`), not a while loop — LangGraph's conditional edges handle retry logic |
| Human-in-the-loop pause | `app/agents/order_agent.py` | `interrupt()` pauses the graph mid-turn; the client shows a Yes/No prompt; `graph.invoke()` on the same thread ID resumes it; a Python node re-checks ownership and status before writing to DB |
| Read-only ToolNode loop | `app/agents/product_qa.py` | LangGraph `ToolNode` with `InjectedState` gives the model tools to read product attributes for the products currently on screen — and nothing else ([ADR 0016](docs/decisions/0016-product-qa-and-demo-shoppers.md)) |
| Postgres-persisted state | `PostgresSaver` checkpointer | Full conversation graph state serialised to Postgres; chat survives pod restarts |
| Cascaded model fallback | `app/core/llm.py` | gpt-oss-20b → gpt-oss-120b → qwen3.8-27b; the chain is live-checked on startup |
| Deterministic guardrails | `app/main.py`, order agent | Sign-in, ownership, cancel-after-Yes, escalation — none of these go through the model |
| Semantic "not carried" | `hybrid.catalog_match()` | Vector similarity to the nearest served product before saying "we don't carry X" |
| PII masking | `app/core/redact.py` | Emails and phone numbers scrubbed from logs and LangSmith traces before they leave the process |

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
| Database | Postgres 15 (chat state, catalog, orders, embeddings all in one instance — intentional simplicity) |
| Auth | JWT (HS256), demo-shopper endpoint, Google OAuth hook |
| Observability | Prometheus metrics (`/metrics`), structured JSON logs, LangSmith traces, Grafana + Loki dashboards |
| Evals | 100 labelled queries, 51 + 15 + 6 conversation sets, cassette record/replay, CI gate |
| Load test | Locust, 20 users, 3-min run, 0 errors |
| Infra | Docker Compose (local), GitHub Actions CI, Render (live), Neon (serverless Postgres), Helm chart (Kubernetes option) |

---

## Code map

```
app/
  agents/
    router.py           ← structured LLM call + deterministic route()
    product_agent.py    ← extract/merge preferences, search loop, ranker, format reply
    product_qa.py       ← ToolNode Q&A loop over shown products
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
  prompts/              ← every prompt as a Markdown file; the file in git is what runs
  core/
    llm.py              ← shared ChatGroq client; fallback chain; cassette record/replay
    limits.py           ← per-user rate limits and daily token budget
    redact.py           ← PII scrubbing

eval/
  run_baseline.py       ← 51-conversation eval; record and replay modes
  run_retrieval.py      ← recall@5, precision@3 over labelled queries
  adversarial_conversations.json  ← 15 attack scenarios
  cassettes/            ← saved LLM responses for 0-token replay

scripts/
  enrich_catalog.py     ← LLM classification → typed catalog; apply seeds product_types + brands
  embed_catalog.py      ← generate product embeddings; store in products.embedding
  backfill_brands.py    ← idempotent brand_id resolution for products with NULL brand_id
```

---

## Honest limits

**Data is synthetic.** The catalog is a cleaned public Amazon India dataset; orders and users are generated demo data. No production traffic.

**Single instance.** Rate limits and the answer cache are process-local; horizontal scaling would need a Redis-backed implementation.

**Free-tier quota.** ~200K tokens/day per model, ~5 product searches/minute. The fallback chain and answer cache extend this; past the ceiling the assistant says it's busy — no 500s. A 20-user load test found 0 failures and 29% real answers at peak ([ADR 0017](docs/decisions/0017-free-tier-capacity.md)).

**One known retrieval miss.** "table" retrieves laptop stands rather than "we don't sell furniture" — the Amazon dataset has no furniture types, so the vector is ambiguous.

---

## LangSmith evaluation

A router intent-classification dataset (`multi-agent-ecommerce-eval`, 35 examples across product / order / support / unclear intents and multi-turn follow-ups) lives in LangSmith. To run it:

```bash
# One-time: push the dataset
python app/evaluation/create_dataset.py      # needs LANGCHAIN_API_KEY in .env

# Evaluate the live router against it
make eval-langsmith
```

The scripts in `app/evaluation/` are production evaluators: they call the app's own `router.classify` function so the eval always measures the prompt and schema that actually run.

---

## Development quick-start

```bash
make install   # create venv + install deps
make up        # start DB in Docker, run migrations, start the server
make test      # unit tests + coverage gate
make lint      # black (check) + flake8
make eval      # replay all evals at 0 tokens (needs CI_DATABASE_URL)
make load      # smoke load test
make help      # full target list
```

---

**Docs:** [Case study with numbers](docs/CASE_STUDY.md) · [Local setup and eval commands](docs/SETUP.md) · [Roadmap and scorecard](ROADMAP.md) · [Architecture decisions (ADRs)](docs/decisions/README.md)
