# VIMAS Phase F05 — Zone & Motion Intelligence Handover Report

**Date:** 2026-12-14  
**Repository:** `/home/sadickgalole/VIMAS`  
**Alembic Head Revision:** `d41e7b209f18` (down revision: `c94f1a8e5d21`)  
**Target Host Hardware:** Intel Core i5-6300U (2 physical cores / 4 logical threads, ~15 GB RAM, CPU-only, Fedora Linux)

---

## 1. Executive Summary & Verification Status Matrix

F05 — Zone & Motion Intelligence extends the existing VIMAS platform (F01 Site & Camera Registry, F02 Unified Observation/Track/Event/Evidence Foundation, F03 Camera Connectivity & Bounded Streaming, F04 Multi-Camera Wall & Priority Monitoring) with explainable, deterministic spatial analytics powered directly by canonical VIMAS observations and session-scoped tracks.

| Capability / Area | Status | Notes |
|---|---|---|
| Camera-relative normalized (`[0, 1]`) polygon & virtual line persistence (`camera_analytics_regions`) | `Automated-tested` | Reversible Alembic migration `0009` (`d41e7b209f18`) applied to live PostgreSQL and tested upgrade/downgrade/upgrade on isolated SQLite. |
| Deterministic geometry validation & math (Python + TypeScript) | `Automated-tested` | Boundary-inclusive point-in-polygon, finite segment intersection, directed crossings, non-self-intersection, letterbox `object-fit: contain` mapping. |
| Deterministic spatial analytics engine (occupancy, entry/exit, line crossing, dwell, image-relative direction) | `Automated-tested` | Debounce/hysteresis, continuity-gap dwell breaks, `UNKNOWN`/out-of-order timestamp protection, bounded track state cap. |
| F02 canonical event linkage (`MODEL_PROPOSED`, `EventTrack`, `EventDetection`, append-only `ReviewRecord`) | `Automated-tested` | Idempotent event persistence, zero duplicate events on re-evaluation, preserves `original_proposal_json` and `region_config_version`. |
| One-pipeline integration (recorded video jobs + live `MonitoringService._consume()`) | `Automated-tested` | Zero second YOLO inference, zero duplicate RTSP/FFmpeg decoders, zero per-frame PostgreSQL writes. |
| `/api/analytics/*` RBAC, cross-site validation, private-job isolation, optimistic concurrency & audit logging | `Automated-tested` | `rules.manage` enforced (`viewer` receives `403`), `409 Conflict` on stale `expected_config_version`, zero secret/URI leakage. |
| Zone Analytics SPA workspace (`ZoneAnalytics.tsx`, navigation route `analytics`, Camera Wall link) | `Implemented` / `Automated-tested` | TypeScript typecheck (`tsc --noEmit`), Vite production build (`1,599` modules), and `8/8` Node unit tests pass. Interactive browser walkthrough is `Not-yet-verified` (no live Chrome DevTools remote port attached). |
| Physical RTSP / ONVIF / NVR / PTZ hardware interoperability | `NOT_HARDWARE_VERIFIED` | No physical IP camera or NVR attached during automated test run. |
| Cross-camera re-ID, face recognition, ANPR/LPR, optical flow, autonomous PTZ | `Deferred` | Explicitly out of scope for F05. |

---

## 2. Preflight Audit Findings & Architectural Decisions

1. **Separation from F01 `SiteZone` and legacy `Zone`:**
   - `SiteZone` (`site_zones`) represents an organizational/physical zone under a `Site`/`SiteArea` without camera FK or image coordinates.
   - Legacy `Zone` (`zones`) is tied to legacy runtime `cameras.id` and supports polygons only.
   - F05 introduces an additive `CameraAnalyticsRegion` (`camera_analytics_regions`) bound to `CameraInventory` + `Site` (+ optional `SiteArea` and `SiteZone`), keeping both F01 `SiteZone` and legacy `Zone` completely intact and backward compatible.
2. **Reuse of canonical F02 `Event` table:**
   - No new event table or competing broker was created. Existing F02 `events` already supports `event_type (String(64))`, `origin`, `provenance_status`, `effective_review_status`, `source_id`, `job_id`, `site_id`, `area_id`, `site_zone_id`, `camera_inventory_id`, `camera_id`, `model_id`, `model_snapshot_id`, exact rational PTS (`start_pts`/`end_pts`/`time_base_num`/`time_base_den`), `timestamp_quality`, `original_proposal_json`, `idempotency_key`, `metadata_json`, plus `EventTrack` and `EventDetection` join tables.
3. **Preserved F01–F04 constraints and models:**
   - Both trained detector weights remain byte-for-byte untouched (verified by SHA-256 in Section 14).
   - F03/F04 streaming caps remain intact (`max_active_preview_streams=4`, `8 FPS`, `1 FFmpeg thread`, `30s` idle timeout).

---

## 3. Database Schema & Alembic Migration (`0009`)

- **Model added:** `CameraAnalyticsRegion` in `backend/app/database/models.py` (`__tablename__ = "camera_analytics_regions"`).
- **Migration file:** `backend/migrations/versions/0009_f05_zone_motion_analytics.py`
  - `revision = "d41e7b209f18"`
  - `down_revision = "c94f1a8e5d21"`
- **Columns & constraints:**
  - `id` (PK, UUID string), `camera_inventory_id` (FK `camera_inventory.id`, `ON DELETE RESTRICT`), `site_id` (FK `sites.id`, `ON DELETE RESTRICT`), optional `area_id` (FK `site_areas.id`, `ON DELETE SET NULL`), optional `site_zone_id` (FK `site_zones.id`, `ON DELETE SET NULL`).
  - `name`, `description`, `geometry_type` (`POLYGON` | `LINE`), `geometry_schema_version` (`vimas.f05.geometry.v1`), `geometry_json`, `rule_config_json`, `config_version` (monotonic optimistic-concurrency integer), `enabled`, `status` (`ACTIVE` | `ARCHIVED`), `archived_at`, `created_by_id`, `updated_by_id`, `created_at`, `updated_at`.
  - Composite indexes on `(camera_inventory_id, status, enabled)` and `(site_id, status)`.
- **Live PostgreSQL Verification:**
  - `alembic heads`: `d41e7b209f18 (head)` (single head).
  - `alembic upgrade head` applied cleanly (`c94f1a8e5d21 -> d41e7b209f18`).
  - `camera_analytics_regions` table verified present; zero historical F02 rows modified or lost (`video_analysis_jobs: 11`, `detections: 44,427`, `object_tracks: 80`, `track_observations: 995`, `events: 19`, `evidence_assets: 43`).

---

## 4. Coordinate Frame & Geometry Engine

- **Backend module:** `backend/app/services/analytics/geometry.py`
- **Frontend mirror module:** `frontend/src/services/zoneGeometry.ts`
- **Coordinate frame:** Normalized `[0.0, 1.0]` top-left camera-image coordinates (`+x` right, `+y` down), schema `vimas.f05.geometry.v1`.
- **Polygon rules:** 3–64 vertices, no duplicate consecutive vertices, minimum edge length `>= 1e-3`, non-zero enclosed area `>= 1e-5`, strict non-self-intersection (including 180° fold-back checks), boundary-inclusive ray-casting point-in-polygon.
- **Virtual line rules:** Exactly 2 distinct endpoints (length `>= 1e-3`), configurable `side_a_label` / `side_b_label`, finite segment intersection check (objects passing past the line's infinite extension never trigger), signed perpendicular distance + configurable dead-band (`line_dead_band`, default `0.005`).
- **Aspect-ratio / letterbox mapping:** `display_to_normalized` and `normalizedToDisplay` compute the exact `object-fit: contain` rendered frame rect so drawings stay aligned across window resizes and aspect ratios.
- **Anchor point policies:** `bottom_center` (default, ground-plane approximation for people/vehicles) or `centroid`.
- **Directional movement:** Explicitly tagged `coordinate_frame = "image_relative"` (`right`, `down_right`, `down`, `down_left`, `left`, `up_left`, `up`, `up_right`). Never claims geographic compass headings or physical speeds (km/h, m/s).

---

## 5. Spatial Analytics Engine & Temporal Semantics

- **Module:** `backend/app/services/analytics/engine.py` (`SpatialAnalyticsEngine`)
- **Supported Event Types (`AnalyticsEventType`):**
  - `zone_entry`
  - `zone_exit`
  - `line_crossing`
  - `dwell_threshold`
  - `occupancy_threshold`
- **Deterministic Guarantees:**
  - **Distinct-track occupancy:** Counts active distinct `track_key`s currently in `INSIDE` or `INITIAL_INSIDE` state, with per-class breakdown (`counts_by_class`).
  - **Honest status reporting:** Never displays `0` when no usable observations exist; distinguishes `evaluating`, `stale_observations`, `no_observations`, and `disabled`.
  - **Initial-inside & disappearance safety:** Tracks first observed inside establish occupancy without fabricating `zone_entry`. Tracks that vanish past `stale_timeout_seconds` expire cleanly without fabricating `zone_exit`.
  - **Debounce & jitter suppression:** Configurable `debounce_observations` (default `2`) prevents single-frame boundary flicker from triggering false entries/exits.
  - **Line crossing directions:** Supports `A_TO_B`, `B_TO_A`, and `BOTH`, preserving the actual crossing direction (`crossing_direction`) and allowing recrossing after departure/cooldown. Per-track cooldown never blocks distinct tracks.
  - **Dwell time & timestamps:** Uses exact/packet PTS timestamps when available (or `LIVE_WALLCLOCK` in live mode). Breaks dwell episodes whenever observation gaps exceed `max_continuity_gap_seconds`, emits at most once per episode, drops out-of-order earlier timestamps, and abstains from dwell calculations when `timestamp_quality == "UNKNOWN"`.
  - **Bounded memory:** `max_tracks_per_source` (default `512`) evicts oldest inactive track states deterministically.

---

## 6. One-Pipeline Integration (Recorded Video & Live Monitoring)

- **Integration service:** `backend/app/services/analytics/service.py`
- **Recorded Video Integration:**
  - Hooked into `ingest_completed_video_analysis_job()` in `backend/app/services/observations/service.py` (non-fatal `try/except`) and exposed on-demand via `POST /api/analytics/evaluate-job/{job_id}`.
  - Reads canonical persisted F02 `ObjectTrack`, `TrackObservation`, and `Detection` rows in 3 batched SQL queries.
  - Performs **zero** video decoding and **zero** additional YOLO inference.
- **Live Monitoring Integration:**
  - `LiveSpatialAnalyticsCoordinator` (`live_spatial_analytics`, bounded to `max_sources=32` with 15s cached active rules) hooked directly into `MonitoringService._consume()` in `backend/app/services/monitoring/manager.py` right after `CentroidTracker`.
  - `CameraPipeline` caches `camera_inventory_id` at startup so warm frames perform **zero** PostgreSQL queries/writes.
  - Only when validated F05 `DerivedAnalyticsEvent`s fire does `_consume()` open a bounded transaction to persist canonical F02 `Event` + `EventTrack` + `EventDetection` rows and broadcast `event.created`.
  - `MonitoringService.stop()` and FastAPI lifespan shutdown in `backend/app/main.py` call `live_spatial_analytics.clear_all()`.

---

## 7. Backend API Contract (`/api/analytics/*`)

Registered in `backend/app/main.py` from `backend/app/api/routes/analytics.py`:

| Method & Path | Permission | Purpose |
|---|---|---|
| `GET /api/analytics/meta` | `current_user` | Real model classes from `ModelConfig`, supported rule types, policies, geometry schema version, disclaimers. |
| `POST /api/analytics/regions/validate` | `current_user` | Dry-run geometry & rule config validation (`422` with clear message on invalid geometry). |
| `GET /api/analytics/regions` | `current_user` | Paginated region list filterable by `site_id`, `area_id`, `zone_id`, `camera_inventory_id`, `geometry_type`, `enabled`, `status` (batched F01 joins, zero N+1). |
| `GET /api/analytics/regions/{region_id}` | `current_user` | Single region detail. |
| `POST /api/analytics/regions` | `rules.manage` | Create validated region with cross-site F01 check, audit log, live cache invalidation. |
| `PATCH /api/analytics/regions/{region_id}` | `rules.manage` | Update geometry/rule/enabled with optimistic `expected_config_version` (`409 Conflict` on mismatch), bumps `config_version`, audit log. |
| `POST /api/analytics/regions/{region_id}/archive` | `rules.manage` | Soft-archive region (preserves historical F02 events), disables evaluation, audit log. |
| `POST /api/analytics/regions/{region_id}/restore` | `rules.manage` | Restore archived region (blocked with `409` if parent camera is archived), remains disabled until explicitly enabled. |
| `GET /api/analytics/cameras/{camera_inventory_id}/status` | `current_user` | Truthful live status (`not_configured`, `configured_disabled`, `evaluating`, `stale_observations`, `no_current_observations`, `unavailable_camera_not_connected`), live occupancy, counts, diagnostics. |
| `GET /api/analytics/summary` | `current_user` | Ownership-filtered scoped occupancy & event summary with explicit `multi_camera_disclaimer`. |
| `POST /api/analytics/evaluate-job/{job_id}` | `rules.manage` | On-demand evaluation of a completed `VideoAnalysisJob`'s canonical F02 tracks (enforces non-admin private-job ownership `403`). |
| `GET /api/analytics/events` | `current_user` | Ownership-filtered list of canonical F02 events derived by F05 (`zone_entry`, `zone_exit`, `line_crossing`, `dwell_threshold`, `occupancy_threshold`). |

---

## 8. Frontend Zone Analytics Workspace

- **Files added/updated:**
  - `frontend/src/services/zoneGeometry.ts` (pure normalized geometry math & validation)
  - `frontend/tests/zoneGeometry.test.ts` (3 Node unit test suites)
  - `frontend/src/services/api.ts` (F05 methods and TypeScript interfaces)
  - `frontend/src/views/ZoneAnalytics.tsx` (full Zone & Motion Intelligence workspace)
  - `frontend/src/components/ui.tsx` & `frontend/src/App.tsx` (added `PageKey: 'analytics'` → `Zone analytics`)
  - `frontend/src/views/CameraWall.tsx` (added compact `Zone analytics` navigation button)
  - `frontend/src/styles.css` (responsive light/dark `.f05-*` styles)
- **Key Operator Features:**
  - Site / Area / SiteZone / Camera Inventory scope selectors with unsaved-changes guard.
  - On-demand bounded live camera preview (`Load live preview` / `Stop preview`) using F03 `startCameraPreview` + `releaseWallStreams` on unmount or camera switch (respects global 4-stream limit).
  - Keyboard-accessible SVG polygon and virtual-line editor (click to place vertices, arrow keys to nudge selected vertex with `Shift` for 5× step, `Delete`/`Backspace` to remove, Undo stack, Swap A↔B line endpoints, real-time validation badge).
  - Rule editor populated from real `/api/analytics/meta` model classes.
  - Truthful status KPI strip, per-region live occupancy cards, recorded-job evaluation launcher, recent F05 events table linking directly to Events & Reviews, and plain-language coordinate-frame & multi-camera overlap disclaimers.

---

## 9. Security, Privacy & RBAC Verification

- **RBAC:** Read routes require authentication (`current_user`); all region mutations and on-demand job evaluations require `rules.manage` (`admin`/`operator`; `viewer` gets `403 Forbidden`).
- **Private Job Isolation:** Non-admin users cannot evaluate another user's private `VideoAnalysisJob` (`403`) and never see F05 events derived from another user's private job in `/api/analytics/events`, `/api/analytics/summary`, or `/api/analytics/cameras/{id}/status`.
- **Cross-Site Integrity:** Creating or updating a region with an `area_id` or `site_zone_id` from a different site is rejected (`422`). Archived cameras cannot receive new regions or restored regions.
- **Zero Secret Leakage:** Region serializers and diagnostics never expose credentials, vault secrets, raw RTSP URLs, or host filesystem paths.
- **Human Review Integrity:** All F05 events are created with `provenance_status = "MODEL_PROPOSED"` and `effective_review_status = "UNREVIEWED"`, preserving `original_proposal_json`. Existing F02 append-only `ReviewRecord` workflows remain untouched.
- **Audit Trail:** Region creation, updates, archive, restore, and on-demand job evaluation write explicit `AuditLog` entries.

---

## 10. Automated Test Suite Results

1. **Focused F05 Backend Suite (`backend/tests/test_f05_zone_motion_analytics.py`):**
   - Command: `/home/sadickgalole/VIMAS/.venv/bin/python -m pytest /home/sadickgalole/VIMAS/backend/tests/test_f05_zone_motion_analytics.py -v --tb=short`
   - Result: **`8 passed, 0 failed`** (`4.23s`).
2. **Full Backend Regression Suite (`backend/tests/`):**
   - Command: `/home/sadickgalole/VIMAS/.venv/bin/python -m pytest /home/sadickgalole/VIMAS/backend/tests/ -v --tb=short`
   - Result: **`127 passed, 1 skipped, 18 warnings`** (`47.29s`).
   - Note: The 1 skipped test is the pre-existing optional live-model integration test `test_phase5_ai_tooling.py::test_real_fire_smoke_model_loads_and_runs_with_general_model`.
3. **Frontend Unit Tests (`wallEngine.test.ts` + `zoneGeometry.test.ts`):**
   - Command: `node --test --experimental-strip-types /home/sadickgalole/VIMAS/frontend/tests/wallEngine.test.ts /home/sadickgalole/VIMAS/frontend/tests/zoneGeometry.test.ts`
   - Result: **`8 passed, 0 failed`** (`570 ms` — `5/5` F04 + `3/3` F05).
4. **Frontend TypeScript Typecheck & Production Build:**
   - Command: `npm --prefix /home/sadickgalole/VIMAS/frontend run typecheck && npm --prefix /home/sadickgalole/VIMAS/frontend run build`
   - Result: **`0` TypeScript errors**, **`1,599` Vite modules transformed** (`5.44s`), output bundle `dist/assets/index-DSjHQv2B.js` (`551.43 kB`, gzip `146.42 kB`) and `dist/assets/index-BVreltwk.css` (`157.98 kB`, gzip `27.75 kB`).

---

## 11. Performance, SQL & Memory Evidence (i5-6300U CPU-Only)

- **Synthetic Engine Throughput (Measured on host Intel i5-6300U):**
  - Workload: `4,000` observations across `4` active regions (`2` polygons with occupancy/entry/exit/dwell + `2` bidirectional virtual lines = `16,000` region evaluations) across `40` concurrent tracks.
  - Elapsed time: **`3,568.06 ms`** → **`1,121.1 observations/sec`** (**`4,484.2 region-evaluations/sec`**; ~`0.89 ms` per observation across 4 regions).
  - Peak traced Python heap (`tracemalloc`): **`491.4 KiB` (`0.48 MiB`)**.
  - Track state count: `160` entries (`40` tracks × `4` regions), strictly bounded by `max_tracks_per_source=512`.
- **SQL Query Budget Guard (`test_f05_live_coordinator_and_bounded_sql_and_performance`):**
  - `GET /api/analytics/regions` and `GET /api/analytics/summary` both verified strictly `<= 12` SQL queries (batched joins, zero N+1).
- **Live Frame DB Impact:** Zero per-frame PostgreSQL queries/writes while rule cache is warm (`15s` TTL); DB write occurs only when a validated F05 event triggers.

---

## 12. Manual Browser & Physical Hardware Verification Status

- **Manual interactive browser walkthrough of `ZoneAnalytics`:** `Not-yet-verified` (no interactive Chrome remote debugging session was attached to this environment).
- **Physical RTSP camera / ONVIF / NVR / PTZ hardware:** `NOT_HARDWARE_VERIFIED` (no physical device connected).

---

## 13. Exact Files Created & Modified

### Created
- `backend/migrations/versions/0009_f05_zone_motion_analytics.py`
- `backend/app/services/analytics/__init__.py`
- `backend/app/services/analytics/geometry.py`
- `backend/app/services/analytics/regions.py`
- `backend/app/services/analytics/engine.py`
- `backend/app/services/analytics/service.py`
- `backend/app/api/routes/analytics.py`
- `backend/tests/test_f05_zone_motion_analytics.py`
- `frontend/src/services/zoneGeometry.ts`
- `frontend/tests/zoneGeometry.test.ts`
- `frontend/src/views/ZoneAnalytics.tsx`
- `docs/F05_ZONE_AND_MOTION_INTELLIGENCE_HANDOVER.md`

### Modified
- `backend/app/database/models.py` (added `CameraAnalyticsRegion`)
- `backend/app/services/monitoring/manager.py` (wired `live_spatial_analytics` into `_consume()` and `stop()`, added `camera_inventory_id` on `CameraPipeline`)
- `backend/app/services/observations/service.py` (non-fatal F05 recorded-job auto-evaluation hook in `ingest_completed_video_analysis_job()`)
- `backend/app/main.py` (registered `analytics.router` and `live_spatial_analytics.clear_all()` shutdown cleanup)
- `frontend/src/services/api.ts` (added F05 API methods and TypeScript types)
- `frontend/src/components/ui.tsx` (added `PageKey: 'analytics'` and navigation item `Zone analytics`)
- `frontend/src/App.tsx` (rendered `<ZoneAnalytics user={user} onNavigate={navigate} />`)
- `frontend/src/views/CameraWall.tsx` (added `Zone analytics` shortcut button in toolbar)
- `frontend/src/styles.css` (appended responsive light/dark `.f05-*` styles)

---

## 14. Untouched Model Weights & Checksums

Verified after all F05 changes:
- `models/weights/yolo26n.pt`: `9b09cc8bf347f0fc8a5f7657480587f25db09b34bf33b0652110fb03a8ad4fef` (unchanged)
- `models/weights/fire_smoke_yolo26n_fp32_640.onnx`: `b9c6421f5666ce9f1664dc1d304f47d3be859552df87332226b99baa9deeffa9` (unchanged)

---

## 15. Known Limitations & Honest Disclaimers

1. **Image-relative coordinates only:** Without per-camera homography/intrinsic calibration, F05 polygons, virtual lines, and motion directions operate strictly in normalized `[0, 1]` camera-image space. Geographic compass headings and physical distances/speeds are intentionally never reported.
2. **Single-camera session-scoped tracks:** Multi-camera occupancy or event sums may double-count objects visible in overlapping fields of view; `MULTI_CAMERA_DISCLAIMER` is surfaced in both API payloads and UI.
3. **Tracker dependence:** Entry, exit, dwell, and line-crossing accuracy depends on the upstream session-scoped `CentroidTracker` continuity (e.g., occlusions or track ID swaps can split a dwell episode).
4. **Live monitoring coverage:** Live F05 evaluation runs on cameras attached to an active `MonitoringService` pipeline with a valid `camera_inventory_id`. Preview-only F03 MJPEG streams do not run YOLO inference by design (CPU protection).

---

## 16. Operational Runbook (Local Development)

```bash
# 1. Verify Alembic head (already applied to live PostgreSQL)
cd /home/sadickgalole/VIMAS/backend && /home/sadickgalole/VIMAS/.venv/bin/alembic current
# Expected: d41e7b209f18 (head)

# 2. Start Backend (FastAPI on http://127.0.0.1:8000)
cd /home/sadickgalole/VIMAS/backend && /home/sadickgalole/VIMAS/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000

# 3. Start Frontend (Vite on http://127.0.0.1:5173)
npm --prefix /home/sadickgalole/VIMAS/frontend run dev
```

---

## 17. Manual UI Verification Checklist (Operator Walkthrough)

1. Sign in as `admin` or `operator` and open **Zone analytics** from the sidebar (or from **Camera wall** → `Zone analytics`).
2. Select a Site and Camera Inventory record; confirm status badge truthfully reflects connection and observation state (never shows `0` occupancy when no observations are arriving).
3. Click **New polygon**, draw a valid 4-point region, test keyboard arrow-key vertex nudging and Undo, verify self-intersecting polygons show an inline validation warning and disable Save.
4. Save the polygon, reload the page, and confirm persistence and version `v1`.
5. Click **New line**, place Point A and Point B, click **Swap A ↔ B**, verify the directional arrow flips, select `A → B only`, and save.
6. Select a completed Video Analysis job and click **Evaluate**; verify derived F05 events appear in the table and open cleanly in **Events & review** as `MODEL_PROPOSED` / `UNREVIEWED`.
7. Sign in as `viewer`; confirm all create/edit/archive/evaluate buttons are hidden and backend mutations return `403`.
8. If an RTSP camera is configured, click **Load live preview**, verify the substream loads cleanly and releases upon clicking **Stop preview** or navigating away.

---

## 18. Rollback & Recovery Procedure

- **Database rollback (if needed):**
  ```bash
  cd /home/sadickgalole/VIMAS/backend && /home/sadickgalole/VIMAS/.venv/bin/alembic downgrade c94f1a8e5d21
  ```
  This drops only `camera_analytics_regions` while leaving all F01–F04 tables and historical F02 `events` completely untouched.
- **Runtime isolation:** Live F05 evaluation in `MonitoringService._consume()` and recorded-job auto-evaluation in `ingest_completed_video_analysis_job()` are wrapped in non-fatal `try/except` guards so analytics errors never interrupt camera monitoring or video analysis completion.

---

## 19. Suggested Next Phase Extension Points (Out of F05 Scope)

- **Camera Calibration (Future):** Store optional planar homography matrices per `CameraInventory` to opt into physical-distance/speed analytics where calibrated.
- **Analytics Search & Reporting (Future):** Filter/aggregate F05 derived F02 events alongside natural-language evidence search and scheduled operational reports.
- **Camera Wall Overlay Toggle (Future):** Optionally render lightweight read-only SVG outlines of active F05 regions over Camera Wall tiles without increasing decoder count.

---

## 20. Final Sign-Off Checklist

- [x] F05.0 Preflight audit completed and confirmed by user.
- [x] `CameraAnalyticsRegion` model and reversible Alembic migration `0009` (`d41e7b209f18`) implemented, tested, and applied to live PostgreSQL.
- [x] Pure deterministic geometry & spatial analytics engine implemented and unit-tested.
- [x] Single-pipeline integration completed for recorded video jobs and live monitoring (zero second YOLO pass, zero duplicate decoders, zero per-frame DB writes).
- [x] `/api/analytics/*` routes implemented with RBAC, optimistic concurrency, cross-site validation, private-job ownership isolation, and audit logs.
- [x] Frontend `ZoneAnalytics.tsx`, `zoneGeometry.ts`, navigation, Camera Wall shortcut, styles, and unit tests completed and built cleanly.
- [x] Full backend regression suite (`127 passed, 1 skipped`), frontend typecheck (`0 errors`), Vite build (`1,599` modules), and frontend unit tests (`8/8 passed`) verified.
- [x] Model weights SHA-256 and existing F02 database records verified untouched.
- [x] Limitations, non-hardware-verified status, and manual browser walkthrough checklist documented honestly.
