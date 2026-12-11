$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Push-Location "$Root\backend"
& "$Root\.venv\Scripts\alembic.exe" upgrade head
Pop-Location
