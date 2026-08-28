# Start ClipAble: web + worker. Registered with Task Scheduler to run at logon, so the
# public URL keeps working after a reboot without anyone opening a terminal.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$pwFile = Join-Path $root ".clipable_password"
if (-not (Test-Path $pwFile)) { throw "no .clipable_password - refusing to serve without one" }
$env:CLIPABLE_PASSWORD = (Get-Content $pwFile -Raw).Trim()
$env:PYTHONUNBUFFERED = "1"
$env:PYTHONIOENCODING = "utf-8"

$logs = Join-Path $root "logs"
New-Item -ItemType Directory -Force -Path $logs | Out-Null

# The worker refuses to start a second copy itself (bound port), so re-running this
# script is safe.
Start-Process -FilePath "py" -ArgumentList "-m","uvicorn","app:app","--port","8000","--host","127.0.0.1" `
  -WindowStyle Hidden -RedirectStandardOutput "$logs\web.log" -RedirectStandardError "$logs\web.err"
Start-Process -FilePath "py" -ArgumentList "worker.py" `
  -WindowStyle Hidden -RedirectStandardOutput "$logs\worker.log" -RedirectStandardError "$logs\worker.err"
