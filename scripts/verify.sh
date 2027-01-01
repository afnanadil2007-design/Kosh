#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
export KOSH_OLLAMA_ENABLED=0 KOSH_FREE_MODEL_ENABLED=0 KOSH_MODEL_ENABLED=0
export KOSH_ASSISTANT_ENABLED=0 KOSH_NEWS_ENABLED=0 KOSH_RESEARCH_LIVE=0 KOSH_GDELT_ENABLED=0
uv lock --check
uv sync --frozen --extra mcp --managed-python
.venv/bin/ruff check backend scripts
.venv/bin/ruff format --check backend scripts
.venv/bin/mypy
.venv/bin/pytest -q
.venv/bin/python scripts/contracts.py --check
npm run format --prefix frontend
npm run lint --prefix frontend
npm run typecheck --prefix frontend
npm run build --prefix frontend
# Full dev-tool advisory results are retained in final evidence; never force a major upgrade.
npm audit --omit=dev --prefix frontend --audit-level=low
.venv/bin/python scripts/evaluate.py
.venv/bin/python scripts/evaluate_assistant.py development-v1
npm run test:product --prefix frontend
