<#
.SYNOPSIS
    Manual sync of the Lineage project to Google Drive excluding heavy/secret items.
.DESCRIPTION
    Mirrors the entire repository (default: G:\My Drive\Lineage\Lineage_Sync), including
    inbox/ (findings.md), data/, exports/, reports/, docs/, scripts/, references/, lessons/, etc.,
    and generates 00_ARCHITECTURE_SNAPSHOT.md at the root of the synced folder.

    Excluded directories: .git, .venv, .venv_htr, scans (at any depth), backups, __pycache__, .pytest_cache
    Excluded files:       .env, .env.*, *.key, *.pem, *.pfx, *.p12, *.kdbx, *.secrets, id_rsa*, id_ed25519*,
                          *.pyc, *.pyo, *.db-wal, *.db-shm, *.lock, *.tmp, *.part, desktop.ini, Thumbs.db, ~$*
.NOTES
    Manual run only (no scheduled task popping up terminals):
      powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/sync_to_drive.ps1
#>

[CmdletBinding()]
param(
    [string]$RepoPath = "",
    [string]$DriveSyncPath = "G:\My Drive\Lineage\Lineage_Sync",
    [switch]$DryRun,
    [switch]$SkipLeakGuard
)

Set-StrictMode -Version 3.0
$ErrorActionPreference = 'Stop'
if ([string]::IsNullOrWhiteSpace($RepoPath)) {
    $RepoPath = Split-Path -Parent $PSScriptRoot
}
if ($PSVersionTable.PSVersion.Major -ge 7) {
    $PSNativeCommandUseErrorActionPreference = $true
}
function Write-Utf8NoBom {
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)][string]$Content)
    [System.IO.File]::WriteAllText($Path, $Content, (New-Object System.Text.UTF8Encoding($false)))
}
function Write-Log {
    param([string]$Message, [string]$Level = "INFO")
    $ts = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    Write-Output "[$ts] [$Level] $Message"
}
function Invoke-RoboSafe {
    param([string[]]$Arguments, [string]$Label)
    $prevNativeErr = if ($PSVersionTable.PSVersion.Major -ge 7) { $PSNativeCommandUseErrorActionPreference } else { $false }
    if ($PSVersionTable.PSVersion.Major -ge 7) { $PSNativeCommandUseErrorActionPreference = $false }
    try {
        $global:LASTEXITCODE = 0
        & robocopy @Arguments | Out-Null
        $rc = $LASTEXITCODE
    } finally {
        if ($PSVersionTable.PSVersion.Major -ge 7) { $PSNativeCommandUseErrorActionPreference = $prevNativeErr }
    }
    if ($rc -ge 8) {
        throw "Robocopy ($Label) failed with exit code $rc"
    }
    return $rc
}

$env:PYTHONUTF8 = "1"

if (-not (Test-Path -LiteralPath $RepoPath)) {
    throw "RepoPath not found: $RepoPath"
}

$driveRoot = Split-Path -Parent $DriveSyncPath
if (-not (Test-Path -LiteralPath $driveRoot)) {
    Write-Log "Google Drive path not mounted/accessible ($driveRoot); skipping sync cleanly." "WARN"
    exit 0
}

if (-not $DryRun) {
    try {
        $probeFile = Join-Path $driveRoot ".lineage_sync_probe.tmp"
        Write-Utf8NoBom -Path $probeFile -Content "ok"
        Remove-Item -LiteralPath $probeFile -Force
    } catch {
        Write-Log "Google Drive destination not writable ($driveRoot): $($_.Exception.Message)" "WARN"
        exit 0
    }
    New-Item -ItemType Directory -Force -Path $DriveSyncPath | Out-Null
}

$excludeDirs = @(
    ".git", ".venv", ".venv_htr", "scans", "pdfs", "gemini_slices", "backups", "__pycache__", ".pytest_cache"
)
$excludeFiles = @(
    ".env", ".env.*", "*.key", "*.pem", "*.pfx", "*.p12", "*.kdbx", "*.secrets",
    "id_rsa*", "id_ed25519*", "*.pyc", "*.pyo", "*.db-wal", "*.db-shm", "*.lock",
    "*.tmp", "*.part", "desktop.ini", "Thumbs.db", "~$*", "00_ARCHITECTURE_SNAPSHOT.md", "GEMINI.md"
)


# 0. Pre-flight DLP leak guard (blocks sync if working tree has PII/secrets)
$venvPy = Join-Path $RepoPath ".venv\Scripts\python.exe"
$pyBin = if (Test-Path -LiteralPath $venvPy) { $venvPy } else { "py" }
$leakScript = Join-Path $RepoPath "scripts\leak_guard.py"
if (-not $SkipLeakGuard -and (Test-Path -LiteralPath $leakScript)) {
    $hasPrivateData = Test-Path -LiteralPath (Join-Path $RepoPath "data\family.ged")
    $lgMode = if ($hasPrivateData) { "exports" } else { "working-tree" }
    Write-Log "Running pre-flight leak_guard.py (--mode $lgMode) ..."
    $lgArgs = if ($pyBin -eq "py") {
        @("-3", "-X", "utf8", $leakScript, "--repo-root", $RepoPath, "--mode", $lgMode)
    } else {
        @("-X", "utf8", $leakScript, "--repo-root", $RepoPath, "--mode", $lgMode)
    }
    $global:LASTEXITCODE = 0
    & $pyBin @lgArgs
    if ($LASTEXITCODE -ne 0) {
        throw "leak_guard.py blocked Drive sync (exit=$LASTEXITCODE). Fix PII/secrets or pass -SkipLeakGuard."
    }
    Write-Log "leak_guard.py ($lgMode) passed." "OK"
}

# 0.5 Refresh RESUME_HERE.md brief before mirroring
$resumeScript = Join-Path $RepoPath "scripts\generate_resume_brief.py"
if ((Test-Path -LiteralPath $resumeScript) -and (-not $DryRun)) {
    Write-Log "Generating RESUME_HERE.md ..."
    $resArgs = if ($pyBin -eq "py") {
        @("-3", "-X", "utf8", $resumeScript, "--repo", $RepoPath, "--out", (Join-Path $RepoPath "RESUME_HERE.md"))
    } else {
        @("-X", "utf8", $resumeScript, "--repo", $RepoPath, "--out", (Join-Path $RepoPath "RESUME_HERE.md"))
    }
    $global:LASTEXITCODE = 0
    & $pyBin @resArgs
    if ($LASTEXITCODE -ne 0) {
        Write-Log "generate_resume_brief.py returned exit=$LASTEXITCODE (continuing)." "WARN"
    }
}

# 1. Mirror full project -> Google Drive (never touches sibling items in G:\My Drive\Lineage\)
Write-Log "Syncing $RepoPath -> $DriveSyncPath (excluding .git, .venv, .venv_htr, scans, backups, .env, keys) ..."
$roboArgs = @(
    $RepoPath, $DriveSyncPath,
    "/MIR", "/FFT", "/XJ", "/COPY:DAT", "/DCOPY:DAT", "/R:1", "/W:1", "/NP", "/NFL", "/NDL",
    "/XD"
) + $excludeDirs + @("/XF") + $excludeFiles
if ($DryRun) { $roboArgs += "/L" }
$driveRc = Invoke-RoboSafe -Arguments $roboArgs -Label "DriveSync"
Write-Log "Robocopy finished (exit=$driveRc)." "OK"

# 2. Generate live aggregate architecture snapshot directly in the synced folder
$snapScript = Join-Path $RepoPath "scripts\generate_architecture_snapshot.py"
$snapOut = Join-Path $DriveSyncPath "00_ARCHITECTURE_SNAPSHOT.md"
$venvPy = Join-Path $RepoPath ".venv\Scripts\python.exe"
$pyBin = if (Test-Path -LiteralPath $venvPy) { $venvPy } else { "py" }
if (Test-Path -LiteralPath $snapScript) {
    Write-Log "Generating 00_ARCHITECTURE_SNAPSHOT.md ..."
    if (-not $DryRun) {
        $pyArgs = if ($pyBin -eq "py") {
            @("-3", "-X", "utf8", $snapScript, "--repo", $RepoPath, "--out", $snapOut, "--compact")
        } else {
            @("-X", "utf8", $snapScript, "--repo", $RepoPath, "--out", $snapOut, "--compact")
        }
        $global:LASTEXITCODE = 0
        & $pyBin @pyArgs
        if ($LASTEXITCODE -ne 0) {
            throw "generate_architecture_snapshot.py failed with exit code $LASTEXITCODE"
        }
    }
}

Write-Log "Drive sync complete -> $DriveSyncPath" "OK"
exit 0
