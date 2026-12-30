# One-click Windows PowerShell setup for Lineage Kit
param(
    [switch]$OpenTree
)

$ErrorActionPreference = "Stop"
Write-Host "==> Lineage Kit Setup (Windows)" -ForegroundColor Cyan

if (-not (Test-Path ".venv")) {
    Write-Host "Creating virtual environment (.venv)..."
    if (Get-Command py -ErrorAction SilentlyContinue) {
        py -3 -m venv .venv
    } else {
        python -m venv .venv
    }
}

$py = Join-Path (Get-Location) ".venv\Scripts\python.exe"
Write-Host "Installing optional helper packages..."
& $py -m pip install --upgrade pip --quiet
& $py -m pip install -r requirements.txt --quiet

Write-Host "Validating demo GEDCOM tree..."
& $py scripts/gedcom_tools.py validate data/family.ged

Write-Host "Running Verification Gate & building interactive offline HTML trees..."
& $py scripts/research_engine.py checkpoint

Write-Host "`n[DONE] Lineage Kit is ready!" -ForegroundColor Green
Write-Host "  Private tree: exports\family_tree_private.html"
Write-Host "  Public tree:  exports\family_tree_public.html"
Write-Host "  New private workspace:"
Write-Host "    .\.venv\Scripts\python.exe scripts/init_workspace.py --target-dir ..\my-family --root-name `"Ім'я Прізвище`" --place `"с. Назва`""

if ($OpenTree -and (Test-Path "exports\family_tree_private.html")) {
    Start-Process "exports\family_tree_private.html"
}
