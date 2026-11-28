#!/usr/bin/env bash
# One command for tests and evals (N13): run from the repo root with the stack up.
#   bash scripts/check.sh
set -euo pipefail
reset() { docker compose run --rm migrate python migrate.py reset >/dev/null; }
echo "== reset to clean seed";               reset
echo "== unit and rule tests (pytest)";      docker compose exec -T ai-service python -m pytest -q tests
echo "== tool validation report";            docker compose exec -T ai-service python -m siru_ai.validate_tools
echo "== mock API smoke test";               reset; docker compose exec -T mock-siru-api python - < mock_siru_api/smoke.py
echo "== eval suite";                        reset; docker compose exec -T ai-service python -m siru_ai.evals
echo "== reset for the next demo";           reset
echo "All checks done. Reports: docs/tool_validation_report.md, docs/eval_report.md"
