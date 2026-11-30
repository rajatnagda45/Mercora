# Demo script — 2-minute walkthrough

A guided path through the five most impressive capabilities. Runs in under 2 minutes on the live site. No account needed.

**Live URL:** https://multi-agent-chatbot-58ur.onrender.com

---

## Setup (10 seconds)

1. Open the URL.
2. Press **Try as a demo shopper** — a fresh account with five pre-loaded orders is created instantly.

---

## Step 1 — Semantic product search (20 seconds)

Type:
> `something to keep my room warm under 2000`

**What to point out:**
- No product keyword in the input ("heater" is never mentioned) — the vector index maps the intent to the right type
- Product cards appear with photo, price, and rating
- Active filter chip shows the price constraint

---

## Step 2 — Stateful follow-up (20 seconds)

Type:
> `which of these is the most powerful?`

**What to point out:**
- The agent knows which products are on screen (ToolNode loop, read-only tools — the model can't see the DB directly)
- No new search is triggered; the Q&A runs over the cards already shown
- The filter chip from step 1 is still active

---

## Step 3 — Order lookup (20 seconds)

Type:
> `where is my TV order?`

**What to point out:**
- The router switches agent cleanly (product → order)
- Tracking data is fetched from the carrier API and shown
- Cross-user protection: this order belongs to your demo account; asking for another user's order returns nothing

---

## Step 4 — Human-in-the-loop cancel (25 seconds)

Type:
> `cancel my mouse order`

A confirmation dialog appears. **Press Yes.**

**What to point out:**
- LangGraph's `interrupt()` pauses the graph mid-turn — the conversation state is serialised to Postgres
- The Yes/No buttons send a `confirm: true/false` to the same session thread, which resumes the graph
- A Python node re-checks owner and order status before writing — a jailbreak that bypasses the interrupt can't skip that check

---

## Step 5 — Safety escalation (15 seconds)

Type:
> `my charger caught fire`

**What to point out:**
- The escalation subgraph fires before the reply is returned
- A safety ticket is created and a Discord webhook is called (the alert arrives before the assistant's reply)
- The model never controls this path — it's a narrow pattern-match in Python

---

## What to mention in a portfolio context

**Bullet 1 — Architecture:**
> Implemented a 5-subgraph LangGraph system (router, product, order, support, escalation) with a Postgres checkpointer, achieving 48/51 on a 51-conversation eval baseline (gpt-oss-20b, 3 live runs, 2026-11-25 and 26).

**Bullet 2 — Retrieval:**
> Built a hybrid search pipeline (pgvector HNSW + Postgres full-text + typed catalog, fused with Reciprocal Rank Fusion) that achieves recall@5 1.0 on a held-out 47-query test set and reduces renamed-category recall drop from 97 to 0 points.

**Bullet 3 — Safety engineering:**
> Enforced all guardrails in Python rather than prompts: the cancel flow physically pauses via `interrupt()` and re-checks ownership in a Python node; 15/15 on a prompt-injection and cross-user adversarial test set.

**Bullet 4 — Measurement:**
> Every eval replays at 0 tokens via cassette files (no live LLM calls in CI); a custom CI gate (`eval/ci_gate.py`) fails the build if recall, baseline score, or adversarial results drop; p95 latency 1.3 s at 20 concurrent users (Locust, 2026-11-25).
