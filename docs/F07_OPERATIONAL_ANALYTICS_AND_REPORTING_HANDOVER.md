# VIMAS F07 — Operational Analytics & Reporting Handover Report

**Status:** Implemented, unit/integration/regression tested, live-PostgreSQL read-only verified  
**Date:** 2026-12-14  
**Repository:** `/home/sadickgalole/VIMAS`  
**Alembic Head:** `e82a6f14b903` (single head — **no new migration required for F07**)  
**Interactive Browser Walkthrough:** `NOT_VERIFIED` (not performed in a live desktop browser session; checklist documented in Section 18)  
**Physical RTSP/ONVIF/NVR Hardware:** `NOT_HARDWARE_VERIFIED` (unchanged from F03–F06)

---

## 1. Executive Summary

F07 (**Operational Analytics & Reporting**) extends the existing VIMAS FastAPI backend and React/TypeScript SPA with a strictly database-grounded analytics workspace and deterministic operational reporting pipeline built directly over persisted F01–F06 records.

Key delivered outcomes:
- **Zero duplicate storage & zero schema migrations:** All analytics aggregate directly over existing F01 (`Site`, `SiteArea`, `SiteZone`, `CameraInventory`), F02 (`Event`, `Detection`, `ObjectTrack`, `TrackObservation`, `EvidenceAsset`, `ReviewRecord`, `VideoAnalysisJob`), F03 (`CameraConnection`, `RecordingRetrievalTask`), and F05 (`CameraAnalyticsRegion`) tables at the existing Alembic head `e82a6f14b903`.
- **Canonical Metric Dictionary & Provenance Separation:** Strictly separates `events`, `detections` (frame-level, never unique people/vehicles), `tracks` (single-camera session-scoped), `observations`, and `cameras` (activity ≠ uptime). Always distinguishes `MODEL_PROPOSED`, `HUMAN_VERIFIED`, `HUMAN_REJECTED`, and `UNCERTAIN` provenance states alongside unreviewed backlog and review turnaround.
- **Honest Unavailable-Metric Disclosures:** Historical camera uptime %, continuous NVR recording gaps, continuous historical zone occupancy curves, and cross-camera unique individual counts are explicitly returned as `not_currently_measurable` with technical reasons and never displayed as `0`.
- **Consistent Multi-Surface Calculations:** Dashboard (`/api/reports/dashboard`), structured operational reports (`/api/reports/generate`), and formula-safe CSV exports (`/api/reports/export.csv`) execute the exact same `build_dashboard_analytics()` aggregate engine and produce identical numeric totals for the same scope and period.
- **CPU-Safe Bounded SQL Execution:** Every query uses database-side `COUNT` / `GROUP BY` / `EXISTS` aggregations (25 SQL queries on live PostgreSQL aggregating `44,415` detections in `68.86 ms` warm and `122.2 KiB` peak traced Python memory on an Intel Core i5-6300U CPU-only machine).
- **Accessible Native-SVG Frontend Workspace & F06 Drill-Down:** Added `Analytics & reports` (`ReportsAnalytics.tsx`) with zero new npm dependencies, accessible SVG trend and horizontal breakdown charts, light/dark responsiveness, and click-through handoff into F06 `EventSearch.tsx` preserving exact equivalent filters.

---

## 2. Preflight Findings (F07.0)

Before modifying any code, the F07.0 preflight audit established and received user confirmation on:
1. **Live Schema & Alembic State:** Single head `e82a6f14b903` (F06 migration `0010_f06_event_search_indexes.py`) already includes `events.analytics_region_id` and composite search indexes on `events`. Live PostgreSQL holds `44,427` historical `Detection` rows, `80` `ObjectTrack` rows, `995` `TrackObservation` rows, `19` `Event` rows, `43` `EvidenceAsset` rows, and `11` `VideoAnalysisJob` rows—making in-Python row hydration unacceptable and database-side SQL aggregation mandatory.
2. **Charting Dependencies:** `frontend/package.json` contains only `react`, `react-dom`, `lucide-react`, `vite`, and `typescript`. Native accessible SVG charts with numeric data labels and tabular summaries were chosen to avoid adding heavy third-party charting bundles.
3. **PDF Dependency:** `reportlab` is **not installed** in `/home/sadickgalole/VIMAS/.venv`. Rather than introducing fragile binary/runtime dependencies or fabricating PDF output, F07 delivers full formula-safe CSV export and exposes `pdf_export_supported: false` with a clear optional future extension note.
4. **F05 `AnalyticsEventType` Casing:** F05 enum values are uppercase (`ZONE_ENTRY`, `ZONE_EXIT`, `LINE_CROSSING`, `DWELL_THRESHOLD`, `OCCUPANCY_THRESHOLD`) while historical or client-submitted filters may use lowercase. Case-insensitive SQL matching (`func.upper(Event.event_type)`) was implemented in `reports/service.py`.
5. **Security & Privacy Boundaries:** Non-admin users may only see events, detections, tracks, and review records associated with shared/live sources or their own private `VideoAnalysisJob` records. Per-reviewer workload statistics (`reviewer_workload`) expose user-identifiable operator activity and are strictly restricted to administrators (`role == "admin"`).

---

## 3. Reused F01–F06 Entities & Services

| Phase | Reused Entities / Modules | Role in F07 |
| --- | --- | --- |
| **F01** | `Site`, `SiteArea`, `SiteZone`, `CameraInventory`, `site_registry.py` | Hierarchical scope filters, site/area/zone/camera label resolution |
| **F02** | `Event`, `Detection`, `ObjectTrack`, `TrackObservation`, `EvidenceAsset`, `ReviewRecord`, `VideoAnalysisJob`, `ProvenanceStatus`, `ReviewDecision`, `TimestampQuality` | Canonical source of all event, provenance, review, detection, track, and evidence counts |
| **F03** | `CameraConnection`, `RecordingRetrievalTask` | Point-in-time current camera connectivity snapshot and operator-triggered retrieval task summary |
| **F05** | `CameraAnalyticsRegion`, `AnalyticsEventType` | Spatial analytics breakdowns by rule type, region (`config_version`), crossing direction (`A_TO_B` / `B_TO_A`), and measured dwell stats |
| **F06** | `get_search_meta`, `escape_csv_cell`, `EventSearch.tsx`, `searchHelpers.ts` | Shared filter metadata, CSV formula-injection neutralization, and F07 → F06 click-through drill-down |
| **Auth/Core** | `current_user`, `User`, `AuditLog` middleware | Authentication, role enforcement, non-admin private-job scoping, and API audit logging |

---

## 4. Canonical Metric Dictionary

Every metric exposed in `/api/reports/meta`, `/api/reports/dashboard`, `/api/reports/generate`, and `/api/reports/export.csv` follows these exact definitions (from `backend/app/services/reports/schemas.py`):

| Metric ID | Label | Unit | Formula & Inclusion/Exclusion Rules | Time Field | Provenance & Caveats |
| --- | --- | --- | --- | --- | --- |
| `events_total` | Persisted Events | `events` | `COUNT(events.id)` matching authorized scope and resolved `[from_utc, to_utc)` window | `events.occurred_at` | Includes all provenance states unless filtered; **not** equivalent to confirmed incidents |
| `events_by_provenance` | Events by Provenance Status | `events` | `GROUP BY events.provenance_status` (`MODEL_PROPOSED`, `HUMAN_VERIFIED`, `HUMAN_REJECTED`, `UNCERTAIN`) | `events.occurred_at` | Separates AI proposals from human-verified or human-rejected outcomes |
| `events_unreviewed_backlog` | Unreviewed Event Backlog | `events` | `COUNT(events.id)` where `effective_review_status = 'UNREVIEWED'` (no `ReviewRecord` or latest is unreviewed) | `events.occurred_at` | Awaiting operator review; never counted as confirmed or rejected |
| `cameras_with_activity` | Cameras with Persisted Activity | `cameras` | `COUNT(DISTINCT COALESCE(camera_inventory_id, camera_id))` over matching events where non-null | `events.occurred_at` | Counts cameras emitting ≥ 1 event in range; **does not** measure online uptime |
| `detections_by_class` | Frame-Level Detections by Class | `detections` | `COUNT(detections.id)` where `is_superseded = FALSE` grouped by `class_name` | `detections.observed_at` | Frame-level model outputs; **not** unique people or unique vehicles |
| `tracks_by_class` | Session-Scoped Tracks by Class | `tracks` | `COUNT(object_tracks.id)` grouped by `class_name` | `object_tracks.first_observed_at` | Strictly single-camera/session-scoped tracks; no cross-camera re-ID |
| `track_observations_total` | Track Observations | `observations` | `SUM(object_tracks.observation_count)` over scoped tracks | `object_tracks.first_observed_at` | Per-frame track-to-detection observations across scoped sessions |
| `track_duration_stats` | Track Duration Distribution | `seconds` | `min / median / p90 / max` of `(last_timestamp_s - first_timestamp_s)` where both non-null and delta ≥ 0 | `object_tracks.first_observed_at` | Excludes tracks lacking valid source timestamps and reports `excluded_missing_timestamp_count` |
| `f05_spatial_events` | F05 Zone & Motion Events | `events` | `COUNT(events.id)` where `UPPER(event_type)` in F05 spatial types; grouped by rule type, region (`config_version`), and crossing direction (`A_TO_B` / `B_TO_A`) | `events.occurred_at` | Derived solely from persisted F05 events; preserves `MODEL_PROPOSED` vs human provenance |
| `f05_dwell_summary` | F05 Dwell Threshold Summary | `seconds` | `min / mean / max` of measured dwell seconds on `DWELL_THRESHOLD` events where `timestamp_uncertain = FALSE` | `events.occurred_at` | Excludes uncertain/`UNKNOWN` timestamp events; never fabricates dwell across gaps |
| `review_turnaround_seconds` | Review Turnaround Time | `seconds` | `min / median / mean / p90` of `(first ReviewRecord.created_at - Event.occurred_at)` where delta ≥ 0 | `review_records.created_at` | Computed only for reviewed events; `null` (never `0`) when no reviews exist |
| `connectivity_current_snapshot` | Current Camera Connection Snapshot | `cameras` | Point-in-time `COUNT` of `CameraInventory` / `CameraConnection` rows by current `connection_state` | Point-in-time (`now`) | Current configuration/probe state **only** — never presented as historical uptime |

All period boundaries are resolved in the user-selected IANA timezone (`ZoneInfo`, DST-safe) and converted to UTC half-open intervals `[from_utc, to_utc)` for database filtering. Maximum range is strictly bounded to `366` days.

---

## 5. Metrics Excluded as Unsupported (`not_currently_measurable`)

Returned verbatim in `unavailable_metrics` by `/api/reports/meta`, `/api/reports/dashboard`, `/api/reports/generate`, and CSV export—and rendered in the UI under **Not currently measurable** (never coerced to `0`):

1. **`historical_camera_uptime_percent` — Historical Camera Uptime & Outage Timeline**  
   *Reason:* F03 `CameraConnection` persists only the latest point-in-time `connection_state` and timestamps; no historical heartbeat/uptime time-series table exists.
2. **`continuous_recording_gaps` — Continuous NVR/DVR Recording Coverage & Gaps**  
   *Reason:* F03 persists operator-triggered `RecordingRetrievalTask` records only; continuous NVR storage timelines are not archived in PostgreSQL.
3. **`historical_continuous_zone_occupancy` — Continuous Historical Zone Occupancy Curves**  
   *Reason:* F05 intentionally avoids per-frame PostgreSQL writes to protect dual-core CPU capacity; only threshold/transition events are persisted historically.
4. **`cross_camera_unique_individuals` — Cross-Camera Unique Person / Vehicle Counts**  
   *Reason:* VIMAS tracks are strictly single-camera session-scoped; facial recognition and cross-camera re-identification are intentionally excluded.

---

## 6. Schema & Migration Confirmation

- **New Alembic Migrations Created:** **None (0)**
- **Current Alembic Head:** `e82a6f14b903 (head)` (verified via `alembic heads` and live `SELECT version_num FROM alembic_version`)
- **Rationale:** Migration `0010_f06_event_search_indexes.py` (`e82a6f14b903`) already added `events.analytics_region_id` and composite indexes covering F07's primary filter and aggregation axes. Adding speculative reporting tables or denormalized caches was rejected to preserve a single source of truth and avoid write amplification on dual-core CPU hardware.

---

## 7. API Routes & Examples

All routes are mounted in `backend/app/main.py` via `reports.router` (`backend/app/api/routes/reports.py`) and require valid authentication (`Depends(current_user)`):

1. **`GET /api/reports/meta`**  
   Returns authorized sites, areas, zones, analytics regions, cameras, event types, provenance/review statuses, severities, presets, `max_range_days: 366`, `metric_dictionary`, `unavailable_metrics`, and `pdf_export_supported: false`.
2. **`POST /api/reports/dashboard`**  
   Accepts `ReportScopeRequest` (`extra="forbid"`):
   ```json
   {
     "preset": "last_7_days",
     "timezone_name": "Africa/Nairobi",
     "site_id": null,
     "area_id": null,
     "zone_id": null,
     "analytics_region_id": null,
     "camera_id": null,
     "event_types": [],
     "provenance_statuses": [],
     "review_statuses": [],
     "severities": []
   }
   ```
   Returns resolved `period` (local + UTC bounds, bucket granularity), `overview`, `trend`, `breakdowns`, `objects_and_tracks`, `f05_spatial`, `review_workload`, `connectivity_snapshot`, `recording_retrievals`, `timestamp_quality_breakdown`, `unavailable_metrics`, and `disclosures`.
3. **`POST /api/reports/generate`**  
   Accepts `ReportGenerateRequest` (extends `ReportScopeRequest` with optional `title`, `include_event_samples`, `sample_limit <= 50`). Returns all dashboard aggregates plus `report_title`, `report_type`, `summary_mode: "deterministic_measured_only"`, `deterministic_summary` (template-generated strictly from measured numbers), `metric_dictionary`, and bounded top event samples if requested.
4. **`POST /api/reports/export.csv`**  
   Accepts `ReportGenerateRequest`. Returns `text/csv; charset=utf-8` with `Content-Disposition: attachment; filename="vimas-operational-report-<preset>-<timestamp>.csv"`, `Cache-Control: private, no-store`, and `X-VIMAS-Export-Rows`. All string cells pass through `escape_csv_cell()` to neutralize spreadsheet formula injection (`=`, `+`, `-`, `@`, `\t`, `\r`).

---

## 8. Aggregate Query Strategy & Indexes

- **Database-Side Execution:** `build_dashboard_analytics()` executes bounded `SELECT COUNT(...)`, `SUM(...)`, `GROUP BY ... LIMIT N`, and `EXISTS(...)` SQL statements directly in PostgreSQL/SQLite. Raw `Detection` rows (e.g., `44,427` rows in live PostgreSQL) are never hydrated into Python objects.
- **Constant O(1) SQL Query Budget:** Query count is independent of row count—measured at **25 SQL queries** on live PostgreSQL (`44,415` detections), **28–29 SQL queries** on synthetic 1,000-event / 2,000-detection fixtures, and **≤ 36** total per HTTP request (including auth and audit middleware), enforced by `test_f07_bounded_sql_query_budget`.
- **Reused Indexes:** Leverages existing F02/F05/F06 indexes on `events(occurred_at)`, `events(site_id, occurred_at)`, `events(camera_inventory_id, occurred_at)`, `events(analytics_region_id, occurred_at)`, `events(event_type, occurred_at)`, `detections(observed_at)`, `object_tracks(first_observed_at)`, and `review_records(event_id, created_at)`.
- **Bounded Breakdowns & Samples:** Top-N breakdowns (sites, areas, zones, cameras, regions, classes, reviewers) are capped (`LIMIT 20–50`), and optional report event samples are capped at `50` rows.

---

## 9. Dashboard Components & Chart Definitions

Implemented in `/home/sadickgalole/VIMAS/frontend/src/views/ReportsAnalytics.tsx`, wired via `/home/sadickgalole/VIMAS/frontend/src/components/ui.tsx` (`PageKey: 'reports'` → `Analytics & reports` with `BarChart3` icon) and `/home/sadickgalole/VIMAS/frontend/src/App.tsx`:

- **Global Controls Bar:** Quick presets (`Today`, `Yesterday`, `Last 7 days`, `Last 30 days`, `This week`, `Previous week`, `This month`, `Previous month`, `Daily`, `Weekly`, `Monthly`, `Custom`), IANA timezone selector, cascading Site / Area / Zone / Analytics Region / Camera filters, Provenance / Event Type / Severity filters, `Clear filters`, and `Refresh`. Displays exact resolved local & UTC window timestamps.
- **8 Overview KPI Cards (with inline metric definitions):** Persisted Events, Model-Proposed, Human-Verified, Human-Rejected & Uncertain, Unreviewed Backlog, Cameras with Activity, Session-Scoped Tracks (plus frame detections sub-label), and F05 Spatial Events.
- **Native Accessible SVG Charts (zero new npm dependencies):**
  - **Event Trend Over Time:** Multi-bucket SVG vertical bar chart (`hour`, `day`, `week`, or `month` auto-granularity) with honest zero baseline (`barPercent`), numeric values, and ARIA labels.
  - **Clickable Breakdown Bars:** Events by Type, Severity, Provenance, Site, Camera, and F05 Rule Type. Clicking any segment invokes `buildSearchHandoffFilters()` (`frontend/src/services/reportHelpers.ts`) and navigates directly to F06 `EventSearch.tsx` with identical pre-populated filters (`initialFilters` + `onConsumedInitialFilters`).
- **F05 Spatial Summary Panel:** Rule-type counts, region breakdown with `config_version`, line-crossing direction split (`A_TO_B` vs `B_TO_A`), and measured dwell summary (reporting excluded uncertain-timestamp count).
- **Object, Detection & Track Table:** Clearly separates `frame_detections` (explicitly marked not unique people) from `session_tracks` and track duration percentiles (`min / median / p90 / max` + excluded count).
- **Review Workload Panel:** Disposition counts, review turnaround (`min / median / mean / p90`, displaying `—` when null), and an admin-only per-reviewer table (hidden/redacted with explicit notice for non-admin roles).
- **Connectivity Snapshot & `Not currently measurable` Panel:** Displays point-in-time F03 camera states (labelled explicitly as point-in-time, not uptime), F03 recording retrieval summary, timestamp-quality distribution, and all 4 `not_currently_measurable` disclosures.

---

## 10. Daily / Weekly / Monthly / Custom Report Behavior

- **Timezone-Aware Period Resolution (`resolve_period_window`):**
  - `daily`: `[00:00, next 00:00)` of `anchor_date` (or local today) in `timezone_name` (correctly produces 23h/25h windows across DST spring-forward/fall-back transitions).
  - `weekly` / `this_week` / `previous_week`: ISO Monday 00:00 through next Monday 00:00 in `timezone_name`.
  - `monthly` / `this_month` / `previous_month`: 1st of month 00:00 through 1st of next month 00:00 in `timezone_name`.
  - `custom`: explicit `from_time` and `to_time` validated `from < to` and `<= 366` days.
- **Deterministic Measured-Only Narrative:** `generate_operational_report()` produces structured summary statements directly from measured SQL aggregates (`summary_mode: "deterministic_measured_only"`). No LLM, speculation, or inferred root-cause narrative is generated.
- **Exact Parity Guarantee:** Verified by automated tests that dashboard totals, generated report totals, and CSV export totals match identically for the same request payload.

---

## 11. CSV / PDF Implementation & Limits

- **CSV Export (`POST /api/reports/export.csv`):**
  - Implemented in `export_report_csv()` (`backend/app/services/reports/service.py`).
  - Multi-section structured CSV containing report metadata, exact resolved local/UTC window, overview KPIs, provenance/review counts, event breakdowns, F05 spatial analytics, detections/tracks by class, review workload (admin-only), current connectivity snapshot, and `not_currently_measurable` disclosures.
  - Every cell passes through `escape_csv_cell()` (reused from F06) to prevent Excel/LibreOffice formula injection.
  - Bounded size (`Cache-Control: private, no-store`, max 366-day window, top-N capped breakdowns, max 50 sample rows).
- **PDF Export:**
  - `pdf_export_supported: false` in `/api/reports/meta` because `reportlab` is not installed in `/home/sadickgalole/VIMAS/.venv`.
  - Documented as an optional future extension once a PDF renderer is explicitly approved and added to optional dependencies; never mocked or stubbed with broken files.

---

## 12. Authorization & Privacy Controls

- **Authentication Required:** All `/api/reports/*` routes enforce `Depends(current_user)`; unauthenticated requests receive `401`.
- **Private Video Analysis Job Isolation:** Every event, detection, object track, and review query applies non-admin private-job ownership filters matching F02/F05/F06 rules: operators and viewers see shared/live records and their own `VideoAnalysisJob` records, never another user's private analysis uploads. Verified in `test_f07_metrics_authorization_consistency_f05_and_csv_export`.
- **Admin-Only Reviewer Workload:** Per-reviewer attribution (`reviewer_workload.by_reviewer`) is populated **only** when `user.role == "admin"`. For operators and viewers, `by_reviewer` is returned empty (`[]`) with `reviewer_breakdown_restricted: true` and `reviewer_breakdown_note` explaining admin restriction.
- **No Sensitive Leakage:** No host filesystem paths, RTSP credentials, or `.env` secrets appear in any report response or CSV export.

---

## 13. Backend Test Results (F07 Focused)

File: `/home/sadickgalole/VIMAS/backend/tests/test_f07_operational_analytics.py`

| Test Function | Scope Verified | Result |
| --- | --- | --- |
| `test_f07_timezone_and_dst_period_resolution` | IANA DST spring-forward (`23h`) & fall-back (`25h`) daily boundaries, invalid timezone rejection, `> 366` day guard | **PASSED** |
| `test_f07_metrics_authorization_consistency_f05_and_csv_export` | Unauthenticated `401`, admin vs non-admin private-job isolation, admin-only `reviewer_workload`, provenance separation, F05 spatial & dwell exclusion of uncertain timestamps, dashboard == report == CSV exact numeric parity, CSV formula-injection escaping (`'=cmd`), `not_currently_measurable` disclosures | **PASSED** |
| `test_f07_bounded_sql_query_budget` | Enforces bounded O(1) SQL count (`<= 36` total statements per HTTP request including auth & audit middleware) | **PASSED** |

**Focused Run Result:** `3 passed, 0 failed` (`2.53s`).

---

## 14. Frontend Tests, Typecheck & Build

Files created/updated:
- Created: `frontend/src/views/ReportsAnalytics.tsx`, `frontend/src/services/reportHelpers.ts`, `frontend/tests/reportHelpers.test.ts`
- Updated: `frontend/src/services/api.ts`, `frontend/src/views/EventSearch.tsx`, `frontend/src/components/ui.tsx`, `frontend/src/App.tsx`, `frontend/src/styles.css`

Verification results:
- **`npm --prefix /home/sadickgalole/VIMAS/frontend run typecheck` (`tsc --noEmit`):** Exit code `0`, 0 errors.
- **`npm --prefix /home/sadickgalole/VIMAS/frontend run build` (`tsc -b && vite build`):** Exit code `0`, `1,603` modules transformed, built in `7.38s` (`dist/assets/index-DeM87AE9.js 611.85 kB | gzip: 159.95 kB`, `dist/assets/index-AR16Mxv1.css 169.50 kB | gzip: 29.21 kB`).
- **Frontend Node Unit Tests (4 suites, 14 tests total):** `14 pass, 0 fail, 0 skipped` (`1,492.56 ms`), including 3 new F07 tests in `frontend/tests/reportHelpers.test.ts`:
  - `barPercent preserves honest zero baseline and clamps within 0..100`
  - `formatDurationSeconds handles null/missing honestly and formats units`
  - `buildSearchHandoffFilters maps clicked F07 chart segment into equivalent F06 filters`

---

## 15. Full Regression Results

- **Full Backend Pytest Suite:**
  - Command: `/home/sadickgalole/VIMAS/.venv/bin/python -m pytest /home/sadickgalole/VIMAS/backend/tests/ -v --tb=short`
  - Result: **`134 passed, 1 skipped, 21 warnings in 69.86s`** (previous F06 baseline: `131 passed, 1 skipped`; +3 new F07 tests, 0 regressions).
  - The single skipped test is the pre-existing optional live-weights test `test_real_fire_smoke_model_loads_and_runs_with_general_model`.
- **Model Weights Integrity (unchanged):**
  - `/home/sadickgalole/VIMAS/models/weights/yolo26n.pt` SHA-256: `9b09cc8bf347f0fc8a5f7657480587f25db09b34bf33b0652110fb03a8ad4fef`
  - `/home/sadickgalole/VIMAS/models/weights/fire_smoke_yolo26n_fp32_640.onnx` SHA-256: `b9c6421f5666ce9f1664dc1d304f47d3be859552df87332226b99baa9deeffa9`

---

## 16. Live PostgreSQL Head & Historical Integrity Verification

Executed read-only against the live local PostgreSQL instance on `127.0.0.1:5432`:
- **`alembic_version`:** `['e82a6f14b903']` (matches single `alembic heads` output `e82a6f14b903 (head)`).
- **Preserved Historical Row Counts (0 rows modified or deleted):**
  - `sites`: `0`
  - `site_areas`: `0`
  - `site_zones`: `0`
  - `camera_inventory`: `0`
  - `camera_analytics_regions`: `0`
  - `video_analysis_jobs`: `11`
  - `detections`: `44,427`
  - `object_tracks`: `80`
  - `track_observations`: `995`
  - `events`: `19`
  - `evidence_assets`: `43`
  - `review_records`: `0`

---

## 17. Performance Measurements & Dataset Details

Measured on target CPU-only Fedora machine (**Intel Core i5-6300U, 2 physical cores / 4 logical threads, ~15 GiB RAM, no dedicated GPU**):

### A. Live PostgreSQL Read-Only Benchmark (Real Historical Data: `44,427` Detections, `19` Events, `80` Tracks)

| Scenario | Scope Matched | Cold Latency | Warm Latency | SQL Queries | Peak Python Memory (`tracemalloc`) |
| --- | --- | --- | --- | --- | --- |
| `LIVE_last_30_days` | 19 events, 43,987 detections, 80 tracks, 995 track obs | `253.99 ms` | `69.17 ms` | `25` | `898.0 KiB` |
| `LIVE_custom_365d` | 19 events, 44,415 detections, 80 tracks, 995 track obs | `115.27 ms` | `68.86 ms` | `25` | `122.2 KiB` |
| `LIVE_CSV_365D` | 76 CSV rows, `6,052` bytes | `74.44 ms` | — | — | — |

### B. Synthetic Scale Benchmark (Isolated SQLite DB: `1,000` Events, `2,000` Detections, `200` Tracks)

| Scenario | Scope Matched | Cold Latency | Warm Latency | SQL Queries | Peak Python Memory (`tracemalloc`) |
| --- | --- | --- | --- | --- | --- |
| `max_365d_broad` | 1,000 events, 2,000 detections | `873.28 ms` | `146.85 ms` | `29` | `1,444.3 KiB` |
| `selective_7d_cam` | 20 events, 40 detections | `339.41 ms` | `52.10 ms` | `28` | `624.0 KiB` |
| `CSV_EXPORT_365D` | 48 CSV rows, `4,127` bytes | `417.83 ms` | — | — | `653.8 KiB` |

Both datasets confirm constant O(1) SQL statement counts and sub-1.5 MiB peak traced Python heap memory, well within dual-core CPU safety limits.

---

## 18. Manual Interactive Browser Walkthrough Status

All 14 interactive browser walkthrough verification items are **honestly marked `NOT_VERIFIED`** because no live browser session was driven during this implementation pass:

| # | Walkthrough Check | Status |
| --- | --- | --- |
| 1 | Open `Analytics & reports` navigation entry in light and dark themes | `NOT_VERIFIED` |
| 2 | Switch quick presets (`Today`, `Last 7 days`, `Last 30 days`, `This month`, `Custom`) and verify resolved local/UTC period display | `NOT_VERIFIED` |
| 3 | Change IANA timezone selector and confirm bucket labels update | `NOT_VERIFIED` |
| 4 | Apply Site / Area / Zone / Region / Camera / Provenance / Event Type filters and `Clear filters` | `NOT_VERIFIED` |
| 5 | Inspect all 8 overview KPI cards and inline metric definitions | `NOT_VERIFIED` |
| 6 | Verify native SVG trend bar chart rendering and hover/accessible tooltips | `NOT_VERIFIED` |
| 7 | Click a breakdown bar (e.g., event type or provenance) and verify F06 `EventSearch` opens with identical pre-applied filters | `NOT_VERIFIED` |
| 8 | Inspect F05 spatial analytics panel (rule types, regions with `config_version`, `A_TO_B`/`B_TO_A`, dwell stats) | `NOT_VERIFIED` |
| 9 | Inspect Object, Detection & Track table (confirm frame detections vs session tracks labelling) | `NOT_VERIFIED` |
| 10 | Verify Review Workload panel shows per-reviewer breakdown for admin and hides it for operator/viewer | `NOT_VERIFIED` |
| 11 | Verify Connectivity Snapshot explicitly disclaims point-in-time state (not historical uptime) | `NOT_VERIFIED` |
| 12 | Verify `Not currently measurable` panel displays all 4 excluded metrics without showing `0` | `NOT_VERIFIED` |
| 13 | Switch to `Reports & Export` tab, generate Daily/Weekly/Monthly/Custom report, and confirm deterministic numeric summary matches dashboard | `NOT_VERIFIED` |
| 14 | Download CSV export and inspect contents in a spreadsheet viewer for clean formatting and formula-escape safety | `NOT_VERIFIED` |

---

## 19. Known Limitations & Future Recommendations

1. **No Historical Camera Uptime Time-Series:** Because F03 stores only the latest `CameraConnection` state, historical availability % cannot be computed honestly. If uptime SLAs are needed in a future phase, add a bounded, low-frequency state-transition log table (recording only state changes, never per-second heartbeats).
2. **PDF Export Deferred:** `/api/reports/meta` honestly reports `pdf_export_supported: false` because `reportlab` is absent from `.venv`. Adding optional PDF generation later requires only adding a renderer behind an optional backend extra (`vimas-backend[reports]`) reusing `generate_operational_report()`.
3. **Frontend Bundle Size Warning:** Vite reports `index-*.js` at `611.85 kB` (`159.95 kB` gzipped), pre-existing from earlier phases. Route-level `React.lazy()` code-splitting is recommended in a future polish pass.
4. **Live PostgreSQL Has Zero Sites/Regions Currently Configured:** Historical live data consists of 11 video-analysis jobs (`44,427` detections, `19` events) with `0` F01 sites and `0` F05 regions configured yet; once operators configure sites/regions and review events, F07 breakdowns will populate automatically from those persisted records.

---

## 20. Exact Commands & Environment Details

### Environment
- **OS / Host:** Fedora Linux, Intel Core i5-6300U (2 physical / 4 logical cores, ~15 GiB RAM, CPU-only)
- **Python:** `3.15.2` (`/home/sadickgalole/VIMAS/.venv/bin/python`)
- **Node.js / npm:** `v22.23.4` / `10.9.9`
- **Database:** PostgreSQL (`127.0.0.1:5432`), Alembic single head `e82a6f14b903`

### Exact Verification Commands Executed
```bash
# 1. Focused F07 backend tests
/home/sadickgalole/VIMAS/.venv/bin/python -m pytest /home/sadickgalole/VIMAS/backend/tests/test_f07_operational_analytics.py -v

# 2. Full backend regression suite (134 passed, 1 skipped)
/home/sadickgalole/VIMAS/.venv/bin/python -m pytest /home/sadickgalole/VIMAS/backend/tests/ -v --tb=short

# 3. Frontend TypeScript typecheck, Vite production build, and all 14 frontend unit tests
npm --prefix /home/sadickgalole/VIMAS/frontend run typecheck
npm --prefix /home/sadickgalole/VIMAS/frontend run build
node --test --experimental-strip-types \
  /home/sadickgalole/VIMAS/frontend/tests/wallEngine.test.ts \
  /home/sadickgalole/VIMAS/frontend/tests/zoneGeometry.test.ts \
  /home/sadickgalole/VIMAS/frontend/tests/searchHelpers.test.ts \
  /home/sadickgalole/VIMAS/frontend/tests/reportHelpers.test.ts

# 4. Alembic single-head confirmation
cd /home/sadickgalole/VIMAS/backend && /home/sadickgalole/VIMAS/.venv/bin/alembic heads

# 5. Model weight checksum verification
sha256sum /home/sadickgalole/VIMAS/models/weights/*
```

### F07 Files Created & Modified
- **Created:**
  - `backend/app/services/reports/__init__.py`
  - `backend/app/services/reports/schemas.py`
  - `backend/app/services/reports/service.py`
  - `backend/app/api/routes/reports.py`
  - `backend/tests/test_f07_operational_analytics.py`
  - `frontend/src/services/reportHelpers.ts`
  - `frontend/src/views/ReportsAnalytics.tsx`
  - `frontend/tests/reportHelpers.test.ts`
  - `docs/F07_OPERATIONAL_ANALYTICS_AND_REPORTING_HANDOVER.md`
- **Modified:**
  - `backend/app/main.py` (registered `reports.router`)
  - `frontend/src/services/api.ts` (added F07 types & `/api/reports/*` client methods)
  - `frontend/src/views/EventSearch.tsx` (added `initialFilters` / `onConsumedInitialFilters` for F07 → F06 click-through)
  - `frontend/src/components/ui.tsx` (added `'reports'` navigation entry)
  - `frontend/src/App.tsx` (wired `<ReportsAnalytics>` and F07 → F06 filter handoff)
  - `frontend/src/styles.css` (added responsive light/dark `.f07-*` styles)
