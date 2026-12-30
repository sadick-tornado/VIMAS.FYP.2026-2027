# VIMAS Database, Evidence & Data Integrity Audit

> **Scope Note:** Audited via full static inspection of `backend/app/database/models.py` (2,879 lines), `session.py`, `migrations/env.py`, all 13 migrations (`0001`–`0013`), in-memory Alembic `compare_metadata` & upgrade/downgrade tests, and read-only SQLAlchemy introspection of the live PostgreSQL `18.3` database (`vimas`). Zero rows or DDL were modified. No real personal data or secrets are included.

---

## 1. Schema, Migration & Live Database Baseline

| Metric | Verified Value |
|---|---|
| **Live Database Engine** | PostgreSQL `18.3` on `x86_64-redhat-linux-gnu` (`127.0.0.1:5432`) — note `docker-compose.yml` pins `postgres:16-alpine` (`DST-006`) |
| **Alembic Head & Live Revision** | Single linear chain (`13` migrations, `59275fa45d0b` → `c41b9e2d8a73`); live DB is at `c41b9e2d8a73 (head)` |
| **Table Count** | `42` ORM tables (`835` columns) + `alembic_version` (`43` total in PostgreSQL) |
| **Alembic `compare_metadata` Diffs (ORM vs Migrations `0001`–`0013`)** | **73 discrepancies** (`VIMAS-AUD-DB-002`) |
| **`CHECK` Constraints Across All 42 Tables** | **`0`** (`VIMAS-AUD-DB-004`) |
| **`JSON` vs `JSONB` Columns** | **`64` `sa.JSON` columns**, **`0` `JSONB` columns** (`VIMAS-AUD-DB-004`) |
| **Unindexed Foreign Key Columns** | **`36`** (`VIMAS-AUD-DB-004`) |
| **Relational `*_id` Columns Missing Foreign Keys** | **`5`** explicit scalar IDs (`monitoring_rules.zone_id`, `camera_connections.current_capability_snapshot_id`, `recorder_devices.current_capability_snapshot_id`, `video_analysis_batches.model_id`, `video_analysis_jobs.model_id`) + JSON `monitoring_rules.camera_ids` (`VIMAS-AUD-DB-004`) |
| **Foreign Keys by `ondelete` Action** | `25` `CASCADE`, `12` `RESTRICT`, remaining `SET NULL` (`VIMAS-AUD-DB-003`, `VIMAS-AUD-SEC-003`) |

### Live PostgreSQL Row Distribution (Read-Only Snapshot `2026-12-24`)
Live operational rows exist **only** from offline video analysis jobs (`VIMAS-AUD-INF-001`):
- **Populated tables:** `detections` (`48,785`), `track_observations` (`5,353`), `event_detections` (`5,226`), `vehicle_sighting_observations` (`1,452`), `object_tracks` (`596`), `audit_logs` (`497`), `event_tracks` (`487`), `evidence_assets` (`414`), `vehicle_sightings` (`210`), `events` (`109`: `108` `proposed`, `1` `closed`), `video_analysis_jobs` (`28`), `media_sources` (`27`), `video_analysis_batches` (`8`), `model_snapshots` (`5`), `review_records` (`3`), `model_configs` (`2`), `users` (`2`: `1 admin`, `1 operator`), `system_logs` (`2`), `monitoring_rules` (`1`).
- **Zero-row tables (23 tables):** `sites`, `site_areas`, `site_zones`, `camera_inventory`, `cameras`, `camera_connections`, `recorder_devices`, `recorder_channels`, `device_credentials`, `device_capability_snapshots`, `discovered_devices`, `recording_retrieval_tasks`, `camera_analytics_regions`, `device_health_states`, `device_health_observations`, `device_health_incidents`, `incident_cases`, `case_source_links`, `case_activities`, `plate_watchlist_entries`, `vehicle_sighting_reviews`, `zones`, `app_settings`.

---

## 2. Schema Drift, Constraints & Migration Defects (`VIMAS-AUD-DB-002`, `DB-004`)

### 2.1 ORM-to-Migration Drift (73 Discrepancies Verified on Both Live PostgreSQL & In-Memory Upgrade)
1. **8 ORM-declared indexes missing from migrations & live PostgreSQL:**
   - `device_capability_snapshots`: `camera_inventory_id`, `recorder_id`, `observed_at` (all 3 declared in `models.py:2092,2095,2125`, **0 exist in PostgreSQL**).
   - `camera_analytics_regions`: `enabled`, `status` (`models.py:2279,2282`, omitted in `0009`).
   - `camera_connections`: `connection_state` (`models.py:1945`, omitted in `0008`).
   - `recording_retrieval_tasks`: `state`, `created_at` (`models.py:2202,2227`, omitted in `0008`).
2. **4 F06 search indexes in migration `0010` missing from ORM `models.py` (`Event`):** `ix_events_object_class`, `ix_events_camera_inv_occurred`, `ix_events_type_occurred`, `ix_events_review_occurred`. Any database initialized via `Base.metadata.create_all()` (including all 172 backend tests) lacks these indexes, and `alembic revision --autogenerate` proposes dropping them.
3. **20+ index naming mismatches & redundant duplicate indexes:** Mismatched index names in `0008`, `0009`, `0013`; redundant duplicate unique + non-unique indexes on `camera_connections.camera_inventory_id`, `recorder_channels.camera_inventory_id`, and `incident_cases.reference_code`.
4. **16+ `server_default` mismatches** across `0003`, `0005`, `0006`, `0007`, `0008`.

### 2.2 Constraint, Data-Type, Pool & Dialect Weaknesses (`VIMAS-AUD-DB-004`)
- **Zero `CHECK` constraints:** Enum values (`role`, `status`, `severity`, `state`, `review_status`), numeric ranges (`confidence`, `progress`, bounding boxes), time ordering (`end_time_utc > start_time_utc`), and polymorphic XOR invariants (`case_source_links`, `device_health_*`, `device_capability_snapshots`) have zero DB-level enforcement. **Live data drift confirmed:** `video_analysis_jobs.state` contains mixed-case `'completed'` (5 rows) and `'COMPLETED'` (22 rows) alongside `'CANCELLED'` (1 row).
- **36 unindexed FK columns:** Includes `audit_logs.user_id` (scanned on user delete & `/api/security/logs`), `review_records.audit_log_id` (full-table scan on every `audit_logs` prune!), `events.{acknowledged_by,runtime_zone_id,model_snapshot_id,created_by_id}`, and 6 FKs on `vehicle_sightings`.
- **Case-sensitive `users.email` unique constraint:** Standard B-tree unique index on `users.email` (`models.py:56`) rather than functional `lower(email)`.
- **No `JSONB` & no DB-side timestamp defaults:** All 64 JSON columns use `sa.JSON` (no GIN indexing); all `created_at`/`updated_at` rely on Python `default=utcnow`/`onupdate=utcnow` (bypassed by bulk SQL updates).
- **Connection pool & SQLite FK gaps:** `session.py:7-10` configures only `pool_pre_ping=True` (no `pool_size`, `max_overflow`, `pool_recycle`, `pool_timeout`, or `statement_timeout`), and SQLite connections never execute `PRAGMA foreign_keys=ON` or WAL mode.
- **Irreversible migration downgrade:** `0006:46` executes `upper(replace(facility_type, ...))` irreversibly; `0003:65` and `0004:46` use bare `op.drop_column`. `backend/alembic.ini:4` defaults DB password to `vimas` (conflicting with `.env.example` / `docker-compose.yml` `vimas-local-change-me`) and triggers 29 `path_separator` deprecation warnings.

---

## 3. Evidence Chain-of-Custody & Integrity Audit (`VIMAS-AUD-DB-001`, `DB-003`, `DB-005`) [SRC-005, SRC-013]

### 3.1 Live `evidence_assets` Cryptographic Hash Audit (`VIMAS-AUD-DB-001`)
Read-only inspection of all `414` live rows in PostgreSQL `evidence_assets`:

| `asset_type` | `storage_domain` | Total Rows | Rows with `sha256 IS NULL` | % Unhashed |
|---|---|---:|---:|---:|
| `SNAPSHOT_IMAGE` (vehicle & plate crops) | `storage` | 230 | **230** | **100.0%** |
| `ANALYZED_VIDEO` | `storage` | 131 | **131** | **100.0%** |
| `ANALYSIS_JSON_EXPORT` | `storage` | 22 | **22** | **100.0%** |
| `ORIGINAL_VIDEO` | `storage` | 18 | **5** | **27.8%** |
| `ORIGINAL_VIDEO` | `phase5f_dataset` | 9 | 0 | 0.0% |
| `NORMALIZED_PROCESSING_VIDEO` | `phase5f_dataset` | 4 | **4** | **100.0%** |
| **Total** | | **414** | **392** | **94.7%** |

Additional chain-of-custody weaknesses:
- `register_evidence_asset()` (`observations/service.py:1519-1589`) never computes SHA-256 on disk when `sha256=None`, and blindly stores caller-supplied `sha256` on `POST /api/observations/evidence`.
- Neither `/api/observations/evidence/{id}/content` nor `/api/events/{id}/evidence/{kind}` computes or verifies SHA-256 against stored metadata before serving files — silent disk corruption or tampering is completely undetectable.
- 13 live `evidence_assets` rows point to external `phase5f_dataset` host path `/home/sadickgalole/datasets/vimas_fire_smoke_videos/` rather than managed `./data/` storage (unportable across hosts).
- Live `model_snapshots` row 1 (`de4a0abf...`) has `model_id=None`, `model_sha256=None`, `class_map={}`, `strict_class_map=False`.
- Live monitoring snapshots and clips use 1-second timestamp filenames (`{YYYYMMDDTHHMMSS}_{cam[:8]}.jpg/.mp4`), overwriting prior evidence within the same second (`PRF-003`).

### 3.2 Destructive Cascades & Provenance Severing (`VIMAS-AUD-DB-003`, `VIMAS-AUD-SEC-003`)
- Deleting a `User` (`security.py:185-191`) deletes and commits all `VideoAnalysisJob` rows and unlinks video files in a separate transaction *before* `db.delete(user)` commits, while `ON DELETE SET NULL` detaches all `Event`, `Detection`, `ObjectTrack`, `EvidenceAsset`, `ReviewRecord`, and `VehicleSighting` records (declassifying private rows and stranding orphaned files).
- Deleting a `CameraInventory` or `RecorderDevice` cascades deletion to `device_health_incidents`, `device_health_observations`, `device_capability_snapshots`, `recording_retrieval_tasks`, and `camera_analytics_regions`, setting `case_source_links.health_incident_id = NULL` (creating ghost links that inflate F10 `list_cases` counts while vanishing in `get_case_detail`).
- Deleting a `Zone` cascades on `cameras` while leaving dangling `monitoring_rules.zone_id` references that cause `RuleEngine` to fail open (`FNC-005`).

### 3.3 Timestamp Provenance Distortions (`VIMAS-AUD-DB-005`)
- `parse_ffprobe_pts_payload()` (`observations/timestamps.py:131,155`) falls back from `pts` to `dts` while still classifying frames as `TimestampQuality.EXACT_PTS`, mislabeling decode timestamps on B-frame videos.
- Packets without PTS are dropped prior to `enumerate(raw_entries)` (`timestamps.py:229`), shifting all subsequent `frame_index` mappings.
- `analysis/media.py:331-334` and `observations/timestamps.py:194-213` apply conflicting start-offset rules (`> 0.5s` vs `stream_start_pts`), drifting timestamps between `job.results` and F02 database rows; OpenCV writes constant-FPS working videos that drift on VFR inputs.
- Uploaded videos without `recording_started_at` receive synthetic wall-clock `observed_at`/`Event.occurred_at` derived from `job.started_at`/`job.created_at` without flagging `occurred_at` as synthetic (`observations/service.py:2010-2023`).
- Live monitoring timestamps use post-inference wall-clock UTC (`manager.py:1138`) rather than capture/RTP PTS, making F05 dwell/continuity timers susceptible to NTP clock jumps (`FNC-006`).

### 3.4 Storage, Retention & Backup/Restore Gaps (`VIMAS-AUD-PRV-002`, `PRF-006`, `DOC-001`)
- `./data/` occupies **522 MiB** (`data/uploads` 520 MiB, `data/evidence` 1.7 MiB, `data/analysis` 764 KiB) with zero automated retention pruning (`RETENTION_DAYS` unused) and zero encryption at rest.
- `docs/15-backup-and-maintenance.md:17-23` omits `data/analysis/thumbnails` and `data/evidence/vehicles` from its documented backup command, and **zero backup/restore test evidence** exists (`PRF-006`).
