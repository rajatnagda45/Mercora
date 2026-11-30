# Runbook — Mercora

Operational reference for the live site and local stack. For setup instructions see [SETUP.md](SETUP.md).

**Live:** https://multi-agent-chatbot-58ur.onrender.com  
**Infra:** Render free web service (Singapore) + Neon serverless Postgres

---

## Health checks

| Check | Command | Expected |
|---|---|---|
| API alive | `curl https://multi-agent-chatbot-58ur.onrender.com/health` | `{"status":"ok"}` |
| Readiness | `curl https://multi-agent-chatbot-58ur.onrender.com/ready` | `{"status":"ready","db":"ok","llm_models_ready":N}` |
| Uptime monitor | UptimeRobot dashboard | HTTP check every 5 min; alerts by email |

If Render's service is sleeping (after 15 min inactivity), the first request wakes it (~20 s). UptimeRobot's 5-minute ping keeps it awake under normal use.

---

## Failure modes and responses

### "busy" reply to users (not a 500)

**Symptom:** Users receive `"I'm a bit busy right now — try again in a few seconds."` for most chat turns.  
**Cause:** All three LLM models have exhausted their quota (200K tokens/day each).  
**Check:** Groq dashboard → Usage. The fallback chain logs `[LLM] all models exhausted` at ERROR level.  
**Response:** Wait for quota reset (midnight UTC), or add a second Groq key in `.env.eval` and restart with `GROQ_API_KEY` from that key.

### Cold start latency (~20 s first response)

**Symptom:** First chat after a long idle period is very slow.  
**Cause:** Render free service slept after 15 minutes of inactivity.  
**Check:** UptimeRobot for recent downtime. Render dashboard → Logs for `Application startup`.  
**Response:** Normal — UptimeRobot pings every 5 minutes. If the monitor itself is down, check at uptimerobot.com.

### Database connection errors

**Symptom:** `/ready` returns `{"db":"error"}`, or logs show `OperationalError: server closed the connection unexpectedly`.  
**Cause:** Neon closes idle connections after 5 minutes (the pool uses `pool_pre_ping=True`, which should handle this).  
**Check:** Neon console → Connections.  
**Response:** `docker compose restart app` (local) or redeploy on Render (live). If persists, check `DATABASE_URL` is the **direct** (unpooled) Neon connection string.

### Discord safety alerts not arriving

**Symptom:** A safety escalation happened (logs show `[ESCALATION]`) but no Discord message.  
**Check:**
```bash
# Test the webhook directly
curl -X POST "$ESCALATION_WEBHOOK_URL" \
  -H 'Content-Type: application/json' \
  -d '{"content":"test from runbook"}'
```
**Cause:** Webhook URL expired or the Discord channel was deleted.  
**Response:** Recreate the webhook in Discord (channel Settings → Integrations → Webhooks), update `ESCALATION_WEBHOOK_URL` in Render's environment variables, redeploy.

### CI eval replay fails

**Symptom:** GitHub Actions `Replay Evals` job fails with `cassette miss: prompt changed`.  
**Cause:** A prompt file was changed without re-recording the cassette.  
**Response:** Re-record the affected cassette (see [CONTRIBUTING.md](../CONTRIBUTING.md)), commit the new cassette, push.

### Alembic multiple heads

**Symptom:** `alembic upgrade head` fails with `Multiple head revisions present`.  
**Cause:** Two migration files both claim to be the current head.  
**Response:**
```bash
alembic heads          # see the two head revisions
alembic merge heads    # creates a merge migration
alembic upgrade head
```

---

## Routine tasks

### Re-embed the catalog (after product data changes)

```bash
# Local
docker compose exec app sh -c 'python scripts/embed_catalog.py --database-url "$DATABASE_URL"'

# Against Neon (from local, with direct URL)
python scripts/embed_catalog.py --database-url "$LIVE_DATABASE_URL"
```

### Add query vectors for new eval cases (0 tokens)

```bash
VECTOR_CASSETTE_RECORD=1 python eval/run_baseline.py \
  --label rec --model openai/gpt-oss-20b --mode replay
# repeat for adversarial and Q&A suites if affected
```

### Run a live eval (costs ~60K tokens per suite per run)

```bash
python eval/run_baseline.py --label live-$(date +%Y%m%d) \
  --model openai/gpt-oss-20b --runs 1
```

### Restore the CI fixture to local Postgres

```bash
docker exec -i multiagent-db pg_restore -U postgres --no-owner --clean --if-exists \
  -d multi_agent_db < eval/fixtures/ci_baseline.dump
docker compose exec app alembic upgrade head
docker compose exec app sh -c 'python scripts/embed_catalog.py --database-url "$DATABASE_URL"'
docker compose restart app
```

### Redeploy to Render manually

Push to `main` through a PR. Render deploys automatically on every push to `main`. No manual deploy step needed; CI must be green first (ADR 0019).

---

## Logs

**Local:**
```bash
docker compose logs -f app
```

**Render:** Dashboard → Your service → Logs tab. Filter for `ERROR` or `[LLM]`.

**Key log patterns:**

| Pattern | Meaning |
|---|---|
| `STARTUP \| env var 'GROQ_API_KEY' missing or test-only` | Key not set or set to placeholder |
| `[LLM] fallback to <model>` | Primary model rate-limited; using fallback |
| `[LLM] all models exhausted` | All quota used; "busy" replies in effect |
| `[ESCALATION] safety ticket created` | Safety escalation fired; check Discord |
| `Feedback DB error` | DB write for user feedback failed; check DB connection |
| `LangSmith feedback skipped` | LangSmith key not set or rate-limited; not critical |

---

## Environment variables reference

All env vars live in `app/core/config.py`. See `.env.example` for the full list with comments.

| Variable | Required | Default | Notes |
|---|---|---|---|
| `DATABASE_URL` | Yes | — | Postgres connection string |
| `GROQ_API_KEY` | Yes | — | Primary LLM key |
| `JWT_SECRET_KEY` | Yes | — | Sessions reset on restart if not set |
| `TOKEN_STREAM_DELAY` | No | `0.015` | Seconds between token chunks in `/chat/stream` |
| `CORS_ALLOWED_ORIGINS` | No | `["*"]` | Comma-separated; set your domain in production |
| `ESCALATION_WEBHOOK_URL` | No | (log only) | Discord/Slack incoming webhook |
| `ALLOW_X_USER_ID` | No | `false` | Never set `true` in production |
