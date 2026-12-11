$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
if (-not (Get-Command py -ErrorAction SilentlyContinue)) { throw 'Python 3.10+ is required.' }
if (-not (Get-Command node -ErrorAction SilentlyContinue)) { throw 'Node.js 20+ is required.' }
py -3 -m venv "$Root\.venv"
& "$Root\.venv\Scripts\python.exe" -m pip install --upgrade pip
& "$Root\.venv\Scripts\pip.exe" install -r "$Root\backend\requirements.txt"
if (-not (Test-Path "$Root\.env")) { Copy-Item "$Root\.env.example" "$Root\.env"; Write-Warning 'Change APP_SECRET in .env before using VIMAS.' }
Push-Location "$Root\frontend"; npm install; Pop-Location
New-Item -ItemType Directory -Force "$Root\data\recordings", "$Root\data\snapshots", "$Root\data\uploads", "$Root\data\logs" | Out-Null
& "$Root\.venv\Scripts\python.exe" "$Root\scripts\check_environment.py"
Write-Host 'Setup complete. Configure PostgreSQL and .env, then run scripts/start_windows.ps1.'
