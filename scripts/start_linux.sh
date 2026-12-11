#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[[ -f "$ROOT/.env" ]] || { echo 'Missing .env; run setup_linux.sh first'; exit 1; }
cd "$ROOT/backend"
source "$ROOT/.venv/bin/activate"
alembic upgrade head
(uvicorn app.main:app --host 127.0.0.1 --port "${PORT:-8000}" > "$ROOT/data/logs/backend.log" 2>&1 & echo $! > "$ROOT/.vimas-backend.pid")
(cd "$ROOT/frontend" && (npm run dev -- --host 127.0.0.1 > "$ROOT/data/logs/frontend.log" 2>&1 & echo $! > "$ROOT/.vimas-frontend.pid"))
for i in {1..30}; do curl -fsS http://127.0.0.1:8000/api/health >/dev/null 2>&1 && break; sleep 1; done
if command -v xdg-open >/dev/null; then xdg-open http://127.0.0.1:5173 >/dev/null 2>&1 || true; fi
echo 'VIMAS API: http://127.0.0.1:8000/docs'
echo 'VIMAS SPA: http://127.0.0.1:5173'
echo 'Logs: data/logs/backend.log and data/logs/frontend.log'
