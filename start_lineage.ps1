Set-StrictMode -Version 3.0
$ErrorActionPreference = 'Stop'
if ($PSVersionTable.PSVersion.Major -ge 7) {
    $PSNativeCommandUseErrorActionPreference = $true
}
function Write-Utf8NoBom {
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)][string]$Content)
    [System.IO.File]::WriteAllText($Path, $Content, (New-Object System.Text.UTF8Encoding($false)))
}

$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

function Resolve-PythonCommand {
    $candidates = @(
        @{ Cmd = "uv";      Args = @("run", "python") },
        @{ Cmd = "py";      Args = @("-3") },
        @{ Cmd = "python3"; Args = @() },
        @{ Cmd = "python";  Args = @() }
    )
    foreach ($c in $candidates) {
        $found = Get-Command $c.Cmd -ErrorAction SilentlyContinue
        if (-not $found) { continue }
        # Guard against Windows 11 Microsoft Store 0-byte App Execution Alias stub
        if ($found.Source -like "*\Microsoft\WindowsApps\*") {
            try {
                & $found.Source @($c.Args + @("-c", "import sys; assert sys.version_info >= (3, 11)")) 2>$null
                if ($LASTEXITCODE -eq 0) { return $c }
            } catch { continue }
            continue
        }
        try {
            & $found.Source @($c.Args + @("-c", "import sys; assert sys.version_info >= (3, 11)")) 2>$null
            if ($LASTEXITCODE -eq 0) { return $c }
        } catch { continue }
    }
    throw "Python 3.11+ not found. Install via: winget install Python.Python.3.14  (or: winget install astral-sh.uv)"
}

Push-Location -LiteralPath $PSScriptRoot
try {
    $py = Resolve-PythonCommand
    Write-Host "[Lineage Kit] Using Python launcher: $($py.Cmd) $($py.Args -join ' ')" -ForegroundColor Cyan

    Write-Host "`n[1/4] Running preflight doctor..." -ForegroundColor Yellow
    & $py.Cmd @($py.Args + @("scripts/bootstrap_lineage.py", "doctor"))
    if ($LASTEXITCODE -ne 0) { throw "Doctor check failed" }

    Write-Host "`n[2/4] Initializing workspace, lessons playbook & FTS5 index..." -ForegroundColor Yellow
    & $py.Cmd @($py.Args + @("scripts/bootstrap_lineage.py", "init", "--demo"))
    if ($LASTEXITCODE -ne 0) { throw "Workspace init failed" }

    Write-Host "`n[3/4] Running AST & security quality gate..." -ForegroundColor Yellow
    & $py.Cmd @($py.Args + @("scripts/code_quality_gate.py", "--dir", "."))
    if ($LASTEXITCODE -ne 0) { throw "Quality gate failed" }

    Write-Host "`n[4/4] Running automated test suite..." -ForegroundColor Yellow
    & $py.Cmd @($py.Args + @("-m", "unittest", "discover", "-s", "scripts", "-p", "test_*.py"))
    if ($LASTEXITCODE -ne 0) { throw "Unit tests failed" }

    Write-Host "`n[READY] Lineage Kit verified! Open exports/family_tree_private.html or run: $($py.Cmd) $($py.Args -join ' ') scripts/bootstrap_lineage.py mcp-config" -ForegroundColor Green
} finally {
    Pop-Location
}
