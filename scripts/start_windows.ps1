$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
if (-not (Test-Path "$Root\.env")) { throw 'Missing .env; run setup_windows.ps1 first.' }
Push-Location "$Root\backend"
& "$Root\.venv\Scripts\alembic.exe" upgrade head
$backend = Start-Process -FilePath "$Root\.venv\Scripts\uvicorn.exe" -ArgumentList 'app.main:app','--host','127.0.0.1','--port','8000' -WorkingDirectory "$Root\backend" -PassThru -RedirectStandardOutput "$Root\data\logs\backend.log" -RedirectStandardError "$Root\data\logs\backend-error.log"
Pop-Location
$npm = (Get-Command npm.cmd -ErrorAction Stop).Source
$frontend = Start-Process -FilePath $env:ComSpec -ArgumentList "/c `"$npm`" run dev -- --host 127.0.0.1" -WorkingDirectory "$Root\frontend" -PassThru -RedirectStandardOutput "$Root\data\logs\frontend.log" -RedirectStandardError "$Root\data\logs\frontend-error.log"
$backend.Id | Set-Content "$Root\.vimas-backend.pid"
$frontend.Id | Set-Content "$Root\.vimas-frontend.pid"
Start-Sleep -Seconds 3
Start-Process 'http://127.0.0.1:5173'
Write-Host 'VIMAS SPA: http://127.0.0.1:5173'; Write-Host 'API docs: http://127.0.0.1:8000/docs'
