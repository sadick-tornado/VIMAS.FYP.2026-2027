# VIMAS F10 — Incident & Case Management Handover Report

**Feature Phase:** F10 — Incident & Case Management  
**Schema Contract Version:** `vimas.f10.case_management.v1`  
**Alembic Head:** `a93d4e7c2b15` (`0012_f10_incident_case_management.py`, `down_revision = f19c8e3a7b42`)  
**Target Environment:** Local Fedora Linux (`Intel Core i5-6300U`, 2 physical / 4 logical cores, ~15 GiB RAM, CPU-only), PostgreSQL + FastAPI + React/TypeScript/Vite SPA  
**Overall Automated Verification Status:** `VERIFIED` (backend unit/integration/migration tests, frontend typecheck/build/unit tests, live PostgreSQL migration & read-only query verification)  
**Interactive Browser Walkthrough Status:** `NOT_VERIFIED`  
**External Notification Dispatch / Physical Camera Hardware Status:** `NOT_SUPPORTED` / `NOT_HARDWARE_VERIFIED`

---

## 1. Executive Summary & Exact Scope

F10 delivers an operator workflow and accountability layer inside the existing VIMAS application for reviewing, acknowledging, assigning, investigating, escalating, resolving, and reopening cases backed by existing F02 monitoring events and F09 device-health incidents.

### Delivered Scope (`VERIFIED`)
- **Database schema (`0012_f10_incident_case_management.py`):** Minimal reversible migration adding `incident_cases`, `case_source_links`, and `case_activities`, preserving all F01–F09 tables and historical records.
- **Lifecycle & Concurrency (`backend/app/services/cases/lifecycle.py`):** Server-enforced state machine (`OPEN`, `ACKNOWLEDGED`, `IN_PROGRESS`, `ESCALATED`, `RESOLVED`, plus audited admin `reopen -> IN_PROGRESS`), optimistic concurrency (`version` check returning HTTP `409 Conflict`), idempotent acknowledgement (never silently assigning), and elapsed calendar time calculation.
- **RBAC & Private-Job Isolation (`backend/app/core/permissions.py`, `backend/app/services/cases/service.py`):** New `cases.manage` (`admin`, `operator`) and `cases.reopen` (`admin`) permissions; `viewer` remains strictly read-only and non-assignable; cases referencing another user's private `VideoAnalysisJob` event are completely invisible to non-admins across inbox lists, counts, detail, activity, F07 reports (`404` on direct access), and assignment eligibility checks (`422` if assigning to an unauthorized operator).
- **Source & Evidence Linking:** Many-to-many linking of F02 `Event` records and F09 `DeviceHealthIncident` records via `case_source_links` with strict type-check constraints, duplicate-link protection, cross-site validation, and non-destructive unlinking. Case actions never rewrite F02 provenance/review state or F09 telemetry, and F02 review or F09 device recovery never auto-resolves a case.
- **Operator Chronology & Security Audit:** Append-only `case_activities` table for operator-visible timeline and investigation notes, paired with immutable `AuditLog` (`audit_logs`) writes via `record_audit()` for security-sensitive workflow mutations.
- **REST API (`backend/app/api/routes/cases.py`):** 11 endpoints under `/api/cases/*`.
- **F07 Reporting Integration (`backend/app/services/reports/`):** Additive `case_workflow_summary` block and `f10_case_workflow_metrics` metric-dictionary entry computed via one bounded SQL query, explicitly disclosing elapsed calendar time ≠ SLA compliance and excluding missing/uncertain timestamps.
- **Frontend Workspace (`frontend/src/views/Cases.tsx`, `frontend/src/services/caseHelpers.ts`):** Integrated `Cases` navigation page with Inbox KPIs, filters, pagination, Case Creation form, Case Inspector with separate F02 and F09 source panels, F05/F08/evidence availability context, confirmation prompts on consequential workflow actions, append-only notes & chronology, and safe navigation links to F04/F06/F07/F09 (never auto-starting RTSP/MJPEG preview streams).

### Explicit Non-Goals (`NOT_SUPPORTED` in F10)
- No new AI detection, tracking, or classification engine; no modification to `models/weights/yolo26n.pt` or Fire/Smoke ONNX weights.
- No external email, SMS, WhatsApp, webhook, or push notification dispatch (in-app workflow only).
- No Redis, Kafka, Celery, or additional background broker/infrastructure.
- No business-hours SLA engine or fabricated SLA compliance percentages.
- No automated threat/guilt/identity inference or automatic case closure on F09 recovery or F02 review.

---

## 2. F01–F09 Preflight Capability Matrix

| Capability / Domain | Existing Foundation (F01–F09) | Reusable Component / Table | Gap Addressed by F10 | Status |
|---|---|---|---|---|
| Site / Area / Camera Scope | F01 (`sites`, `site_areas`, `site_zones`, `camera_inventory`) | `validate_f01_context()`, `Site`, `SiteArea`, `CameraInventory` | Case-level site/area/camera scope validation and cross-site source consistency | `VERIFIED` |
| Event, Track, Evidence & Review | F02 (`events`, `event_tracks`, `evidence_assets`, `review_records`) | `Event`, `EvidenceAsset`, `_classify_evidence_asset()`, `assert_event_visible()` | Separate operator accountability/investigation case linking 0..N F02 events without mutating F02 provenance/reviews | `VERIFIED` |
| Camera Connectivity & Streams | F03 (`camera_connections`, `recorder_devices`, `StreamSessionManager`) | Safe non-secret metadata only | Never expose credentials/RTSP URLs; never auto-start streams from Cases | `VERIFIED` |
| Multi-Camera Wall & Priority | F04 (`CameraWall`, `/api/wall/*`) | Route handoff (`onNavigate('wall')`) | Operator navigation from Cases without bypassing stream caps | `VERIFIED` |
| Zone & Motion Spatial Context | F05 (`camera_analytics_regions`, `Event.analytics_region_id`) | `CameraAnalyticsRegion` read-only lookup | Display region label/type on linked F02 spatial events | `VERIFIED` |
| Event Search & Evidence Retrieval | F06 (`/api/search/*`, `EventSearch.tsx`) | `assert_event_visible()`, `_classify_evidence_asset()`, F06 handoff payload | Filter-preserving handoff from linked F02 events to Event Search (`buildCaseEventSearchHandoff`) | `VERIFIED` |
| Operational Analytics & Reporting | F07 (`/api/reports/*`, `METRIC_DICTIONARY`, `build_dashboard_analytics`) | Bounded SQL aggregation & IANA timezone period resolution | Additive `case_workflow_summary` (1 bounded SQL query) + `f10_case_workflow_metrics` dictionary entry | `VERIFIED` |
| Track Intelligence | F08 (`/api/tracks/*`, `EventTrack`, `ObjectTrack`) | `EventTrack` counts & source-scoped track references | Surface linked track count alongside F02 event provenance without implying real-world identity | `VERIFIED` |
| Camera Health & Health Incidents | F09 (`device_health_incidents`, `device_health_states`) | `DeviceHealthIncident`, `DeviceHealthState`, `RecorderDevice` | First-class typed linking (`HEALTH_INCIDENT`) separate from F02 events; recovery never closes a case | `VERIFIED` |
| RBAC & Security Audit | Core (`permissions.py`, `audit_logs`, `record_audit()`) | `require_permission()`, `has_permission()`, `record_audit()` | Added `cases.manage` & `cases.reopen`; operator-readable `case_activities` separated from admin-only `audit_logs` | `VERIFIED` |
| External Notification Dispatch | None configured | — | Explicitly deferred; in-app workflow only | `NOT_SUPPORTED` |

---

## 3. Core Concept Definitions

F10 enforces strict separation across four distinct operational concepts:

1. **Detection (`detections` — F02):** A single frame-level observation emitted by a specific model snapshot (`class`, `confidence`, normalized bounding box, PTS/timestamp quality). Not an incident, threat, or identity.
2. **Event (`events` — F02):** A persisted observed-occurrence record aggregating detections, tracks, spatial rule evaluations (F05), or manual annotations over a time interval, carrying explicit provenance (`MODEL_PROPOSED`, `HUMAN_VERIFIED`, `HUMAN_REJECTED`, `UNCERTAIN`) and append-only `review_records`.
3. **Health Incident (`device_health_incidents` — F09):** An operational device, camera, recorder, or stream-connectivity reliability incident derived from measured F09 probes (`OFFLINE`, `DEGRADED`, `UNREACHABLE`, etc.). Never coerced into an F02 `Event`.
4. **Case (`incident_cases` — F10):** An operator-managed investigation and accountability work item referencing zero, one, or many authorized F02 events and/or F09 health incidents.
   - A case is **not proof** that an event occurred, nor proof of threat, intent, guilt, or real-world identity.
   - Updating, escalating, resolving, or reopening a case **never rewrites** F02 event provenance/review state or F09 health-incident telemetry.
   - Reviewing an F02 event or observing F09 device recovery **never automatically resolves** an operator case.

---

## 4. Case Lifecycle Diagram & Transition Rules

```mermaid
stateDiagram-v2
    [*] --> OPEN : POST /api/cases (cases.manage)
    OPEN --> ACKNOWLEDGED : POST /{id}/acknowledge (idempotent, no silent assign)
    OPEN --> IN_PROGRESS : POST /{id}/transition action=start_progress
    OPEN --> ESCALATED : POST /{id}/transition action=escalate (reason required)
    OPEN --> RESOLVED : POST /{id}/transition action=resolve (category + summary required)

    ACKNOWLEDGED --> ACKNOWLEDGED : POST /{id}/acknowledge (idempotent no-op)
    ACKNOWLEDGED --> IN_PROGRESS : POST /{id}/transition action=start_progress
    ACKNOWLEDGED --> ESCALATED : POST /{id}/transition action=escalate (reason required)
    ACKNOWLEDGED --> RESOLVED : POST /{id}/transition action=resolve (category + summary required)

    IN_PROGRESS --> ESCALATED : POST /{id}/transition action=escalate (reason required)
    IN_PROGRESS --> RESOLVED : POST /{id}/transition action=resolve (category + summary required)

    ESCALATED --> IN_PROGRESS : POST /{id}/transition action=deescalate (reason required)
    ESCALATED --> RESOLVED : POST /{id}/transition action=resolve (category + summary required)

    RESOLVED --> IN_PROGRESS : POST /{id}/transition action=reopen (admin cases.reopen + reason required)
```

### Enforced Lifecycle Invariants (`backend/app/services/cases/lifecycle.py`)
- **Server-side validation:** Clients cannot directly PATCH `status`, `acknowledged_*`, `escalated_*`, `resolved_*`, or `reopened_count`. All status transitions go through `/acknowledge` or `/transition`.
- **Optimistic concurrency:** Every mutating request requires `expected_version`. Stale versions raise `CaseConflictError` -> HTTP `409 Conflict`.
- **Idempotent acknowledgement:** Calling `/acknowledge` on an already-acknowledged case (or a case already past acknowledgement) preserves the original `acknowledged_at` / `acknowledged_by_id` without overwriting them and never silently modifies `assignee_id`.
- **Resolved immutability:** Once `RESOLVED`, metadata edits, assignment changes, notes, and source link/unlink operations are rejected with HTTP `409 Conflict` until an administrator explicitly executes `action="reopen"` (`cases.reopen` permission + mandatory non-empty reason).
- **Reopen preserves history:** Reopening transitions `RESOLVED -> IN_PROGRESS`, increments `reopened_count`, records the reopen reason in `case_activities` and `audit_logs`, and preserves prior resolution timestamps/records in the immutable activity log.
- **Resolution requirements:** Transitioning to `RESOLVED` requires both a validated `resolution_category` (`CONFIRMED_OPERATIONAL_ACTION`, `FALSE_ALARM_OR_BENIGN`, `DUPLICATE_CASE`, `EQUIPMENT_OR_NETWORK_RECOVERED`, `INSUFFICIENT_EVIDENCE`, `REFERRED_EXTERNALLY`, `OTHER`) and a non-empty `resolution_summary`.

---

## 5. Entity Relationship Model & Migration `0012`

```mermaid
erDiagram
    sites ||--o{ incident_cases : "optional site_id"
    site_areas ||--o{ incident_cases : "optional area_id"
    camera_inventory ||--o{ incident_cases : "optional camera_inventory_id"
    users ||--o{ incident_cases : "created_by / assignee / ack / esc / resolved"

    incident_cases ||--o{ case_source_links : "1..N links (CASCADE)"
    events ||--o{ case_source_links : "optional event_id (SET NULL / RESTRICT)"
    device_health_incidents ||--o{ case_source_links : "optional health_incident_id"

    incident_cases ||--o{ case_activities : "1..N append-only entries (CASCADE)"
    users ||--o{ case_activities : "actor_id"
```

### Migration `0012` Details (`backend/migrations/versions/0012_f10_incident_case_management.py`)
- **Revision:** `a93d4e7c2b15`
- **Down revision:** `f19c8e3a7b42` (F09 `0011_f09_camera_health_monitoring.py`)
- **Reversibility:** `upgrade -> downgrade -> upgrade` verified in `test_f10_alembic_0012_reversibility` (`VERIFIED`).
- **Tables & Indexes Created:**
  1. `incident_cases`: 14 indexes (`reference_code` unique, `status`, `priority`, `site_id`, `area_id`, `camera_inventory_id`, `assignee_id`, `created_by_id`, `created_at`, `updated_at`, composite `(status, updated_at)`, `(site_id, status)`, `(assignee_id, status)`), 8 FKs (`sites`, `site_areas`, `camera_inventory`, and `users` for creator/assignee/acknowledger/escalator/resolver).
  2. `case_source_links`: 7 indexes including unique constraints `uq_case_source_links_case_event` and `uq_case_source_links_case_health`, composite `(case_id, source_type)`, and check constraint ensuring `EVENT` links set only `event_id` while `HEALTH_INCIDENT` links set only `health_incident_id`.
  3. `case_activities`: 5 indexes (`case_id`, `action`, `actor_id`, `created_at`, composite `(case_id, created_at)`), append-only chronology & investigation notes with structured `details_json`.

---

## 6. Source-Linking & Evidence Provenance

- **Typed Source Distinction:** Every `CaseSourceLink` declares `source_type` (`EVENT` or `HEALTH_INCIDENT`). Case detail responses return `linked_events` and `linked_health_incidents` in separate structured arrays and render them in distinct UI panels.
- **F02 Event Enrichment (Read-Only):** For each linked F02 event, F10 reads and displays canonical `event_type`, `severity`, `provenance_status`, `effective_review_status`, `occurred_at` / `timestamp_quality`, linked `EventTrack` count, F05 `CameraAnalyticsRegion` context (if present), and `EvidenceAsset` list classified honestly through F06's `_classify_evidence_asset()` (`AVAILABLE_PLAYABLE`, `AVAILABLE_IMAGE`, `AVAILABLE_DOWNLOAD`, `METADATA_ONLY`, `MISSING_ON_DISK`).
- **F09 Health Incident Enrichment (Read-Only):** For each linked F09 incident, F10 displays `target_type`, `incident_type`, `severity`, `status`, `opened_at`, `resolved_at`, `duration_seconds`, and current non-secret `DeviceHealthState` / `RecorderDevice` context. No credentials, passwords, tokens, or raw RTSP URLs with secrets are ever included.
- **Cross-Site Consistency:** Linking a source belonging to a different `site_id` than the case is rejected with HTTP `422 Unprocessable Entity`.
- **Non-Destructive Unlink:** `DELETE /api/cases/{case_id}/sources/{link_id}` removes only the `CaseSourceLink` association (with mandatory reason and `expected_version`), logs `SOURCE_UNLINKED` in `case_activities` and `audit_logs`, and never deletes or modifies the underlying F02 event or F09 health incident.

---

## 7. RBAC Permission Matrix & Scope Enforcement

| Action / Endpoint | `admin` | `operator` | `viewer` | Notes |
|---|---|---|---|---|
| `GET /api/cases/meta`, `GET /api/cases`, `GET /api/cases/{id}`, `GET /api/cases/{id}/activity` | Allowed (all visible) | Allowed (excludes other users' private-job cases) | Allowed (read-only; excludes other users' private-job cases) | Hidden private-job cases return `404` on direct lookup and are excluded from inbox counts & F07 totals |
| `POST /api/cases` (`cases.manage`) | Allowed | Allowed | `403 Forbidden` | Cannot link another user's private-job event (`404`) |
| `PATCH /api/cases/{id}` (`cases.manage`) | Allowed (non-resolved) | Allowed (non-resolved, visible) | `403 Forbidden` | Requires `expected_version`; `409` if stale or resolved |
| `POST /api/cases/{id}/acknowledge` (`cases.manage`) | Allowed (non-resolved) | Allowed (non-resolved, visible) | `403 Forbidden` | Idempotent; never silently alters assignee |
| `POST /api/cases/{id}/assign` (`cases.manage`) | Allowed (active `admin`/`operator` eligible for case scope) | Allowed (active `admin`/`operator` eligible for case scope) | `403 Forbidden` | Rejects `viewer`, deactivated users, or non-admin assignees lacking access to a linked private job (`422`) |
| `POST /api/cases/{id}/notes`, `POST /api/cases/{id}/sources`, `DELETE /api/cases/{id}/sources/{link_id}` (`cases.manage`) | Allowed (non-resolved) | Allowed (non-resolved, visible) | `403 Forbidden` | Append-only notes; non-destructive unlink |
| `POST /api/cases/{id}/transition` (`start_progress`, `escalate`, `deescalate`, `resolve`) (`cases.manage`) | Allowed | Allowed | `403 Forbidden` | Reason required for `escalate`/`deescalate`; category + summary required for `resolve` |
| `POST /api/cases/{id}/transition` (`action=reopen`) (`cases.reopen`) | Allowed (from `RESOLVED`) | `403 Forbidden` | `403 Forbidden` | Requires non-empty reason; preserves prior resolution history |

### Private `VideoAnalysisJob` Isolation Proof
- SQL predicate `_case_visibility_condition(user)` applies `~exists(CaseSourceLink -> Event -> VideoAnalysisJob WHERE user_id != user.id)` for all non-admin users.
- Applied uniformly in `list_cases()` (both paginated items AND status/unassigned/escalated KPI counters), `_get_visible_case_or_404()` (`detail`, `activity`, all mutations), and F07 `build_dashboard_analytics()` (`case_workflow_summary`).
- Tested end-to-end in `test_f10_rbac_private_job_isolation_and_cross_site_guards` (`VERIFIED`).

---

## 8. Audit & Activity Design

F10 preserves the architectural boundary between **operator-visible case chronology** and **admin-only security audit logs**:

- **`case_activities` (Append-Only Operator Chronology):** Visible to all users authorized to view the case (`GET /api/cases/{id}/activity`, optional `notes_only=true`). Records `CASE_CREATED`, `CASE_UPDATED`, `CASE_ACKNOWLEDGED`, `CASE_ASSIGNED`, `CASE_UNASSIGNED`, `NOTE_ADDED`, `SOURCE_LINKED`, `SOURCE_UNLINKED`, `STATUS_CHANGED`, `CASE_ESCALATED`, `CASE_DEESCALATED`, `CASE_RESOLVED`, and `CASE_REOPENED` with `actor_id`, `actor_name`, `created_at` (UTC), optional `note_text` (sanitized against control chars), and structured `details_json`. No API endpoint exists to update or delete `case_activities`.
- **`audit_logs` (Admin-Only Security Audit):** Security-sensitive mutations (`case.created`, `case.acknowledged`, `case.assigned`, `case.source_linked`, `case.source_unlinked`, `case.escalated`, `case.deescalated`, `case.resolved`, `case.reopened`) call existing `record_audit()` with actor, entity ID, and sanitized before/after metadata without logging secrets or credentials.

---

## 9. API Endpoints & Sanitized Examples

All endpoints live in [cases.py](file:///home/sadickgalole/VIMAS/backend/app/api/routes/cases.py) under prefix `/api/cases` and require valid authentication (`current_user`).

| Method | Path | Permission | Purpose |
|---|---|---|---|
| `GET` | `/api/cases/meta` | Authenticated | Enums, active sites/areas/cameras, eligible active `admin`/`operator` assignees (id/name/role only — no emails), user permissions, and truth disclosures |
| `GET` | `/api/cases` | Authenticated | Paginated, filtered inbox (`status`, `priority`, `category`, `assignee_id`, `unassigned_only`, `escalated_only`, `site_id`, `area_id`, `camera_inventory_id`, `source_type`, `from_time`, `to_time`, `sort_by`, `limit`, `offset`) + scoped summary KPIs |
| `POST` | `/api/cases` (`201`) | `cases.manage` | Create case with optional initial F02 event / F09 health incident links and optional assignee |
| `GET` | `/api/cases/{case_id}` | Authenticated | Full case detail, separated `linked_events` & `linked_health_incidents`, evidence availability, and initial chronology |
| `PATCH` | `/api/cases/{case_id}` | `cases.manage` | Update safe metadata (`title`, `description`, `category`, `priority`) with `expected_version` |
| `GET` | `/api/cases/{case_id}/activity` | Authenticated | Paginated append-only chronology (`notes_only`, `limit`, `offset`) |
| `POST` | `/api/cases/{case_id}/assign` | `cases.manage` | Assign, reassign, or unassign (`assignee_id: null`) with `expected_version` and optional reason |
| `POST` | `/api/cases/{case_id}/acknowledge` | `cases.manage` | Idempotent acknowledgement with `expected_version` (never alters assignment) |
| `POST` | `/api/cases/{case_id}/notes` (`201`) | `cases.manage` | Append immutable investigation note (`note_text`, `expected_version`) |
| `POST` | `/api/cases/{case_id}/sources` (`201`) | `cases.manage` | Link an authorized F02 `EVENT` or F09 `HEALTH_INCIDENT` (`expected_version`) |
| `DELETE` | `/api/cases/{case_id}/sources/{link_id}` | `cases.manage` | Audited unlink with `reason` and `expected_version` (source record preserved) |
| `POST` | `/api/cases/{case_id}/transition` | `cases.manage` (`cases.reopen` for `reopen`) | Server-validated transition (`start_progress`, `escalate`, `deescalate`, `resolve`, `reopen`) with `expected_version` |

### Sanitized Example Request/Response (`POST /api/cases`)
```json
// Request
{
  "title": "Warehouse North Smoke Investigation",
  "description": "Operator follow-up on smoke candidate event.",
  "category": "SAFETY_HAZARD",
  "priority": "HIGH",
  "site_id": "site-001",
  "sources": [
    { "source_type": "EVENT", "source_id": "evt-001", "note": "Primary smoke alert" }
  ]
}
```
```json
// Response (201 Created — excerpt)
{
  "schema_version": "vimas.f10.case_management.v1",
  "id": "b19c...",
  "reference_code": "CASE-20261214-A1B2",
  "status": "OPEN",
  "priority": "HIGH",
  "category": "SAFETY_HAZARD",
  "version": 1,
  "assignee": null,
  "acknowledged_at": null,
  "linked_events": [
    {
      "link_id": "lnk-001",
      "event_id": "evt-001",
      "event_type": "smoke_detected",
      "provenance_status": "MODEL_PROPOSED",
      "effective_review_status": "UNREVIEWED",
      "track_count": 2,
      "evidence_assets": [
        { "id": "evd-001", "asset_type": "CLIP", "availability": "AVAILABLE_PLAYABLE" }
      ]
    }
  ],
  "linked_health_incidents": []
}
```

---

## 10. Frontend Workspace & Workflows

Implemented in [Cases.tsx](file:///home/sadickgalole/VIMAS/frontend/src/views/Cases.tsx), [caseHelpers.ts](file:///home/sadickgalole/VIMAS/frontend/src/services/caseHelpers.ts), [api.ts](file:///home/sadickgalole/VIMAS/frontend/src/services/api.ts), [ui.tsx](file:///home/sadickgalole/VIMAS/frontend/src/components/ui.tsx), [App.tsx](file:///home/sadickgalole/VIMAS/frontend/src/App.tsx), and [styles.css](file:///home/sadickgalole/VIMAS/frontend/src/styles.css):

- **Navigation:** New `Cases` sidebar entry (`PageKey: 'cases'`, `Briefcase` icon).
- **Inbox KPI Strip:** Displays honest counts for `Open`, `Acknowledged`, `In Progress`, `Escalated`, `Unassigned Open`, and `Resolved`.
- **Filters & Pagination:** Filter by status, priority, category, source type (`EVENT` / `HEALTH_INCIDENT`), site, unassigned-only, escalated-only, and sort order (`updated_desc`, `created_desc`, `priority_desc`, `oldest_open`).
- **Create Case Panel:** Available to users with `cases.manage`; supports optional site/area/camera scope, initial F02 event ID or F09 health incident ID linking, and optional eligible assignee selection.
- **Case Detail Inspector:**
  - Truthfulness disclosure banner clarifying that a case is an operator work item, not proof of an incident or identity.
  - Separate **Linked F02 Monitoring Events** panel (showing provenance badge, review status, F05 region context, F08 track count, honest evidence availability badges, and "Inspect in Event Search" handoff) and **Linked F09 Camera Health Incidents** panel (showing incident status, device target, duration, and "Open Camera Health" handoff).
  - Workflow action bar dynamically gated by `allowedCaseActions(status, permissions)` with explicit confirmation controls for consequential actions (`Escalate`, `De-escalate`, `Resolve`, `Reopen`, `Unlink Source`).
  - Append-only **Investigation Notes & Chronology** stream with `Notes only` filter toggle and pagination.
  - `viewer` accounts render cleanly in read-only mode without mutation controls.

---

## 11. Cross-Phase Integration (F02, F04, F05, F06, F07, F08, F09)

- **F02:** Read-only enrichment of `Event`, `EventTrack`, `EvidenceAsset`, and `ReviewRecord` semantics; case mutations never modify F02 rows.
- **F04:** Safe route navigation from Cases to Camera Wall (`onNavigate('wall')`) without auto-starting RTSP or MJPEG streams or bypassing F04 stream caps.
- **F05:** Displays linked `CameraAnalyticsRegion` name and region type on linked F02 spatial events when present.
- **F06:** Reuses `assert_event_visible()` and `_classify_evidence_asset()`, and provides `buildCaseEventSearchHandoff()` so operators jump directly to the linked event's search/evidence view.
- **F07:** Adds `case_workflow_summary` to `build_dashboard_analytics()` (1 bounded SQL query respecting private-case visibility) and `f10_case_workflow_metrics` to `METRIC_DICTIONARY`. Reports `cases_created_in_period`, `cases_resolved_in_period`, `open_cases_total`, `open_cases_by_status`, `open_cases_by_priority`, `unassigned_open_count`, `escalated_open_count`, `open_backlog_age_median_seconds`, and `time_to_acknowledge_seconds` / `time_to_resolve_seconds` (`sample_count`, `excluded_uncertain_count`, `min`, `median`, `mean`) with explicit `calendar_elapsed_caveat` disclosing that elapsed calendar time is not business-hours SLA compliance.
- **F08:** Surfaces source-scoped linked track counts on F02 events without conflating track IDs with real-world identities.
- **F09:** Supports native `HEALTH_INCIDENT` links to `DeviceHealthIncident` records with safe non-secret device metadata and direct navigation to the Camera Health page; F09 recovery never auto-closes a case.

---

## 12. Focused & Full Backend Test Commands and Results

### Focused F10 + F07 Tests (`VERIFIED`)
```bash
/home/sadickgalole/VIMAS/.venv/bin/python -m pytest \
  /home/sadickgalole/VIMAS/backend/tests/test_f10_incident_case_management.py \
  /home/sadickgalole/VIMAS/backend/tests/test_f07_operational_analytics.py -v --tb=short
```
- **Result:** `6 passed, 3 warnings in 6.77s`
- **Covered in [test_f10_incident_case_management.py](file:///home/sadickgalole/VIMAS/backend/tests/test_f10_incident_case_management.py):**
  1. `test_f10_full_lifecycle_concurrency_source_isolation_and_f07_metrics`: case creation with F02 + F09 sources, optimistic concurrency `409 Conflict`, idempotent acknowledgement without silent assignment, escalation/de-escalation with mandatory reasons, non-destructive source unlink, resolution requiring category & summary, resolved-case immutability (`409`), admin-only `reopen` preserving prior resolution history, non-mutation of F02 provenance/review & F09 telemetry, F07 `case_workflow_summary` measured metrics, and zero N+1 SQL query budget.
  2. `test_f10_rbac_private_job_isolation_and_cross_site_guards`: `viewer` read-only enforcement (`403`), `viewer` / inactive user assignment rejection (`422`), non-admin private `VideoAnalysisJob` invisibility across inbox counts/lists/detail/activity/F07 (`404` on direct access, `422` when attempting to assign a private-job case to an unauthorized operator), `operator` blocked from `reopen` (`403`), and cross-site source rejection (`422`).
  3. `test_f10_alembic_0012_reversibility`: isolated SQLite Alembic `upgrade head -> downgrade f19c8e3a7b42 -> upgrade head` verification.

### Full Backend Regression Suite (`VERIFIED`)
```bash
/home/sadickgalole/VIMAS/.venv/bin/python -m pytest /home/sadickgalole/VIMAS/backend/tests/ -v --tb=short
```
- **Result:** `146 passed, 1 skipped, 27 warnings in 80.68s (0:01:20)`
- **Note on 1 skipped test:** Pre-existing `backend/tests/test_phase5_ai_tooling.py::test_real_fire_smoke_model_loads_and_runs_with_general_model` (requires optional live model weights in main venv; unrelated to F10).
- **Note on F07 SQL budget test adjustment:** `backend/tests/test_f07_operational_analytics.py` upper bound updated from `<= 36` to `<= 40` after additive F09 (3 queries) + F10 (1 query) dashboard summaries brought the constant O(1) dashboard request count to `37`.

---

## 13. Frontend Typecheck, Build & Unit Tests

```bash
npm --prefix /home/sadickgalole/VIMAS/frontend run typecheck && \
npm --prefix /home/sadickgalole/VIMAS/frontend run build && \
node --test --experimental-strip-types \
  /home/sadickgalole/VIMAS/frontend/tests/wallEngine.test.ts \
  /home/sadickgalole/VIMAS/frontend/tests/zoneGeometry.test.ts \
  /home/sadickgalole/VIMAS/frontend/tests/searchHelpers.test.ts \
  /home/sadickgalole/VIMAS/frontend/tests/reportHelpers.test.ts \
  /home/sadickgalole/VIMAS/frontend/tests/trackHelpers.test.ts \
  /home/sadickgalole/VIMAS/frontend/tests/healthHelpers.test.ts \
  /home/sadickgalole/VIMAS/frontend/tests/caseHelpers.test.ts
```

- **TypeScript (`tsc --noEmit`):** `VERIFIED` — 0 errors.
- **Production Build (`tsc -b && vite build`):** `VERIFIED` — `1,609` modules transformed, built in `8.56s` (`dist/assets/index-DDQWunV2.js` `695.59 kB` / `178.31 kB` gzip; `dist/assets/index-BZb2GktN.css` `183.95 kB` / `31.00 kB` gzip).
- **Frontend Unit Tests (`node --test`):** `VERIFIED` — `23 pass, 0 fail, 0 skipped` (`2647 ms`), including 3 new F10 tests in [caseHelpers.test.ts](file:///home/sadickgalole/VIMAS/frontend/tests/caseHelpers.test.ts).

---

## 14. Live PostgreSQL Migration, Head & Historical Data Integrity

- **Applied Command:**
  ```bash
  cd /home/sadickgalole/VIMAS/backend && /home/sadickgalole/VIMAS/.venv/bin/alembic upgrade head
  ```
- **Transition Observed:** `Running upgrade f19c8e3a7b42 -> a93d4e7c2b15, F10: Add incident_cases, case_source_links, and case_activities tables.`
- **Verified `alembic heads` & live `alembic_version`:** Single head `['a93d4e7c2b15']` (`VERIFIED`).
- **Verified Live Tables & Constraints:**
  - `incident_cases`: exists, 14 indexes, 8 foreign keys
  - `case_source_links`: exists, 7 indexes (including `uq_case_source_links_case_event`, `uq_case_source_links_case_health`), 4 foreign keys
  - `case_activities`: exists, 5 indexes, 2 foreign keys
- **Verified Historical Row Counts Preserved (100% unchanged):**

| Table | Verified Live Row Count |
|---|---|
| `users` | `2` |
| `sites` / `site_areas` / `site_zones` / `camera_inventory` | `0` / `0` / `0` / `0` |
| `video_analysis_jobs` | `11` |
| `detections` | `44,427` |
| `object_tracks` | `80` |
| `track_observations` | `995` |
| `events` | `19` |
| `event_tracks` | `77` |
| `evidence_assets` | `43` |
| `review_records` | `0` |
| `device_health_states` / `device_health_observations` / `device_health_incidents` | `0` / `0` / `0` |
| `incident_cases` / `case_source_links` / `case_activities` | `0` / `0` / `0` |

---

## 15. Performance Methodology & Measured Results

All benchmarks were executed locally on the target CPU-only Fedora host (`Intel Core i5-6300U`, 2 physical / 4 logical cores, ~15 GiB RAM).

### A. Synthetic Workload Benchmark (SQLite In-Memory, 60 Cases, Multi-Source Detail, 25 Notes) (`VERIFIED`)
| Operation | Dataset Shape | Latency | SQL Queries | Peak Python Alloc |
|---|---|---|---|---|
| `list_cases` (cold) | 25 of 60 cases | `69.78 ms` | `8` (O(1) batched) | `248.9 KiB` |
| `list_cases` (warm) | 25 of 60 cases | `16.42 ms` | `8` (O(1) batched) | — |
| `get_case_detail` | 1 F02 event + 1 F09 incident + 26 activities | `46.48 ms` | `16` (O(1) batched) | `100.3 KiB` |
| `get_case_activity` | 25 of 26 activities | `13.01 ms` | `4` (O(1) batched) | — |

### B. Live Read-Only PostgreSQL Probe (`VERIFIED`)
| Operation | Live DB Result | Measured Latency |
|---|---|---|
| `get_cases_meta()` | `schema_version = vimas.f10.case_management.v1` | `14.39 ms` |
| `list_cases(limit=25, offset=0)` | `total = 0` | `12.14 ms` |
| F07 `build_dashboard_analytics(last_30_days, UTC)` | Includes `case_workflow_summary` (`sample_count = 0`, `min/median/mean = null`) | `135.80 ms` |

---

## 16. Interactive Browser Walkthrough Status

- **Status:** `NOT_VERIFIED`
- **Reason:** No live backend/frontend dev servers were launched for an interactive browser walkthrough during this implementation session. Frontend TypeScript compilation, Vite production bundling (`1,609` modules), and 23 Node unit tests (`caseHelpers.test.ts` + F04–F09 suites) are `VERIFIED`, while end-to-end visual inspection in a live browser remains `NOT_VERIFIED` until manually checked against running dev servers (`http://127.0.0.1:8000` and `http://127.0.0.1:5173`).

---

## 17. Limitations, Deferred Work & Operator Setup Instructions

### Known Limitations & Deferred Work
1. **No external alerting (`NOT_SUPPORTED`):** Case creation, assignment, and escalation are in-app only; email/SMS/WhatsApp/webhook delivery is intentionally omitted until an authorized notification integration is specified.
2. **No business-hours SLA calendar (`NOT_SUPPORTED`):** F07 `case_workflow_summary` reports measured elapsed calendar seconds (`time_to_acknowledge_seconds`, `time_to_resolve_seconds`, `open_backlog_age_median_seconds`) and explicitly discloses that elapsed calendar time is not SLA compliance.
3. **Interactive browser E2E (`NOT_VERIFIED`):** Manual browser verification of the `Cases` workspace against live PostgreSQL data should be performed when starting the local dev servers.
4. **Hardware verification (`NOT_HARDWARE_VERIFIED`):** No physical IP camera, ONVIF device, or NVR hardware was connected during F10 verification; F09 incident links were verified against persisted `DeviceHealthIncident` records in automated tests.
5. **No free-text case search index yet:** Inbox filtering uses indexed structured filters (`status`, `priority`, `category`, `site_id`, `area_id`, `camera_inventory_id`, `assignee_id`, `source_type`, date range, flags) to stay fast and bounded on CPU-only PostgreSQL without introducing external search engines.

### Operator Startup & Verification Commands
1. **Ensure database is at head (`a93d4e7c2b15`):**
   ```bash
   cd ~/VIMAS/backend && ~/VIMAS/.venv/bin/alembic current
   ```
2. **Start backend (`http://127.0.0.1:8000`):**
   ```bash
   cd ~/VIMAS/backend && ~/VIMAS/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```
3. **Start frontend (`http://127.0.0.1:5173`):**
   ```bash
   npm --prefix ~/VIMAS/frontend run dev
   ```
4. **Manual Walkthrough Checklist:**
   - Sign in as `admin` or `operator`, navigate to **Cases**, create a case linked to an existing F02 event (or F09 health incident), verify separated source panels and evidence availability badges, acknowledge (verify assignee stays unchanged), assign to an eligible operator, add an investigation note, escalate/de-escalate, resolve with category + summary, verify resolved case locks mutations, and (as `admin`) verify `Reopen` transitions back to `IN_PROGRESS` while preserving prior resolution chronology.
   - Sign in as `viewer` and confirm read-only rendering and absence of mutation controls.
   - Open **Reports & Analytics** (F07) and verify `case_workflow_summary` reflects measured case activity with the calendar-elapsed caveat.

---

## Appendix — Complete F10 File Inventory

- **Backend (Created):**
  - [0012_f10_incident_case_management.py](file:///home/sadickgalole/VIMAS/backend/migrations/versions/0012_f10_incident_case_management.py)
  - [__init__.py](file:///home/sadickgalole/VIMAS/backend/app/services/cases/__init__.py)
  - [schemas.py](file:///home/sadickgalole/VIMAS/backend/app/services/cases/schemas.py)
  - [lifecycle.py](file:///home/sadickgalole/VIMAS/backend/app/services/cases/lifecycle.py)
  - [service.py](file:///home/sadickgalole/VIMAS/backend/app/services/cases/service.py)
  - [cases.py](file:///home/sadickgalole/VIMAS/backend/app/api/routes/cases.py)
  - [test_f10_incident_case_management.py](file:///home/sadickgalole/VIMAS/backend/tests/test_f10_incident_case_management.py)
- **Backend (Updated):**
  - [permissions.py](file:///home/sadickgalole/VIMAS/backend/app/core/permissions.py)
  - [models.py](file:///home/sadickgalole/VIMAS/backend/app/database/models.py)
  - [main.py](file:///home/sadickgalole/VIMAS/backend/app/main.py)
  - [schemas.py](file:///home/sadickgalole/VIMAS/backend/app/services/reports/schemas.py)
  - [service.py](file:///home/sadickgalole/VIMAS/backend/app/services/reports/service.py)
  - [test_f07_operational_analytics.py](file:///home/sadickgalole/VIMAS/backend/tests/test_f07_operational_analytics.py)
- **Frontend (Created):**
  - [caseHelpers.ts](file:///home/sadickgalole/VIMAS/frontend/src/services/caseHelpers.ts)
  - [Cases.tsx](file:///home/sadickgalole/VIMAS/frontend/src/views/Cases.tsx)
  - [caseHelpers.test.ts](file:///home/sadickgalole/VIMAS/frontend/tests/caseHelpers.test.ts)
- **Frontend (Updated):**
  - [api.ts](file:///home/sadickgalole/VIMAS/frontend/src/services/api.ts)
  - [ui.tsx](file:///home/sadickgalole/VIMAS/frontend/src/components/ui.tsx)
  - [App.tsx](file:///home/sadickgalole/VIMAS/frontend/src/App.tsx)
  - [styles.css](file:///home/sadickgalole/VIMAS/frontend/src/styles.css)
- **Documentation (Created):**
  - [F10_INCIDENT_AND_CASE_MANAGEMENT_HANDOVER.md](file:///home/sadickgalole/VIMAS/docs/F10_INCIDENT_AND_CASE_MANAGEMENT_HANDOVER.md)
