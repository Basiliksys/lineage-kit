#!/usr/bin/env sh
# One-click setup for Lineage Kit v1.0.0 on macOS / Linux.
set -eu

REPO_ROOT="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
cd "$REPO_ROOT"
export PYTHONUTF8=1

if command -v python3 >/dev/null 2>&1; then
  PY=python3
elif command -v python >/dev/null 2>&1; then
  PY=python
else
  echo "[ERROR] Python 3.11+ not found in PATH." >&2
  exit 1
fi

if [ ! -x ".venv/bin/python" ]; then
  echo "[1/4] Creating virtual environment (.venv) ..."
  "$PY" -m venv .venv
fi

VENV_PY=".venv/bin/python"
if [ "${SKIP_OPTIONAL_PACKAGES:-0}" != "1" ] && [ -f "requirements.txt" ]; then
  echo "[2/4] Installing optional packages from requirements.txt (falling back to stdlib if offline) ..."
  "$VENV_PY" -m pip install --upgrade pip -q >/dev/null 2>&1 || true
  "$VENV_PY" -m pip install -r requirements.txt -q >/dev/null 2>&1 || echo "      (Offline / skipped optional wheels — stdlib core remains 100% functional)"
fi

echo "[3/4] Initializing local gitignored workspace & activating Git leak-guard hooks ..."
"$VENV_PY" lineage.py init
"$VENV_PY" lineage.py tree

echo "[4/4] Running workspace doctor & privacy leak-scan ..."
"$VENV_PY" lineage.py doctor
"$VENV_PY" lineage.py leak-scan --mode working-tree
"$VENV_PY" lineage.py leak-scan --mode exports

echo "[READY] Lineage Kit v1.0.0 initialized! Open exports/family_tree_private.html in your browser."
