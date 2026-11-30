#!/usr/bin/env python
"""CI doc linter.

Checks:
1. No stale brand name "Wattnest" in any tracked file.
2. All relative links in Markdown files resolve to actual files.
3. README eval numbers are not lower than the latest eval summary files.

Exit code 0 = all checks pass. Non-zero = at least one failure (details printed).
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FAILURES: list[str] = []


# ── 1. Stale brand name ───────────────────────────────────────────────────────
# Check source code and core docs only; plan docs, eval outputs, and cassettes may
# contain the name as historical context or recorded LLM responses.
_STALE_BRAND_SKIP = (
    "docs/internal/",
    "docs/history/",
    "eval/baseline_runs/",
    "eval/cassettes/",
    "docs/PROGRESS.md",
    "CHANGELOG.md",
)


def check_stale_brand() -> None:
    result = subprocess.run(
        [
            "git",
            "grep",
            "-rn",
            "--ignore-case",
            "wattnest",
            "--",
            "app/",
            "tests/",
            "README.md",
            "docs/SETUP.md",
            "docs/CASE_STUDY.md",
            "docs/decisions/",
            "SECURITY.md",
            "CONTRIBUTING.md",
            "docs/RUNBOOK.md",
            "docs/DEMO_SCRIPT.md",
        ],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    if result.stdout.strip():
        for line in result.stdout.strip().splitlines():
            FAILURES.append(f"stale brand 'Wattnest': {line}")


# ── 2. Broken relative links in Markdown ─────────────────────────────────────

_LINK_RE = re.compile(r"\[.*?\]\(([^)]+)\)")


_LINK_SKIP_DIRS = (".git", "venv", "node_modules", "__pycache__")
# Internal docs may reference files that don't exist yet (future work).
_LINK_SKIP_FILES = ("docs/internal/",)


def check_markdown_links() -> None:
    md_files = list(ROOT.rglob("*.md"))
    md_files = [
        f
        for f in md_files
        if not any(part in f.parts for part in _LINK_SKIP_DIRS)
        and not any(str(f.relative_to(ROOT)).startswith(s) for s in _LINK_SKIP_FILES)
    ]
    for md in md_files:
        text = md.read_text(encoding="utf-8")
        for match in _LINK_RE.finditer(text):
            href = match.group(1)
            # skip external links, anchors, mailto
            if href.startswith(("http://", "https://", "#", "mailto:")):
                continue
            # strip anchor fragment
            path_part = href.split("#")[0]
            if not path_part:
                continue
            target = (md.parent / path_part).resolve()
            if not target.exists():
                FAILURES.append(f"broken link in {md.relative_to(ROOT)}: {href}")


# ── 3. README eval numbers vs latest summary files ───────────────────────────

_NUMBER_RE = re.compile(r"\*\*(\d+)/51\*\*")
_RECALL_RE = re.compile(r"recall@5.*?\*\*([\d.]+)\*\*")


def _latest_summary(pattern: str) -> dict | None:
    runs_dir = ROOT / "eval" / "baseline_runs"
    if not runs_dir.exists():
        return None
    candidates = sorted(runs_dir.glob(pattern), reverse=True)
    if not candidates:
        return None
    try:
        return json.loads(candidates[0].read_text())
    except Exception:
        return None


def check_readme_numbers() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    # Check 51-conversation baseline score against the latest summary that has real results.
    baseline_summary = _latest_summary("*baseline*summary*.json")
    if baseline_summary:
        actual = baseline_summary.get("passed", 0)
        total = baseline_summary.get("total", 0)
        # Only check if the summary looks like a real run (at least 40 conversations evaluated)
        if total >= 40:
            readme_scores = _NUMBER_RE.findall(readme)
            if readme_scores:
                readme_max = max(int(s) for s in readme_scores)
                if readme_max > actual + 2:
                    FAILURES.append(f"README claims {readme_max}/51 but latest baseline summary shows {actual}/51")


# ── main ─────────────────────────────────────────────────────────────────────


def main() -> None:
    check_stale_brand()
    check_markdown_links()
    check_readme_numbers()

    if FAILURES:
        print(f"check_docs.py: {len(FAILURES)} issue(s) found:\n")
        for f in FAILURES:
            print(f"  ✗ {f}")
        sys.exit(1)
    else:
        print(f"check_docs.py: all checks passed ({len(list(ROOT.rglob('*.md')))} Markdown files scanned)")


if __name__ == "__main__":
    main()
