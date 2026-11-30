# Contributing

## Ground rules

1. **Measure before and after.** Any change to prompts, search, data, or models needs a before/after eval run. The numbers go in the PR description (ADR 0004).
2. **Fix behaviour in code, data or tests — never with one-off prompt rules.** Each new prompt rule makes the next bug harder to find. Prompts stay under 40 lines (ADR 0010).
3. **Guardrails stay in Python.** Sign-in, order ownership, cancel-after-Yes, and escalation never go through the model (ADR 0002).
4. **`main` is live.** Render deploys every push without waiting for CI. Work on a branch, open a PR, let CI go green (ADR 0019).
5. **No secrets in git.** `.env`, API keys, and `helm/templates/secret.yaml` are git-ignored. Never commit them.

## Workflow

```
main ← PR (green CI only)
  └── your-branch  (small, conventional commits)
```

Conventional commit prefixes: `feat`, `fix`, `test`, `docs`, `ci`, `refactor`.

## Running locally

See [docs/SETUP.md](docs/SETUP.md) for the full setup and eval commands.

Quick check before opening a PR:

```bash
# Tests + coverage (needs ALLOW_X_USER_ID=true set for the test helpers)
DATABASE_URL=sqlite:///./test.db GROQ_API_KEY=ci-mock-key LANGCHAIN_TRACING_V2=false \
  python -m pytest -m "not integration" --cov=app

# Lint
black --check app/ tests/ eval/
flake8 app/ tests/ eval/

# Replay evals at 0 tokens (needs CI_DATABASE_URL pointing at the fixture DB)
bash eval/ci_replay.sh
```

## Cassettes and replays

The eval harnesses record LLM responses to cassette files. If your change alters a prompt, the replay will fail loudly — which is intentional. To re-record:

```bash
# Re-record the baseline cassette
python eval/run_baseline.py --label re-record --model openai/gpt-oss-20b --mode record

# Record missing query vectors (0 tokens)
VECTOR_CASSETTE_RECORD=1 python eval/run_baseline.py --label rec --model openai/gpt-oss-20b --mode replay
```

Always commit updated cassettes alongside the prompt change. Mention the before/after numbers in the PR.

## Adding a new eval case

If you found a failure scenario, add it to the right eval file (baseline, adversarial, or Q&A), record its cassette entry, and check that the CI gate catches a regression. Never lower a gate threshold to make something pass.

## ADRs

For a decision that would be costly to reverse, write an ADR in `docs/decisions/` and reference it in the PR. The template is at the bottom of [docs/decisions/README.md](docs/decisions/README.md).

## Code style

- Black + flake8 (CI enforces both).
- No multi-line docstrings or inline planning comments. If the why is non-obvious, one short comment is enough.
- No new agents, supervisor agents, or model-driven tool calling for deterministic flows (ADR 0009).
- Facts about products belong in the database, not in prompt constants (ADR 0005).
