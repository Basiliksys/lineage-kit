<#
.SYNOPSIS
    One-click setup for Lineage Kit v1.0.0 on Windows 11 / PowerShell.
.DESCRIPTION
    1. Creates local .venv (Python 3.11+) and optionally installs helper packages from requirements.txt.
    2. Initializes local gitignored data/ from synthetic sample_data/ and activates .githooks leak-guard.
    3. Validates GEDCOM, builds private & redacted public HTML trees, and runs leak-scan.
#>
[CmdletBinding()]
param(
    [switch]$SkipOptionalPackages,
    [switch]$OpenTree
)

Set-StrictMode -Version 3.0
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$env:PYTHONUTF8 = "1"

$RepoRoot = $PSScriptRoot
Push-Location -LiteralPath $RepoRoot
try {
    $PyCmd = $null
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $PyCmd = @("py", "-3")
    } elseif (Get-Command python -ErrorAction SilentlyContinue) {
        $PyCmd = @("python")
    } else {
        throw "Python 3.11+ was not found in PATH. Install Python 3.11+ from https://www.python.org/downloads/"
    }

    $VenvPy = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $VenvPy)) {
        Write-Host "[1/4] Creating virtual environment (.venv) ..." -ForegroundColor Cyan
        if ($PyCmd.Count -gt 1) {
            & $PyCmd[0] $PyCmd[1] -m venv .venv
        } else {
            & $PyCmd[0] -m venv .venv
        }
    }

    if (-not $SkipOptionalPackages -and (Test-Path -LiteralPath "requirements.txt")) {
        Write-Host "[2/4] Installing optional acceleration packages (Pillow, rapidfuzz, curl_cffi) ..." -ForegroundColor Cyan
        & $VenvPy -m pip install --upgrade pip --quiet
        & $VenvPy -m pip install -r requirements.txt --quiet
    } else {
        Write-Host "[2/4] Using zero-dependency Python stdlib mode ..." -ForegroundColor Cyan
    }

    Write-Host "[3/4] Initializing local gitignored workspace & activating Git leak-guard hooks ..." -ForegroundColor Cyan
    & $VenvPy lineage.py init
    & $VenvPy lineage.py tree

    Write-Host "[4/4] Running workspace doctor & privacy leak-scan ..." -ForegroundColor Cyan
    & $VenvPy lineage.py doctor
    & $VenvPy lineage.py leak-scan --mode working-tree
    & $VenvPy lineage.py leak-scan --mode exports

    $PrivTree = Join-Path $RepoRoot "exports\family_tree_private.html"
    Write-Host "`n[READY] Lineage Kit v1.0.0 is ready! Your data/ and exports/ folders are protected from Git leaks." -ForegroundColor Green
    if ($OpenTree -and (Test-Path -LiteralPath $PrivTree)) {
        Start-Process $PrivTree
    }
} finally {
    Pop-Location
}
