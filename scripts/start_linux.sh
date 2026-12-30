#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[[ -f "$ROOT/.env" ]] || { echo 'Missing .env; run setup_linux.sh first'; exit 1; }
PORT="${PORT:-8000}"

# Build static frontend bundle once if missing (SEC-007: never launch Vite dev server for runtime use)
if [[ ! -f "$ROOT/frontend/dist/index.html" ]]; then
  (cd "$ROOT/frontend" && npm run build)
fi

mkdir -p "$ROOT/data/logs"
cd "$ROOT/backend"
source "$ROOT/.venv/bin/activate"
alembic upgrade head
(
  SERVE_FRONTEND_DIST=true uvicorn app.main:app --host 127.0.0.1 --port "$PORT" \
    > "$ROOT/data/logs/backend.log" 2>&1 &
  echo $! > "$ROOT/.vimas-backend.pid"
)

for i in {1..30}; do
  curl -fsS "http://127.0.0.1:${PORT}/api/health" >/dev/null 2>&1 && break
  sleep 1
done

if command -v xdg-open >/dev/null; then
  xdg-open "http://127.0.0.1:${PORT}" >/dev/null 2>&1 || true
fi
echo "VIMAS App: http://127.0.0.1:${PORT}"
echo "VIMAS API: http://127.0.0.1:${PORT}/docs"
echo "Logs: data/logs/backend.log"
