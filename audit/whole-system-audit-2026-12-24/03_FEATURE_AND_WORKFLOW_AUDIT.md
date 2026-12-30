# VIMAS Feature-by-Feature & End-to-End Workflow Audit

> **Scope Note:** Every feature discovered in the current checkout (`F01`–`F11`, core Auth/Settings/Models/Rules/Legacy Cameras, and Offline Video Analysis) was audited directly from source code, database metadata, API schemas, and isolated test execution. Historical descriptions were not accepted as proof of status. No remediation advice is included.

---

## 1. Feature Implementation & Verification Status Summary

| Feature / Module | Code Status in Checkout | Live PostgreSQL Usage | Automated Test Basis | Primary Finding IDs |
|---|---|---|---|---|
| **Auth, Users, Roles & System Settings** | Implemented (uncommitted updates) | 2 users (`1 admin`, `1 operator`), 0 `app_settings`, 497 `audit_logs`, 2 `system_logs` | SQLite unit/API tests only | `SEC-006`, `SEC-009`..`012`, `FNC-003`, `PRF-005` |
| **Legacy Cameras, Models, Rules & Zones** | Implemented (coexists with F01/F03/F05) | 0 `cameras`, 2 `model_configs`, 1 `monitoring_rules`, 0 `zones` | SQLite mocked tests | `SEC-004`, `SEC-005`, `SEC-013`, `FNC-005` |
| **Offline Video Analysis & Multi-Video Wall** | Implemented (uncommitted) | 28 `video_analysis_jobs`, 8 `video_analysis_batches` | SQLite + mocked FFmpeg/AI | `SEC-001`..`003`, `SEC-010`, `FNC-002`, `PRF-004` |
| **F01 — Site & Installation Profile Management** | Implemented (uncommitted) | 0 `sites`, 0 `site_areas`, 0 `site_zones`, 0 `camera_inventory` | SQLite CRUD tests | `SEC-012`, `FNC-004`, `DB-002`, `DB-003` |
| **F02 — Detection, Track, Event & Evidence Foundation** | Implemented (uncommitted) | 27 `media_sources`, 5 `model_snapshots`, 48,785 `detections`, 596 `object_tracks`, 5,353 `track_observations`, 109 `events`, 414 `evidence_assets`, 3 `review_records` | SQLite mocked tests | `SEC-001`..`003`, `FNC-002`, `DB-001`, `DB-005` |
| **F03 — Camera & Recorder Connectivity (RTSP/ONVIF/PTZ/NVR)** | Implemented (uncommitted; 0 vendor adapters) | 0 `camera_connections`, 0 `recorder_devices`, 0 `device_credentials`, 0 `discovered_devices` | Mocked SOAP / loopback `lavfi` only (`NOT_HARDWARE_VERIFIED`) | `SEC-004`, `SEC-011`, `SEC-013`, `SEC-016`, `FNC-004`, `FNC-007`, `DOC-003` |
| **F04 — Multi-Camera Live Wall & Priority Monitoring** | Implemented (uncommitted; broken live start) | 0 live cameras; wall queries offline events only | Mocked stream/priority tests | `FNC-001`, `PRF-001`, `PRF-003`, `PRV-001`, `SEC-011` |
| **F05 — Zone & Motion Intelligence** | Implemented (uncommitted) | 0 `camera_analytics_regions`; 2 live `/api/analytics/meta` `AttributeError` logs | SQLite geometry/engine tests | `FNC-002`, `FNC-004`, `FNC-006`, `PRF-005` |
| **F06 — Intelligent Event Search (EN/SW)** | Implemented (uncommitted) | Queried via API (`21` `api.search.post` audit logs) | SQLite + parser unit tests | `SEC-014`, `PRV-001`, `FNC-008`, `SEC-016` |
| **F07 — Operational Analytics & Reporting** | Implemented (uncommitted; **no PDF route**) | Queried via API (`31` `api.reports.post` audit logs) | SQLite aggregate tests | `FNC-009`, `SEC-014`, `PRF-005` |
| **F08 — Object & Track Intelligence** | Implemented (uncommitted) | 596 tracks / 5,353 obs (`30` `api.tracks.post` audit logs) | SQLite math/API tests | `FNC-010`, `SEC-003`, `PRV-001` |
| **F09 — Camera Health & Reliability Monitoring** | Implemented (uncommitted) | 0 health states/observations/incidents; lockfile held by PID `34098` | SQLite mocked probes (worker skipped in `TestClient`!) | `FNC-011`, `SEC-004`, `SEC-013`, `DB-003`, `DOC-003` |
| **F10 — Incident & Case Management** | Implemented (uncommitted) | 0 `incident_cases`, 0 `case_source_links`, 0 `case_activities` | SQLite lifecycle tests | `FNC-012`, `PRV-006`, `SEC-003`, `DOC-001` |
| **F11 — Vehicle Intelligence / ANPR** | **Implemented** (uncommitted: FastALPR + FastPlateOCR + OpenVINO + optional VehicleDINO) | 210 `vehicle_sightings`, 1,452 `vehicle_sighting_observations`, 0 reviews, 0 watchlist entries; 230 crop JPEGs on disk | Mocked `FakeVehicleSession` + regex tests (**0 accuracy data**) | `PRV-001`, `PRV-002`, `PRV-005`, `AI-001`, `AI-005`, `AI-006`, `AI-007`, `AI-008`, `SEC-003`, `SEC-014`, `PRF-001` |

---

## 2. Detailed Feature-by-Feature Findings

### 2.1 Core Platform: Auth, RBAC, Settings, Legacy Cameras & Legacy Rules
- **System Settings UI Completely Broken (`VIMAS-AUD-FNC-003`):** `GET /api/settings` (`backend/app/api/routes/system.py:79-100`) returns only top-level nested dictionaries (`vehicle_intelligence`, plus optional `site`, `inference`, `recording`, `appearance`, `f09_health_monitoring_policy`). `frontend/src/views/Settings.tsx:161-171,390-396` renders editable inputs *only* for top-level scalar fields (`string | number | boolean | null`). Consequently `editable.length === 0` always, trapping administrators on `"No editable settings returned"` while rendering `vehicle_intelligence` read-only only when `advancedMode` is toggled on (`Settings.tsx:514-564`). Furthermore, 4 of the 5 `PUT /api/settings` keys (`site`, `inference`, `recording`, `appearance`) are never read anywhere in the backend.
- **Legacy `RuleEngine` Safety & Correctness Flaws (`VIMAS-AUD-FNC-005`):**
  - `backend/app/services/rules/engine.py:56,64,84-87` initializes `applies = True` and skips polygon containment when `zone` is missing, disabled, or deleted (`monitoring_rules.zone_id` lacks a FK), causing `restricted_zone` rules to fail open to whole-frame triggers. `zone_by_id` ignores `zone.camera_id`.
  - Same-class `proximity` rules (`engine.py:71-78`) match each detection against itself (`hypot(0, 0) <= threshold`).
  - `line_crossing` (`engine.py:88-98`) tests crossing an infinite line instead of a finite segment and overwrites `_previous_centers[(camera_id, track)]` without keying by `rule_id`, clobbering multi-line rules on the same camera.
  - `_last_trigger` and `_previous_centers` grow unboundedly in memory, and `rules.py` `PATCH` endpoints overwrite omitted fields with defaults while lacking FK checks.
- **Broken Demo Seeder (`VIMAS-AUD-FNC-004`):** `scripts/seed_demo.py:17` omits required `NOT NULL` `Site.code` (added in migration `0006`), crashing with `IntegrityError`, uses legacy mixed-case `facility_type="Office"`, and leaves the seeded `restricted_zone` rule with `zone_id=None`.
- **Auth/RBAC/Legacy Camera Security Defects:** Covered in detail under `VIMAS-AUD-SEC-004`, `SEC-005`, `SEC-006`, `SEC-009`..`013`.

### 2.2 F01 — Sites, Areas, Zones & Camera Inventory (`sites.py`, `site_registry.py`)
- **Zero Multi-Site Tenancy Isolation (`VIMAS-AUD-SEC-012`):** `User` has no site association; every `operator` can manage all sites globally, and every `viewer` can read all sites and cameras globally.
- **Archive & Hierarchy Consistency Defects (`VIMAS-AUD-FNC-004`, `VIMAS-AUD-DB-003`):**
  - `archive_site()` (`sites.py:457-485`) checks only `SiteArea`, `SiteZone`, and `CameraInventory`, ignoring operational `Camera` rows, `RecorderDevice`, `CameraConnection`, `CameraAnalyticsRegion`, and active preview/monitoring streams. `archive_camera()` (`sites.py:1037-1052`) does not stop running streams or disable connections/regions.
  - `update_zone()` (`sites.py:779-805`) allows changing `zone.area_id` without checking or updating `CameraInventory` rows pointing to that zone, violating `cam.area_id == zone.area_id`.
  - Archive, parent-cycle, and uniqueness checks execute without `SELECT ... FOR UPDATE` locking (TOCTOU race conditions).
  - Editing `CameraInventory.camera_type` (`sites.py:1022`) silently downgrades F03-verified `capability_certainty` (`VERIFIED`/`DISCOVERED` → `DECLARED_BY_OPERATOR`/`UNKNOWN`).
  - Installation profile fields (`profile_environment`, `profile_use_cases`) are inert metadata never consumed outside `sites.py` CRUD.

### 2.3 F02 — Detection, Track, Event, Evidence & Review Foundation (`events.py`, `observations.py`, `observations/*`)
- **Critical Ingestion Crash on F05 Events (`VIMAS-AUD-FNC-002`):** `backend/app/services/observations/service.py` never imports or defines `logger`, yet calls `logger.info(...)` and `logger.exception(...)` at lines `2224–2230` inside `ingest_completed_video_analysis_job()`. Whenever an analyzed job linked to a `camera_inventory_id` triggers an F05 event or errors in F05, a `NameError` rolls back **all** F02 detections, tracks, events, evidence assets, and F11 vehicle sightings silently (`jobs.py:1735-1760` swallows exceptions in `finally:`); in `backfill_unindexed_completed_jobs()`, one crash rolls back up to 100 jobs.
- **Critical Isolation & Arbitrary File Read Flaws (`VIMAS-AUD-SEC-001`, `SEC-002`, `SEC-003`):** `POST /api/observations/evidence` + `/content` allows any `operator` to read any file in `storage_dir` or `phase5f_dataset_dir`; `/api/events/*` and `/api/observations/{events,evidence,reviews,export}` leak/mutate private analysis data across users; `GET /api/observations/detections` leaks global counts and corrupts pagination (`observations.py:473-479`).
- **Evidence Integrity & Timestamp Provenance Gaps (`VIMAS-AUD-DB-001`, `DB-005`):** 392/414 live `evidence_assets` have `sha256 IS NULL`; caller-supplied `sha256` is trusted blindly; downloads never verify SHA-256; `parse_ffprobe_pts_payload` falls back from `pts` to `dts` while still labeling `EXACT_PTS` (`timestamps.py:131,155`); missing PTS packets shift `frame_index`; `ingest_detection_batch` never updates `ObjectTrack.mean_confidence` on extension; `append_human_review` marks `HUMAN_VERIFIED`/`CORRECTED` even on empty `new_state={}`; `iter_f02_jsonl_export` materializes the full package in RAM.

### 2.4 F03 — Camera & Recorder Connectivity (`connectivity.py`, `connectivity/*`, `cameras/*`)
- **Zero Physical Hardware Verification (`VIMAS-AUD-DOC-003`):** Explicitly `NOT_HARDWARE_VERIFIED`; `RecorderProtocolMode.VENDOR_ADAPTER` has zero registered adapters (`ADAPTER_REGISTRY` contains only `generic_onvif` and `rtsp_channels_only`).
- **Stream Slot Leak, NVR Time-Range Bug & PTZ Safety Gaps (`VIMAS-AUD-FNC-007`, `VIMAS-AUD-PRF-002`):**
  - `ManagedStreamSession.last_consumer_released_at` initializes to `None` (`rtsp.py:433`): calling `/stream/start` without opening/closing `/stream/preview` permanently leaks 1 of 4 preview slots.
  - `session.latest_jpeg` is never cleared on disconnect/auth failure (serving stale frames), and `start_or_attach()` ignores updated host/path/credentials while a session exists.
  - `OnvifClient.find_recordings()` (`onvif.py:916-968`) never sends `start_time_utc`/`end_time_utc` in the ONVIF `<tse:FindRecordings>` SOAP query and never closes the search with `<tse:EndSearch>`. `_default_ffmpeg_downloader()` (`nvr.py:449-490`) omits `start_time_utc` (downloading from archive start), has no `-rw_timeout`, no wall-clock timeout, no `-fs` size cap, and spawns untracked daemon threads (`connectivity.py:1168`) that strand `downloading` tasks and `.mp4.part` files on restart. `nvr.py:597-598` reads nonexistent `nominal_fps`/`video_codec` keys from `extract_stream_pts_timeline()`.
  - PTZ `continuous_move` `_safe_auto_stop()` (`ptz.py:257-261`) silently swallows all errors (`except Exception: pass`), returns `auto_stop_issued=True` before Stop runs, lacks per-camera mutexes, and is never triggered during backend lifespan shutdown (`main.py`), risking physical PTZ cameras continuing to pan/tilt after server stop.
  - `bulk_import.py:602,1242` crashes globally with `AttributeError` whenever any `SiteZone` in DB has `code=None` (`VIMAS-AUD-FNC-004`).
  - Both F03 preview and NVR download open `stderr=subprocess.PIPE` without draining it (deadlock >64 KiB) and pass plaintext RTSP passwords on `ffmpeg`/`ffprobe` argv (`VIMAS-AUD-SEC-013`, `PRF-002`).

### 2.5 F04 — Multi-Camera Live Wall & Live Monitoring (`monitoring.py`, `wall.py`, `monitoring/*`)
- **Critical Unconditional Crash on Start (`VIMAS-AUD-FNC-001`):** `POST /api/monitoring/start` (`monitoring.py:59-66`) is a synchronous `def` executed in an AnyIO worker thread and calls `asyncio.get_running_loop()` unconditionally outside `try:`, raising `RuntimeError: no running event loop` (HTTP 500) on every request. Zero automated tests exercise this route.
- **Dual Decoder Pools, Races & Reliability Flaws (`VIMAS-AUD-PRF-001`, `PRF-003`):**
  - F03 `StreamSessionManager` (max 4 FFmpeg) and F04 `MonitoringService` (max 4 OpenCV) operate independently (`monitoring_owned=True` never passed), permitting up to 8 simultaneous decoders while `/api/wall/streams/status` reports only F03 streams.
  - `configure_models()` (`manager.py:470-509`) calls `old_det.unload()` while camera threads may still execute `predict()` without holding `_model_swap_lock`; `RuleEngine` is shared across camera threads unsynchronized.
  - `settings.camera_reconnect_seconds` is unused: after 10 read failures (~1s), `CameraWorker` permanently terminates with no reconnect.
  - Between 2.0s fire/smoke ticks, `_infer_frame()` re-injects `cached_fire_tracked` verbatim into `normalized` (`manager.py:1012-1015`), feeding fabricated detections into rules/F05/DB.
  - Wall priority `SEVERITY_WEIGHTS` (`wall.py:49-56`) omits `"attention"`, ranking smoke/attention alerts (`15.0`) *below* `"low"` (`20.0`), and caps the DB query to `.limit(500)` newest events *before* ranking/grouping.
  - `POST /api/monitoring/start` / `stop` drops buffered post-event clips and unflushed vehicle tracks; same-second snapshots/clips overwrite prior files (`{YYYYMMDDTHHMMSS}_{cam[:8]}`); clips use `mp4v` (not browser-playable H.264).
  - Unmasked `plate_text` is broadcast to all WebSocket clients including `viewer` (`VIMAS-AUD-PRV-001`).

### 2.6 F05 — Zone & Motion Intelligence (`analytics.py`, `analytics/*`)
- **Broken Event Type Filter (`VIMAS-AUD-FNC-004`):** `GET /api/analytics/events?event_type=...` (`analytics.py:662-666`) lowercases `event_type` before testing membership in uppercase `F05_EVENT_TYPES`, returning HTTP 422 for every valid event type.
- **Frozen Occupancy, Missed Line Crossings & Memory Leaks (`VIMAS-AUD-FNC-006`):**
  - `process_live_frame()` returns early when `obs_batch` is empty (`analytics/service.py:451`) without advancing `last_observed_at` or expiring departed tracks; empty live cameras freeze at their previous non-zero occupancy and then flip to `STALE_OBSERVATIONS` (`occupancy_available=False`) instead of reporting `0`.
  - `evaluate_line_crossing()` (`geometry.py:322-352`) rejects any step landing inside `[-dead_band, +dead_band]` while `engine.py:364` unconditionally overwrites `st.last_anchor`, causing tracks crossing a line with a mid-step inside the dead-band to miss `LINE_CROSSING` entirely.
  - `SpatialAnalyticsEngine._cooldowns` and `_SourceMetrics.unique_tracks_seen` grow unboundedly in live monitoring.
  - `GET /api/analytics/events?region_id=...` (`analytics.py:670-678`) ignores indexed `Event.analytics_region_id`, fetching 1,000 unscoped rows and filtering JSON in Python.
  - Live F05 events lack `source_id`, `EventTrack`, `EventDetection`, and snapshot evidence links; `evaluate_recorded_job_analytics` re-evaluates `SUPERSEDED` tracks; `PATCH /api/analytics/regions/{id}` leaves `expected_config_version` optional; live PostgreSQL `system_logs` recorded two unhandled `AttributeError` exceptions on `GET /api/analytics/meta` (`VIMAS-AUD-PRF-005`).

### 2.7 F06 — Intelligent Event Search (`search.py`, `search/*`)
- **Parser, Source-Type & Mapping Defects (`VIMAS-AUD-FNC-008`):**
  - Maps `"nvr recording"` / `"retrieved recording"` / `"rekodi ya nvr"` to nonexistent `source_type="RETRIEVED_RECORDING"` (`parser.py:671`) instead of canonical `"NVR_RECORDING"`, returning 0 results.
  - `EVENT_TYPE_TO_F05_RULE` (`search/service.py:75-81`) looks up lowercase keys against uppercase persisted F05 types without `.lower()`, causing `f05_rule_type` to always be `null`.
  - Swahili `m_rel_sw` (`parser.py:904-907`) makes `zilizopita` optional, colliding with clock times (`"saa 09:00 hadi 11:00 tarehe 12 Desemba"` -> overwritten with `now - 9 hours`).
  - Time-of-day phrases (`"yesterday morning"`, `"last night"`) are silently dropped via `_STOP_WORDS`; multi-day date ranges silently truncate to the first day; default timezone is `"UTC"` instead of site timezone (`Africa/Dar_es_Salaam`, UTC+3); naive `reference_time` uses host OS timezone; `"left"` / `"juu"` / `"chini"` / `"taarifa"` trigger spurious filters; `"daladala"` omitted from `has_vehicle_context`.
  - `get_search_meta().unsupported_nl_note` still contradicts F11 by claiming plates/make/colour are refused.
  - Track-linked vehicle sightings match filters (`service.py:409-416`) but return `vehicle_sighting: null` because enrichment queries only `VehicleSighting.event_id`; `has_evidence` ignores job-level assets and disk existence; `export_search_results_csv` uses non-atomic multi-query `OFFSET` pagination.
- **Security & Privacy Defects:** Unescaped SQL `LIKE` on `vehicle_makes`/`vehicle_models` (`VIMAS-AUD-SEC-016`), `escape_csv_cell` whitespace/CR/LF formula bypass (`VIMAS-AUD-SEC-014`), `viewer` watchlist plate exposure (`VIMAS-AUD-PRV-001`), 403-vs-404 private-event existence oracle.

### 2.8 F07 — Operational Analytics & Reporting (`reports.py`, `reports/*`)
- **Metric Distortion, Truncation & Missing PDF Export (`VIMAS-AUD-FNC-009`):**
  - `f09_probe_success_rate` divides healthy persisted observations by total persisted observations (`reports/service.py:703-713`), while F09 persists *every* failure (120s) but compacts healthy heartbeats to 1800s (15× bias understating success rate).
  - `detections_by_class` and `tracks_by_class` apply `.limit(30)` before summing totals (`reports/service.py:394-417`), silently omitting COCO classes #31–80 and disagreeing with F08 totals.
  - Un-ordered caps at `50,000` (timeseries/tracks/F05/turnaround) and `5,000` (F10 cases) truncate silently; `events_by_camera` drops legacy `camera_id` cameras; `reviews_total_in_period` excludes reviews performed today on older events; F10 open-backlog KPIs measure current `now_utc` rather than the historical period; reopened cases erase prior resolutions.
  - Hardcodes `360.0s` staleness instead of reading F09 policy (`reports/service.py:694`), loads archived/unfiltered health states, and omits unprobed active devices.
  - **No `/api/reports/export.pdf` route or PDF generator exists**, and `reportlab` is not installed in `.venv`, even though `get_reports_meta` misleads operators into thinking installing `reportlab` enables PDF export.
  - `export_report_csv` ignores `MAX_CSV_EXPORT_ROWS = 2000`, inherits the `escape_csv_cell` bypass (`VIMAS-AUD-SEC-014`), and omits all F09, F10, site/area/zone, F05 region/dwell, and review-workload sections.

### 2.9 F08 — Object & Track Intelligence (`tracks.py`, `tracks/*`)
- **Geometry, Starvation, DoS & Contradictions (`VIMAS-AUD-FNC-010`):**
  - Proximity (`proximity.py:67`) and trajectory direction/length (`trajectory.py:50-71,293-305`) use isotropic Euclidean math on `[0,1]×[0,1]` normalized coordinates without aspect-ratio correction (1.78× X/Y distortion on 16:9 CCTV) and ignore bounding-box size.
  - `query_same_source_proximity` applies a global SQL `.limit(len(track_ids) * 300)` ordered by `(track_id, sequence_index)` (`tracks/service.py:876-885`); one long track (>300 obs) starves all subsequent tracks of observations, which `proximity.py:158` misreports as `tracks_abstained_uncertain_ts`.
  - `_match_track_pair` is order-dependent, midpoints can be non-monotonic, and worst-case `C(50,2) × 300 × 300` (~110M loop iterations) enables single-request CPU exhaustion.
  - `/api/tracks/capabilities` (`capabilities.py:51-72`) still hardcodes `license_plate_anpr`, `vehicle_color`, and `vehicle_make_model` as unsupported ("No plate-detection or OCR provider is installed"), directly contradicting F11, and ignores `ModelConfig.metadata_json["class_map"]`.
  - When `tr.job_id` is `None`, `get_track_intelligence_detail` (`tracks/service.py:530-544`) queries `EvidenceAsset.source_id` without private-job filtering, leaking other users' evidence assets (`VIMAS-AUD-SEC-003`).

### 2.10 F09 — Camera Health & Reliability Monitoring (`health_monitoring.py`, `health_monitoring/*`)
- **Hysteresis, Backoff, Cycle-Budget & Multi-Worker Flaws (`VIMAS-AUD-FNC-011`):**
  - `DEGRADED` increments `consecutive_failures` (`classifier.py:297-300`), causing a single `OFFLINE` timeout after one slow check to open an outage incident immediately. For `recovery_threshold >= 3`, Probe #2 flips status to `HEALTHY` while leaving the outage incident `OPEN` (`classifier.py:301-329`).
  - Default exponential backoff reaches `480s` by failure #4, exceeding default `stale_threshold_seconds = 360s` (`service.py:212-213`), causing sustained outages to oscillate between `OFFLINE` and `UNKNOWN` (stale).
  - `ThreadPoolExecutor` context manager (`worker.py:238`) blocks on `shutdown(wait=True)` past `cycle_budget_seconds`; single camera/recorder probes can run 58s–88s because `OnvifProfileGRecorderAdapter` ignores `policy.probe_timeout_seconds`.
  - Multi-worker leadership uses local `fcntl.flock` (broken across containers/hosts, crashes Windows on import `VIMAS-AUD-DST-006`, non-leader workers never fail over, `/meta` reports false `running: false` on non-leader workers), and `main.py:197` skips the worker completely on SQLite.
  - Concurrent manual + scheduled probes lack `FOR UPDATE` locks and a partial unique index on `OPEN` incidents (allowing duplicate permanently unresolvable `OPEN` incidents); manual-check cooldown is written *after* probing (burst bypass).
  - `ffprobe` SDP-only checks mark frozen/corrupt streams `HEALTHY`; `first_failure_at` is overwritten with `now` before incident creation; archiving/disabling a device strands `OPEN` incidents; F09 never syncs `CameraConnection.connection_state`.

### 2.11 F10 — Incident & Case Management (`cases.py`, `cases/*`)
- **Concurrency, Escalation Trap & Privacy Flaws (`VIMAS-AUD-FNC-012`, `VIMAS-AUD-PRV-006`):**
  - Optimistic concurrency checks `c.version == req.expected_version` in Python after an unlocked `SELECT` (no `FOR UPDATE`, no `WHERE version = :expected`, no `version_id_col`), permitting silent lost updates under concurrent edits. `add_case_note` lacks version checks and structured `AuditLog` entries. `_generate_reference_code` uses 16-bit randomness (`token_hex(2)`) with no collision retry.
  - `resolve` and `reopen` never reset `c.escalation_level` (`cases/service.py:1029-1071`): reopening a formerly escalated case permanently traps it so neither `escalate` nor `deescalate` can succeed. Meanwhile operators lacking `admin` de-escalation authority can unilaterally resolve an `ESCALATED` case directly (`lifecycle.py:28`).
  - Case privacy depends solely on active `CaseSourceLink -> Event -> VideoAnalysisJob`: unlinking a private event or deleting the job immediately exposes the case and all internal investigation notes to all operators and `viewer`s. All `GET /api/cases*` routes expose internal notes, staff directory (`assignable_users`), and unmasked watchlist event titles to `viewer`s.
  - Ghost `CaseSourceLink` rows (after `ON DELETE SET NULL`) inflate `list_cases` `source_counts` while disappearing from `get_case_detail`; `get_case_detail` displays raw stale F09 `health_status` as `HEALTHY` without freshness checks; unreviewed/rejected AI events can be resolved as `CONFIRMED_ACTION_TAKEN`; `DELETE /api/cases/{id}/sources/{link_id}` requires a JSON request body.

### 2.12 F11 — Vehicle Intelligence & ANPR (`vehicles.py`, `vehicles/*`, `ai/vehicle_*`)
- **Status Confirmed:** FastALPR (`0.4.0`), FastPlateOCR (`1.1.0`), OpenVINO `vehicle-attributes-recognition-barrier-0039` (`2026.5.1`), and optional VehicleDINO INT8 (`vehicledino_dinov2_int8.onnx`) **are integrated** in the working tree (`migration 0013`), backed by external venv `/home/sadickgalole/.venvs/vimas-vehicle-ai`.
- **Critical & High Shortcomings (`PRV-001`, `PRV-002`, `PRV-005`, `SEC-003`, `SEC-014`, `AI-001`, `AI-005`..`008`, `PRF-001`):**
  - 4 independent bypasses of `viewer` plate masking (`observations/.../content`, `/api/ws`, MJPEG overlay, watchlist F02 events/F06 search/CSV).
  - Deleting a private analysis job declassifies its `VehicleSighting` rows and crop JPEGs to all users while leaving 230+ crop JPEGs orphaned until 90-day expiry.
  - CSV formula injection in `export_vehicle_sightings_csv` (`vehicles/service.py:869-943`).
  - VehicleDINO reads arbitrary DETR query slot `arr[0, 0]` (`AI-001`) and `make_model_enabled` runtime wiring is silently inert (`AI-007`).
  - Zero labelled accuracy evaluation for Tanzanian plates/attributes/make-model; FastPlateOCR includes 0 African training countries (`AI-005`).
  - Synchronous global `RLock` stalls live camera loop up to ~38.9s on 5 vehicles with VehicleDINO (`PRF-001`); overlapping vehicles misassociate plates; live stop discards last 10s of in-flight tracks; `CORRECT`/`REJECT` human reviews do not sync watchlist alerts (`AI-008`).
  - Plate detail views, unfiltered sighting searches, watchlist reads, and crop downloads are unaudited (`PRV-005`); `GET /api/vehicles/worker/status` spawns an uncached Python subprocess per request for any `viewer` (`PRF-005`).

### 2.13 Offline Video Analysis Pipeline (`analysis.py`, `analysis/*`)
- **Stability, Scale & Isolation Flaws (`VIMAS-AUD-PRF-004`, `VIMAS-AUD-FNC-002`, `VIMAS-AUD-SEC-003`, `SEC-010`, `SEC-016`):**
  - `subprocess.run()` calls in `media.py` lack timeouts; `transcode_annotated_video()` ignores cancellation (permanent FIFO queue hang risk).
  - `GET /api/analysis/{id}/source-video` runs synchronous FFmpeg transcoding with deterministic temp filenames (`{stem}.preview_tmp.mp4`), causing concurrent request corruption and blocking worker threads.
  - `pending_unsampled` buffers up to 120 raw BGR frames (~3 GB at 4K); `AnalysisManager._jobs` caches all jobs indefinitely in RAM; `_on_progress` rewrites the entire `results` JSON to PostgreSQL every 2s (O(N²) write amplification).
  - `analysis_worker_concurrency` is ignored (strictly 1 FIFO dispatcher thread); `delete_job` / `delete_for_user` race with `_dispatcher_loop`, orphan cached thumbnails, and leave broken `MediaSource`/`EvidenceAsset` links; `recover_pending()` auto-starts `auto_start=False` `PENDING` jobs; disk space is not checked for incoming upload size or output encodes; `POST /api/analysis` uploads/probes/hashes up to 500 MB before validating F01 IDs.
  - `POST /api/analysis/queue/{pause,resume,start}` lets any non-admin operator pause the global queue for all users; `analysis.py` enforces strict `user_id` ownership without admin override, breaking F04 Priority Events thumbnails for `admin` (`HTTP 404`).
  - `POST /api/analysis/{id}/reanalyze` drops F01 links and vehicle settings; `query_analysis_wall_videos` silently truncates to 250 newest jobs before filtering; `contextual_feed.py` duplicates events and leaks unmasked watchlist plates.
