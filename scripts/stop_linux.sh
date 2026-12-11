#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
for f in "$ROOT/.vimas-frontend.pid" "$ROOT/.vimas-backend.pid"; do
  if [[ -f "$f" ]]; then pid=$(cat "$f"); kill "$pid" 2>/dev/null || true; rm -f "$f"; fi
done
# Stop any child Vite process started by the dev server.
pkill -f "$ROOT/frontend/node_modules/.bin/vite" 2>/dev/null || true
echo 'VIMAS launcher processes stopped. Monitoring workers shut down when the API exits.'
