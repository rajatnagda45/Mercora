# ADR 0022 — Token streaming via SSE

**Date:** 2026-11-28  
**Status:** Accepted

## Context

The `/chat` endpoint returned the full reply in one HTTP response. For long product answers (100+ words) the browser showed nothing for 2–4 seconds, then the entire reply appeared. Users perceived the assistant as slow even when the backend was responding normally.

## Decision

Add a parallel `/chat/stream` endpoint that emits the same turn as Server-Sent Events:

1. `step` events label each LangGraph node as it runs (gives the user live progress).
2. After the graph completes, the reply text is split into 4-word chunks and yielded as `token` events with 15 ms between chunks.
3. A single `reply` event closes the stream with the full structured response (products, chips, action, run_id).

The delay (15 ms, `TOKEN_STREAM_DELAY` in `config.py`) is set to 0 in tests via `conftest.py` so no test sleeps.

Token events are suppressed for action turns (confirm cancel, etc.) where text is minimal and structure matters more than pacing.

## Consequences

- The browser creates a streaming bubble on the first token, removes the typing indicator, and appends chunks in real time — producing a typewriter effect without polling.
- The `reply` event carries the same schema as `/chat`, so the UI adds cards, chips and the feedback bar on the same event handler.
- Both endpoints share `finish_turn()` — behaviour is identical; only the delivery changes.
- Tests set `TOKEN_STREAM_DELAY=0` in `conftest.py` before the app import so the config constant is frozen at 0 before any test runs.

## Alternatives considered

**WebSocket:** bidirectional, but adds connection management complexity. SSE is one-directional and natively retried by browsers.

**Streaming from Groq:** true token-level streaming from the LLM. Requires restructuring the graph to pass a stream handle through subgraphs; the architecture gains weren't worth it for a demo portfolio. Word-chunk streaming already eliminates the perceived wait for most replies.
