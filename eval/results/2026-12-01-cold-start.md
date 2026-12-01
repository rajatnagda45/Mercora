# Cold start / warm latency — 2026-12-01

**git SHA:** 136212a  
**Live URL:** https://multi-agent-chatbot-58ur.onrender.com (Render free tier, Singapore)

## Warm latency (3 samples)

```bash
for i in 1 2 3; do
  curl -s -w "health: %{time_total}s\n" --connect-timeout 10 --max-time 15 \
    -o /dev/null "https://multi-agent-chatbot-58ur.onrender.com/health"
done
```

| Sample | /health latency |
|---|---|
| 1 | 302 ms |
| 2 | 153 ms |
| 3 | 171 ms |

Average: ~209 ms. Network is Singapore → local Mac.

## Cold start

App was warm during measurement; cold start could not be measured directly
(Render free tier puts the app to sleep after ~15 min of no requests).

Render free tier cold start is typically **10–30 s**. This is documented as a known
limitation in the README and CASE_STUDY.

The external uptime monitor (documented in Phase 5) sends a HEAD request to /health
every 5 minutes, which keeps the app warm during business hours but cannot prevent
sleep during long idle periods.

## UptimeRobot limits

- Free tier: 5-minute check interval
- Render free tier: sleeps after 15 minutes of no requests
- Gap: a 15-minute idle window between pings can still cause a cold start
- Mitigation: the monitor's ping typically arrives within the 15-minute window, reducing (not eliminating) cold starts

## Reduction options (for future work)

1. **Upgrade to Render paid tier**: eliminates cold start entirely
2. **Add a 1-minute cron job** (GitHub Actions scheduled workflow that pings /health): reduces cold-start window to 1 minute
3. **Keep fastembed warm**: the main startup cost is loading the BAAI/bge-small-en-v1.5 model (~2 s); it's already baked into the image, not downloaded at startup
