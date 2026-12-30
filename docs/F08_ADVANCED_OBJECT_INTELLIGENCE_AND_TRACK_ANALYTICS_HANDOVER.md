# VIMAS F08 — Advanced Object Intelligence & Track Analytics Handover Report

**Status:** Implemented, unit/integration/regression tested, live-PostgreSQL read-only verified  
**Date:** 2026-12-14  
**Repository:** `/home/sadickgalole/VIMAS`  
**Alembic Head:** `e82a6f14b903` (single head — **no new migration required for F08**)  
**Algorithm Version:** `vimas.f08.track_intelligence.v1`  
**Interactive Browser Walkthrough:** `NOT_VERIFIED` (checklist in Section 14)  
**Physical RTSP/ONVIF/NVR Hardware:** `NOT_HARDWARE_VERIFIED` (unchanged from F03–F07)

---

## 1. Executive Summary & Preflight Findings

F08 (**Object & Track Intelligence**) extends VIMAS's F02 observation/track persistence, F05 spatial analytics, F06 event search, and F07 reporting foundations with read-only, source-scoped track lifecycle diagnostics, gap-aware normalized image trajectories, class-aware counts preserving `ModelSnapshot` provenance, strictly bounded same-camera image-space proximity, and a live installed-model capability gate.

### Key Preflight Findings (F08.0)
- **Existing Track Persistence:** Live PostgreSQL already contains `80` `ObjectTrack` rows (`70` `fire_smoke`, `10` `general`), `995` `TrackObservation` rows (`995/995` with `source_pts`, `source_timestamp_s`, normalized `bbox_*`, `centroid_x/y`, and `EXACT_PTS` quality on linked `Detection`s), and `77` `EventTrack` links across `11` `MediaSource` records.
- **No Camera Calibration Available:** Neither `cameras`, `camera_inventory`, nor `camera_connections` stores camera intrinsics, extrinsics, or ground-plane homography. All trajectories, displacements, directions, and proximity remain strictly **normalized image-relative (`[0, 1] × [0, 1]`)**.
- **No Appearance-Attribute Provider Installed:** Installed models are generic YOLO26n object (`general`, 80 COCO classes) and Fire/Smoke (`fire_smoke`, 2 classes) detectors only.
- **Data-Quality & Security Gaps Identified & Handled:**
  1. Legacy `ModelSnapshot` (`de4a0abf-...`, `yolo26n.pt`) has an empty `class_map: {}` and `model_sha256: null`; F08 explicitly flags `snapshot_taxonomy_complete: false`.
  2. `TrackObservation.velocity_json` is JSON `null` in all `995` persisted rows; F08 never assumes tracker velocity is persisted.
  3. Existing trackers (`MultiObjectVideoTracker`, `CentroidTracker`) do not record termination reasons; F08 exposes `termination_reason: "not_recorded_by_tracker"` and explicitly states `last observed != confirmed exit`.
  4. Hardened legacy F02 `GET /api/observations/tracks` to enforce non-admin private `VideoAnalysisJob` isolation even when `job_id` is omitted.

---

## 2. Model Capability Matrix, Exact Class Taxonomies & Unsupported Attributes

Exposed dynamically via `GET /api/tracks/capabilities` (`backend/app/services/tracks/capabilities.py`), which reads actual persisted `ModelConfig` and `ModelSnapshot` rows and defines a typed `AttributeProvider` extension protocol (`installed_attribute_providers: []`).

### Installed Models (Verified in Live DB)
| Model | Role | Format / Precision / Input | SHA-256 | Exact Taxonomy | Output Fields |
| --- | --- | --- | --- | --- | --- |
| **YOLO26 nano** | `general` | `.pt` / FP32 / `640×640` | `9b09cc8bf347f0fc8a5f7657480587f25db09b34bf33b0652110fb03a8ad4fef` | **80 COCO classes** (`person`, `bicycle`, `car`, `motorcycle`, `airplane`, `bus`, `train`, `truck`, `boat`, `traffic light`, …) | `class_id`, `class_name`, `confidence (0..1)`, `bbox_normalized_xyxy`, `bbox_pixel_xyxy` |
| **Fire/Smoke YOLO26n ONNX** | `fire_smoke` | `.onnx` / FP32 / static `[1,3,640,640]` | `b9c6421f5666ce9f1664dc1d304f47d3be859552df87332226b99baa9deeffa9` | **2 classes:** `{0: "fire", 1: "smoke"}` | `class_id`, `class_name`, `confidence (0..1)`, `bbox_normalized_xyxy`, `bbox_pixel_xyxy` |

### Strict Unsupported-Attribute Capability Gate (`supported: false`)
All 8 categories below are explicitly reported as unsupported and never fabricated via heuristics:
1. `clothing_color` — `unsupported_by_installed_models`
2. `bag_color` — `unsupported_by_installed_models`
3. `vehicle_make_model` — `unsupported_by_installed_models`
4. `vehicle_color` — `unsupported_by_installed_models`
5. `license_plate_anpr` — `unsupported_by_installed_models`
6. `age_gender_demographics` — `out_of_scope_and_unsupported`
7. `facial_recognition_biometrics` — `explicitly_prohibited`
8. `physical_distance_speed` — `requires_camera_calibration`

---

## 3. Track Identity Scope, Lifecycle & Timestamp/PTS Semantics

- **Strict Source-Scoped Identity:** `ObjectTrack` enforces `UNIQUE(track_scope, model_role, tracker_track_id)` (e.g. `job:<uuid> · T1`). Two sources containing local ID `T1` are always kept strictly distinct and never merged across cameras, jobs, or recordings.
- **Detection ≠ Track ≠ Real-World Identity:** All list, detail, and stats responses include explicit scope notices and set `unique_real_world_objects: null` (`"not_measurable_without_identity"`).
- **Timestamp & PTS Semantics:** Reuses F02 `source_timestamp_s`, `source_pts`, and `Detection.timestamp_quality` via `is_timestamp_uncertain()` (`backend/app/services/observations/timestamps.py`). Never substitutes `frame_index / fps` when PTS exists.
- **Authoritative Duration & Continuity:**
  - `duration_s` is computed **only** when `>= 2` observations exist with monotonic, authoritative timestamps (`EXACT_PTS`, `PACKET_PTS_TIME`, `LIVE_WALLCLOCK`). When uncertain (`DECODER_POS_MSEC`, `NOMINAL_FPS_FALLBACK`, `UNKNOWN`) or non-monotonic, `duration_s` is returned as `null` (`duration_status: "uncertain_timestamps"` or `"non_monotonic_timestamps"`).
  - When gaps exceed `gap_threshold_s`, both overall `duration_s` and `continuous_observed_duration_s` (sum of continuous in-segment spans excluding gaps) are reported alongside `gap_count`, `segment_count`, and `discontinuities`.
  - `termination_reason` is honestly reported as `"not_recorded_by_tracker"` with `last_observed_note: "Last observed timestamp only; never represents a confirmed exit from the scene."`

---

## 4. Reused F02 / F05 / F06 / F07 Services

| Phase | Reused Components | Integration Details |
| --- | --- | --- |
| **F02** | `ObjectTrack`, `TrackObservation`, `Detection`, `EventTrack`, `MediaSource`, `ModelSnapshot`, `EvidenceAsset`, `ReviewRecord`, `is_timestamp_uncertain`, `serialize_evidence_asset`, `serialize_review_record` | Read-only track intelligence over immutable F02 records; hardened `query_tracks()` / `GET /api/observations/tracks` with non-admin private-job visibility filter |
| **F05** | `CameraAnalyticsRegion`, F05 spatial `Event` records & `original_proposal_json` (`region_config_version`) | Zero duplicate spatial engine; track detail links directly to persisted F05 events and displays region name & `config_version` |
| **F06** | `get_search_meta`, `SearchFilterSpec`, `search_events`, `EventSearch.tsx` | Added optional `track_id` filter to F06 `SearchFilterSpec` (`EXISTS(EventTrack)`) and frontend `searchHelpers.ts` for one-click F08 → F06 event & evidence drill-down |
| **F07** | `METRIC_DICTIONARY` in `backend/app/services/reports/schemas.py` | Appended F08 continuity/trajectory and image-space proximity entries without altering any F07 metric formulas; automated tests verify identical detection & track counts between F07 and F08 |

---

## 5. Schema & Migration Confirmation

- **New Alembic Migrations Created:** **None (0)**
- **Current Alembic Head:** `e82a6f14b903 (head)` (verified via `alembic heads` and live PostgreSQL `alembic_version`)
- **Justification:** All required columns and indexes already exist (`object_tracks` has indexes on `track_scope`, `source_id`, `job_id`, `site_id`, `area_id`, `site_zone_id`, `camera_id`, `camera_inventory_id`, `class_name`, `(source_id, first_timestamp_s)`, and unique `(track_scope, model_role, tracker_track_id)`; `track_observations` has `(track_id, sequence_index, source_timestamp_s)` and `detection_id`; `event_tracks` has `track_id`). Historical rows remain completely untouched.

---

## 6. API Routes & Examples

Mounted at `/api/tracks/*` via `backend/app/api/routes/tracks.py` and registered in `backend/app/main.py` (all read-only, authenticated via `Depends(current_user)`):

1. **`GET /api/tracks/meta`** — Authorized F01 scope options, sources with tracks, track scopes, observed classes, sort options, and live capability matrix.
2. **`GET /api/tracks/capabilities`** — Exact installed model capability matrix, `ModelSnapshot` taxonomy completeness status, `installed_attribute_providers: []`, and `unsupported_attributes`.
3. **`POST /api/tracks/search`** — Authorized paginated source-scoped track search (`limit <= 100`, `TrackSearchRequest` with `extra="forbid"`):
   ```json
   {
     "source_id": null,
     "model_role": "fire_smoke",
     "class_names": ["smoke"],
     "min_observations": 2,
     "sort_by": "observations_desc",
     "limit": 25,
     "offset": 0
   }
   ```
4. **`GET /api/tracks/{track_id}?gap_threshold_s=3.0&max_points=150`** — Track detail with lifecycle/continuity diagnostics, bounded downsampled trajectory (`max_points <= 200`, `MAX_OBSERVATION_LOAD = 5000`), `ModelSnapshot` provenance, linked F05/F02 events, linked `EvidenceAsset`s, reviews, and explicit `appearance_attributes.supported = false` notice.
5. **`POST /api/tracks/stats`** — Class-aware `frame_detections_total` vs `distinct_session_tracks_total` vs `track_observations_total`, broken down both by `(model_role, model_snapshot_id, class_name)` and `(model_role, class_name)`.
6. **`POST /api/tracks/proximity`** — Strictly single-source / single-scope (`source_id`, `track_scope`, or `job_id` required; `422` otherwise) bounded image-space proximity analysis.

---

## 7. Track Metric Formulas & Trajectory Coordinate Semantics / Bounds

- **Coordinate Space:** `normalized_image_xy` (`x ∈ [0, 1]` left → right, `y ∈ [0, 1]` top → bottom; origin top-left). Never metres, km/h, or real-world compass bearing.
- **Image-Relative Direction (`classify_image_direction`):** Net displacement `< 0.015` norm → `stationary_in_image`; otherwise 8-sector image-relative labels (`left_to_right`, `right_to_left`, `top_to_bottom`, `bottom_to_top`, diagonals).
- **Gap Breaking (`analyze_track_observations`):** Splits into a new segment whenever `dt > gap_threshold_s`, `dt < 0` (non-monotonic), or either endpoint has uncertain/missing timestamp quality. `total_continuous_path_length_norm` sums Euclidean segment steps *within* continuous segments only—never bridging gaps.
- **Deterministic Bounds:**
  - DB observation load cap: `MAX_OBSERVATION_LOAD = 5,000` rows per track detail request.
  - Trajectory output point cap: `MAX_TRAJECTORY_POINTS = 200` (default `150`), proportionally budgeted across segments while preserving exact start/end points of every segment (`was_downsampled: true` disclosed when reduced).
  - Track search page cap: `MAX_TRACK_PAGE_SIZE = 100` (default `25`).

---

## 8. Same-Camera Image-Space Proximity Implementation

- **Decision:** **Implemented as an opt-in, strictly bounded single-source tool** because `995/995` persisted track observations carry normalized centroids and `EXACT_PTS` timestamps.
- **Strict Guards (`backend/app/services/tracks/proximity.py`):**
  - Requires `source_id`, `track_scope`, or `job_id` (`422` if omitted); additionally rejects any pair where `ta.source_id != tb.source_id` or `ta.track_scope != tb.track_scope` (`cross_source_pairs_skipped` reported).
  - Abstains on tracks/observations with uncertain timestamps (`tracks_abstained_uncertain_ts` reported).
  - Splits co-occurrence intervals across `gap_threshold_s`.
  - Bounded CPU/memory caps: `max_tracks <= 50` (default `30`), `MAX_PROXIMITY_OBS_PER_TRACK = 300`, `max_pairs <= 250` (default `100`), single batched SQL query for candidate observations.
  - Explicitly labeled `metric_kind: "image_space_proximity"` with mandatory disclaimer stating 2D closeness does **not** prove physical distance, contact, collision, or aggression.

---

## 9. Frontend Components & Navigation

- **Navigation:** Added `Object & tracks` (`PageKey: 'tracks'`, `Route` icon) in `frontend/src/components/ui.tsx` and mounted `<ObjectTracks>` in `frontend/src/App.tsx` with `onOpenSearchWithFilters` handoff to F06 `EventSearch`.
- **Workspace (`frontend/src/views/ObjectTracks.tsx`):**
  - **Track Explorer tab:** Class-aware KPI strip (Frame Detections vs Session-Scoped Tracks vs Track Observations vs `Not measurable` Unique Real-World Objects), scope/class/observation/event filters, paginated source-scoped track table (keyboard accessible via Enter/Space), Track Detail Inspector with native accessible SVG trajectory (separate solid segment polylines + explicit dashed gap connectors, zero new charting libraries), Model Provenance & Unsupported Attributes notice, linked F05 events (`config_version`) + one-click **View in Event Search (F06)**, and Class-by-Snapshot breakdown table.
  - **Image-Space Proximity tab:** Single-source selector, explicit 2D-only warning banner, threshold controls, abstention/evaluation counters, and clickable pair table.
  - **Model Capabilities tab:** Live installed models table + 8-row Strict Attribute Capability Gate table.
- **Pure Helpers (`frontend/src/services/trackHelpers.ts`):** `IMAGE_DIRECTION_LABELS`, `continuityMeta`, `formatTrackDuration`, `buildTrajectorySvgData`, `buildTrackToSearchHandoff`.
- **Stream Safety:** Historical track views never start F03/F04 live preview streams.

---

## 10. Security & Privacy Controls

- **Authentication:** Every `/api/tracks/*` endpoint enforces `Depends(current_user)` (`401` unauthenticated).
- **Private Job Ownership Isolation:** Non-admin users only see tracks, detections, stats, and proximity results belonging to shared/live cameras (`job_id IS NULL`) or their own `VideoAnalysisJob`s; direct access to another user's track (`GET /api/tracks/{id}`) or proximity job (`POST /api/tracks/proximity`) returns `403`. Legacy F02 `GET /api/observations/tracks` was hardened identically.
- **No Sensitive Leakage:** Responses expose managed `logical_uri` (`vimas://...`) and `content_url` only—never raw host filesystem paths, RTSP credentials, or `.env` secrets.
- **Privacy Boundaries:** No facial recognition, biometric embeddings, cross-camera re-identification, demographic inference, or unvalidated proximity-based threat claims.

---

## 11. Backend & Frontend Tests, Typecheck/Build & Full Regression

- **Focused F08 Backend Tests (`backend/tests/test_f08_track_intelligence.py`):** **`4 passed, 0 failed in 1.89s`**:
  - `test_f08_trajectory_gaps_uncertain_timestamps_and_downsampling`
  - `test_f08_same_source_proximity_bounds_abstention_and_cross_source_block`
  - `test_f08_api_source_scoped_ids_authorization_f05_f06_f07_and_capabilities`
  - `test_f08_bounded_sql_query_budget`
- **Full Backend Regression Suite:** **`138 passed, 1 skipped, 21 warnings in 70.76s`** (up from `134 passed`; +4 new F08 tests, 0 failures; single skip is pre-existing optional live-weights test `test_real_fire_smoke_model_loads_and_runs_with_general_model`).
- **Frontend Typecheck & Production Build:**
  - `tsc --noEmit`: exit `0` (`0` errors)
  - `tsc -b && vite build`: exit `0`, `1,605` modules transformed in `6.08s` (`dist/assets/index-DvjQUBEw.js 643.59 kB | gzip: 167.57 kB`, `dist/assets/index-BpydJlFR.css 174.89 kB | gzip: 30.18 kB`).
- **Frontend Node Unit Tests (5 suites):** **`17 passed, 0 failed in 1,242.65 ms`**, including 3 new F08 unit tests in `frontend/tests/trackHelpers.test.ts`.

---

## 12. Live PostgreSQL Head & Historical Integrity

Read-only verification against live PostgreSQL (`127.0.0.1:5432`):
- **`alembic_version`:** `['e82a6f14b903']` (single head confirmed).
- **Preserved Historical Counts (0 rows mutated/deleted):**
  - `video_analysis_jobs`: `11`
  - `detections`: `44,427`
  - `object_tracks`: `80`
  - `track_observations`: `995`
  - `events`: `19`
  - `event_tracks`: `77`
  - `evidence_assets`: `43`

---

## 13. Performance Measurements & Dataset Details

Measured on target CPU-only Fedora machine (**Intel Core i5-6300U, 2 physical / 4 logical cores, ~15 GiB RAM, no GPU**):

### A. Live PostgreSQL Read-Only Measurements (`80` Tracks, `995` Track Observations, `44,427` Detections)
| Operation | Dataset Scope | Cold Latency | Warm Latency | SQL Queries | Peak Python Memory (`tracemalloc`) | JSON Response Size |
| --- | --- | --- | --- | --- | --- | --- |
| `search_tracks` (`limit=25`) | `80` total tracks, `25` returned | `91.41 ms` | `15.62 ms` | `6` | `625.6 KiB` | `37,473 B` |
| `get_track_intelligence_detail` | Longest live track (`124` obs, `1` seg, `0` gaps) | `104.91 ms` | `17.36 ms` | `6` | `953.6 KiB` | `57,431 B` |
| `query_same_source_proximity` | `7` tracks in source, `21` pairs evaluated (`0` matched) | `18.33 ms` | — | `2` | `175.9 KiB` | `835 B` |
| `compute_track_stats` | `44,427` detections, `80` tracks, `995` obs | `90.54 ms` | `62.05 ms` | `6` | `180.7 KiB` | — |

### B. Synthetic Stress Benchmarks (In-Memory Python / Isolated)
| Workload | Parameters | Latency | Peak Python Memory | Output Size | Behavior |
| --- | --- | --- | --- | --- | --- |
| Long Track Trajectory (`1,500` obs, `2` gaps) | `gap_threshold_s=3.0`, `max_points=150` | `104.53 ms` | `321.8 KiB` | `50,227 B` | `3` segments, `2` gaps, downsampled cleanly to `150/1500` pts |
| Same-Source Proximity (`30` tracks × `150` obs) | `435` pairs evaluated, `84` matched (`dist<=0.10`, `tol=0.30s`) | `2,267.61 ms` | `139.0 KiB` | `71,360 B` | Bounded, zero cross-source joins |

---

## 14. Manual Browser Walkthrough Status

All 10 manual browser walkthrough items are honestly marked **`NOT_VERIFIED`** because no live desktop browser session was executed during this pass:

| # | Walkthrough Item | Status |
| --- | --- | --- |
| 1 | Open `Object & tracks` workspace in light and dark themes | `NOT_VERIFIED` |
| 2 | Filter by site/camera/source and actual model class (`person`, `fire`, `smoke`, `boat`) | `NOT_VERIFIED` |
| 3 | Confirm track ID is clearly displayed as source-scoped (`track_scope · tracker_track_id`) | `NOT_VERIFIED` |
| 4 | Inspect first/last observation timestamps, `last observed != confirmed exit` notice, and timestamp quality | `NOT_VERIFIED` |
| 5 | Inspect SVG trajectory plot and confirm gaps render as dashed discontinuities (never misleadingly joined) | `NOT_VERIFIED` |
| 6 | Confirm unsupported attributes (clothing, vehicle colour, plates, biometrics) are not fabricated | `NOT_VERIFIED` |
| 7 | Navigate from a track to related F05 events and F06 Event Search (`track_id` pre-filtered) | `NOT_VERIFIED` |
| 8 | Compare detection and session-track counts against F07 `Analytics & reports` for identical scope | `NOT_VERIFIED` |
| 9 | Verify non-admin authorization blocks another user's private analysis job tracks | `NOT_VERIFIED` |
| 10 | Check long-track downsampling badge, responsive layout, light/dark themes, and keyboard navigation | `NOT_VERIFIED` |

---

## 15. Known Limitations, Future Recommendations & Exact Commands

### Known Limitations & Future Recommendations
1. **No Camera Calibration:** Physical distance (metres) and real-world speed (km/h) remain unsupported until an explicit, per-camera ground-plane calibration/homography workflow is added and validated.
2. **No Installed Appearance-Attribute Models:** `AttributeProvider` protocol is in place for future opt-in, explicitly benchmarked models (e.g., vehicle colour or ANPR in a dedicated future phase) without silently adding heavy CPU dependencies today.
3. **Legacy Snapshot Metadata:** One historical `ModelSnapshot` (`yolo26n.pt`) lacks `class_map` and `model_sha256`; F08 flags it rather than backfilling speculative metadata.
4. **Proximity Latency at Upper Cap:** Evaluating `30` tracks × `150` obs (`435` pairs) takes ~`2.27s` in pure Python on i5-6300U; keeping `max_tracks <= 50` and `max_obs_per_track <= 300` keeps worst-case CPU strictly bounded.

### Exact Verification Commands
```bash
# Focused F08 backend tests
/home/sadickgalole/VIMAS/.venv/bin/python -m pytest /home/sadickgalole/VIMAS/backend/tests/test_f08_track_intelligence.py -v --tb=short

# Full backend regression suite (138 passed, 1 skipped)
/home/sadickgalole/VIMAS/.venv/bin/python -m pytest /home/sadickgalole/VIMAS/backend/tests/ -v --tb=short

# Frontend typecheck, Vite production build, and all 17 frontend unit tests
npm --prefix /home/sadickgalole/VIMAS/frontend run typecheck
npm --prefix /home/sadickgalole/VIMAS/frontend run build
node --test --experimental-strip-types \
  /home/sadickgalole/VIMAS/frontend/tests/wallEngine.test.ts \
  /home/sadickgalole/VIMAS/frontend/tests/zoneGeometry.test.ts \
  /home/sadickgalole/VIMAS/frontend/tests/searchHelpers.test.ts \
  /home/sadickgalole/VIMAS/frontend/tests/reportHelpers.test.ts \
  /home/sadickgalole/VIMAS/frontend/tests/trackHelpers.test.ts

# Single Alembic head check
cd /home/sadickgalole/VIMAS/backend && /home/sadickgalole/VIMAS/.venv/bin/alembic heads
```

### F08 Files Created & Modified
- **Created:**
  - `backend/app/services/tracks/__init__.py`
  - `backend/app/services/tracks/schemas.py`
  - `backend/app/services/tracks/capabilities.py`
  - `backend/app/services/tracks/trajectory.py`
  - `backend/app/services/tracks/proximity.py`
  - `backend/app/services/tracks/service.py`
  - `backend/app/api/routes/tracks.py`
  - `backend/tests/test_f08_track_intelligence.py`
  - `frontend/src/services/trackHelpers.ts`
  - `frontend/src/views/ObjectTracks.tsx`
  - `frontend/tests/trackHelpers.test.ts`
  - `docs/F08_ADVANCED_OBJECT_INTELLIGENCE_AND_TRACK_ANALYTICS_HANDOVER.md`
- **Modified:**
  - `backend/app/main.py` (registered `tracks.router`)
  - `backend/app/services/observations/service.py` & `backend/app/api/routes/observations.py` (hardened non-admin private-job isolation on `GET /api/observations/tracks`)
  - `backend/app/services/search/schemas.py` & `backend/app/services/search/service.py` (added optional F06 `track_id` filter via `EXISTS(EventTrack)`)
  - `backend/app/services/reports/schemas.py` (appended F08 continuity/trajectory and image-space proximity definitions to `METRIC_DICTIONARY`)
  - `frontend/src/services/searchHelpers.ts` (added `track_id` filter state & chip support)
  - `frontend/src/services/api.ts` (added F08 types & `/api/tracks/*` client methods)
  - `frontend/src/components/ui.tsx`, `frontend/src/App.tsx`, `frontend/src/styles.css` (added `Object & tracks` navigation, F08 → F06 handoff, and responsive `.f08-*` light/dark styles)
