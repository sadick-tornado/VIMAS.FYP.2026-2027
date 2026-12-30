# VIMAS Phase F06 — Intelligent Event Search & Evidence Retrieval Handover Report

**Date:** 2026-12-14  
**Repository:** `/home/sadickgalole/VIMAS`  
**Alembic Head Revision:** `e82a6f14b903` (down revision: `d41e7b209f18`)  
**Host Hardware:** Intel Core i5-6300U (2 physical cores / 4 logical threads, ~15 GiB RAM, CPU-only, Fedora Linux)

---

## 1. Executive Summary

F06 — **Intelligent Event Search & Evidence Retrieval** delivers an integrated, authorization-safe, database-grounded search and evidence-retrieval system built directly on the existing VIMAS F01–F05 architecture.

Operators can now:
1. Search persisted F02/F05 events using **structured filters** (site, area, zone, F05 analytics region, camera, date/time range with timezone, event type, F05 rule type, object class, severity, review/provenance/lifecycle status, source type, evidence presence, and safe parameterized text matching).
2. Query using a **natural-language search box** powered by a deterministic, constrained intent/slot parser (`deterministic_v1`) that outputs only a validated `SearchFilterSpec` — never SQL, code, or uncontrolled actions — while explicitly disclosing ambiguities and refusing unsupported attributes (such as clothing colour, license plates, or facial identity).
3. Inspect full **event provenance and evidence** (F01 hierarchy, F02 detections/tracks/append-only reviews, F05 region configuration version, exact timestamp + `timestamp_quality`, and honest playable video/snapshot/unavailable states with video seek to `start_timestamp_s`) and return to preserved search & pagination state.
4. Export bounded (`<= 1,000` rows), authorized, CSV-formula-safe search result summaries.

---

## 2. Preflight Findings (F06.0)

Before modifying any code, the F06.0 preflight audit inspected Git state, F01–F05 models/migrations/APIs/UI, indexes, and RBAC:
- Confirmed single Alembic head `d41e7b209f18` and intact historical F02 data (`11` jobs, `44,427` detections, `80` tracks, `995` track observations, `19` events, `43` evidence assets).
- Confirmed no local LLM was integrated in VIMAS, establishing the deterministic constrained parser + `SearchQueryParser` protocol design.
- Identified four concrete gaps addressed by F06:
  1. Private `VideoAnalysisJob` ownership isolation needed enforcement across search, detail, CSV export, and legacy `/api/events/{id}/evidence/{kind}`.
  2. `events` lacked a direct indexed `analytics_region_id` FK and composite `(camera_inventory_id, occurred_at)`, `(event_type, occurred_at)`, `(effective_review_status, occurred_at)`, and `(object_class)` indexes.
  3. Evidence serializers did not distinguish playable video vs snapshot preview vs missing-on-disk vs unavailable metadata-only assets.
  4. `ModelConfig` class taxonomy helper `list_supported_model_classes()` referenced `.format` instead of `.model_format` (fixed cleanly during F06 testing).

---

## 3. Architecture & Reuse Decisions

- **One Source of Truth:** Zero duplicate event, detection, track, evidence, camera, zone, or recording tables were created. F06 queries canonical F02 `Event`, `Detection`, `ObjectTrack`, `EventDetection`, `EventTrack`, `EvidenceAsset`, `ReviewRecord`, `MediaSource`, F01 `Site`/`SiteArea`/`SiteZone`/`CameraInventory`, and F05 `CameraAnalyticsRegion` directly.
- **No External Search Infrastructure:** No Elasticsearch, vector database, message broker, or background worker was added.
- **No AI Inference During Search:** Zero video decoding or YOLO/ONNX inference runs during search or evidence inspection.
- **Clean Parser Boundary:** `SearchQueryParser` protocol in `backend/app/services/search/parser.py` allows a vetted local LLM to be plugged in later while keeping all SQL construction exclusively inside `backend/app/services/search/service.py`.

---

## 4. Schema & Migration Changes

- **Migration:** `backend/migrations/versions/0010_f06_event_search_indexes.py`
  - `revision = "e82a6f14b903"`
  - `down_revision = "d41e7b209f18"`
  - Reversible `upgrade()` / `downgrade()` verified on isolated SQLite (`upgrade -> downgrade -> upgrade`).
- **Model change (`backend/app/database/models.py`):**
  - Added nullable indexed `Event.analytics_region_id` (`ForeignKey("camera_analytics_regions.id", ondelete="SET NULL")`).
  - Populated automatically by `persist_derived_analytics_events()` in `backend/app/services/analytics/service.py`.
- **Indexes added on `events`:**
  - `ix_events_analytics_region_id` (`analytics_region_id`)
  - `ix_events_object_class` (`object_class`)
  - `ix_events_camera_inv_occurred` (`camera_inventory_id, occurred_at`)
  - `ix_events_type_occurred` (`event_type, occurred_at`)
  - `ix_events_review_occurred` (`effective_review_status, occurred_at`)

---

## 5. API Routes & Request/Response Examples

Registered in `backend/app/main.py` from `backend/app/api/routes/search.py` (all read-only, authenticated via `current_user`):

| Endpoint | Purpose |
|---|---|
| `GET /api/search/meta` | Real active sites, areas, zones, F05 regions, cameras, model classes, event/rule/source types, severities, and NL examples. |
| `POST /api/search/parse` | Parse natural language + `timezone_name` into a `ParsedQueryProposal` (`intent`, `ready_to_execute`, `filters`, `interpretation`, `ambiguities`, `unsupported_concepts`, `unresolved_terms`). |
| `POST /api/search/events` | Execute validated `StructuredSearchRequest` (`filters`, `sort`, `limit <= 100`, `offset`) with AND semantics, zero duplicates, and batched enrichment. |
| `GET /api/search/events/{event_id}` | Authorized F02/F05 event detail with honest `primary_evidence` availability/seek metadata and F05 region provenance. |
| `POST /api/search/export.csv` | Bounded (`<= 1,000` rows), formula-safe CSV export with `Content-Disposition: attachment` and `X-VIMAS-Export-Rows`. |

**Example `POST /api/search/parse` request:**
```json
{
  "query_text": "Show smoke events from the warehouse cameras yesterday",
  "timezone_name": "UTC",
  "reference_time": "2026-12-14T10:00:00+00:00"
}
```
**Example response excerpt:**
```json
{
  "parser_provider": "deterministic_v1",
  "intent": "search_events",
  "ready_to_execute": true,
  "interpretation": "Searching events matching: Object class: smoke · Site: Central Warehouse (WH-01) · Date: 2026-12-13 (UTC)",
  "filters": {
    "site_id": "<warehouse-site-id>",
    "object_classes": ["smoke"],
    "from_time": "2026-12-13T00:00:00Z",
    "to_time": "2026-12-13T23:59:59.999999Z",
    "timezone_name": "UTC"
  },
  "ambiguities": [],
  "unsupported_concepts": []
}
```

---

## 6. Structured Search Semantics & Supported Filters

- **AND semantics** across all active filters in `SearchFilterSpec`:
  - `site_id`, `area_id`, `zone_id`, `analytics_region_id`, `camera_id`, `source_id`, `job_id`, `source_type`
  - `event_types`, `f05_rule_types` (`occupancy`, `entry`, `exit`, `line_crossing`, `dwell`), `object_classes` (matches `Event.object_class` OR `EXISTS` linked `EventDetection`/`Detection`)
  - `severities`, `provenance_statuses` (`MODEL_PROPOSED`, `HUMAN_VERIFIED`, `HUMAN_REJECTED`, `UNCERTAIN`), `review_statuses`, `lifecycle_statuses`
  - `from_time`, `to_time` (resolved in validated IANA `timezone_name`, converted to UTC; rejects reversed ranges and ranges `> 366` days with `422`)
  - `has_evidence` (`true`/`false`), `text_query` (escaped parameterized `ILIKE` on `title`/`explanation`/`object_class`)
- **Zero Duplicate Rows:** Detection and source-type joins use SQL `EXISTS` subqueries so events with hundreds of detections never duplicate in result pages or totals.
- **Deterministic Sorting:** Default `occurred_at_desc` (`occurred_at DESC, id ASC`), plus `occurred_at_asc` and `severity_desc`.

---

## 7. Natural-Language Grammar, Examples, Ambiguity Handling & Limitations

Implemented in `backend/app/services/search/parser.py` (`DeterministicSearchParser`):
- **Supported Grammar Verified in Tests:**
  - `"Show smoke events from the warehouse cameras yesterday"`
  - `"Find people entering the restricted zone this morning"`
  - `"Show events where a vehicle crossed the north gate line"`
  - `"Find unreviewed fire events from Camera 3 during the last seven days"`
  - `"Show all events at Site A between 09:00 and 11:00 on 12 December"`
- **Timezone-Aware Dates:** `today`, `yesterday`, `this morning/afternoon/evening/tonight`, `last/past N hours/days/weeks` (digits or English number words), `YYYY-MM-DD`, `12 December` / `Dec 12`, and `between HH:MM and HH:MM`.
- **Explicit Uncertainty & Ambiguity:** Vague time terms (`recently`, `a while ago`), clock windows without a date, unknown cameras (`Camera 99`), or multiple matching sites/cameras/zones return `intent = "clarification_required"`, `ready_to_execute = false`, and candidate choices for one-click disambiguation.
- **Explicit Unsupported Attribute Refusal:** Clothing/appearance (`red shirt`, `wearing`), license plates (`ANPR`/`LPR`), facial/personal identity, vehicle make/colour, demographic attributes, physical speed (`km/h`), SQL/prompt injection, and write/PTZ commands return `intent = "unsupported_request"` and `ready_to_execute = false` without silently downgrading to a generic object-class search.

---

## 8. Authorization & Privacy Enforcement

- **Read-Only Search:** Search endpoints never mutate events, trigger reviews, move PTZ cameras, or start NVR recording retrieval.
- **Private Job Ownership Isolation:** Non-admin users are restricted at the SQL layer to `Event.job_id IS NULL OR Event.job_id IN (owned VideoAnalysisJob IDs)` across `POST /api/search/events`, `GET /api/search/events/{id}` (`403`), `POST /api/search/export.csv`, and tightened `GET /api/events/{id}/evidence/{kind}` (`403`). Explicitly querying another user's `job_id` returns `0` results (no existence leak via counts).
- **Zero Secret / Path Leakage:** Responses and CSV exports never contain RTSP URLs, vault secrets, credentials, or host filesystem paths.
- **CSV Formula Injection Escaping:** Cells starting with `=`, `+`, `-`, `@`, `\t`, or `\r` are prefixed with `'` via `escape_csv_cell()`.

---

## 9. Event Detail & Evidence Playback Behavior

- `GET /api/search/events/{event_id}` reuses `get_event_detail_enriched()` and checks real managed-root file presence via `resolve_managed_file()`.
- Honest `primary_evidence.mode` values:
  - `PLAYABLE_VIDEO`: Renders `<video controls>` using authenticated `/api/observations/evidence/{id}/content` (or legacy clip endpoint), seeks automatically on `loadedmetadata` to `seek_timestamp_s`, provides a manual "Seek to event start" button, and displays `timestamp_quality` + rational PTS/timebase.
  - `IMAGE_PREVIEW`: Renders authenticated snapshot image preview with explicit notice that no video clip is attached.
  - `MISSING_ON_DISK`: Explicitly states the referenced evidence file is missing from managed storage and sets `content_url = null`.
  - `UNAVAILABLE`: Displays a truthful metadata-only unavailable panel with zero fake player or misleading live badge.
- Returning from Event Detail preserves the exact active search query, filters, sort order, and pagination offset.

---

## 10. Frontend Components & Navigation

- **New files:**
  - `frontend/src/services/searchHelpers.ts`
  - `frontend/tests/searchHelpers.test.ts`
  - `frontend/src/views/EventSearch.tsx`
- **Updated files:**
  - `frontend/src/services/api.ts` (typed F06 methods & response interfaces)
  - `frontend/src/components/ui.tsx` (added `PageKey: 'search'` → `Event search` sidebar item & topbar label)
  - `frontend/src/App.tsx` (rendered `<EventSearch user={user} onNavigate={navigate} />`)
  - `frontend/src/styles.css` (responsive light/dark `.f06-*` styles)

---

## 11. Database Indexes & Query-Plan Evidence

Verified live on PostgreSQL (`events` table, 25 total indexes including all 5 new F06 indexes):
- `ix_events_analytics_region_id`
- `ix_events_object_class`
- `ix_events_camera_inv_occurred`
- `ix_events_type_occurred`
- `ix_events_review_occurred`

Observed PostgreSQL `EXPLAIN` on current 19-row live table:
```text
Limit (cost=4.25..4.25 rows=1 width=98)
  -> Sort (cost=4.25..4.25 rows=1 width=98) [Sort Key: occurred_at DESC, id]
       -> Seq Scan on events (cost=0.00..4.24 rows=1 width=98) [Filter: ((event_type)::text = 'smoke_temporal'::text)]
```
On a 19-row table PostgreSQL's planner intentionally chooses a 1-page Seq Scan (cheaper than index lookup); as `events` grows into thousands of rows, the composite B-tree indexes `(event_type, occurred_at)`, `(camera_inventory_id, occurred_at)`, and `(effective_review_status, occurred_at)` serve range+sort queries directly without full scans.

---

## 12. Backend Tests

- **File:** `backend/tests/test_f06_event_search.py`
- **Command:** `/home/sadickgalole/VIMAS/.venv/bin/python -m pytest /home/sadickgalole/VIMAS/backend/tests/test_f06_event_search.py -v --tb=short`
- **Result:** **`4 passed, 0 failed, 3 warnings`** (`5.71s`).
- Covers: structured AND semantics, multi-detection zero-duplicate guarantee, timezone boundaries (`Africa/Nairobi` UTC+3), reversed/excessive range `422`, sorting & pagination, SQL injection parameterization, private-job isolation (`403` + zero count leak), honest evidence availability states, CSV formula escaping, all 5 NL reference examples, ambiguity & unsupported attribute refusal, prompt-injection refusal, SQL query count guard (`<= 16`), and reversible Alembic `0010` upgrade/downgrade/upgrade.

---

## 13. Frontend Tests, Typecheck & Build

- **Typecheck:** `npm --prefix /home/sadickgalole/VIMAS/frontend run typecheck` → **PASSED (`0` errors)**.
- **Production Build:** `npm --prefix /home/sadickgalole/VIMAS/frontend run build` → **PASSED (`1,601` modules transformed in `5.82s`)**, `dist/assets/index-BLTwE0zd.js` (`583.92 kB`, gzip `154.16 kB`), `dist/assets/index-sXojKA4s.css` (`165.11 kB`, gzip `28.67 kB`).
- **Frontend Unit Tests:** `node --test --experimental-strip-types frontend/tests/wallEngine.test.ts frontend/tests/zoneGeometry.test.ts frontend/tests/searchHelpers.test.ts` → **`11 passed, 0 failed`** (`707.3 ms`: `5/5` F04 + `3/3` F05 + `3/3` F06).

---

## 14. Full Regression Results

- **Command:** `/home/sadickgalole/VIMAS/.venv/bin/python -m pytest /home/sadickgalole/VIMAS/backend/tests/ -v --tb=short`
- **Result:** **`131 passed, 1 skipped, 21 warnings`** (`52.28s`).
- Pre-existing skipped test: `test_phase5_ai_tooling.py::test_real_fire_smoke_model_loads_and_runs_with_general_model`. Zero regressions across F01, F02, F03, F04, F05, Phase 5B–5F, dual-monitoring, or core tests.

---

## 15. Live PostgreSQL Migration & Head Verification

- **Upgrade command:** `cd /home/sadickgalole/VIMAS/backend && /home/sadickgalole/VIMAS/.venv/bin/alembic upgrade head && /home/sadickgalole/VIMAS/.venv/bin/alembic current`
- **Observed output:** `Running upgrade d41e7b209f18 -> e82a6f14b903` → single head **`e82a6f14b903 (head)`**.
- Live `events` table inspected via SQLAlchemy: `analytics_region_id` column and all 5 F06 indexes confirmed present.

---

## 16. Historical Data Integrity Checks

Read-only counts verified on live PostgreSQL immediately after migration `0010`:
- `video_analysis_jobs`: **`11`** (unchanged)
- `detections`: **`44,427`** (unchanged)
- `object_tracks`: **`80`** (unchanged)
- `track_observations`: **`995`** (unchanged)
- `events`: **`19`** (unchanged)
- `evidence_assets`: **`43`** (unchanged)

---

## 17. Resource & Performance Measurements

Measured on host Intel Core i5-6300U (CPU-only, Fedora Linux):

| Benchmark Scenario | Dataset | Cold Latency | Warm Latency | SQL Queries / Page | Peak Python Heap (`tracemalloc`) |
|---|---|---:|---:|---:|---:|
| Synthetic broad page (25 rows, event #0 has 200 linked detections) | 1,000 events, 200 dets | `97.18 ms` | `7.97 ms` | `11` | `737.8 KiB` |
| Synthetic filtered (`site` + `analytics_region` + `object_class` + 2-day range) | 1,000 events (`241` matching) | `53.97 ms` | `12.91 ms` | `10` | `245.2 KiB` |
| Synthetic empty result (`nonexistent_class`) | 1,000 events (`0` matching) | `20.11 ms` | `6.60 ms` | `2` | `98.7 KiB` |
| Deterministic NL Parser (`200` iterations average, independent of DB search) | Active sites/cams/regions/classes | — | **`3.013 ms`** | — | Bounded |
| Live PostgreSQL read-only search (all historical events + disk evidence check) | `19` live events | `217.77 ms` | — | Bounded | Bounded |

---

## 18. Manual Browser Walkthrough Checklist & Status

No interactive Chrome browser session was attached in this environment; therefore all interactive UI items are honestly marked **`NOT_VERIFIED`** until executed by the operator:

1. Open **Event search** from the left navigation sidebar — **`NOT_VERIFIED`**
2. Search by camera and date range in structured filters — **`NOT_VERIFIED`**
3. Search for a known fire/smoke event — **`NOT_VERIFIED`**
4. Search for an F05 zone-entry or line-crossing event — **`NOT_VERIFIED`**
5. Apply and remove individual filter chips and click Clear all — **`NOT_VERIFIED`**
6. Run `"Show smoke events from the warehouse cameras yesterday"` and inspect parsed interpretation — **`NOT_VERIFIED`**
7. Run `"Show fire events recently"` and confirm clarification prompt — **`NOT_VERIFIED`**
8. Run `"Find a person wearing a red shirt yesterday"` and confirm unsupported-attribute refusal — **`NOT_VERIFIED`**
9. Click **Inspect & evidence** on a result — **`NOT_VERIFIED`**
10. Verify playable video seeks to `start_timestamp_s` with `timestamp_quality` displayed — **`NOT_VERIFIED`**
11. Open an event with no playable evidence and confirm truthful unavailable state — **`NOT_VERIFIED`**
12. Test with two non-admin operator accounts to verify private-job isolation — **`NOT_VERIFIED`** (automated backend test **VERIFIED**)
13. Click **Return to search results** and verify filters & page offset are preserved — **`NOT_VERIFIED`**
14. Toggle light/dark theme and test keyboard Tab/Enter navigation — **`NOT_VERIFIED`**

---

## 19. Hardware & Evidence Limitations

- Physical IP camera / RTSP / ONVIF / NVR / PTZ hardware remains **`NOT_HARDWARE_VERIFIED`**.
- Events produced by live monitoring without an attached clip file show `IMAGE_PREVIEW` (snapshot only) or `UNAVAILABLE` (metadata-only); F06 never invents a video player or triggers automatic NVR retrieval.
- Exact video seek precision in HTML5 `<video>` depends on browser keyframe seeking of the underlying MP4 container; F06 displays the exact F02 `start_timestamp_s`, rational PTS/timebase, and `timestamp_quality` alongside the player.

---

## 20. Known Issues & Future Recommendations

1. **Optional Future Local LLM Provider:** Implement the `SearchQueryParser` protocol in `backend/app/services/search/parser.py` only when a local LLM runtime is deployed and benchmarked; keep all output strictly constrained to `SearchFilterSpec` Pydantic validation.
2. **Full-Text Search Index at Scale:** For deployments exceeding `100,000+` events, consider adding a PostgreSQL `tsvector` GIN index on `(title, explanation)` for fast keyword search.
3. **Bilingual EN/SW Grammar Extension — COMPLETED (Post-F06 Upgrade):** Deterministic Swahili synonym tables (`moto`, `moshi`, `mtu`/`watu`, `gari`/`magari`, `kuingia`, `kutoka`, `kuvuka mstari`, `jana`, `leo`, `asubuhi hii`, Swahili months, review states, severities), Kiswahili clarification prompts, Kiswahili safety/unsupported-attribute refusals, `Accept-Language` header handling, and `supported_nl_examples_sw` are now live in `backend/app/services/search/parser.py`, `backend/app/api/routes/search.py`, and `frontend/src/views/EventSearch.tsx`. Verified by `backend/tests/test_swahili_search_parser.py` and `frontend/tests/i18n.test.ts`. See [`docs/BILINGUAL_I18N_AND_SWAHILI_SEARCH.md`](BILINGUAL_I18N_AND_SWAHILI_SEARCH.md).
4. **Code-Splitting Frontend Bundle:** Lazy-loading views via `React.lazy()` can reduce initial bundle size in a future frontend polish pass.
