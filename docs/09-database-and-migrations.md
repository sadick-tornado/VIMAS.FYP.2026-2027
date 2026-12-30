# Database Schema & Alembic Migrations

PostgreSQL 14+ is the primary production/local database configured via `DATABASE_URL` in `.env` (local Docker Compose listens strictly on `127.0.0.1:5432`). SQLAlchemy 2.x ORM definitions live in [`backend/app/database/models.py`](../backend/app/database/models.py) (**42 tables**), and Alembic (`backend/migrations/`) is the sole schema authority.

> Media binaries (uploaded videos, annotated MP4s, cached opening-frame thumbnails, snapshots, recordings) stay on the local filesystem under `data/`; SQL stores validated paths, SHA-256 checksums, timestamps, and structured metadata.

---

## 1. Authoritative Alembic Migration Chain (13 Sequential Revisions)

Current single Alembic head: **`c41b9e2d8a73`** (linear chain, zero branch heads).

```mermaid
flowchart LR
  M01["0001 Initial"] --> M02["0002 Analysis Jobs"]
  M02 --> M03["0003 Security & System Logs"]
  M03 --> M04["0004 Model Roles"]
  M04 --> M05["0005 Batch Queue & Review"]
  M05 --> M06["0006 F01 Sites & Cameras"]
  M06 --> M07["0007 F02 Unified Observations"]
  M07 --> M08["0008 F03 Connectivity"]
  M08 --> M09["0009 F05 Spatial Zones"]
  M09 --> M10["0010 F06 Search Indexes"]
  M10 --> M11["0011 F09 Camera Health"]
  M11 --> M12["0012 F10 Incident Cases"]
  M12 --> M13["0013 F11 Vehicles & ANPR (HEAD c41b9e2d8a73)"]
```

| # | Migration File | Revision ID | Down Revision | Scope / Tables Added or Altered |
|---|---|---|---|---|
| 01 | `0001_initial.py` | `59275fa45d0b` | `None` | Initial core schema: `users`, `sites`, `cameras`, `model_configs`, `monitoring_rules`, `zones`, `events`, `app_settings`, `audit_logs` |
| 02 | `0002_video_analysis_jobs.py` | `a41d8c6f2b90` | `59275fa45d0b` | Persistent offline video analysis jobs (`video_analysis_jobs`) |
| 03 | `0003_user_security_and_system_logs.py` | `d3a85c1907be` | `a41d8c6f2b90` | User activation controls and dedicated `system_logs` table |
| 04 | `0004_model_config_roles.py` | `e7c91a4b2f03` | `d3a85c1907be` | Multi-role model support (`role` on `model_configs`: `general`, `fire_smoke`) |
| 05 | `0005_video_analysis_platform_upgrade.py` | `f8a4c2d91b05` | `e7c91a4b2f03` | Multi-model config fields, `video_analysis_batches`, persistent FIFO queue, and review fields on `video_analysis_jobs` |
| 06 | `0006_sites_and_camera_inventory.py` | `a1f3c9d27e64` | `f8a4c2d91b05` | **F01:** Extends `sites` with installation profiles; adds `site_areas`, `site_zones`, `camera_inventory` |
| 07 | `0007_f02_unified_observations.py` | `b72e4d918c3a` | `a1f3c9d27e64` | **F02:** `media_sources`, `model_snapshots`, `detections`, `object_tracks`, `track_observations`, `event_detections`, `event_tracks`, `evidence_assets`, `review_records` + provenance columns on `events` |
| 08 | `0008_f03_camera_connectivity.py` | `c94f1a8e5d21` | `b72e4d918c3a` | **F03:** `device_credentials`, `camera_connections`, `recorder_devices`, `recorder_channels`, `device_capability_snapshots`, `discovered_devices`, `recording_retrieval_tasks` |
| 09 | `0009_f05_zone_motion_analytics.py` | `d41e7b209f18` | `c94f1a8e5d21` | **F05:** `camera_analytics_regions` (camera-relative normalized polygons & virtual lines) |
| 10 | `0010_f06_event_search_indexes.py` | `e82a6f14b903` | `d41e7b209f18` | **F06:** `events.analytics_region_id` FK and composite search indexes |
| 11 | `0011_f09_camera_health_monitoring.py` | `f19c8e3a7b42` | `e82a6f14b903` | **F09:** `device_health_states`, `device_health_observations`, `device_health_incidents` |
| 12 | `0012_f10_incident_case_management.py` | `a93d4e7c2b15` | `f19c8e3a7b42` | **F10:** `incident_cases`, `case_source_links`, `case_activities` |
| 13 | `0013_f11_vehicle_intelligence_anpr.py` | `c41b9e2d8a73` | `a93d4e7c2b15` | **F11:** `plate_watchlist_entries`, `vehicle_sightings`, `vehicle_sighting_observations`, `vehicle_sighting_reviews` |

---

## 2. All 42 SQLAlchemy ORM Entities

- **Core & Security (10):** `users`, `sites`, `cameras`, `model_configs`, `monitoring_rules`, `zones`, `events`, `app_settings`, `audit_logs`, `system_logs`
- **Persistent Video Analysis (2):** `video_analysis_batches`, `video_analysis_jobs`
- **F01 Site Hierarchy & Inventory (3):** `site_areas`, `site_zones`, `camera_inventory`
- **F02 Unified Observations & Provenance (9):** `media_sources`, `model_snapshots`, `detections`, `object_tracks`, `track_observations`, `event_detections`, `event_tracks`, `evidence_assets`, `review_records`
- **F03 Device Connectivity & Recorders (7):** `device_credentials`, `camera_connections`, `recorder_devices`, `recorder_channels`, `device_capability_snapshots`, `discovered_devices`, `recording_retrieval_tasks`
- **F05 Spatial Analytics (1):** `camera_analytics_regions`
- **F09 Health & Reliability Monitoring (3):** `device_health_states`, `device_health_observations`, `device_health_incidents`
- **F10 Incident & Case Management (3):** `incident_cases`, `case_source_links`, `case_activities`
- **F11 Vehicle Intelligence & ANPR (4):** `plate_watchlist_entries`, `vehicle_sightings`, `vehicle_sighting_observations`, `vehicle_sighting_reviews`

> **Zero-Migration UI & Media Additions:** Multi-Video Analysis Wall layouts, Live Wall pinned videos, Contextual Video Information Overlays, Opening-Frame Thumbnails, and Zero-FOUC Boot Readiness intentionally reuse the existing F01/F02/F11 tables and filesystem caches without adding speculative schema migrations.

---

## 3. Running & Creating Migrations

```bash
# Apply all migrations up to head (c41b9e2d8a73)
./scripts/migrate.sh

# Inspect current live revision and verify single head
cd ~/VIMAS/backend
PYTHONPATH=. ../.venv/bin/alembic current
PYTHONPATH=. ../.venv/bin/alembic heads

# Generate a new revision (always review autogenerated ops before applying)
PYTHONPATH=. ../.venv/bin/alembic revision --autogenerate -m "describe change"
```

### Rules & Test Policy
- **Never edit or delete an applied migration** (`0001`–`0013`); always append a new sequential revision linking to `c41b9e2d8a73`.
- **SQLite in Tests Only:** Automated backend `pytest` runs inject isolated SQLite databases via `get_db` overrides; PostgreSQL remains the mandatory runtime database.

---

## 4. Backup & Restore

Back up PostgreSQL and runtime `data/` files together for a consistent recovery point:

```bash
pg_dump --format=custom --file=vimas-backup.dump vimas
pg_restore --dbname=vimas --clean vimas-backup.dump
```

Keep backups encrypted and access-controlled, back up `.env` (`APP_SECRET`) separately, and verify restores in a staging database periodically.
