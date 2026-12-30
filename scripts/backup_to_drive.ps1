<#
.SYNOPSIS
    Safe zero-cost backup of local Lineage Kit (NTFS) to Google Drive for Desktop.
.DESCRIPTION
    Avoids Google Drive sync corruption of .git/, .venv/, SQLite WAL (.db-wal/-shm),
    and active JSONL files by keeping the live repo on local NTFS (e.g. <local-ntfs-path>\lineage-kit)
    and exporting atomic verified snapshots to Google Drive:
      1. Checks for stray desktop.ini files inside .git/
      2. Verifies refs exist (`git show-ref`), creates atomic `.bundle.tmp` -> `.bundle`, and verifies it
      3. Snapshots any SQLite .db files safely via Python sqlite3 VACUUM INTO,
         verifies PRAGMA integrity_check AND FTS5 integrity-check, and writes .sha256 sidecar
      4. Performs a write-probe on Google Drive (`G:\My Drive`) before syncing
      5. Mirrors immutable snapshots + data/ + public exports via robocopy /FFT /XJ /R:1 /W:1
.NOTES
    Schedule via Windows Task Scheduler WITHOUT `conhost.exe --headless` (which swallows exit codes):
      Program/script: powershell.exe
      Arguments:      -NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "<path-to-lineage-kit>\scripts\backup_to_drive.ps1"
      LogonType:      Interactive (Session 0 / S4U cannot see Google Drive virtual drive G:\My Drive)
      Settings:       MultipleInstancesPolicy = IgnoreNew, DontStopIfGoingOnBatteries, ExecutionTimeLimit = 1h
#>

[CmdletBinding()]
param(
    [string]$RepoPath = (Split-Path -Parent $PSScriptRoot),
    [string]$DriveBackupPath = "$env:USERPROFILE\Google Drive\My Drive\LineageKit_Backups",
    [string]$StagingPath = "$env:LOCALAPPDATA\LineageKit_BackupStaging",
    [switch]$MirrorMode,
    [switch]$DryRun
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
$env:PYTHONUTF8 = "1"

function Write-Log {
    param([string]$Message, [string]$Level = "INFO")
    $ts = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    Write-Output "[$ts] [$Level] $Message"
}

if (-not (Test-Path -LiteralPath $RepoPath)) {
    throw "RepoPath not found: $RepoPath"
}

$gitDir = Join-Path $RepoPath ".git"
if (Test-Path -LiteralPath $gitDir) {
    $strayDesktopIni = Get-ChildItem -LiteralPath $gitDir -Filter "desktop.ini" -Recurse -Force -ErrorAction SilentlyContinue
    if ($strayDesktopIni) {
        Write-Log "WARNING: Found $($strayDesktopIni.Count) desktop.ini file(s) inside .git/! Remove them and run 'git fsck'." "WARN"
    }
}

New-Item -ItemType Directory -Force -Path $StagingPath | Out-Null
$bundleStaging = Join-Path $StagingPath "git_bundles"
$dbStaging     = Join-Path $StagingPath "sqlite_snapshots"
$dataStaging   = Join-Path $StagingPath "data_snapshot"
New-Item -ItemType Directory -Force -Path $bundleStaging, $dbStaging, $dataStaging | Out-Null

# 1. Atomic Git bundle (pre-check refs + atomic .bundle.tmp -> .bundle rename)
if (Test-Path -LiteralPath $gitDir) {
    $bundleFile = Join-Path $bundleStaging "lineage_kit_latest.bundle"
    $bundleTmp  = "$bundleFile.tmp"
    Write-Log "Creating atomic Git bundle -> $bundleFile"
    if (-not $DryRun) {
        Push-Location $RepoPath
        try {
            $global:LASTEXITCODE = 0
            $refs = & git show-ref 2>$null
            if ($LASTEXITCODE -ne 0 -or -not $refs) {
                Write-Log "No git refs found in $RepoPath; skipping git bundle." "WARN"
            } else {
                if (Test-Path -LiteralPath $bundleTmp) { Remove-Item -LiteralPath $bundleTmp -Force }
                $global:LASTEXITCODE = 0
                & git bundle create $bundleTmp --all
                if ($LASTEXITCODE -ne 0) { throw "git bundle create failed (exit $LASTEXITCODE)" }
                $global:LASTEXITCODE = 0
                & git bundle verify $bundleTmp
                if ($LASTEXITCODE -ne 0) { throw "git bundle verify failed (exit $LASTEXITCODE)" }
                Move-Item -LiteralPath $bundleTmp -Destination $bundleFile -Force
            }
        } finally {
            Pop-Location
        }
    }
} else {
    Write-Log "No .git directory in $RepoPath; skipping git bundle." "WARN"
}

# 2. Safe SQLite live snapshots (VACUUM INTO + PRAGMA integrity_check + FTS5 integrity-check + .sha256)
$dbFiles = Get-ChildItem -LiteralPath $RepoPath -Filter "*.db" -Recurse -File -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -notmatch "\\(\.git|\.venv|venv|node_modules)\\" }

foreach ($db in $dbFiles) {
    $relKey = ($db.FullName.Substring($RepoPath.Length).TrimStart('\','/') -replace '[^a-zA-Z0-9._-]', '_')
    $destDb = Join-Path $dbStaging $relKey
    $destTmp = "$destDb.tmp"
    Write-Log "Snapshotting & verifying SQLite DB: $($db.FullName) -> $destDb"
    if (-not $DryRun) {
        if (Test-Path -LiteralPath $destTmp) { Remove-Item -LiteralPath $destTmp -Force }
        $pyCode = @"
from contextlib import closing
import hashlib, pathlib, sqlite3, sys
src, dst_tmp, dst_final = sys.argv[1], sys.argv[2], sys.argv[3]
with closing(sqlite3.connect(src, timeout=30.0)) as conn, conn:
    conn.execute("VACUUM INTO ?", (dst_tmp,))
with closing(sqlite3.connect(dst_tmp, timeout=30.0)) as vconn:
    ic = vconn.execute("PRAGMA integrity_check;").fetchall()
    if ic != [("ok",)]:
        raise SystemExit(f"PRAGMA integrity_check failed: {ic}")
    fts_tables = [
        r[0] for r in vconn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND lower(coalesce(sql,'')) LIKE '%using fts5%'"
        ).fetchall()
    ]
    for tbl in fts_tables:
        q = '"' + tbl.replace('"', '""') + '"'
        vconn.execute(f"INSERT INTO {q}({q}) VALUES('integrity-check');")
digest = hashlib.sha256(pathlib.Path(dst_tmp).read_bytes()).hexdigest()
pathlib.Path(dst_final + ".sha256.tmp").write_text(f"{digest}  {pathlib.Path(dst_final).name}\n", encoding="utf-8")
"@
        $venvPy = Join-Path $RepoPath ".venv\Scripts\python.exe"
        $pyBin = if (Test-Path -LiteralPath $venvPy) { $venvPy } else { "py" }
        $pyArgs = if ($pyBin -eq "py") { @("-3", "-X", "utf8", "-c", $pyCode, $db.FullName, $destTmp, $destDb) } else { @("-X", "utf8", "-c", $pyCode, $db.FullName, $destTmp, $destDb) }
        $global:LASTEXITCODE = 0
        & $pyBin @pyArgs
        if ($LASTEXITCODE -ne 0) {
            Remove-Item -LiteralPath $destTmp, "$destDb.sha256.tmp" -Force -ErrorAction SilentlyContinue
            throw "SQLite VACUUM INTO / integrity verification failed for $($db.FullName)"
        }
        Move-Item -LiteralPath $destTmp -Destination $destDb -Force
        Move-Item -LiteralPath "$destDb.sha256.tmp" -Destination "$destDb.sha256" -Force
    }
}

# 3. Copy immutable data/ + family.ged snapshot (scoped PS 7.3+ native-error guard for robocopy exit 1..7)
$dataSrc = Join-Path $RepoPath "data"
if (Test-Path -LiteralPath $dataSrc) {
    Write-Log "Staging data/ snapshot -> $dataStaging"
    $roboStageArgs = @(
        $dataSrc, $dataStaging,
        "/MIR", "/FFT", "/XJ", "/COPY:DAT", "/DCOPY:DAT", "/R:1", "/W:1", "/NP", "/NFL", "/NDL",
        "/XD", ".git", ".venv", "__pycache__", ".pytest_cache",
        "/XF", "*.db", "*.db-wal", "*.db-shm", "*.lock", "*.tmp", "*.part", "~$*", "desktop.ini", "Thumbs.db"
    )
    if ($DryRun) { $roboStageArgs += "/L" }
    $prevNativeErr = $PSNativeCommandUseErrorActionPreference
    $PSNativeCommandUseErrorActionPreference = $false
    try {
        $global:LASTEXITCODE = 0
        & robocopy @roboStageArgs | Out-Null
        $stageRc = $LASTEXITCODE
    } finally {
        $PSNativeCommandUseErrorActionPreference = $prevNativeErr
    }
    if ($stageRc -ge 8) { throw "Robocopy staging failed with exit code $stageRc" }
}

# 4. Write-probe Google Drive destination before syncing
if (-not $DryRun) {
    New-Item -ItemType Directory -Force -Path $DriveBackupPath | Out-Null
    $probeFile = Join-Path $DriveBackupPath ".lineage_write_probe.tmp"
    try {
        [System.IO.File]::WriteAllText($probeFile, "ok", (New-Object System.Text.UTF8Encoding($false)))
        Remove-Item -LiteralPath $probeFile -Force
    } catch {
        throw "Google Drive destination is not writable ($DriveBackupPath): $($_.Exception.Message)"
    }
}

# 5. Sync staging to Google Drive backup folder (/FFT 2s FAT timestamps, /XJ exclude junctions, /R:1 /W:1)
$syncFlag = if ($MirrorMode) { "/MIR" } else { "/E" }
Write-Log "Syncing staging -> $DriveBackupPath (mode: $syncFlag, /FFT /XJ /R:1 /W:1)"
$roboDriveArgs = @(
    $StagingPath, $DriveBackupPath,
    $syncFlag, "/FFT", "/XJ", "/COPY:DAT", "/DCOPY:DAT", "/R:1", "/W:1", "/NP", "/NFL", "/NDL",
    "/XD", ".git", ".venv", "__pycache__",
    "/XF", "*.db-wal", "*.db-shm", "*.lock", "*.tmp", "*.part", "~$*", "desktop.ini", "Thumbs.db"
)
if ($DryRun) { $roboDriveArgs += "/L" }
$prevNativeErr = $PSNativeCommandUseErrorActionPreference
$PSNativeCommandUseErrorActionPreference = $false
try {
    $global:LASTEXITCODE = 0
    & robocopy @roboDriveArgs | Out-Null
    $driveRc = $LASTEXITCODE
} finally {
    $PSNativeCommandUseErrorActionPreference = $prevNativeErr
}
if ($driveRc -ge 8) { throw "Robocopy to Google Drive failed with exit code $driveRc" }

Write-Log "Backup completed cleanly (robocopy exit=$driveRc)." "OK"
exit 0
