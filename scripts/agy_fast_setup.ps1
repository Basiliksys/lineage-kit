<#
.SYNOPSIS
    Safe Windows 11 setup for INK-Q/agy-fast with Lineage Kit guardrails.
.DESCRIPTION
    1. Verifies Node.js >= 20 and git.
    2. Clones or updates INK-Q/agy-fast into $env:USERPROFILE\.gemini\config\plugins\agy-fast.
    3. Configures lazy MCP tool loading (saves ~3k tokens in short Q&A) and notify-only updates.
    4. Copies AGENTS.lineage.rules.md into Lineage Kit (if -RepoPath exists) so apply_edits
       is strictly blocked from touching canonical genealogical files in data/.
    5. Runs agy-fast doctor to verify the local Stdio MCP handshake.
#>

[CmdletBinding()]
param(
    [string]$RepoPath = (Split-Path -Parent $PSScriptRoot),
    [string]$PluginDir = "$env:USERPROFILE\.gemini\config\plugins\agy-fast",
    [switch]$SkipRulesCopy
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

function Write-Step([string]$Msg) {
    Write-Output "[agy-fast-setup] $Msg"
}

# 1. Verify Node.js >= 20
$nodeVerRaw = (& node -v) 2>$null
if (-not $nodeVerRaw) { throw "Node.js >= 20 is required. Install from https://nodejs.org/ and re-run." }
$nodeMajor = [int](($nodeVerRaw -replace '^v', '').Split('.')[0])
if ($nodeMajor -lt 20) { throw "Found Node.js $nodeVerRaw, but agy-fast requires Node.js >= 20." }
Write-Step "Node.js verified: $nodeVerRaw"

# 2. Clone or update INK-Q/agy-fast
$parentDir = Split-Path -Parent $PluginDir
New-Item -ItemType Directory -Force -Path $parentDir | Out-Null

if (Test-Path -LiteralPath (Join-Path $PluginDir ".git")) {
    Write-Step "Existing agy-fast clone found at $PluginDir; checking status..."
    & node (Join-Path $PluginDir "scripts\install.mjs") update --check
    if ($LASTEXITCODE -ne 0) { throw "agy-fast update --check failed (exit $LASTEXITCODE)" }
} else {
    Write-Step "Cloning https://github.com/INK-Q/agy-fast.git -> $PluginDir"
    & git clone https://github.com/INK-Q/agy-fast.git $PluginDir
    if ($LASTEXITCODE -ne 0) { throw "git clone failed (exit $LASTEXITCODE)" }
}

# 3. Safe configuration: lazy tool loading + notify-only updates (never silent auto-update)
$installScript = Join-Path $PluginDir "scripts\install.mjs"
Write-Step "Configuring --tool-loading lazy and --auto-update notify"
& node $installScript config --tool-loading lazy
if ($LASTEXITCODE -ne 0) { throw "Failed to set tool-loading=lazy" }
& node $installScript config --auto-update notify --interval 24
if ($LASTEXITCODE -ne 0) { throw "Failed to set auto-update=notify" }

# 4. Run doctor check
Write-Step "Running agy-fast doctor..."
& node $installScript doctor
if ($LASTEXITCODE -ne 0) { throw "agy-fast doctor failed (exit $LASTEXITCODE)" }

# 5. Copy Lineage Kit guardrails rules file if present alongside this script
if (-not $SkipRulesCopy -and (Test-Path -LiteralPath $RepoPath)) {
    $rulesSrc = Join-Path (Split-Path -Parent $PSScriptRoot) "AGENTS.lineage.rules.md"
    if (Test-Path -LiteralPath $rulesSrc) {
        $rulesDst = Join-Path $RepoPath "AGENTS.lineage.rules.md"
        Copy-Item -LiteralPath $rulesSrc -Destination $rulesDst -Force
        Write-Step "Copied Lineage Kit guardrails -> $rulesDst"
    }
}

Write-Step "Done! Open Antigravity -> Customizations -> Installed, confirm agy-fast is enabled, and start a new session."
Write-Step "Offline quota benchmark command:"
Write-Output "  node `"$PluginDir\dist\benchmark.mjs`" analyze --local --split-usage"
exit 0
