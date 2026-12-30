<#
.SYNOPSIS
    Deploy and verify the hardened Lineage Kit 3-tier toolkit (Checkpoint 03) on Windows 11 (NTFS).
.DESCRIPTION
    1. Sets PYTHONUTF8=1 for the current session and user profile (PEP 686).
    2. Backs up existing scripts/config in the target repository directory before deploying.
    3. Copies all 13 audited Python tools, opencode.hardened.json, omniroute.hardened.env.example,
       backup_to_drive.ps1, family.ged, tree_template.html, and family_tree_private.html.
    4. Builds the dual SQLite FTS5 + Daitch-Mokotoff index, verifies GEDCOM 5.5.1 provenance,
       runs audit_health.py, and executes the full test_lineage_suite.py verification suite.
    5. Optionally registers a headless daily Windows Task Scheduler job for backup_to_drive.ps1.
#>
[CmdletBinding()]
param(
    [string]$SourceDir = (Split-Path -Parent $PSScriptRoot),
    [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$DriveBackupDir = "G:\My Drive\LineageKit_Backup",
    [switch]$OverwriteCanonicalData,
    [switch]$RegisterBackupTask,
    [switch]$SkipTests
)

Set-StrictMode -Version 3.0
$ErrorActionPreference = 'Stop'
if ($PSVersionTable.PSVersion.Major -ge 7) {
    $PSNativeCommandUseErrorActionPreference = $true
}
function Write-Utf8NoBom {
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)][string]$Content)
    [System.IO.File]::WriteAllText($Path, $Content, (New-Object System.Text.UTF8Encoding($false)))
}
function Copy-ItemWithRetry {
    param([Parameter(Mandatory)][string]$Source, [Parameter(Mandatory)][string]$Destination, [int]$MaxAttempts = 5)
    for ($attempt = 1; $attempt -le $MaxAttempts; $attempt++) {
        try {
            Copy-Item -LiteralPath $Source -Destination $Destination -Force -ErrorAction Stop
            return
        } catch [System.IO.IOException] {
            if ($attempt -eq $MaxAttempts) { throw }
            Start-Sleep -Milliseconds (300 * [math]::Pow(2, $attempt - 1))
        }
    }
}
$env:PYTHONUTF8 = "1"
[Environment]::SetEnvironmentVariable("PYTHONUTF8", "1", "User")

Write-Host "[1/5] Preparing target directories in $RepoRoot ..." -ForegroundColor Cyan
$ScriptsDir = Join-Path $RepoRoot "scripts"
$DocsDir    = Join-Path $RepoRoot "docs"
$BackupDir  = Join-Path $RepoRoot ("backups\pre_deploy_" + (Get-Date -Format "yyyyMMdd_HHmmss"))

foreach ($d in @($RepoRoot, $ScriptsDir, $DocsDir, $BackupDir)) {
    if (-not (Test-Path $d)) { New-Item -ItemType Directory -Path $d -Force | Out-Null }
}

$PythonTools = @(
    "archive_dossier_builder.py",
    "archive_proxy_router.py",
    "audit_health.py",
    "binary_locate_village.py",
    "bootstrap_lineage.py",
    "code_quality_gate.py",
    "duck_inspector_client.py",
    "gedcom_fix_provenance.py",
    "gemini_vision_verify.py",
    "lineage_analyzer.py",
    "lineage_fts_index.py",
    "lineage_mcp.py",
    "osint_query_expander.py",
    "preprocess_scan.py",
    "research_engine.py",
    "self_improve_engine.py",
    "slavic_linkage.py",
    "wikimedia_fetch_v2.py",
    "test_lineage_suite.py",
    "test_edge_cases_and_fuzz.py"
)

Write-Host "[2/5] Deploying audited scripts with pre-deploy backup ..." -ForegroundColor Cyan
foreach ($f in $PythonTools) {
    $src = Join-Path $SourceDir $f
    if (-not (Test-Path $src)) { $src = Join-Path $SourceDir "scripts\$f" }
    if (Test-Path $src) {
        $dst = Join-Path $ScriptsDir $f
        if (Test-Path $dst) { Copy-Item $dst (Join-Path $BackupDir $f) -Force }
        Copy-ItemWithRetry -Source $src -Destination $dst
        Write-Host "  + scripts\$f"
    }
}

$PsBackupSrc = Join-Path $SourceDir "backup_to_drive.ps1"
if (-not (Test-Path $PsBackupSrc)) { $PsBackupSrc = Join-Path $SourceDir "ops\backup_to_drive.ps1" }
if (Test-Path $PsBackupSrc) {
    Copy-Item $PsBackupSrc (Join-Path $ScriptsDir "backup_to_drive.ps1") -Force
    Write-Host "  + scripts\backup_to_drive.ps1"
}

$OmniEnvSrc = Join-Path $SourceDir "omniroute.hardened.env.example"
if (-not (Test-Path $OmniEnvSrc)) { $OmniEnvSrc = Join-Path $SourceDir "ops\omniroute.hardened.env.example" }
if (Test-Path $OmniEnvSrc) {
    Copy-Item $OmniEnvSrc (Join-Path $RepoRoot "omniroute.hardened.env.example") -Force
    Write-Host "  + omniroute.hardened.env.example"
}

$OpenCodeSrc = Join-Path $SourceDir "opencode.hardened.json"
if (Test-Path $OpenCodeSrc) {
    $ocDst = Join-Path $RepoRoot "opencode.json"
    if (Test-Path $ocDst) { Copy-Item $ocDst (Join-Path $BackupDir "opencode.json") -Force }
    # Write UTF-8 without BOM (required by OpenCode V2 JSON parser)
    $rawJson = Get-Content -Path $OpenCodeSrc -Raw -Encoding UTF8
    [System.IO.File]::WriteAllText($ocDst, $rawJson, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "  + opencode.json (UTF-8 without BOM)"
}

$TreeSrc = Join-Path $SourceDir "family_tree_private.html"
if (-not (Test-Path $TreeSrc)) { $TreeSrc = Join-Path $SourceDir "exports\family_tree_private.html" }
if (Test-Path $TreeSrc) {
    $treeDst = Join-Path $DocsDir "family_tree_private.html"
    if (Test-Path $treeDst) { Copy-Item $treeDst (Join-Path $BackupDir "family_tree_private.html") -Force }
    Copy-Item $TreeSrc $treeDst -Force
    Write-Host "  + docs\family_tree_private.html"
}

$TplDir = Join-Path $ScriptsDir "templates"
if (-not (Test-Path $TplDir)) { New-Item -ItemType Directory -Path $TplDir -Force | Out-Null }
$TplSrc = Join-Path $SourceDir "scripts\templates\tree_template.html"
if (-not (Test-Path $TplSrc)) { $TplSrc = Join-Path $SourceDir "tree_template.html" }
if (Test-Path $TplSrc) {
    $tplDst = Join-Path $TplDir "tree_template.html"
    if (Test-Path $tplDst) { Copy-Item $tplDst (Join-Path $BackupDir "tree_template.html") -Force }
    Copy-Item $TplSrc $tplDst -Force
    Write-Host "  + scripts\templates\tree_template.html"
}

$GedSrc = Join-Path $SourceDir "data\family.ged"
if (-not (Test-Path $GedSrc)) { $GedSrc = Join-Path $SourceDir "family.ged" }
if (Test-Path -LiteralPath $GedSrc) {
    $dataDir = Join-Path $RepoRoot "data"
    if (-not (Test-Path -LiteralPath $dataDir)) { New-Item -ItemType Directory -Path $dataDir -Force | Out-Null }
    $gedDst = Join-Path $dataDir "family.ged"
    if ((-not (Test-Path -LiteralPath $gedDst)) -or $OverwriteCanonicalData) {
        if (Test-Path -LiteralPath $gedDst) { Copy-ItemWithRetry -Source $gedDst -Destination (Join-Path $BackupDir "family.ged") }
        Copy-ItemWithRetry -Source $GedSrc -Destination $gedDst
        Write-Host "  + data\family.ged (canonical GEDCOM 5.5.1)"
    } else {
        Write-Host "  = data\family.ged preserved (Zero-Direct-Mutation guard; pass -OverwriteCanonicalData to replace)"
    }
}

Write-Host "[3/5] Resolving Python interpreter ..." -ForegroundColor Cyan
$VenvPy = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$PyExe = if (Test-Path $VenvPy) { $VenvPy } else { "python" }
Write-Host "  Using Python: $PyExe"

Write-Host "[4/5] Running health audit, GEDCOM provenance check & FTS5 index build ..." -ForegroundColor Cyan
$GedPath = Join-Path $RepoRoot "data\family.ged"
if (Test-Path -LiteralPath $GedPath) {
    & $PyExe (Join-Path $ScriptsDir "gedcom_fix_provenance.py") --json $GedPath
    if ($LASTEXITCODE -ne 0) { throw "gedcom_fix_provenance.py failed with exit code $LASTEXITCODE" }
    & $PyExe (Join-Path $ScriptsDir "audit_health.py") --repo $RepoRoot
    if ($LASTEXITCODE -ne 0) { throw "audit_health.py failed with exit code $LASTEXITCODE" }
    & $PyExe (Join-Path $ScriptsDir "lineage_fts_index.py") build --data-dir (Join-Path $RepoRoot "data")
    if ($LASTEXITCODE -ne 0) { throw "lineage_fts_index.py failed with exit code $LASTEXITCODE" }
} else {
    Write-Warning "data\family.ged not found in $RepoRoot; skipping live data audit."
}

if (-not $SkipTests) {
    $TestFile = Join-Path $ScriptsDir "test_lineage_suite.py"
    if (Test-Path $TestFile) {
        Write-Host "[5/5] Running unit & integration test suite ..." -ForegroundColor Cyan
        & $PyExe -m unittest discover -s $ScriptsDir -p "test_lineage_suite.py" -v
        if ($LASTEXITCODE -ne 0) { throw "test_lineage_suite.py failed with exit code $LASTEXITCODE" }
    }
}

if ($RegisterBackupTask) {
    Write-Host "[Task Scheduler] Registering daily backup task LineageRepoDailyBackup (direct powershell.exe, Interactive logon) ..." -ForegroundColor Cyan
    $TaskAction = New-ScheduledTaskAction -Execute "powershell.exe" `
        -Argument "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$ScriptsDir\backup_to_drive.ps1`" -RepoPath `"$RepoRoot`" -DriveBackupPath `"$DriveBackupDir`""
    $TaskTrigger = New-ScheduledTaskTrigger -Daily -At 22:30
    $TaskPrincipal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
    $TaskSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 1) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName "LineageRepoDailyBackup" -Action $TaskAction -Trigger $TaskTrigger -Principal $TaskPrincipal -Settings $TaskSettings -Force | Out-Null
    Write-Host "  Registered daily backup at 22:30 (Interactive logon for DriveFS visibility) -> $DriveBackupDir"
}

Write-Host "Deployment and verification completed successfully." -ForegroundColor Green
