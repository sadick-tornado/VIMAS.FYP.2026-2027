#!/usr/bin/env bash
# VIMAS Coordinated Backup & Verification Script (VIMAS-AUD-PRV-002 / Phase 2 §7.6)
#
# Creates a consistent backup bundle containing:
#   1. PostgreSQL custom-format dump with blobs (pg_dump --format=custom --blobs)
#   2. Complete managed media directories (uploads, snapshots, recordings, analysis, evidence)
#   3. SHA-256 integrity manifest (SHA256SUMS.txt)
#
# SECURITY: Never copies .env, APP_SECRET, or DEVICE_CREDENTIAL_KEY into the backup archive.
# Store secrets separately in a dedicated encrypted password manager / vault!
#
# Usage:
#   ./scripts/backup_vimas.sh [--output-dir /path/to/backups] [--verify]

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKUP_ROOT="${REPO_ROOT}/backups"
VERIFY_ONLY=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --output-dir)
      BACKUP_ROOT="$2"
      shift 2
      ;;
    --verify)
      VERIFY_ONLY=1
      shift
      ;;
    -h|--help)
      echo "Usage: $0 [--output-dir DIR] [--verify]"
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
done

# Read DATABASE_URL and STORAGE_DIR from environment or .env without printing secrets
if [[ -z "${DATABASE_URL:-}" && -f "${REPO_ROOT}/.env" ]]; then
  DATABASE_URL="$(grep -E '^DATABASE_URL=' "${REPO_ROOT}/.env" | head -n 1 | cut -d= -f2- | tr -d "\"'")"
fi
if [[ -z "${STORAGE_DIR:-}" && -f "${REPO_ROOT}/.env" ]]; then
  STORAGE_DIR="$(grep -E '^STORAGE_DIR=' "${REPO_ROOT}/.env" | head -n 1 | cut -d= -f2- | tr -d "\"'")"
fi
STORAGE_DIR="${STORAGE_DIR:-${REPO_ROOT}/data}"
if [[ "${STORAGE_DIR}" != /* ]]; then
  STORAGE_DIR="${REPO_ROOT}/${STORAGE_DIR}"
fi

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
DEST_DIR="${BACKUP_ROOT}/vimas-backup-${STAMP}"
mkdir -p "${DEST_DIR}"
chmod 700 "${DEST_DIR}"

echo "[VIMAS Backup] Target directory: ${DEST_DIR}"

# 1. PostgreSQL dump
DB_DUMP="${DEST_DIR}/vimas-db-${STAMP}.dump"
if [[ -n "${DATABASE_URL:-}" && "${DATABASE_URL}" == postgresql* ]]; then
  PG_URL="${DATABASE_URL/postgresql+psycopg:\/\//postgresql://}"
  PG_URL="${PG_URL/postgresql+psycopg2:\/\//postgresql://}"
  command -v pg_dump >/dev/null 2>&1 || { echo "ERROR: pg_dump not found in PATH" >&2; exit 1; }
  echo "[VIMAS Backup] Dumping PostgreSQL database (--format=custom --blobs)..."
  pg_dump --format=custom --blobs --no-owner --file="${DB_DUMP}" "${PG_URL}"
  if [[ "${VERIFY_ONLY}" -eq 1 ]]; then
    command -v pg_restore >/dev/null 2>&1 || { echo "ERROR: pg_restore not found" >&2; exit 1; }
    pg_restore --list "${DB_DUMP}" >/dev/null
    echo "[VIMAS Backup] pg_restore --list archive verification PASSED."
  fi
else
  echo "[VIMAS Backup] WARNING: DATABASE_URL is not PostgreSQL; skipping pg_dump." >&2
fi

# 2. Archive ALL managed media directories (uploads, snapshots, recordings, analysis, evidence)
MEDIA_TAR="${DEST_DIR}/vimas-media-${STAMP}.tar.gz"
MEDIA_DIRS=()
for sub in uploads snapshots recordings analysis evidence; do
  if [[ -d "${STORAGE_DIR}/${sub}" ]]; then
    MEDIA_DIRS+=("${sub}")
  fi
done

if [[ "${#MEDIA_DIRS[@]}" -gt 0 ]]; then
  echo "[VIMAS Backup] Archiving managed media directories: ${MEDIA_DIRS[*]} (excluding .env and caches)..."
  tar -czf "${MEDIA_TAR}" \
    --exclude="uploads/source_previews" \
    --exclude=".env" \
    -C "${STORAGE_DIR}" \
    "${MEDIA_DIRS[@]}"
  if [[ "${VERIFY_ONLY}" -eq 1 ]]; then
    tar -tzf "${MEDIA_TAR}" >/dev/null
    echo "[VIMAS Backup] tar -tzf archive verification PASSED."
  fi
else
  echo "[VIMAS Backup] No managed media subdirectories found under ${STORAGE_DIR}."
fi

# 3. Emit SHA-256 manifest
(
  cd "${DEST_DIR}"
  sha256sum vimas-* > SHA256SUMS.txt
)
echo "[VIMAS Backup] Completed. Manifest written to ${DEST_DIR}/SHA256SUMS.txt"
echo "[VIMAS Backup] REMINDER: Back up .env (APP_SECRET / DEVICE_CREDENTIAL_KEY) separately in an encrypted secret store."
