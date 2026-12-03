#!/usr/bin/env bash
# Security checks: known-vulnerable dependencies (pip-audit) and risky code patterns (bandit).
# Run after updates, or monthly:  ./scripts/audit.sh
set -uo pipefail
cd "$(dirname "$0")/.."
PY="${PY:-.venv/bin/python}"
"$PY" -m pip install -q pip-audit "bandit[toml]" >/dev/null 2>&1
echo "== Dependencies ==";  "$PY" -m pip_audit --progress-spinner off; a=$?
echo "== Code ==";          "$PY" -m bandit -q -c pyproject.toml -r vbhub; b=$?
[ $a -eq 0 ] && [ $b -eq 0 ] && echo "No issues found." || { echo "Issues found (see above)."; exit 1; }
