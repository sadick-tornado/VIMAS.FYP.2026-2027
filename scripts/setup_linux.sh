#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
command -v python3 >/dev/null || { echo 'Python 3.10+ is required'; exit 1; }
command -v node >/dev/null || { echo 'Node.js 20+ is required'; exit 1; }
python3 -m venv "$ROOT/.venv"
"$ROOT/.venv/bin/python" -m pip install --upgrade pip
"$ROOT/.venv/bin/pip" install -r "$ROOT/backend/requirements.txt"
if [[ ! -f "$ROOT/.env" ]]; then cp "$ROOT/.env.example" "$ROOT/.env"; echo 'Created .env. Change APP_SECRET before use.'; fi
(cd "$ROOT/frontend" && npm install)
mkdir -p "$ROOT/data"/{recordings,snapshots,uploads,logs}
"$ROOT/.venv/bin/python" "$ROOT/scripts/check_environment.py"
echo 'Setup complete. Configure PostgreSQL and .env, then run scripts/start_linux.sh.'
