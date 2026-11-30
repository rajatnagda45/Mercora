#!/usr/bin/env bash
# start.sh — start the full local stack (macOS + Colima setup)
# Usage: bash start.sh
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

# ── 1. Ensure Colima (Docker VM) is running ───────────────────────────────────
if ! colima status 2>/dev/null | grep -q "colima is running"; then
  echo "Starting Colima..."
  colima start --cpu 4 --memory 6 --disk 60
fi

# ── 2. Start DB and mock-carrier (skip monitoring — no Desktop mount access) ──
echo "Starting Postgres + mock-carrier-api..."
docker compose up -d db mock-carrier-api

# Wait for Postgres to be healthy
echo "Waiting for Postgres..."
until docker exec multiagent-db pg_isready -U postgres -q 2>/dev/null; do sleep 1; done

# ── 3. Restore CI fixture if the catalog is empty ────────────────────────────
PRODUCT_COUNT=$(docker exec multiagent-db psql -U postgres -d multi_agent_db -tAc \
  "SELECT COUNT(*) FROM products;" 2>/dev/null || echo "0")
if [ "$PRODUCT_COUNT" -lt "100" ]; then
  echo "Restoring CI baseline catalog..."
  docker exec -i multiagent-db pg_restore -U postgres --no-owner --clean --if-exists \
    -d multi_agent_db < eval/fixtures/ci_baseline.dump
fi

# ── 4. Run migrations ─────────────────────────────────────────────────────────
echo "Running migrations..."
DATABASE_URL=postgresql://postgres:mypassword@localhost:5433/multi_agent_db \
  venv/bin/alembic upgrade head

# ── 5. Embed catalog if embeddings are missing ───────────────────────────────
EMBEDDED_COUNT=$(docker exec multiagent-db psql -U postgres -d multi_agent_db -tAc \
  "SELECT COUNT(*) FROM products WHERE embedding IS NOT NULL;" 2>/dev/null || echo "0")
if [ "$EMBEDDED_COUNT" -lt "100" ]; then
  echo "Embedding catalog (~30 s on CPU)..."
  DATABASE_URL=postgresql://postgres:mypassword@localhost:5433/multi_agent_db \
    venv/bin/python scripts/embed_catalog.py \
    --database-url postgresql://postgres:mypassword@localhost:5433/multi_agent_db
fi

# ── 6. Kill any existing uvicorn on :8000 ────────────────────────────────────
lsof -ti:8000 | xargs kill -9 2>/dev/null || true

# ── 7. Load .env into environment ────────────────────────────────────────────
set -a
source .env
set +a

# ── 8. Start FastAPI with correct DB URL for local access ────────────────────
export DATABASE_URL=postgresql://postgres:mypassword@localhost:5433/multi_agent_db
export MOCK_CARRIER_API_URL=http://localhost:9000

echo ""
echo "Starting backend at http://localhost:8000"
echo "Open http://localhost:8000/static/login.html and press 'Try as a demo shopper'"
echo ""
exec venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
