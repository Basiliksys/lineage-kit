# Starts OmniRoute standalone on 127.0.0.1:20128 without OpenCode Desktop auto-kill.
param(
  [int]$Port = 20128,
  [int]$WaitSeconds = 15
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)

function Test-OmniRoutePort {
  param([string]$HostName = "127.0.0.1", [int]$PortNum = 20128, [int]$TimeoutMs = 300)
  $client = New-Object System.Net.Sockets.TcpClient
  try {
    $iar = $client.BeginConnect($HostName, $PortNum, $null, $null)
    if (-not $iar.AsyncWaitHandle.WaitOne($TimeoutMs, $false)) { return $false }
    $client.EndConnect($iar) | Out-Null
    return $true
  } catch {
    return $false
  } finally {
    $client.Close()
  }
}

if (Test-OmniRoutePort -PortNum $Port) {
  Write-Output "OMNIROUTE_ALREADY_RUNNING on 127.0.0.1:$Port"
  exit 0
}

$nodeCmd = Get-Command node -ErrorAction SilentlyContinue
$nodeExe = @(
  $(if ($nodeCmd) { $nodeCmd.Source }),
  (Join-Path $env:ProgramFiles "nodejs\node.exe")
) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1

$omniBin = @(
  $(if ($env:NVM_SYMLINK) { Join-Path $env:NVM_SYMLINK "node_modules\omniroute\bin\omniroute.mjs" }),
  (Join-Path $env:APPDATA "npm\node_modules\omniroute\bin\omniroute.mjs")
) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1

if (-not $nodeExe) { Write-Error "node.exe not found in PATH or Program Files\nodejs"; exit 1 }
if (-not $omniBin) { Write-Error "omniroute.mjs not found"; exit 1 }

Start-Process -FilePath $nodeExe -ArgumentList "`"$omniBin`" serve --no-open" -WindowStyle Hidden | Out-Null

$tries = $WaitSeconds * 2
for ($i = 0; $i -lt $tries; $i++) {
  Start-Sleep -Milliseconds 500
  if (Test-OmniRoutePort -PortNum $Port) {
    Write-Output "OMNIROUTE_STARTED on 127.0.0.1:$Port ($omniBin)"
    exit 0
  }
}

Write-Error "OmniRoute failed to bind 127.0.0.1:$Port within ${WaitSeconds}s"
exit 1
