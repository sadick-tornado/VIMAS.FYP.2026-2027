# 09 — Universal Topbar Search Specification (Near-Term Post-Audit Capability)

> [!IMPORTANT]
> **DEFERRED EXECUTION GATE — DO NOT IMPLEMENT YET:**
> Universal Search is classified as a **Near-Term Product Capability (Stage 3 / Category B)**, **NOT** an immediate code change. Implementation may start **ONLY AFTER** all remaining audit remediation findings (`36/70` open at commit `5eca0ea`, especially database integrity `DB-001`/`003`/`005`, privacy `PRV-002`/`003`, AI/model validity `AI-001`–`008`, and UI accessibility `UX-001`–`004`) are verified closed. Universal Search must **never** outrank unresolved security, authorization, or data-integrity work.

| Metadata | Value |
|---|---|
| **Document ID** | `09_UNIVERSAL_SEARCH_SPECIFICATION.md` |
| **Authoring Date** | `2026-12-30` |
| **Priority & Stage** | **Stage 3 (Near-Term Post-Audit)** — Task IDs `VIMAS-SEARCH-001` through `VIMAS-SEARCH-004` |
| **Verified Current Search Endpoints (`5eca0ea`)** | F06 `backend/app/api/routes/search.py` (events/evidence), F08 `routes/tracks.py` (tracks), F11 `routes/vehicles.py` (plates/sightings) — no unified cross-module global search exists today |

---

## 1. Current Search Capability Analysis

Inspecting commit `5eca0ea` confirms that VIMAS currently provides **module-siloed search endpoints** rather than a unified global discovery experience:
- **F06 Event Search (`routes/search.py`):** Structured filters + natural-language query parser over `Event` / `Observation` / `EvidenceAsset`, already protected by `tenancy.py` and private-job ownership filters (`SEC-002`, `SEC-003`).
- **F08 Track Search (`routes/tracks.py`):** Queries `Track` & `TrackObservation` within authorised sources.
- **F11 Vehicle Search (`routes/vehicles.py`):** Queries `VehicleSighting` and `VehicleTrack` with viewer license-plate masking (`PRV-001`).
- **No Global Entry Point:** Operators looking for a specific camera (`CAM-GATE-01`), site (`Mwenge Depot`), zone (`Loading Bay`), case (`INC-2026-0041`), health incident, analysis job, or plate must manually navigate through the sidebar to the correct module first.

---

## 2. Authorised Searchable Entities (Strictly Existing Models Only)

Universal Search MUST query **only entities that actually exist in `backend/app/database/models.py`** and are explicitly permitted for the authenticated actor's role and site memberships:

| Entity Group | Backing Table(s) | Searchable Attributes | Required Role / Authorization Boundary | Deep-Link Destination |
|---|---|---|---|---|
| **Sites** | `sites` | `name`, `code`, `location`, `site_type` | `user_site_memberships` (or `admin`) | `/sites?siteId={id}` |
| **Areas & Zones** | `site_areas`, `zones` | `name`, `area_type`, `zone_type`, parent site name | Authorised `site_id` only | `/sites?siteId={site_id}&zoneId={id}` |
| **Cameras & Recorders** | `camera_inventory`, `recorder_devices` | `name`, `camera_code`, `model`, `location_label` (**NEVER** RTSP credentials/secrets) | Authorised `site_id` only | `/cameras?cameraId={id}` |
| **Camera Health Incidents** | `device_health_incidents`, `device_health_states` | `incident_code`, `severity`, `current_state`, camera name | Authorised `site_id` only | `/health?incidentId={id}` |
| **Events** | `events` | `id`, `event_type`, `label`, `summary`, camera/zone name | Authorised `site_id` + private-job owner gate | `/events?eventId={id}` |
| **Evidence Assets** | `evidence_assets` | `id`, `asset_kind`, `integrity_status`, parent event label (**NEVER** raw filesystem paths) | Authorised parent event/job/site only | `/events?eventId={event_id}&evidenceId={id}` |
| **Video Analysis Jobs** | `video_analysis_jobs` | `id`, `original_filename`, `status`, `summary` | **Strict private-job owner isolation (`user_id == actor.id` unless admin)** (`SEC-002`/`003`) | `/analysis?jobId={id}` |
| **Object Tracks** | `tracks` | `id`, `primary_label`, source/camera label | Authorised `site_id` + private-job owner gate | `/tracks?trackId={id}` |
| **Vehicle Sightings (F11)** | `vehicle_sightings` | Normalised plate text, vehicle class (**viewer role receives masked plate display; plate prefix search restricted per `PRV-001`**) | Authorised `site_id` + private-job gate + `PRV-001` masking policy | `/vehicles?sightingId={id}` |
| **Incident Cases (F10)** | `incident_cases` | `case_number`, `title`, `status`, `severity`, `category` | Authorised `site_id` + case visibility policy (**private notes excluded unless creator/admin**) | `/cases?caseId={id}` |
| **Saved Reports (F07)** | `report_exports` / report history (when persisted) | `title`, `report_type`, `time_window` | Authorised `site_id` + admin-only report exclusions | `/analytics?reportId={id}` |

---

## 3. UX Interaction Specification & 10-State Machine

### 3.1 Visual & Accessibility Design
- **Trigger:** Persistent search input button in the VIMAS application topbar (`Ctrl+K` / `Cmd+K` or `/` shortcut when not typing in a form field, plus pointer/touch click).
- **Overlay Presentation:** Centered command-palette modal (`max-width: 720px`) above a controlled scrim (`rgba(10, 14, 24, 0.55)`) with `backdrop-filter: blur(6px)` (respecting `prefers-reduced-transparency` and `prefers-reduced-motion` by falling back to a clean opaque dim overlay without jarring zoom animations).
- **Grouped Results:** Maximum **5 top matches per entity group** in instant preview (overall cap `<= 25` items) with highlighted matched substrings (rendered strictly as safe React text spans — **zero `dangerouslySetInnerHTML`**), entity badges, relative timestamps, and a **"View all results (`Enter` / full page)"** action linking to `/search?q=...`.
- **Keyboard & Screen-Reader Contract (WCAG 2.2 AA):**
  - `role="dialog"` + `aria-modal="true"` + focus trap inside overlay while open.
  - Input implements ARIA `role="combobox"`, `aria-expanded`, `aria-controls`, `aria-activedescendant`.
  - `ArrowDown` / `ArrowUp` traverse grouped results; `Tab` cycles quick entity filter chips (`All`, `Cameras`, `Events`, `Vehicles`, `Cases`, `Jobs`); `Enter` activates focused item (or opens Complete Results if none highlighted); `Escape` closes overlay and restores focus to the topbar trigger.
  - Live region (`aria-live="polite"`) announces result counts, loading, empty state, and errors without interrupting typing.

### 3.2 Explicit 10-State Machine

```mermaid
stateDiagram-v2
    [*] --> Closed
    Closed --> OpenEmpty: "Click topbar / Ctrl+K"
    OpenEmpty --> Closed: "Escape / Backdrop click"
    OpenEmpty --> Typing: "User enters characters"
    Typing --> OpenEmpty: "Input cleared"
    Typing --> Loading: "Debounce elapsed (200ms) & len >= 2"
    Loading --> Typing: "New keystroke cancels in-flight AbortController"
    Loading --> SuggestionsAvailable: "200 OK (all permitted groups succeeded)"
    Loading --> PartialResults: "200 OK (partial=true; >=1 group timed out)"
    Loading --> NoMatches: "200 OK (total_returned == 0)"
    Loading --> Error: "Network / 5xx / 429 error"
    SuggestionsAvailable --> Typing: "User edits query"
    SuggestionsAvailable --> CompleteResults: "Click View All / Submit query"
    SuggestionsAvailable --> SelectedNavigating: "Click item / Enter on active row"
    PartialResults --> Typing: "User edits query"
    PartialResults --> SelectedNavigating: "Click item / Enter on active row"
    NoMatches --> Typing: "User edits query / clicks suggestion"
    Error --> Loading: "User clicks Retry"
    CompleteResults --> SelectedNavigating: "Select paginated result"
    SelectedNavigating --> Closed: "Route mounted & record resolved"
    SelectedNavigating --> Error: "Target became 403/404 since suggestion"
```

---

## 4. Architecture, Component Data Flow & Indexing Strategy

```mermaid
flowchart LR
    subgraph FE ["Frontend React SPA [PROPOSED — STAGE 3]"]
        TB["Topbar Search Trigger\n(Ctrl+K / Click)"]
        OV["UniversalSearchModal\n(10-State Machine + Focus Trap\n+ 200ms Debounce + AbortController\n+ Monotonic seqId Guard)"]
        NAV["Deep-Link Router\n(Handles 403/404 Stale Record Banner)"]
    end

    subgraph API ["Backend FastAPI [PROPOSED — STAGE 3]"]
        EP["GET /api/universal-search/suggest\nGET /api/universal-search/results\n(JWT Auth + Rate Limit + Query Validation)"]
        POL["Authorization Scope Resolver\n(Reuses tenancy.py + authorization.py\n+ Private-Job Owner Predicate\n+ PRV-001 Plate Masking Policy)"]
        PLAN["Bounded Entity Query Planner\n(Per-Entity 300ms Statement Timeout,\nHard LIMIT 5 Preview / Paginated Full,\nPartial-Failure Isolation)"]
    end

    subgraph DB ["PostgreSQL 18.3 [EXISTING BASE + PROPOSED INDEXES]"]
        PG[("pg_trgm GIN Indexes +\ntsvector Full-Text Indexes\non Permitted Columns Only\n(ZERO Cross-Tenant Leakage)")]
    end

    TB --> OV
    OV -->|"Cancellable GET + q + scopes"| EP
    EP --> POL
    POL --> PLAN
    PLAN -->|"Parameterised SQL + Inline ACL WHERE"| PG
    PG -->|"Scoped Rows + Rank Scores"| PLAN
    PLAN -->|"Grouped JSON (No Leaked Counts)"| OV
    OV --> NAV
```

### 4.1 Search Backend Technology Comparison

| Approach | ACL / Permission Safety | Operational Footprint | Typo / Fuzzy Matching | Index Sync Lag | Recommendation |
|---|---|---|---|---|---|
| **Option A — PostgreSQL 18.3 Native (`pg_trgm` GIN + `tsvector` FTS + Inline SQL Tenancy Predicates)** | **HIGHEST** — exact same transaction, row ownership, `user_site_memberships`, and private-job SQL predicates as primary endpoints (`0` ACL drift) | **ZERO new services** — works identically on single-machine desktop AND regional server | **Strong** (`word_similarity` / `%` trigram + prefix `ILIKE` + FTS stemming; optional `"Did you mean"` dictionary from authorised terms only) | **0 ms** (strictly transactional) | **RECOMMENDED PRIMARY IMPLEMENTATION** |
| **Option B — Meilisearch** | Moderate-High Risk (requires mirroring every user/site/private-job ACL change into search filter attributes; stale sync leaks records) | Extra Rust daemon + disk footprint on desktop installs | Excellent out-of-the-box | Asynchronous (eventual consistency risk) | Rejected for single-node/desktop; reconsider only if single regional DB exceeds 50M searchable documents |
| **Option C — OpenSearch / Elasticsearch** | Moderate-High Risk (ACL sync complexity) | **Very Heavy** (2–4 GB+ JVM RAM minimum; incompatible with desktop/small-server footprint) | Excellent | Asynchronous | **REJECTED** for VIMAS |

---

## 5. Strict Security & Anti-Leakage Rules

1. **Zero Existence or Count Leakage:** Every SQL subquery executes with the caller's exact `tenancy.py` & `authorization.py` WHERE clauses **before** `COUNT(*)` or `LIMIT`. A viewer with access to Site A must receive `0` results and `0` counts when searching for a camera, job filename, or plate belonging exclusively to Site B or another user's private video-analysis job.
2. **Viewer Plate Masking Consistency (`PRV-001`):** For `viewer` accounts without unmasked plate permission, Universal Search must **never** return unmasked registration plates in titles, subtitles, highlight snippets, or spelling suggestions, and must **never** enable character-by-character blind plate oracle probing against restricted plates.
3. **Zero Sensitive Field Indexing:** Never index or return `encrypted_credentials`, RTSP URLs with credentials, `file_path` host filesystem paths (`SEC-016`), `password_hash`, `session_token`, private incident notes of other users, or raw SQL error details.
4. **Spelling / Fuzzy Suggestion Safety:** Any "Did you mean" suggestion must be computed **solely from the actor's authorised vocabulary** (never leaking another tenant's site name, case title, or plate number as a spelling suggestion!).
5. **Query Safety & DoS Protection:** Strict query length cap (`2 <= len(q) <= 120`), parameterised SQLAlchemy bindings only (zero string concatenation), per-user rate limit (e.g., `60 req/min` on `/suggest`), and bounded statement timeout (`<= 300 ms` per entity provider so one slow table triggers `partial: true` rather than hanging the UI).

---

## 6. Testing Strategy & Acceptance Criteria (`VIMAS-SEARCH-*`)

| Test Category | Required Automated Verification |
|---|---|
| **Authorization & Isolation Regression** | Multi-user PostgreSQL test matrix (`admin`, `operator` Site A, `operator` Site B, `viewer` Site A) verifying zero cross-site, zero cross-user private-job, zero private-note, and zero unmasked-plate leakage across `/suggest`, `/results`, counts, and fuzzy suggestions. |
| **Stale-Record & Revocation Handling** | Test where a user receives a search suggestion for Job X / Site Y, then loses access or record is archived before click -> UI shows clear permission/unavailable notice instead of crashing or exposing cached data. |
| **Concurrency & Cancellation (Frontend)** | Vitest/RTL test firing rapid keystrokes (`"c"` -> `"ca"` -> `"cam"`) confirming earlier `AbortController` requests are aborted and an out-of-order slow response cannot overwrite newer suggestions. |
| **Performance Gate (PG 18.3)** | `EXPLAIN (ANALYZE, BUFFERS)` confirming index-backed scans (no full sequential scans on `events`/`detections`/`tracks`/`vehicle_sightings`) with `/suggest` p95 `<= 150 ms` on 100k+ seeded rows. |
| **Accessibility Gate** | Automated axe-core + keyboard-only E2E walkthrough (`Ctrl+K`, `ArrowDown`, `Enter`, `Escape`, focus restoration, screen-reader ARIA attributes). |
