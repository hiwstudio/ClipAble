# Start ClipAble: web + worker.
#   .\serve.ps1            start if not already running
#   .\serve.ps1 -Restart   stop both first, then start
#
# -Restart matters more than it looks: a running worker holds the code it was started
# with. Editing worker.py, engines.py or notify.py changes nothing until it restarts,
# and the symptom is silent - jobs keep succeeding with the OLD behaviour. That is
# exactly how a finished job failed to send its Telegram notification.
param([switch]$Restart)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$pwFile = Join-Path $root ".clipable_password"
if (-not (Test-Path $pwFile)) { throw "no .clipable_password - refusing to serve without one" }
$env:CLIPABLE_PASSWORD = (Get-Content $pwFile -Raw).Trim()
$env:PYTHONUNBUFFERED = "1"
$env:PYTHONIOENCODING = "utf-8"

if ($Restart) {
  Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -match 'worker\.py|uvicorn' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
  Start-Sleep -Seconds 3
}

$logs = Join-Path $root "logs"
New-Item -ItemType Directory -Force -Path $logs | Out-Null

# The worker refuses to start a second copy itself (bound port), so re-running this
# script is safe.
Start-Process -FilePath "py" -ArgumentList "-m","uvicorn","app:app","--port","8000","--host","127.0.0.1" `
  -WindowStyle Hidden -RedirectStandardOutput "$logs\web.log" -RedirectStandardError "$logs\web.err"
Start-Process -FilePath "py" -ArgumentList "worker.py" `
  -WindowStyle Hidden -RedirectStandardOutput "$logs\worker.log" -RedirectStandardError "$logs\worker.err"
