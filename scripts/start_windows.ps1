$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
if (-not (Test-Path "$Root\.env")) { throw 'Missing .env; run setup_windows.ps1 first.' }

# Build static frontend bundle once if missing (SEC-007: never launch Vite dev server for runtime use)
if (-not (Test-Path "$Root\frontend\dist\index.html")) {
    $npm = (Get-Command npm.cmd -ErrorAction Stop).Source
    Push-Location "$Root\frontend"
    & $npm run build
    Pop-Location
}

New-Item -ItemType Directory -Force -Path "$Root\data\logs" | Out-Null
Push-Location "$Root\backend"
& "$Root\.venv\Scripts\alembic.exe" upgrade head
$env:SERVE_FRONTEND_DIST = 'true'
$backend = Start-Process -FilePath "$Root\.venv\Scripts\uvicorn.exe" `
    -ArgumentList 'app.main:app','--host','127.0.0.1','--port','8000' `
    -WorkingDirectory "$Root\backend" `
    -PassThru `
    -RedirectStandardOutput "$Root\data\logs\backend.log" `
    -RedirectStandardError "$Root\data\logs\backend-error.log"
Pop-Location
$backend.Id | Set-Content "$Root\.vimas-backend.pid"
Start-Sleep -Seconds 3
Start-Process 'http://127.0.0.1:8000'
Write-Host 'VIMAS App: http://127.0.0.1:8000'
Write-Host 'API docs: http://127.0.0.1:8000/docs'
