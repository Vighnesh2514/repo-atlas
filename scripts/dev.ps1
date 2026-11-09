# Starts the RepoAtlas API and web app for local development.
#
#   powershell -ExecutionPolicy Bypass -File .\scripts\dev.ps1
#
# Both processes bind to 127.0.0.1 only. Ctrl+C stops the web server and the
# finally block also stops the API.

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "Missing .venv. Run: py -3.14 -m venv .venv; .\.venv\Scripts\Activate.ps1; pip install -r apps\api\requirements-dev.txt"
}

Write-Host "Starting API on http://127.0.0.1:8000 ..." -ForegroundColor Cyan
$api = Start-Process -FilePath $python `
    -ArgumentList "-m", "uvicorn", "app.main:app", "--app-dir", "apps/api", "--host", "127.0.0.1", "--port", "8000", "--reload" `
    -PassThru `
    -NoNewWindow

try {
    Write-Host "Starting web on http://127.0.0.1:3000 ..." -ForegroundColor Cyan
    Push-Location (Join-Path $root "apps\web")
    npm run dev
}
finally {
    Pop-Location -ErrorAction SilentlyContinue
    if ($api -and -not $api.HasExited) {
        Stop-Process -Id $api.Id -Force -ErrorAction SilentlyContinue
    }
}
