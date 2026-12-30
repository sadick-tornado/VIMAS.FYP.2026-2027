# Backup and Maintenance

A complete recoverable VIMAS backup includes the **PostgreSQL database** (all 38 tables including persistent video-analysis batches/jobs, F01 site/camera inventory, F02 observations/events/reviews, F03 connectivity metadata, F05 regions, F09 health history, and F10 incident cases) together with the **runtime media directory (`data/`)** and **model weights (`models/weights/`)**.

> Keep `.env` (specifically `APP_SECRET`) backed up separately in a secure secret store. Do not place `.env` inside an unencrypted backup archive; without the original `APP_SECRET`, encrypted F03/camera credentials cannot be decrypted after a restore.

---

## 1. Coordinated Backup & Restore Procedure

Stop active monitoring and pause the persistent video-analysis queue (`POST /api/analysis/queue/pause`) or stop VIMAS cleanly (`./scripts/stop_linux.sh` / `scripts\stop_windows.ps1`) before snapshotting database and filesystem state together:

```bash
# 1. PostgreSQL custom-format dump
pg_dump --format=custom --file=vimas-backup-$(date +%F).dump vimas

# 2. Archive runtime media (excluding ephemeral logs if desired)
tar -czf vimas-media-$(date +%F).tar.gz \
  data/uploads/sources \
  data/uploads/analysis_output \
  data/uploads/analysis_results \
  data/snapshots \
  data/recordings
```

Note: `data/uploads/source_previews/` holds regenerable H.264 browser preview caches for legacy `.avi` sources and can be excluded to save space.

```bash
# Restore PostgreSQL into a clean target database first to verify integrity
pg_restore --dbname=vimas --clean vimas-backup-YYYY-MM-DD.dump

# Confirm schema matches current Alembic head (a93d4e7c2b15)
cd ~/VIMAS/backend
PYTHONPATH=. ../.venv/bin/alembic current
PYTHONPATH=. ../.venv/bin/alembic upgrade head
```

---

## 2. Persistence & Restart Behavior

- **Survives Restarts (PostgreSQL-persisted):** Users, RBAC roles, F01 sites/areas/zones/camera inventory, model registry, persistent `video_analysis_batches` and `video_analysis_jobs` queue/history/reviews, F02 detections/tracks/events/evidence/reviews, F03 camera/recorder configs & encrypted credentials, F05 analytics regions, F09 health states/observations/incidents, F10 incident cases, and security audit/system logs.
- **In-Process Transient State:** Active WebSocket client sockets, live RTSP decoder handles in `StreamSessionManager`, and in-flight worker subprocesses re-initialize cleanly on restart (queued analysis jobs resume automatically through the persistent FIFO worker).

---

## 3. Ongoing Maintenance & Storage Hygiene

- **Security Log Pruning:** `audit_logs` and `system_logs` retain 90 days by default and can be pruned by administrators via the UI (**Security Logs**) or `DELETE /api/security/logs/expired`.
- **Media Retention Policy:** `RETENTION_DAYS` is stored in application settings, but automatic unattended deletion of video clips/snapshots is intentionally **not** enabled. Manage disk usage under `data/uploads`, `data/snapshots`, and `data/recordings` according to organizational retention policies, and verify backups before removing files.
- **Pre-Upgrade Routine:** Always back up PostgreSQL + `data/`, inspect new Alembic migrations, run `./scripts/migrate.sh`, and verify `.venv/bin/pytest backend/tests -q` and `npm --prefix frontend run build` + `node --test --experimental-strip-types frontend/tests/*.test.ts`.
