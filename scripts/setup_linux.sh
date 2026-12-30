#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
command -v python3 >/dev/null || { echo 'Python 3.10+ is required'; exit 1; }
command -v node >/dev/null || { echo 'Node.js 20+ is required'; exit 1; }
python3 -m venv "$ROOT/.venv"
"$ROOT/.venv/bin/python" -m pip install --upgrade pip
"$ROOT/.venv/bin/pip" install -r "$ROOT/backend/requirements.txt"
if [[ ! -f "$ROOT/.env" ]]; then
  (
    umask 077
    python3 - "$ROOT/.env.example" "$ROOT/.env" <<'PY'
import secrets, sys
from pathlib import Path
from urllib.parse import quote

tpl_path, out_path = Path(sys.argv[1]), Path(sys.argv[2])
app_secret = secrets.token_urlsafe(48)
vault_key = secrets.token_urlsafe(48)
pg_pw = secrets.token_urlsafe(32)
lines = []
for line in tpl_path.read_text(encoding="utf-8").splitlines():
    if line.startswith("APP_SECRET="):
        lines.append(f"APP_SECRET={app_secret}")
    elif line.startswith("DEVICE_CREDENTIAL_KEY="):
        lines.append(f"DEVICE_CREDENTIAL_KEY={vault_key}")
    elif line.startswith("POSTGRES_PASSWORD="):
        lines.append(f"POSTGRES_PASSWORD={pg_pw}")
    elif line.startswith("DATABASE_URL="):
        lines.append(f"DATABASE_URL=postgresql+psycopg://vimas:{quote(pg_pw, safe='')}@localhost:5432/vimas")
    else:
        lines.append(line)
out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
PY
    chmod 0600 "$ROOT/.env"
  )
  echo 'Created .env (mode 0600) with cryptographically random APP_SECRET, DEVICE_CREDENTIAL_KEY, and POSTGRES_PASSWORD.'
else
  chmod 0600 "$ROOT/.env"
fi
(cd "$ROOT/frontend" && npm install)
mkdir -p "$ROOT/data"/{recordings,snapshots,uploads,logs}
"$ROOT/.venv/bin/python" "$ROOT/scripts/check_environment.py"
echo 'Setup complete. Configure PostgreSQL and .env, then run scripts/start_linux.sh.'
