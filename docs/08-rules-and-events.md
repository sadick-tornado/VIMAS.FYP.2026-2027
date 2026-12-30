# Rules, Spatial Zones, Canonical Events, Reviews & Incident Cases

VIMAS pairs real-time detection rules with a canonical observation pipeline (**F02**), visual camera-relative polygon and virtual-line analytics (**F05**), bilingual natural-language event search (**F06**), operational reporting (**F07**), track intelligence (**F08**), and operator case management (**F10**).

---

## 1. Visual Spatial Zones & Virtual Lines (F05)

While legacy text-based zones/rules remain supported (`/api/zones`, `/api/rules`), spatial monitoring is centered on **Zone & Motion Intelligence** (`ZoneAnalytics.tsx`, `/api/analytics/...`):

- **Interactive Visual Canvas Editor:** Operators draw camera-relative normalized polygons (`[0, 1]` coordinates) and directional virtual lines directly over a real camera or video reference frame—with aspect-ratio-safe letterboxing math (`zoneGeometry.ts`), self-intersection validation, vertex nudging, and direction-arrow reversal.
- **Supported Spatial Analytics:**
  1. **Zone Occupancy:** Count of currently active tracked objects inside a polygon.
  2. **Zone Entry & Exit:** Track transitions across polygon boundaries.
  3. **Virtual Line Crossing:** Directional movement across a configured line segment.
  4. **Dwell Time:** Tracked objects remaining inside a region beyond a configured duration threshold.
  5. **Distinct-Track Counts:** Counts grounded in distinct F02 `ObjectTrack` IDs—never raw frame detection totals.
- **Explicit Status Transparency:** The UI distinguishes **Configured**, **Enabled**, **Receiving observations**, **Evaluating**, **Stale / No current observations**, and **Unavailable / Unsupported** (e.g., if timestamp quality or target classes cannot support a dwell calculation).

See [F05 Zone & Motion Intelligence Handover](F05_ZONE_AND_MOTION_INTELLIGENCE_HANDOVER.md).

---

## 2. Monitoring Rules & Schedules

Rules (`/api/rules`, `services/rules/engine.py`) evaluate real detections against:
- Target model class names (strictly restricted to classes actually emitted by active models)
- Camera and polygon/zone bindings
- Minimum confidence and cooldown deduplication windows
- Daily IANA timezone schedules (`timezone`, `days` where Monday=`0`, `start_time`, `end_time`, including overnight intervals)
- Pairwise image-space proximity (`conditions.class_a`, `conditions.class_b`, normalized `distance_threshold`)—explicitly labeled as image-relative, never physical distance in meters without calibration.

---

## 3. Canonical Observations, Events, Evidence & Human Reviews (F02)

All live monitoring alerts and offline video analysis outputs map into the canonical **F02** data foundation (`/api/observations/...`, `/api/events/...`):

- **Traceable Chain:** `MediaSource` -> `ModelSnapshot` (immutable config) -> `Detection` -> `ObjectTrack` & `TrackObservation` (source-scoped track IDs, never claimed as real-world identities) -> `Event` (`EventDetection`, `EventTrack`) -> `EvidenceAsset` (original video, annotated output, JPEG snapshot, pre/post clip, export) -> append-only `ReviewRecord`.
- **Strict Provenance Distinction:**
  - `MODEL_PROPOSED` — Automated candidate alert produced by AI/rules (never presented as confirmed truth).
  - `HUMAN_VERIFIED` — Confirmed by an authorized operator.
  - `HUMAN_REJECTED` — Dismissed / marked false alarm by an authorized operator.
  - `UNCERTAIN` — Flagged for follow-up review.
- **Timestamp Provenance:** Preserves rational PTS/timebase and explicit `timestamp_quality` flags so approximate frame timings are never disguised as authoritative container PTS.
- **Standardized Export:** Canonical JSON export uses `schema_id: "vimas.f02.observations.v1"` (`schema_version: "1.0.0"`), alongside Phase 5F video-validation JSON exports.

See [F02 Unified Detection, Event & Evidence Foundation](F02_UNIFIED_DETECTION_EVENT_EVIDENCE.md).

---

## 4. Bilingual Search, Reporting & Incident Cases (F06 / F07 / F10)

- **F06 Event Search (`EventSearch.tsx`, `/api/search/...`):** Filter events by site, area, zone, camera, time range, event type, severity, class, review status, region, or natural-language queries in **English (`en`)** or **Kiswahili (`sw`)** (e.g., `"Show smoke events from the warehouse cameras yesterday"` or `"Onyesha matukio ya moshi jana"`). Opens directly into playable evidence with seek-to-timestamp and review history.
- **F07 Operational Reporting (`ReportsAnalytics.tsx`, `/api/reports/...`):** Generates daily, weekly, monthly, and custom-range dashboards and bounded CSV exports with explicit metric denominators and provenance breakdowns.
- **F10 Incident & Case Management (`Cases.tsx`, `/api/cases/...`):** Group one or more eligible F02 events or F09 camera-health incidents into an accountable operator case (`OPEN` -> `TRIAGED` / `IN_PROGRESS` -> `ESCALATED` -> `RESOLVED` / `CLOSED`) with assignment, acknowledgement, notes, optimistic concurrency, and immutable audit trails—without ever altering original F02 source facts.

See [F06 Search Handover](F06_INTELLIGENT_EVENT_SEARCH_AND_EVIDENCE_RETRIEVAL_HANDOVER.md), [F07 Reporting Handover](F07_OPERATIONAL_ANALYTICS_AND_REPORTING_HANDOVER.md), and [F10 Incident & Case Management Handover](F10_INCIDENT_AND_CASE_MANAGEMENT_HANDOVER.md).
