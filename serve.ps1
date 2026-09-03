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

# Auth moved to per-account passwords in the database (accounts.py); the app no
# longer reads CLIPABLE_PASSWORD at all. Keeping that file/env-var around after the
# switch is what made a previous outage look password-related when it was not.
$env:PYTHONUNBUFFERED = "1"
$env:PYTHONIOENCODING = "utf-8"

if ($Restart) {
  # Other people use this now. Killing the worker mid-job costs someone their whole
  # run: the orphan requeue restarts it from the beginning, and they just wait again.
  # Measured the hard way - a restart for a code change threw away may's job.
  $running = & py running.py
  if (($running -as [int]) -gt 0 -and -not $Force) {
    Write-Host "$running job(s) running right now. Restarting would throw that work away."
    Write-Host "Wait for it, or re-run with -Force to restart anyway."
    exit 1
  }
  Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -match 'worker\.py|uvicorn' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
  Start-Sleep -Seconds 3
}

$logs = Join-Path $root "logs"
New-Item -ItemType Directory -Force -Path $logs | Out-Null

# Start only what is actually missing. This script runs every few minutes as a
# watchdog (Task Scheduler task "ClipAble"), so blindly launching both every time
# would spawn a doomed uvicorn that fails to bind and dump a stack into web.err on
# every single pass. Checking first keeps the logs readable enough to debug from.
$procs = @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
           Where-Object { $_.CommandLine -match 'uvicorn|worker\.py' })
$webUp = [bool]($procs | Where-Object { $_.CommandLine -match 'uvicorn' })
$workerUp = [bool]($procs | Where-Object { $_.CommandLine -match 'worker\.py' })

if (-not $webUp) {
  Start-Process -FilePath "py" -ArgumentList "-m","uvicorn","app:app","--port","8000","--host","127.0.0.1" `
    -WindowStyle Hidden -RedirectStandardOutput "$logs\web.log" -RedirectStandardError "$logs\web.err"
  Write-Host "started web"
}
if (-not $workerUp) {
  Start-Process -FilePath "py" -ArgumentList "worker.py" `
    -WindowStyle Hidden -RedirectStandardOutput "$logs\worker.log" -RedirectStandardError "$logs\worker.err"
  Write-Host "started worker"
}
if ($webUp -and $workerUp) { Write-Host "already running" }
