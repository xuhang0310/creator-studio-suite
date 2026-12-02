param(
  [ValidateSet("start", "stop", "status")]
  [string]$Action = "start",
  [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$CopyDir = Join-Path $Root "apps\copy-workbench"
$QwenDir = Join-Path $Root "apps\qwen-image-studio"
$CopyPort = 8765
$QwenPort = 3788
$CopyUrl = "http://127.0.0.1:$CopyPort"
$QwenUrl = "http://127.0.0.1:$QwenPort"

function Get-PortPid([int]$Port) {
  $line = netstat -ano | Select-String -Pattern ":$Port\s+.*LISTENING\s+(\d+)$" | Select-Object -First 1
  if ($line -and $line.Matches.Count -gt 0) {
    return [int]$line.Matches[0].Groups[1].Value
  }
  return $null
}

function Show-Status {
  $p1 = Get-PortPid $CopyPort
  $p2 = Get-PortPid $QwenPort
  Write-Host "=== Creator Studio Suite Status ==="
  if ($p1) { Write-Host "[RUNNING] Copy Workbench     $CopyUrl (PID $p1)" -ForegroundColor Green }
  else     { Write-Host "[STOPPED] Copy Workbench     $CopyUrl" -ForegroundColor Yellow }
  if ($p2) { Write-Host "[RUNNING] Qwen Image Studio  $QwenUrl (PID $p2)" -ForegroundColor Green }
  else     { Write-Host "[STOPPED] Qwen Image Studio  $QwenUrl" -ForegroundColor Yellow }
}

if ($Action -eq "status") {
  Show-Status
  exit 0
}

if ($Action -eq "stop") {
  foreach ($item in @(@{Name="Copy Workbench"; Port=$CopyPort}, @{Name="Qwen Image Studio"; Port=$QwenPort})) {
    $procId = Get-PortPid $item.Port
    if ($procId) {
      Write-Host "Stopping $($item.Name) (PID $procId)..."
      Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
    } else {
      Write-Host "$($item.Name) is not running."
    }
  }
  Start-Sleep -Milliseconds 500
  Show-Status
  exit 0
}

# Start Copy Workbench (Python FastAPI :8765)
if (-not (Get-PortPid $CopyPort)) {
  Write-Host "[1/2] Starting Copy Workbench on $CopyUrl ..."
  Start-Process -FilePath "python" -ArgumentList "server.py" -WorkingDirectory $CopyDir -WindowStyle Minimized
} else {
  Write-Host "[1/2] Copy Workbench is already running on $CopyUrl"
}

# Start Qwen Image Studio (Node + Vue :3788)
if (-not (Get-PortPid $QwenPort)) {
  Write-Host "[2/2] Preparing Qwen Image Studio on $QwenUrl ..."
  if (-not (Test-Path (Join-Path $QwenDir "node_modules"))) {
    Write-Host "      Installing npm dependencies (first run)..."
    Push-Location $QwenDir
    npm ci
    Pop-Location
  }
  if (-not (Test-Path (Join-Path $QwenDir "dist\index.html"))) {
    Write-Host "      Building Vue frontend (first run)..."
    Push-Location $QwenDir
    npm run build
    Pop-Location
  }
  Start-Process -FilePath "node" -ArgumentList "server.js" -WorkingDirectory $QwenDir -WindowStyle Minimized
} else {
  Write-Host "[2/2] Qwen Image Studio is already running on $QwenUrl"
}

Start-Sleep -Seconds 2
Show-Status

if (-not $NoBrowser) {
  Start-Process $CopyUrl
  Start-Process $QwenUrl
}
