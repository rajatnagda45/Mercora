# Mercora — common development tasks
# Requires: Python venv at venv/, Docker running, .env present.
# Colima users on macOS: set DOCKER_HOST=unix://$HOME/.colima/default/docker.sock

PYTHON   := venv/bin/python
PIP      := venv/bin/pip
BLACK    := venv/bin/black
PYTEST   := venv/bin/python -m pytest
UVICORN  := venv/bin/uvicorn

DB_URL   ?= postgresql://postgres:mypassword@localhost:5433/multi_agent_db
TEST_DB  ?= sqlite:///./test.db

.PHONY: help install up down test lint eval eval-retrieval eval-adversarial \
        eval-langsmith load clean

help:          ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
	  awk 'BEGIN{FS=":.*?## "}; {printf "  \033[36m%-20s\033[0m %s\n", $$1, $$2}'

# ── Environment ──────────────────────────────────────────────────────────────

install:       ## Create venv and install dependencies
	python3 -m venv venv
	$(PIP) install -r requirements.txt
	$(PIP) install black==26.5.1 flake8==7.3.0

# ── Stack ────────────────────────────────────────────────────────────────────

up:            ## Start the full stack (DB + app) in Docker
	docker compose up -d --build db mock-carrier-api
	@echo "Waiting for DB to be healthy…"
	@until docker exec multiagent-db pg_isready -U postgres -q; do sleep 1; done
	DATABASE_URL=$(DB_URL) $(PYTHON) -m alembic upgrade head
	DATABASE_URL=$(DB_URL) LANGCHAIN_TRACING_V2=false JWT_SECRET_KEY=local-dev-secret \
	  MOCK_CARRIER_API_URL=http://localhost:9000 \
	  $(UVICORN) app.main:app --host 0.0.0.0 --port 8000 --reload

down:          ## Stop all Docker services
	docker compose down

# ── Quality gates ─────────────────────────────────────────────────────────────

lint:          ## Run black (check) + flake8
	$(BLACK) --check app/ tests/ eval/
	flake8 app/ tests/ eval/

fmt:           ## Auto-format with black
	$(BLACK) app/ tests/ eval/

test:          ## Unit tests (no integration), coverage gate ≥89%
	DATABASE_URL=$(TEST_DB) GROQ_API_KEY=ci-mock-key LANGCHAIN_TRACING_V2=false \
	  $(PYTEST) -m "not integration" --cov=app --cov-fail-under=89 \
	  -p no:cacheprovider -q
	git checkout -q test.db 2>/dev/null || true

# ── Eval suite ────────────────────────────────────────────────────────────────

eval:          ## Replay all evals at 0 tokens against the CI fixture DB
	@echo "Needs CI_DATABASE_URL pointing at a restored ci_baseline.dump"
	CI_DATABASE_URL=$(CI_DATABASE_URL) bash eval/ci_replay.sh

eval-retrieval: ## Product-search metrics (replay, 0 tokens)
	BASELINE_DATABASE_URL=$(DB_URL) LANGCHAIN_TRACING_V2=false \
	  $(PYTHON) eval/run_split.py retrieval-local all PRODUCT_RANKER=off --mode replay

eval-adversarial: ## Adversarial safety set (replay, 0 tokens)
	BASELINE_DATABASE_URL=$(DB_URL) LANGCHAIN_TRACING_V2=false \
	  MOCK_CARRIER_API_URL=http://localhost:9000 JWT_SECRET_KEY=local-dev-secret \
	  $(PYTHON) eval/run_baseline.py --label local-adv --model openai/gpt-oss-20b \
	  --mode replay \
	  --conversations eval/adversarial_conversations.json \
	  --cassette eval/cassettes/adversarial_openai-gpt-oss-20b.json

eval-langsmith: ## LangSmith router eval (requires LANGCHAIN_API_KEY in .env)
	@echo "Step 1: push dataset (run once)"
	@echo "  $(PYTHON) app/evaluation/create_dataset.py"
	@echo "Step 2: run evaluation against live router"
	@echo "  DATABASE_URL=$(DB_URL) $(PYTHON) app/evaluation/run_eval.py"
	@echo "Step 3: view results at https://smith.langchain.com"
	@echo ""
	@echo "Requires LANGCHAIN_API_KEY and LANGCHAIN_PROJECT in .env or environment."
	@echo "The dataset 'multi-agent-ecommerce-eval' tests 35 router examples across"
	@echo "product/order/support/unclear intents with follow-up history."

# ── Load test ────────────────────────────────────────────────────────────────

load:          ## Smoke load test (5 users, 40 s, 0 tokens)
	SMOKE=1 USERS=5 DURATION=40s bash eval/loadtest/run.sh smoke

# ── Utility ──────────────────────────────────────────────────────────────────

clean:         ## Remove .pyc, __pycache__, .coverage, pytest-cache
	find . -type f -name "*.pyc" -delete
	find . -type d -name "__pycache__" -not -path "./venv/*" -exec rm -rf {} + 2>/dev/null; true
	rm -f .coverage
	rm -rf htmlcov/
