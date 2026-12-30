# Backup and Maintenance

A complete recoverable VIMAS backup includes the **PostgreSQL database** (all 43 ORM tables including persistent video-analysis batches/jobs, F01 site/camera inventory, F02 observations/events/evidence/reviews, F03 connectivity metadata, F05 regions, F09 health history/leases, F10 incident cases, F11 vehicle sightings, hash-chained security audit logs, and `file_deletion_outbox`) together with **all managed runtime media directories under `data/`** (`uploads`, `snapshots`, `recordings`, `analysis`, and `evidence`) and **model weights (`models/weights/`)**.

> **Secret Separation Rule:** Back up `.env` (`APP_SECRET` and `DEVICE_CREDENTIAL_KEY`) separately in an encrypted password manager or secret vault. Never store `.env` inside an unencrypted backup archive; without `DEVICE_CREDENTIAL_KEY` / `APP_SECRET`, encrypted F03/camera credentials cannot be decrypted after a restore.

---

## 1. Coordinated Backup & Restore Procedure

Stop active monitoring and pause the persistent video-analysis queue (`POST /api/analysis/queue/pause`) or stop VIMAS cleanly (`./scripts/stop_linux.sh` / `scripts\stop_windows.ps1`) before snapshotting database and filesystem state together.

Use the bundled coordinated backup script (produces PostgreSQL `--format=custom --blobs`, complete managed media archive covering `uploads`, `snapshots`, `recordings`, `analysis`, and `evidence`, and a `SHA256SUMS.txt` integrity manifest — while explicitly excluding `.env` and regenerable preview caches):

```bash
# Create & verify a coordinated backup bundle
./scripts/backup_vimas.sh --output-dir ./backups --verify
```

To restore and verify into a clean PostgreSQL database:

```bash
# 1. Verify SHA-256 manifest before restoring
(cd ./backups/vimas-backup-YYYYMMDDTHHMMSSZ && sha256sum -c SHA256SUMS.txt)

# 2. Restore PostgreSQL into a clean target database
pg_restore --dbname=vimas --clean --if-exists ./backups/vimas-backup-YYYYMMDDTHHMMSSZ/vimas-db-*.dump

# 3. Extract managed media directories into STORAGE_DIR (./data)
tar -xzf ./backups/vimas-backup-YYYYMMDDTHHMMSSZ/vimas-media-*.tar.gz -C ./data

# 4. Confirm schema matches current Alembic head (a4e9d3b7c102) and zero schema drift
cd ~/VIMAS/backend
../.venv/bin/alembic current
../.venv/bin/alembic upgrade head
../.venv/bin/alembic check

# 5. Verify evidence SHA-256 integrity after restore
../.venv/bin/python -m app.cli backfill-evidence-hashes --dry-run --json
```

---

## 2. Persistence & Restart Behavior

- **Survives Restarts (PostgreSQL-persisted):** Users, RBAC roles, site memberships, F01 sites/areas/zones/camera inventory, model registry, persistent `video_analysis_batches` and `video_analysis_jobs` queue/history/reviews, F02 detections/tracks/events/evidence/reviews, F03 camera/recorder configs & encrypted credentials, F05 analytics regions, F09 health states/observations/incidents/leases, F10 incident cases, F11 vehicle sightings, hash-chained `audit_logs`, and `file_deletion_outbox`.
- **Crash-Safe File Deletion Outbox:** Pending post-commit deletions in `file_deletion_outbox` are automatically drained at startup (`python -m app.cli drain-file-outbox` for manual runs).
- **In-Process Transient State:** Active WebSocket client sockets, live RTSP decoder handles in `StreamSessionManager`, and in-flight worker subprocesses re-initialize cleanly on restart.

---

## 3. Automated Data Retention & Legal Hold (`VIMAS-AUD-PRV-002`)

- **Scheduled Retention Worker (`RetentionWorker`):** Runs automatically on an hourly schedule (`RETENTION_SWEEP_INTERVAL_SECONDS=3600`) coordinated across processes via the PostgreSQL/SQLite `worker_leases` table (`vimas_retention_worker`).
- **Dynamic Policy Cutoffs:** Shortening `RETENTION_DAYS` / `recording.retention_days` (media, unheld events, completed analysis jobs, security logs) or `vehicle_retention_days` (F11 vehicle sightings + ref-counted vehicle crops, plate crops, and full-frame evidence) takes effect immediately on the next scheduled cycle rather than freezing old `expires_at` dates.
- **F10 Legal Hold Protection:** Any `Event`, `VehicleSighting`, or `EvidenceAsset` with `legal_hold = true` — or linked via `case_source_links` to an F10 `IncidentCase` — is automatically exempt from retention deletion.
- **Manual Dry-Run / Execution CLI:**
  ```bash
  cd ~/VIMAS/backend
  ../.venv/bin/python -m app.cli run-retention-sweep --dry-run --json
  ../.venv/bin/python -m app.cli run-retention-sweep --json
  ```
- **Pre-Upgrade Routine:** Always run `./scripts/backup_vimas.sh --verify`, inspect new Alembic migrations, run `./scripts/migrate.sh`, verify `alembic check` reports zero diffs, and run `.venv/bin/pytest backend/tests -q`.
