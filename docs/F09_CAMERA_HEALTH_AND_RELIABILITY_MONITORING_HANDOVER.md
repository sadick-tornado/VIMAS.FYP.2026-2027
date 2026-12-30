# VIMAS F09 — Camera Health & Reliability Monitoring Handover Report

**Status:** Implemented, unit/integration/regression tested, Alembic migration `0011` applied to live PostgreSQL  
**Date:** 2026-12-14  
**Repository:** `/home/sadickgalole/VIMAS`  
**Alembic Head:** `f19c8e3a7b42` (`0011_f09_camera_health_monitoring.py`, single head)  
**Schema Version:** `vimas.f09.health_monitoring.v1`  
**Automated Backend & Frontend Verification:** `VERIFIED`  
**Live PostgreSQL Migration & Integrity:** `VERIFIED`  
**Manual Interactive Browser Walkthrough:** `NOT_VERIFIED`  
**Physical IP Camera / ONVIF / NVR Hardware Verification:** `NOT_HARDWARE_VERIFIED`

---

## 1. Executive Summary & Delivered Scope

F09 (**Camera Health & Reliability Monitoring**) delivers operational observability for registered F01/F03 cameras, RTSP endpoints, ONVIF services, NVR/DVR recorder devices, recorder channels, and bounded recording-availability paths inside the existing VIMAS FastAPI backend and React/TypeScript SPA.

Delivered capabilities:
- **Normalized Health Model:** Explicitly distinguishes `HEALTHY`, `DEGRADED`, `OFFLINE`, `UNKNOWN`, and `DISABLED` with freshness/staleness enforcement (`UNKNOWN` when missing or stale — never `HEALTHY`), evidence certainty (`DEFINITIVE`, `PARTIAL`, `STALE`, `INCONCLUSIVE`, `NONE`), consecutive success/failure streaks, and sanitized reasons.
- **Direct F03 Reuse (Zero Duplicate Decoders/Clients):** Reuses `probe_rtsp_stream` (`ffprobe` only), `OnvifClient.inspect_device()` (read-only, never moves PTZ), `RecorderAdapter` (`inspect_recorder` & bounded `search_recordings`), `DeviceCredential` AES-256-GCM vault, SSRF/host checks, and `redact_secrets()`. Never consumes F03/F04 `StreamSessionManager` preview slots.
- **Compact Persistence & Debounced Incidents (Migration `0011`):** Adds `device_health_states`, `device_health_observations`, and `device_health_incidents` (strictly separate from F02 AI detection/safety events) with configurable hysteresis, incident deduplication, automatic recovery closure, and conservative retention pruning.
- **Lifespan-Managed Bounded Worker:** `HealthMonitorWorker` with non-blocking `fcntl.flock` duplicate-worker lease protection, detached DB sessions (zero sessions held open across network I/O), bounded `ThreadPoolExecutor` (`max_concurrency` 1..4), per-device timeout, total cycle budget, exponential failure backoff, and sub-millisecond clean shutdown.
- **Camera Health Frontend Workspace & F04/F07 Integration:** Added `Camera health` (`CameraHealth.tsx`) with summary cards, filters, device detail & check history, recorder channels, permission-protected rate-limited **`Check now`**, Incidents tab, Policy & Worker tab, links to F04 `Camera wall` and F07 `Analytics & reports`, plus additive measured F09 metrics in F07 reports.

---

## 2. Preflight Capability Matrix & Architecture Decisions

| Capability | Existing implementation | Reusable interface | Gap | F09 decision |
| --- | --- | --- | --- | --- |
| **Camera reachability** | `CameraConnection`, `validate_device_host`, `DeviceConnectionState` | `load_connection_credentials`, `validate_device_host` | Latest state only; no freshness or hysteresis streaks | **Reused & extended** via `device_health_states` & `classifier.py` |
| **RTSP endpoint health** | `connectivity/rtsp.py` (`probe_rtsp_stream`, `RtspProbeResult`) | `probe_rtsp_stream(...)` | No scheduled probes, latency threshold, or history | **Reused directly**; zero `StreamSessionManager` consumption |
| **ONVIF device health** | `connectivity/onvif.py` (`OnvifClient.inspect_device`) | `OnvifClient.inspect_device()` | No capability-aware health scoring | **Reused directly**; missing PTZ/Profile G is `NOT_SUPPORTED`, never unhealthy |
| **Recorder health** | `RecorderDevice`, `RecorderChannel`, `get_recorder_adapter` | `adapter.inspect_recorder(...)` | No unified health status or outage history | **Reused directly**; tracks API reachability, auth, and channels separately |
| **Recording availability** | `OnvifProfileGRecorderAdapter.search_recordings`, `RecordingRetrievalTask` | `adapter.search_recordings(...)` + retrieval task rows | No 5-state availability classification or separate slower cadence | **Reused & extended** on slower bounded window; never downloads recordings |
| **Health history** | Latest timestamps only on `CameraConnection`/`RecorderDevice` | None | No transition history or outage intervals | **Minimal reversible migration `0011`** (3 compact tables) |
| **Alert / event integration** | `AuditLog` (`record_audit`), F02 AI `Event` | `record_audit` for operator actions | Mixing health outages into AI `events` pollutes safety analytics | **Dedicated `device_health_incidents`** (debounced, deduplicated, auto-recovering) |
| **Dashboard / reporting** | F07 `reports/service.py` & `METRIC_DICTIONARY`, F04 `CameraWall` | `build_dashboard_analytics`, `METRIC_DICTIONARY` | F07 only had point-in-time counts | **Extended F07 additively** with measured probe rate & outage metrics |

---

## 3. Files Added & Modified

### Added
- `backend/migrations/versions/0011_f09_camera_health_monitoring.py` (`f19c8e3a7b42`)
- `backend/app/services/health_monitoring/__init__.py`
- `backend/app/services/health_monitoring/schemas.py`
- `backend/app/services/health_monitoring/classifier.py`
- `backend/app/services/health_monitoring/probes.py`
- `backend/app/services/health_monitoring/service.py`
- `backend/app/services/health_monitoring/worker.py`
- `backend/app/api/routes/health_monitoring.py`
- `backend/tests/test_f09_camera_health_monitoring.py`
- `frontend/src/services/healthHelpers.ts`
- `frontend/src/views/CameraHealth.tsx`
- `frontend/tests/healthHelpers.test.ts`
- `docs/F09_CAMERA_HEALTH_AND_RELIABILITY_MONITORING_HANDOVER.md`

### Modified
- `backend/app/database/models.py` (added `DeviceHealthState`, `DeviceHealthObservation`, `DeviceHealthIncident`)
- `backend/app/core/config.py` (added F09 default settings; preserved all F03/F04 limits)
- `backend/app/main.py` (registered `health_monitoring.router` and lifespan `health_monitor_worker` start/stop)
- `backend/app/services/reports/schemas.py` & `backend/app/services/reports/service.py` (additive F09 metric definitions and `health_monitoring_summary` block)
- `frontend/src/services/api.ts` (added F09 client methods & types)
- `frontend/src/components/ui.tsx`, `frontend/src/App.tsx`, `frontend/src/styles.css` (added `Camera health` navigation and `.f09-*` light/dark styles)

---

## 4. Schema & Migration Details

- **Revision:** `f19c8e3a7b42` (`down_revision = "e82a6f14b903"`) — single head verified via `alembic heads` and live PostgreSQL `alembic_version`.
- **Tables Created:**
  1. `device_health_states`: 1 row per monitored device (`UNIQUE(device_type, device_id)`), foreign keys to `sites`, `site_areas`, `camera_inventory`, `recorder_devices`, current normalized state, certainty, streaks, freshness/backoff timestamps, RTSP/ONVIF/recorder dimension JSON, and recording availability status.
  2. `device_health_observations`: Compact check/transition log indexed on `(device_type, device_id, checked_at)` and `(site_id, checked_at)`. Persists rows on state transitions, manual checks, failures, or when `heartbeat_persist_interval_seconds` (default `1800s`) elapses — preventing unnecessary write amplification.
  3. `device_health_incidents`: Debounced outage records (`OPEN` / `RESOLVED`) indexed on `(device_type, device_id, state)` and `(site_id, opened_at)` storing `opened_at`, `first_failure_at`, `resolved_at`, `duration_seconds`, and `duration_uncertain`.
- **Policy Storage:** Reuses existing `app_settings` (`key = "f09_health_monitoring_policy"`).
- **Reversibility:** `VERIFIED` via `test_f09_alembic_0011_upgrade_downgrade_upgrade_reversibility` (`upgrade head` → `downgrade e82a6f14b903` → `upgrade head`).

---

## 5. Health State Definitions & Classification Rules

Implemented in `backend/app/services/health_monitoring/classifier.py`:
- **`HEALTHY`:** Primary bounded probe succeeded within `stale_threshold_seconds` (default `360s`), latency ≤ `degraded_latency_ms` (default `3500 ms`), secondary checks did not fail, and `consecutive_successes >= recovery_threshold` (default `2`) when recovering from `OFFLINE`.
- **`DEGRADED`:** Endpoint responded with partial check failure (e.g., RTSP failed while ONVIF responded, or recorder API ok while bounded recording search failed), probe latency exceeded `degraded_latency_ms`, failure streak is below `failure_threshold` (`1..failure_threshold-1`), or recovery from `OFFLINE` is awaiting consecutive confirmations (`RECOVERY_PENDING`).
- **`OFFLINE`:** Definitive primary endpoint probe failures reached `consecutive_failures >= failure_threshold` (default `2`). Opens one deduplicated `OPEN` incident.
- **`UNKNOWN`:** Device is not configured, never checked, stale (`age > stale_threshold_seconds`), or no supported checks ran. Never rendered green or healthy.
- **`DISABLED`:** Camera/recorder or its connectivity configuration is explicitly disabled.
- **Outage Duration Rule:** Computed only when both start and recovery timestamps exist and are monotonic; otherwise `duration_seconds = None` and `duration_uncertain = True`.

---

## 6. RTSP / ONVIF / NVR Checks & Capability Limitations

- **RTSP (`probe_rtsp_stream`):** Bounded `ffprobe` handshake measuring reachability, classified failure code, probe latency, and negotiated stream metadata (`video_codec`, resolution, `nominal_fps`, `timestamp_quality`). Never claims continuous FPS, packet loss, jitter, or image quality. Never opens `StreamSessionManager`.
- **ONVIF (`OnvifClient.inspect_device`):** Read-only Device info, clock offset, and Media/PTZ/Profile G service availability. Missing PTZ or Profile G is explicitly recorded as `NOT_SUPPORTED` and never degrades device health. Never issues PTZ movement commands.
- **NVR/DVR & Recording Availability:** Separates recorder API reachability, sanitized auth outcome, channel inventory, and bounded recording search (`NOT_SUPPORTED`, `NOT_CHECKED`, `NO_RECORDING_FOUND`, `CHECK_FAILED`, `RECORDING_FOUND`). `RTSP_CHANNELS_ONLY` recorders explicitly report `NOT_SUPPORTED`. Bounded searches run on a slower cadence (`900s` default) and never download recordings. Completed `RecordingRetrievalTask` outcomes are surfaced cleanly as supplemental evidence.

---

## 7. Worker Scheduling, Lifecycle, Concurrency & Resource Limits

Implemented in `backend/app/services/health_monitoring/worker.py` (`HealthMonitorWorker`):
- **Duplicate-Worker Protection:** Non-blocking `fcntl.flock` exclusive lease on `<storage_dir>/logs/f09_health_worker.lock`. Secondary backend worker processes detect the held lease and operate cleanly in API-only mode.
- **DB Session Isolation:** Detached `DeviceProbeTarget` snapshots are built in a short DB session, the session is closed before launching network probes, and results are persisted in a short write session afterward.
- **Bounded Execution:** `ThreadPoolExecutor(max_workers=policy.max_concurrency)` (default `2`, max `4`), `probe_timeout_seconds` (default `6.0s`), `cycle_budget_seconds` (default `30.0s`), per-device exception isolation, exponential backoff (up to `4×` interval) on sustained failures, deferred-check counting, and ±10% schedule jitter.
- **Clean Shutdown:** `threading.Event` cancellation + lease release wired into FastAPI lifespan teardown (measured `0.21 ms` shutdown in benchmark).
- **F03/F04 Preview Limits Preserved Unchanged:** `max_active_preview_streams=4`, `stream_preview_max_fps=8.0`, 1 FFmpeg thread/preview, `30s` idle timeout. Verified `0` active preview sessions before/after health probes.

---

## 8. Security, Credential Sanitization, RBAC & Privacy

- **Registered Devices Only:** All probes target persisted `CameraInventory` / `RecorderDevice` records only; manual check schema (`ManualHealthCheckRequest`, `extra="forbid"`) rejects arbitrary hostnames, URLs, ports, or subnets (`422`).
- **Secret Redaction:** Every error/reason passes through `sanitize_health_message()` invoking F03 `redact_secrets()` before persistence or API serialization. Credentials stay inside F03's AES-256-GCM `DeviceCredential` vault.
- **RBAC & Auditing:**
  - Read endpoints (`/meta`, `/summary`, `/devices`, `/devices/{id}`, `/history`, `/incidents`, `/policy`): authenticated `current_user` (`401` unauthenticated).
  - Manual bounded check (`POST /devices/{id}/check`): requires `cameras.manage` (admin/operator; `403` for viewer), enforces per-device cooldown (`429` on burst), and writes `AuditLog`.
  - Policy updates (`PUT /policy`): requires `settings.manage` (admin-only; `403` for operator/viewer) and writes `AuditLog`.
  - Routine automatic polls are NOT written to `AuditLog` to prevent audit-log flooding.

---

## 9. API Endpoints & Sanitized Response Examples

Base prefix: `/api/health-monitoring` (`backend/app/api/routes/health_monitoring.py`):
- `GET /api/health-monitoring/meta`
- `GET /api/health-monitoring/summary?site_id=&area_id=`
- `GET /api/health-monitoring/devices?site_id=&area_id=&device_type=&status=&stale_only=&limit=25&offset=0`
- `GET /api/health-monitoring/devices/{device_id}?device_type=`
- `GET /api/health-monitoring/devices/{device_id}/history?from_time=&to_time=&transitions_only=&limit=50&offset=0`
- `POST /api/health-monitoring/devices/{device_id}/check` (`cameras.manage`, rate-limited)
- `GET /api/health-monitoring/incidents?site_id=&device_type=&device_id=&state=&limit=25&offset=0`
- `GET /api/health-monitoring/policy` & `PUT /api/health-monitoring/policy` (`settings.manage`)

Example sanitized device health item (zero credentials or raw authenticated URIs):
```json
{
  "device_type": "CAMERA",
  "device_id": "cam-uuid",
  "name": "Dock Gate Cam",
  "effective_status": "HEALTHY",
  "is_stale": false,
  "evidence_certainty": "DEFINITIVE",
  "reason_code": "PROBE_OK",
  "sanitized_reason": "Bounded RTSP stream probe succeeded.",
  "last_latency_ms": 42.5,
  "consecutive_successes": 2,
  "consecutive_failures": 0,
  "supported_checks": ["RTSP"],
  "recording_availability_status": "NOT_SUPPORTED"
}
```

---

## 10. Frontend Workspace & Workflows

Implemented in `frontend/src/views/CameraHealth.tsx` (`Camera health`, `HeartPulse` icon):
- **Summary Cards:** Healthy, Degraded, Offline, Unknown (with stale count), Disabled, and Open Incidents, using text labels + ARIA labels (never color alone).
- **Devices Tab:** Site/Area/Device Type/Health State/Stale filters, keyboard-accessible table, and Device Detail Inspector displaying freshness/age, last success, latency, streak, separate RTSP/ONVIF/Recording Availability cards, Recorder Channels, Outage/Recovery Incidents, Check History Timeline, and permission-gated **`Check now`** action.
- **Incidents Tab:** Filterable OPEN/RESOLVED debounced operational incidents with explicit disclosure separating them from AI safety events.
- **Policy & Worker Tab:** Displays validated resource limits and worker status; editable by administrators (`settings.manage`), read-only for operators/viewers.
- **Browser Walkthrough Status:** `NOT_VERIFIED` (not manually exercised in a live desktop browser session).

---

## 11. F03 / F04 / F07 Integration

- **F03:** Reuses `CameraConnection`, `RecorderDevice`, `RecorderChannel`, `DeviceCredential`, `DeviceCapabilitySnapshot`, `RecordingRetrievalTask`, `probe_rtsp_stream`, `OnvifClient`, and `RecorderAdapter` without modifying F03 endpoints or preview decoder limits.
- **F04:** Direct navigation from `Camera Health` to `Camera wall` preserving F04 stream caps (`max_active_preview_streams=4`) and keeping scheduled probe state explicitly distinct from live rendered preview frames.
- **F07:** Added `health_monitoring_summary` to `build_dashboard_analytics()` and appended `f09_probe_success_rate` & `f09_observed_outage_intervals` to `METRIC_DICTIONARY`. Preserves all F07 formulas, periods, authorization, and sparse-probe caveats (never reports point-in-time counts as continuous uptime %).

---

## 12. Focused & Full Backend Test Results

- **Focused F09 Backend Tests (`VERIFIED`):**
  - Command: `/home/sadickgalole/VIMAS/.venv/bin/python -m pytest /home/sadickgalole/VIMAS/backend/tests/test_f09_camera_health_monitoring.py -v --tb=short`
  - Result: **`5 passed, 3 warnings in 3.54s`**
- **Full Backend Regression Suite (`VERIFIED`):**
  - Command: `/home/sadickgalole/VIMAS/.venv/bin/python -m pytest /home/sadickgalole/VIMAS/backend/tests/ -v --tb=short`
  - Result: **`143 passed, 1 skipped, 24 warnings in 74.34s`** (+5 F09 tests, 0 failures; single skip is pre-existing optional live-weights test).

---

## 13. Frontend Typecheck, Production Build & Unit Tests

- **TypeScript Typecheck (`VERIFIED`):** `npm --prefix /home/sadickgalole/VIMAS/frontend run typecheck` → exit `0` (`0` errors).
- **Vite Production Build (`VERIFIED`):** `npm --prefix /home/sadickgalole/VIMAS/frontend run build` → exit `0`, `1,607` modules transformed in `7.57s` (`index-XQ2jNGKf.js 668.57 kB | gzip: 172.72 kB`, `index-CrAry913.css 179.39 kB | gzip: 30.56 kB`).
- **Frontend Unit Tests (`VERIFIED`):** 6 suites (`wallEngine`, `zoneGeometry`, `searchHelpers`, `reportHelpers`, `trackHelpers`, `healthHelpers`) → **`20 passed, 0 failed in 1,850.77 ms`**.

---

## 14. Live PostgreSQL Verification & Historical Data Integrity

Executed against live local PostgreSQL (`127.0.0.1:5432`) after `alembic upgrade head` (`VERIFIED`):
- **`alembic_version`:** `['f19c8e3a7b42']` (single head confirmed).
- **New F09 Tables Verified Present:** `device_health_states`, `device_health_observations`, `device_health_incidents`.
- **Historical Data Intact (0 rows lost/mutated):** `video_analysis_jobs: 11`, `detections: 44,427`, `object_tracks: 80`, `track_observations: 995`, `events: 19`, `event_tracks: 77`, `evidence_assets: 43`.
- **Live Read-Only Query Timings (current live DB with 0 registered cameras):**
  - `get_health_summary`: `87.16 ms`
  - `list_device_health`: `8.87 ms`
  - `build_dashboard_analytics` (F07 + F09 over `44,427` detections): `121.99 ms`

---

## 15. Performance Benchmarks & Methodology

Measured on target CPU-only Fedora host (**Intel Core i5-6300U, 2 physical / 4 logical cores, ~15 GiB RAM, no GPU**) using an isolated 50-camera SQLite fixture (`200` persisted observations, `3` simulated slow/timeout cameras + `47` fast cameras, `max_concurrency=2`):

| Operation | Workload | Latency | SQL Queries | Peak Python Memory (`tracemalloc`) |
| --- | --- | --- | --- | --- |
| `get_health_summary` (cold / warm) | `50` registered cameras | `108.79 ms` / `14.09 ms` | `8` | `1,072.1 KiB` |
| `list_device_health` (`limit=25`) | `25` of `50` cameras | `17.33 ms` | `8` | — |
| `get_device_health_detail` | `1` camera (`4` obs) | `29.16 ms` | `11` | — |
| `get_device_health_history` | `1` camera (`limit=50`) | `6.05 ms` | `3` | — |
| `HealthMonitorWorker.run_single_cycle` | `50` cameras (`3` timed-out, `max_concurrency=2`) | `802.82 ms` (`0` deferred, `0` errors) | — | `574.1 KiB` |
| `HealthMonitorWorker.stop()` | Thread join + `flock` lease release | `0.21 ms` | — | — |

**Estimated Steady-State DB Write Volume (Defaults: `120s` probe interval, `1800s` heartbeat persist, `30d` retention):**
- `device_health_states`: 1 row per device, updated in-place (`720` updates/day/device).
- `device_health_observations`: `48` heartbeat inserts/day/healthy device (15× fewer inserts than polling every 120s) + transition/error rows; capped at ~`1,440` steady-state rows/device over `30` days via `prune_expired_health_observations()`.
- `device_health_incidents`: `0` writes/day while healthy; `1` deduplicated row per sustained outage.

---

## 16. Hardware Verification Status

- **Physical IP Camera RTSP Probe:** `NOT_HARDWARE_VERIFIED` (no physical IP camera connected in this environment; verified via deterministic mocked F03 probe adapters).
- **Physical ONVIF Device Inspection:** `NOT_HARDWARE_VERIFIED`.
- **Physical NVR/DVR Profile G Recording Search:** `NOT_HARDWARE_VERIFIED`.

---

## 17. Known Limitations, Deferred Work & Setup Instructions

### Known Limitations & Deferred Work
1. **No External Alert Channels:** Email, SMS, WhatsApp, and webhook notifications are intentionally excluded until an authorized external notification channel is configured and approved; in-app incident history and summary badges are provided.
2. **Sparse-Probe Sampling Limitation:** Periodic `120s` probes detect sustained outages and endpoint unavailability, not brief sub-minute frame drops or real-time bitrate degradation.
3. **Interactive Browser Walkthrough:** `NOT_VERIFIED` — start backend & frontend locally to visually verify `Camera health` in light/dark themes.

### Setup & Verification Commands
```bash
# Apply migrations (already applied to live PostgreSQL at f19c8e3a7b42)
cd /home/sadickgalole/VIMAS/backend && /home/sadickgalole/VIMAS/.venv/bin/alembic upgrade head

# Focused F09 tests & full backend regression suite
/home/sadickgalole/VIMAS/.venv/bin/python -m pytest /home/sadickgalole/VIMAS/backend/tests/test_f09_camera_health_monitoring.py -v
/home/sadickgalole/VIMAS/.venv/bin/python -m pytest /home/sadickgalole/VIMAS/backend/tests/ -v --tb=short

# Frontend typecheck, build, and all 20 unit tests
npm --prefix /home/sadickgalole/VIMAS/frontend run typecheck
npm --prefix /home/sadickgalole/VIMAS/frontend run build
node --test --experimental-strip-types /home/sadickgalole/VIMAS/frontend/tests/*.test.ts
```
