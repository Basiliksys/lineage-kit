#!/usr/bin/env bash
set -euo pipefail

echo "==> Lineage Kit Setup (macOS / Linux)"

if [ ! -d ".venv" ]; then
  echo "Creating virtual environment (.venv)..."
  python3 -m venv .venv
fi

PY=".venv/bin/python"
echo "Installing optional helper packages..."
"$PY" -m pip install --upgrade pip --quiet
"$PY" -m pip install -r requirements.txt --quiet

echo "Validating demo GEDCOM tree..."
"$PY" scripts/gedcom_tools.py validate data/family.ged

echo "Running Verification Gate & building interactive offline HTML trees..."
"$PY" scripts/research_engine.py checkpoint

echo ""
echo "[DONE] Lineage Kit is ready!"
echo "  Private tree: exports/family_tree_private.html"
echo "  Public tree:  exports/family_tree_public.html"
echo "  New private workspace:"
echo "    .venv/bin/python scripts/init_workspace.py --target-dir ../my-family --root-name \"Ім'я Прізвище\" --place \"с. Назва\""
