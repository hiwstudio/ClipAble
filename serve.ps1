# Start ClipAble: web + worker.
#   .\serve.ps1                  start if not already running
#   .\serve.ps1 -Restart         stop both first, then start
#   .\serve.ps1 -Restart -Force  restart even while a job is running
#
# -Restart matters more than it looks: a running worker holds the code it was started
# with. Editing worker.py, engines.py or notify.py changes nothing until it restarts,
# and the symptom is silent - jobs keep succeeding with the OLD behaviour. That is
# exactly how a finished job failed to send its Telegram notification.
param([switch]$Restart, [switch]$Force)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root
$python = (Get-Command python -ErrorAction Stop).Source

function Get-ClipAbleProcesses {
  # Ports identify this app. Another project's uvicorn/worker.py must not be
  # mistaken for ClipAble or stopped by a ClipAble restart.
  $sockets = @(Get-NetTCPConnection -LocalPort 8000,47653 -ErrorAction SilentlyContinue)
  $webIds = @($sockets | Where-Object { $_.LocalPort -eq 8000 -and $_.State -eq 'Listen' } |
              Select-Object -ExpandProperty OwningProcess -Unique)
  $workerIds = @($sockets | Where-Object { $_.LocalPort -eq 47653 -and $_.State -eq 'Bound' } |
                 Select-Object -ExpandProperty OwningProcess -Unique)
  Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object {
      ($webIds -contains $_.ProcessId -and $_.CommandLine -match 'uvicorn\s+app:app') -or
      ($workerIds -contains $_.ProcessId -and $_.CommandLine -match 'worker\.py')
    }
}

# Auth moved to per-account passwords in the database (accounts.py); the app no
# longer reads CLIPABLE_PASSWORD at all. Keeping that file/env-var around after the
# switch is what made a previous outage look password-related when it was not.
$env:PYTHONUNBUFFERED = "1"
$env:PYTHONIOENCODING = "utf-8"

if ($Restart) {
  # Other people use this now. Killing the worker mid-job costs someone their whole
  # run: the orphan requeue restarts it from the beginning, and they just wait again.
  # Measured the hard way - a restart for a code change threw away may's job.
  $running = & $python (Join-Path $root 'running.py')
  if ($LASTEXITCODE -ne 0) { throw 'Could not check active jobs; leaving ClipAble running.' }
  if (($running -as [int]) -gt 0 -and -not $Force) {
    Write-Host "$running job(s) running right now. Restarting would throw that work away."
    Write-Host "Wait for it, or re-run with -Force to restart anyway."
    exit 1
  }
  Get-ClipAbleProcesses |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
  Start-Sleep -Seconds 3
}

$logs = Join-Path $root "logs"
New-Item -ItemType Directory -Force -Path $logs | Out-Null

# Start only what is actually missing. This script runs every few minutes as a
# watchdog (Task Scheduler task "ClipAble"), so blindly launching both every time
# would spawn a doomed uvicorn that fails to bind and dump a stack into web.err on
# every single pass. Checking first keeps the logs readable enough to debug from.
$procs = @(Get-ClipAbleProcesses)
$webUp = [bool]($procs | Where-Object { $_.CommandLine -match 'uvicorn' })
$workerUp = [bool]($procs | Where-Object { $_.CommandLine -match 'worker\.py' })

if (-not $webUp) {
  $quotedRoot = '"' + $root + '"'
  Start-Process -FilePath $python -ArgumentList "-m","uvicorn","app:app","--app-dir",$quotedRoot,"--port","8000","--host","127.0.0.1" `
    -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput "$logs\web.log" -RedirectStandardError "$logs\web.err"
  Write-Host "started web"
}
if (-not $workerUp) {
  $quotedWorker = '"' + (Join-Path $root 'worker.py') + '"'
  Start-Process -FilePath $python -ArgumentList $quotedWorker `
    -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput "$logs\worker.log" -RedirectStandardError "$logs\worker.err"
  Write-Host "started worker"
}
if ($webUp -and $workerUp) { Write-Host "already running" }
