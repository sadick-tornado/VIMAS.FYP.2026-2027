# VIMAS Complete Findings Register (Master Authoritative List)

> **Mandate Notice:** This register is the authoritative catalog of all **70** shortcomings, defects, security/privacy exposures, platform blockers, and assurance gaps discovered during the `2026-12-24` independent whole-system audit of VIMAS (`/home/sadickgalole/VIMAS`, commit `25f3a12` + 188 working-tree entries). Every finding adheres strictly to the Section 17 classification schema and contains **no remediation recommendations or fixes**.

---

## 1. Master Summary Table (All 70 Findings)

| # | Finding ID | Short Title | Severity | Evidence Status | Confidence | Defect Type | Primary Specialist Report |
|---:|---|---|---|---|---|---|---|
| 1 | `VIMAS-AUD-SEC-001` | Arbitrary managed-storage file read via `POST /api/observations/evidence` + `/content` | CRITICAL | CONFIRMED | High | Security weakness | `04_SECURITY`, `03_FEATURE` |
| 2 | `VIMAS-AUD-SEC-002` | Cross-user private analysis job event/evidence/review/export leakage & unauthorized mutation | CRITICAL | CONFIRMED | High | Security weakness | `04_SECURITY`, `03_FEATURE` |
| 3 | `VIMAS-AUD-SEC-003` | Deleting a private `VideoAnalysisJob` (`SET NULL`) silently declassifies retained records & crops | CRITICAL | CONFIRMED | High | Security weakness | `04_SECURITY`, `07_DATABASE` |
| 4 | `VIMAS-AUD-SEC-004` | Global `resolve_dns=False` SSRF/DNS-rebinding bypass, `is_test_source` override & legacy local file access | CRITICAL | CONFIRMED | High | Security weakness | `04_SECURITY`, `03_FEATURE` |
| 5 | `VIMAS-AUD-SEC-005` | PyTorch pickle deserialization (`weights_only=False`) executes before `expected_sha256` verification | CRITICAL | CONFIRMED | High | Security weakness | `04_SECURITY`, `06_AI` |
| 6 | `VIMAS-AUD-SEC-006` | Committed `.env.example` placeholder `APP_SECRET` bypasses production & F03 vault guards | CRITICAL | CONFIRMED | High | Security weakness | `04_SECURITY`, `08_DESKTOP` |
| 7 | `VIMAS-AUD-SEC-007` | Installed Vite `6.4.5` exposed to critical RCE CVE-2026-140097 with `0.0.0.0` host binding | CRITICAL | CONFIRMED | High | Architecture/dependency risk | `04_SECURITY`, `08_DESKTOP` |
| 8 | `VIMAS-AUD-SEC-008` | Installed Starlette `1.10.0` multipart DoS (CVE-2026-155725) & outdated `cryptography`/`torchvision` CVEs | HIGH | PARTIALLY CONFIRMED | High | Security weakness | `04_SECURITY` |
| 9 | `VIMAS-AUD-SEC-009` | Unauthenticated first-user auto-admin race, account enumeration & zero login rate limiting | HIGH | CONFIRMED | High | Security weakness | `04_SECURITY` |
| 10 | `VIMAS-AUD-SEC-010` | Stateless 12h custom HMAC tokens, no-op logout, `localStorage` & live `?token=` log leakage | HIGH | CONFIRMED | High | Security weakness | `04_SECURITY`, `10_FRONTEND` |
| 11 | `VIMAS-AUD-SEC-011` | Deactivated/deleted users retain access to `/api/ws` and live MJPEG stream endpoints | HIGH | CONFIRMED | High | Security weakness | `04_SECURITY`, `03_FEATURE` |
| 12 | `VIMAS-AUD-SEC-012` | Absent multi-site tenant isolation & `viewer` exposure of host/settings/path/camera telemetry | HIGH | CONFIRMED | High | Security weakness | `04_SECURITY`, `03_FEATURE` |
| 13 | `VIMAS-AUD-SEC-013` | Plaintext camera/NVR credentials in `ffmpeg`/`ffprobe` argv, unredacted errors & legacy Fernet downgrade | HIGH | CONFIRMED | High | Security weakness | `04_SECURITY`, `03_FEATURE` |
| 14 | `VIMAS-AUD-SEC-014` | CSV formula injection in F11 vehicle export and leading-whitespace/CR/LF bypass in F06/F07 CSVs | HIGH | CONFIRMED | High | Security weakness | `04_SECURITY`, `03_FEATURE` |
| 15 | `VIMAS-AUD-SEC-015` | Missing HTTP security headers, unauthenticated `/docs`/`/openapi.json`, `target="_blank"` & `0644` `.env` | MEDIUM | CONFIRMED | High | Security weakness | `04_SECURITY`, `10_FRONTEND` |
| 16 | `VIMAS-AUD-SEC-016` | Unescaped SQL `LIKE`, regex-only ONVIF XML guard, FFmpeg missing `-protocol_whitelist`, TLS PATCH skip & path leak | MEDIUM | POTENTIAL | Medium | Security weakness | `04_SECURITY`, `03_FEATURE` |
| 17 | `VIMAS-AUD-PRV-001` | Four independent backend bypasses of `viewer` license-plate masking (`vehicles.read_full`) | CRITICAL | CONFIRMED | High | Privacy/data-protection gap | `05_PRIVACY`, `03_FEATURE` |
| 18 | `VIMAS-AUD-PRV-002` | `RETENTION_DAYS` unimplemented for media/events; startup-only pruners & omitted `full_frame_evidence_id` | HIGH | CONFIRMED | High | Privacy/data-protection gap | `05_PRIVACY`, `07_DATABASE` |
| 19 | `VIMAS-AUD-PRV-003` | Absence of PDPA 2022 / GDPR / ICO governance artefacts, privacy masking & media encryption-at-rest | HIGH | PARTIALLY CONFIRMED | High | Compliance evidence gap | `05_PRIVACY` |
| 20 | `VIMAS-AUD-PRV-004` | Undisclosed external egress & telemetry (Google Fonts, Ultralytics sync, OpenVINO telemetry, GitHub fetches) | HIGH | CONFIRMED | High | Privacy/data-protection gap | `05_PRIVACY`, `06_AI` |
| 21 | `VIMAS-AUD-PRV-005` | Unaudited plate/watchlist/evidence reads, GET-side-effect log pruning, mutable audit logs & log flood | MEDIUM | CONFIRMED | High | Privacy/data-protection gap | `05_PRIVACY`, `04_SECURITY` |
| 22 | `VIMAS-AUD-PRV-006` | Case privacy declassification on source unlink, `viewer` internal note/staff access & unreviewed AI confirmation | MEDIUM | CONFIRMED | High | Privacy/data-protection gap | `05_PRIVACY`, `03_FEATURE` |
| 23 | `VIMAS-AUD-AI-001` | VehicleDINO INT8 postprocessing reads arbitrary DETR query index `arr[0, 0]` ignoring boxes/scores | CRITICAL | CONFIRMED | High | AI/model-validity weakness | `06_AI`, `03_FEATURE` |
| 24 | `VIMAS-AUD-AI-002` | Severe `fire_only` split collapse in `dfire_grouped` (`val=0`, `test=6`), negative skew & exact-dHash-only checks | CRITICAL | CONFIRMED | High | AI/model-validity weakness | `06_AI` |
| 25 | `VIMAS-AUD-AI-003` | Zero reproducible training logs, held-out accuracy metrics, or 60/60 ONNX parity artefacts; unexecuted Colab notebooks | CRITICAL | NOT VERIFIED | High | Test/verification gap | `06_AI`, `11_DOCS` |
| 26 | `VIMAS-AUD-AI-004` | Phase 5F temporal fire/smoke video validation unexecuted (`manifests/` & `test/` empty; stock YouTube clips) | CRITICAL | NOT VERIFIED | High | Test/verification gap | `06_AI`, `11_DOCS` |
| 27 | `VIMAS-AUD-AI-005` | Zero labelled Tanzanian ANPR/attribute/VehicleDINO accuracy evaluation; 0 African regions in FastPlateOCR | CRITICAL | NOT VERIFIED | High | AI/model-validity weakness | `06_AI`, `03_FEATURE` |
| 28 | `VIMAS-AUD-AI-006` | Silent AI worker/stage failure masquerades as "no detection" in live fire/smoke & F11 pipelines | HIGH | CONFIRMED | High | Safety/reliability weakness | `06_AI`, `05_PRIVACY` |
| 29 | `VIMAS-AUD-AI-007` | Unlabeled ONNX defaults to fire/smoke, end-to-end truncation, JPEG crop loss & inert `make_model_enabled` wiring | HIGH | CONFIRMED | High | AI/model-validity weakness | `06_AI` |
| 30 | `VIMAS-AUD-AI-008` | Tanzanian/EAC plate regex omissions, overlapping-vehicle plate misassociation & unsynced F11 review/watchlist | MEDIUM | CONFIRMED | High | AI/model-validity weakness | `06_AI`, `03_FEATURE` |
| 31 | `VIMAS-AUD-FNC-001` | `POST /api/monitoring/start` unconditionally crashes with `RuntimeError: no running event loop` | CRITICAL | CONFIRMED | High | Functional defect | `03_FEATURE`, `02_ARCH` |
| 32 | `VIMAS-AUD-FNC-002` | Undefined `logger` in `observations/service.py:2224-2230` crashes F02 ingestion on F05 events, rolling back all rows | CRITICAL | CONFIRMED | High | Functional defect | `03_FEATURE`, `02_ARCH` |
| 33 | `VIMAS-AUD-FNC-003` | System Settings UI (`Settings.tsx`) permanently non-functional (scalar filter vs nested API) & 4 dead setting groups | HIGH | CONFIRMED | High | Functional defect | `03_FEATURE`, `10_FRONTEND` |
| 34 | `VIMAS-AUD-FNC-004` | Broken F05 `event_type` filter (422), `bulk_import` crash on `SiteZone.code=None`, `seed_demo.py` crash & F01 archive gaps | HIGH | CONFIRMED | High | Functional defect | `03_FEATURE` |
| 35 | `VIMAS-AUD-FNC-005` | Legacy `RuleEngine` fails open on missing/disabled/deleted zones, self-matches proximity & clobbers line crossing | HIGH | CONFIRMED | High | Functional defect | `03_FEATURE` |
| 36 | `VIMAS-AUD-FNC-006` | F05 empty live frames freeze occupancy/report `STALE`, dead-band misses line crossings & unbounded engine memory | HIGH | CONFIRMED | High | Functional defect | `03_FEATURE`, `09_PERF` |
| 37 | `VIMAS-AUD-FNC-007` | F03 NVR search/retrieval ignores `start_time_utc`, lacks timeouts/recovery, leaks preview slots & misses PTZ shutdown stop | HIGH | CONFIRMED | High | Functional defect | `03_FEATURE`, `09_PERF` |
| 38 | `VIMAS-AUD-FNC-008` | F06 NVR `RETRIEVED_RECORDING` bug, Swahili clock collision, dropped time-of-day/UTC defaults & null `f05_rule_type` | HIGH | CONFIRMED | High | Functional defect | `03_FEATURE` |
| 39 | `VIMAS-AUD-FNC-009` | F07 15× biased `f09_probe_success_rate`, top-30 class/row truncations, hardcoded 360s stale & missing PDF endpoint | HIGH | CONFIRMED | High | Functional defect | `03_FEATURE` |
| 40 | `VIMAS-AUD-FNC-010` | F08 aspect-ratio distortion (1.78×), SQL `LIMIT` track starvation, O(N²·M²) CPU DoS & F11 capability contradiction | HIGH | CONFIRMED | High | Functional defect | `03_FEATURE`, `09_PERF` |
| 41 | `VIMAS-AUD-FNC-011` | F09 480s backoff>360s stale flip, broken hysteresis (`recovery>=3`), `ThreadPoolExecutor` block & no worker failover | HIGH | CONFIRMED | High | Functional defect | `03_FEATURE`, `09_PERF` |
| 42 | `VIMAS-AUD-FNC-012` | F10 non-atomic optimistic locking, reopen traps escalation, operator closes escalated cases & ghost links | HIGH | CONFIRMED | High | Functional defect | `03_FEATURE` |
| 43 | `VIMAS-AUD-DB-001` | 94.7% of live `evidence_assets` (392/414) lack SHA-256 hashes; zero hash verification on download | HIGH | CONFIRMED | High | Data-integrity/evidence weakness | `07_DATABASE`, `05_PRIVACY` |
| 44 | `VIMAS-AUD-DB-002` | 73 Alembic autogenerate schema diffs between `models.py` and migrations `0001`–`0013` (8 missing migration indexes, 4 missing ORM indexes) | HIGH | CONFIRMED | High | Data-integrity/evidence weakness | `07_DATABASE` |
| 45 | `VIMAS-AUD-DB-003` | Destructive `ON DELETE CASCADE` paths & split-transaction user deletion sever evidentiary provenance | HIGH | CONFIRMED | High | Data-integrity/evidence weakness | `07_DATABASE` |
| 46 | `VIMAS-AUD-DB-004` | 0 DB `CHECK` constraints, 64 non-`JSONB` columns, 5 missing FKs, 36 unindexed FKs, mixed-case live job state & SQLite FK off | MEDIUM | CONFIRMED | High | Data-integrity/evidence weakness | `07_DATABASE` |
| 47 | `VIMAS-AUD-DB-005` | Timestamp provenance distortions (`pts`-to-`dts` labeled `EXACT_PTS`, dropped packets, synthetic `occurred_at`, VFR drift) | MEDIUM | CONFIRMED | High | Data-integrity/evidence weakness | `07_DATABASE`, `03_FEATURE` |
| 48 | `VIMAS-AUD-DST-001` | Strictly browser-hosted Vite+FastAPI dev SPA: zero desktop shell, no static UI serving & hardcoded `API_BASE='/api'` | CRITICAL | CONFIRMED | High | Desktop/platform compatibility blocker | `08_DESKTOP`, `02_ARCH` |
| 49 | `VIMAS-AUD-DST-002` | Hardcoded `/home/sadickgalole/...` paths, 4 fragmented Python venvs (~2.85 GiB) & missing `PyYAML`/`numpy` declarations | CRITICAL | CONFIRMED | High | Distribution/release blocker | `08_DESKTOP`, `06_AI` |
| 50 | `VIMAS-AUD-DST-003` | Redistribution licensing blockers: placeholder `LICENSE`, AGPL-3.0 `ultralytics`/weights, GPLv3+ FFmpeg & CompCars lineage | CRITICAL | CONFIRMED | High | Distribution/release blocker | `08_DESKTOP`, `06_AI` |
| 51 | `VIMAS-AUD-DST-004` | Zero Linux desktop packaging (AppImage/deb/rpm/Flatpak), no XDG dirs, no glibc/ARM64 verification & root writes | CRITICAL | CONFIRMED | High | Desktop/platform compatibility blocker | `08_DESKTOP` |
| 52 | `VIMAS-AUD-DST-005` | Complete absence of macOS support/verification (no bundles, signing, notarization, entitlements, Apple Silicon or `Darwin` info) | CRITICAL | NOT VERIFIED | High | Desktop/platform compatibility blocker | `08_DESKTOP` |
| 53 | `VIMAS-AUD-DST-006` | Mandatory external PostgreSQL daemon without embedded lifecycle (`PG 16` vs `18.3`) & Unix `fcntl` crashing Windows | HIGH | CONFIRMED | High | Architecture/dependency risk | `08_DESKTOP`, `07_DATABASE` |
| 54 | `VIMAS-AUD-DST-007` | Zero release engineering: no CI/CD, Dockerfiles, Python lockfile, SBOM, signing, update channel & 1-commit dirty Git tree | HIGH | CONFIRMED | High | Distribution/release blocker | `08_DESKTOP`, `04_SECURITY` |
| 55 | `VIMAS-AUD-DST-008` | Fragile launcher lifecycle: serves Vite dev server, ignores `.env` `HOST`/`PORT`, blind PID kills & pre-bind DB mutation | HIGH | CONFIRMED | High | Operational/supportability gap | `08_DESKTOP`, `09_PERF` |
| 56 | `VIMAS-AUD-PRF-001` | CPU/RAM oversubscription on 2-core i5-6300U: duplicate AI workers, uncapped OpenVINO, sync vehicle lock & dual decoder pools | HIGH | PARTIALLY CONFIRMED | High | Performance/scalability weakness | `09_PERF`, `06_AI` |
| 57 | `VIMAS-AUD-PRF-002` | Un-timeouted IPC/FFmpeg calls, undrained `stderr=PIPE` deadlocks, IPC stream desync & zombie/FD leaks | HIGH | POTENTIAL | High | Safety/reliability weakness | `09_PERF`, `06_AI` |
| 58 | `VIMAS-AUD-PRF-003` | Live monitoring lacks camera reconnect, races model `unload()`, fabricates cached fire boxes & overwrites same-second files | HIGH | CONFIRMED | High | Safety/reliability weakness | `09_PERF`, `03_FEATURE` |
| 59 | `VIMAS-AUD-PRF-004` | Analysis queue hazards: 3 GB frame buffer, unbounded `_jobs` RAM, O(N²) DB writes, sync preview temp-file race & ignored concurrency | HIGH | CONFIRMED | High | Performance/scalability weakness | `09_PERF`, `03_FEATURE` |
| 60 | `VIMAS-AUD-PRF-005` | Misleading `/api/health` (200 on DB outage, `model_ready:false`), uncached subprocess DoS, `POST` audit amplification & live 500 error | MEDIUM | CONFIRMED | High | Operational/supportability gap | `09_PERF` |
| 61 | `VIMAS-AUD-PRF-006` | Zero combined multi-model throughput, multi-camera soak, thermal, large-DB scale, or backup/restore test evidence | MEDIUM | NOT VERIFIED | High | Test/verification gap | `09_PERF`, `12_TESTS` |
| 62 | `VIMAS-AUD-UX-001` | Whole-DOM `MutationObserver` Swahili translator; 21/22 views omit `useI18n`, 331+ untranslated strings, 35+ unlocalized dates & broken `/` | HIGH | CONFIRMED | High | Functional defect | `10_FRONTEND` |
| 63 | `VIMAS-AUD-UX-002` | WCAG 2.2 gaps: `Modal` lacks focus trap/restoration, 25+ clickable non-buttons, 23 `outline: none` & missing `aria-modal` | MEDIUM | CONFIRMED | High | Functional defect | `10_FRONTEND` |
| 64 | `VIMAS-AUD-UX-003` | SPA resilience & desktop UX: 0 Error Boundaries, no URL routing, no fetch timeout, 1.1 MB single chunk, shortcut conflicts & UI-only hiding | MEDIUM | CONFIRMED | High | Functional defect | `10_FRONTEND` |
| 65 | `VIMAS-AUD-UX-004` | Wrong env var `VIMAS_DEVICE_CREDENTIAL_KEY` in UI, leaked `Phase 5F`/`F02` JSX labels & 12 ungenerated visual assets | LOW | CONFIRMED | High | Documentation/claim mismatch | `10_FRONTEND`, `11_DOCS` |
| 66 | `VIMAS-AUD-DOC-001` | Pervasive doc-vs-code & internal contradictions across 44 docs (Windows/Node/Phase 5C-5F/F08/F10/WS/counts/HCI) | HIGH | CONFIRMED | High | Documentation/claim mismatch | `11_DOCS` |
| 67 | `VIMAS-AUD-DOC-002` | Systemic test blind spots: 0 PostgreSQL tests, 0 real AI/worker tests, 0 React/API/browser tests, missing security tests & `./data/` writes | CRITICAL | CONFIRMED | High | Test/verification gap | `12_TESTS` |
| 68 | `VIMAS-AUD-DOC-003` | Physical surveillance hardware (`NOT_HARDWARE_VERIFIED`), interactive F05–F11 browser workflows & clean-OS installs completely unverified | HIGH | NOT VERIFIED | High | Test/verification gap | `12_TESTS`, `15_LIMITS` |
| 69 | `VIMAS-AUD-INF-001` | Live PostgreSQL DB contains 0 physical cameras, sites, recorders, health records, regions, cases, or vehicle reviews | INFORMATIONAL | CONFIRMED | High | Test/verification gap | `07_DATABASE`, `03_FEATURE` |
| 70 | `VIMAS-AUD-INF-002` | Workspace hygiene: uncommitted root binary presentations, typo `presentatio_script.md`, incomplete `.gitignore` & `0777` dirs | LOW | CONFIRMED | High | Operational/supportability gap | `11_DOCS`, `08_DESKTOP` |

---

## 2. Detailed Findings Entries (1–35)

---

### VIMAS-AUD-SEC-001
1. **Finding ID:** `VIMAS-AUD-SEC-001`
2. **Short title:** Arbitrary managed-storage file read across all users via `POST /api/observations/evidence` + `/content`
3. **Severity:** CRITICAL
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Security weakness
7. **Affected component(s):** `backend/app/api/routes/observations.py`, `backend/app/services/observations/service.py`
8. **Affected workflow(s):** F02 evidence registration and evidence content retrieval
9. **Exact evidence:** `backend/app/api/routes/observations.py:826-898` (`create_evidence_reference`, `serve_evidence_asset_content`), `backend/app/services/observations/service.py:1519-1589` (`register_evidence_asset`); [SRC-008] OWASP API1:2023 BOLA, [SRC-009] CWE-639/CWE-862.
10. **Observed condition:** `POST /api/observations/evidence` (accessible to any `operator` with `events.update`) accepts caller-supplied `storage_domain` (`"storage"` or `"phase5f_dataset"`), arbitrary relative `storage_key`, and optional `job_id=None` without verifying file ownership or ownership of linked `source_id`/`event_id`/`detection_id`. `GET /api/observations/evidence/{evidence_id}/content` checks only `_assert_job_visible(db, asset.job_id, user)`, which immediately passes when `asset.job_id is None`.
11. **Reproduction/verification context:** Static code trace of `POST /api/observations/evidence` followed by `GET /api/observations/evidence/{id}/content` with `job_id=None` and `storage_key="logs/frontend.log"` or `"uploads/sources/<other_user_uuid>.mp4"`.
12. **Technical impact:** Any authenticated `operator` can read any file inside `settings.storage_dir` (other users' private uploaded videos, analysis JSONs, logs containing bearer tokens, snapshots, recordings, plate crops) or `settings.phase5f_dataset_dir`.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Total confidentiality compromise of all stored surveillance footage, private uploads, plate crops, and runtime logs across users; severe privacy and PDPA/GDPR breach risk.
14. **Scope and prerequisites:** Any authenticated user with `events.update` permission (`operator` or `admin`).
15. **Why existing evidence is insufficient:** N/A — confirmed defect.
16. **Related findings:** `VIMAS-AUD-SEC-002`, `VIMAS-AUD-SEC-003`, `VIMAS-AUD-SEC-010`, `VIMAS-AUD-PRV-001`.

---

### VIMAS-AUD-SEC-002
1. **Finding ID:** `VIMAS-AUD-SEC-002`
2. **Short title:** Cross-user private analysis job event, evidence, review, and export leakage & unauthorized mutation in `/api/events/*` and `/api/observations/*`
3. **Severity:** CRITICAL
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Security weakness
7. **Affected component(s):** `backend/app/api/routes/events.py`, `backend/app/api/routes/observations.py`, `backend/app/services/observations/service.py`, `backend/app/services/observations/exporter.py`
8. **Affected workflow(s):** F02 event listing/detail/review, observation listing/export, detection batch creation
9. **Exact evidence:** `events.py:73-243`, `observations.py:425-549,609-823,907-1067`, `observations/service.py:3057-3221` (`query_events_enriched`), `observations/exporter.py:216-243`; [SRC-008] OWASP API1:2023.
10. **Observed condition:** `GET/PATCH /api/events*` and `POST /api/events/{id}/reviews` never enforce private-job ownership (`assert_event_visible` is called only on `/evidence/{kind}`). `GET /api/observations/{events,evidence,reviews}` enforce `_assert_job_visible` only when `job_id` is explicitly supplied; omitting `job_id` returns private-job rows across all users. `GET /api/observations/export?source_id=...` exports all jobs/detections/events/reviews on that source without ownership checks. `GET /api/observations/detections` leaks global counts and corrupts pagination (`observations.py:473-479`). `POST /api/observations/{events,detections/batch,reviews}` allow attaching or reviewing other users' private detections/tracks/sources.
11. **Reproduction/verification context:** Static route and service authorization inspection across `events.py`, `observations.py`, `observations/service.py`, and `exporter.py`.
12. **Technical impact:** Complete bypass of private-job isolation for reading, exporting, reviewing, and modifying events and evidence metadata.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Any `viewer` or `operator` can inspect other users' private uploaded video findings and reviewer identities; any `operator` can alter or falsely confirm/reject another user's private events.
14. **Scope and prerequisites:** Any authenticated user (`viewer` for read/export; `operator` for write/review).
15. **Why existing evidence is insufficient:** N/A — confirmed defect.
16. **Related findings:** `VIMAS-AUD-SEC-001`, `VIMAS-AUD-SEC-003`, `VIMAS-AUD-PRV-001`.

---

### VIMAS-AUD-SEC-003
1. **Finding ID:** `VIMAS-AUD-SEC-003`
2. **Short title:** Deleting a private `VideoAnalysisJob` (`ondelete="SET NULL"`) silently declassifies retained events, detections, tracks, evidence, vehicle sightings, and cases
3. **Severity:** CRITICAL
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Security weakness
7. **Affected component(s):** `backend/app/database/models.py`, `backend/app/services/analysis/jobs.py`, `backend/app/services/vehicles/service.py`, `backend/app/services/search/service.py`, `backend/app/services/tracks/service.py`, `backend/app/services/cases/service.py`, `backend/app/api/routes/observations.py`
8. **Affected workflow(s):** Video analysis job deletion, user deletion, F02/F06/F07/F08/F10/F11 private-job visibility
9. **Exact evidence:** `models.py:645,1515,1620,1772-1774,2715-2717` (`ondelete="SET NULL"`), `jobs.py:1265-1340`, `vehicles/service.py:94-98`, `search/service.py:141-147,281`, `tracks/service.py:70-74,530-544`, `cases/service.py:85-99`, `observations.py:78-83,878`; [SRC-008], [SRC-003].
10. **Observed condition:** Every downstream isolation check treats `job_id IS NULL` as globally visible live camera data. When a user deletes a private `VideoAnalysisJob` (or an admin deletes a user), PostgreSQL `ON DELETE SET NULL` sets `job_id = NULL` on `Event`, `Detection`, `ObjectTrack`, `EvidenceAsset`, and `VehicleSighting`, while `_remove_job_files()` leaves plate/vehicle crop JPEGs in `data/evidence/vehicles/`. Separately, `get_track_intelligence_detail` (`tracks/service.py:530-544`) queries `EvidenceAsset.source_id` without job filtering when `tr.job_id is None`.
11. **Reproduction/verification context:** Static inspection of SQLAlchemy FK `ondelete` definitions and isolation predicates across F02, F06, F07, F08, F10, and F11.
12. **Technical impact:** Deleting a private analysis job escalates visibility of all surviving derivative records, plate sightings, crop JPEGs, and linked cases from private-owner-only to globally accessible by every authenticated user.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Operators deleting sensitive private footage expecting erasure instead expose its extracted events, license plates, crop images, and case notes to the entire user base.
14. **Scope and prerequisites:** Any PostgreSQL deployment where a private `VideoAnalysisJob` (or its owning user) is deleted after F02/F11 ingestion.
15. **Why existing evidence is insufficient:** N/A — confirmed defect.
16. **Related findings:** `VIMAS-AUD-SEC-001`, `VIMAS-AUD-SEC-002`, `VIMAS-AUD-PRV-006`, `VIMAS-AUD-DB-003`.

---

### VIMAS-AUD-SEC-004
1. **Finding ID:** `VIMAS-AUD-SEC-004`
2. **Short title:** Global `resolve_dns=False` SSRF & DNS-rebinding bypass, `is_test_source` loopback override, and unrestricted local file access via `/api/cameras`
3. **Severity:** CRITICAL
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Security weakness
7. **Affected component(s):** `backend/app/services/connectivity/security.py`, `rtsp.py`, `onvif.py`, `service.py`, `ptz.py`, `bulk_import.py`, `backend/app/services/health_monitoring/probes.py`, `backend/app/api/routes/cameras.py`, `backend/app/services/monitoring/manager.py`, `cameras/source.py`
8. **Affected workflow(s):** Legacy camera add/test/monitor, F03 camera/recorder/ONVIF/PTZ/bulk import, F09 health probes
9. **Exact evidence:** `connectivity/security.py:194-298,379-410` (`resolve_dns: bool = False`; repo-wide grep = 0 callers passing `True`), `connectivity.py:461`, `connectivity/service.py:385,417,524,659,801`, `ptz.py:235`, `probes.py:303,348`, `cameras.py:32-60,113-125,132-203`, `manager.py:207-244`; [SRC-008] OWASP API7:2023 SSRF, [SRC-009] CWE-918/CWE-22.
10. **Observed condition:** (1) `validate_device_host()` never resolves DNS by default and no caller enables `resolve_dns=True`, nor pins resolved IPs against DNS rebinding; `_check_ip_allowed()` also permits RFC1918 private networks, public IPs, and IPv6 ULA (`fd00:ec2::254` AWS IMDSv2). (2) Any operator can persist `is_test_source=True` to override `ALLOW_LOOPBACK_TEST_SOURCES=False` in F03 and F09. (3) Legacy `/api/cameras` and `OpenCVCameraSource` perform zero SSRF validation on `rtsp://`/`http://`/`https://` and zero directory confinement on `source_type="video"`, providing an arbitrary server filesystem existence oracle (`cameras.py:39`) and un-timeouted OpenCV file/URL open.
11. **Reproduction/verification context:** Static inspection across all F03, F09, and legacy camera call sites plus Python `ipaddress` check on `fd00:ec2::254`.
12. **Technical impact:** Server-side HTTP/SOAP/RTSP requests can target loopback services (`127.0.0.1`), cloud metadata endpoints (`169.254.169.254`, `fd00:ec2::254`), or internal hosts; arbitrary local file paths can be probed and fed to OpenCV/FFmpeg.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Authenticated `operator` can pivot into internal LAN/host services, scan local ports, reach cloud metadata, or probe host filesystem contents.
14. **Scope and prerequisites:** Any user with `cameras.manage` (`operator` or `admin`).
15. **Why existing evidence is insufficient:** N/A — confirmed defect.
16. **Related findings:** `VIMAS-AUD-SEC-012`, `VIMAS-AUD-SEC-013`, `VIMAS-AUD-SEC-016`.

---

### VIMAS-AUD-SEC-005
1. **Finding ID:** `VIMAS-AUD-SEC-005`
2. **Short title:** Arbitrary code execution via unsafe PyTorch pickle deserialization (`weights_only=False`) executed before `expected_sha256` verification
3. **Severity:** CRITICAL
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Security weakness
7. **Affected component(s):** `backend/app/api/routes/models.py`, `backend/app/services/ai/pt_runtime.py`, `pt_worker.py`, `yolo.py`, `monitoring/manager.py`, `analysis/engine.py`
8. **Affected workflow(s):** Model registration (`POST /api/models/register`), model activation (`POST /api/models/{id}/load`), AI worker startup
9. **Exact evidence:** `models.py:106-127,138-152,224-225,265`, `pt_runtime.py:72-76`, `pt_worker.py:72,124`, `yolo.py:169,224`, `.venvs/vimas-yolo-cpu/.../ultralytics/utils/patches.py:228-252` (`kwargs.setdefault("weights_only", False)`); [SRC-009] CWE-502.
10. **Observed condition:** Installed `ultralytics 8.4.225` forces `weights_only=False` inside `torch_load`, permitting arbitrary Python pickle execution on `.pt` files. In `register_model` (`models.py:224-225`), `validate_weights(supplied)` invokes `inspect_pt_weights` → `YOLO(str(path))` *before* `_collect_registration_metadata()` checks `expected_sha256` (`models.py:138-143`). Neither `load_model` (`models.py:265`), `MonitoringService`, nor `CachedModelSessionManager` verifies on-disk file SHA-256 against `ModelConfig.sha256` at load or inference time.
11. **Reproduction/verification context:** Static inspection of call order in `models.py` and `ultralytics/utils/patches.py` inside the installed `vimas-yolo-cpu` venv (malicious pickle intentionally not executed).
12. **Technical impact:** Supplying `expected_sha256` fails to prevent pickle code execution during registration, and post-registration weight tampering on disk executes arbitrary code undetected at runtime.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Full host compromise under the VIMAS service user if an untrusted, tampered, or supply-chain-compromised `.pt` weight file enters `models/weights/`.
14. **Scope and prerequisites:** Any `.pt` registration (`models.manage`) or modification of registered `.pt` files in `models/weights/`.
15. **Why existing evidence is insufficient:** N/A — confirmed defect.
16. **Related findings:** `VIMAS-AUD-DST-003`, `VIMAS-AUD-PRV-004`, `VIMAS-AUD-AI-007`.

---

### VIMAS-AUD-SEC-006
1. **Finding ID:** `VIMAS-AUD-SEC-006`
2. **Short title:** Committed `.env.example` placeholder `APP_SECRET` bypasses both production and F03 credential-vault guards; missing key separation and rotation
3. **Severity:** CRITICAL
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Security weakness
7. **Affected component(s):** `.env.example`, `scripts/setup_linux.sh`, `scripts/setup_windows.ps1`, `backend/app/core/config.py`, `backend/app/core/security.py`, `backend/app/services/connectivity/security.py`
8. **Affected workflow(s):** Initial setup, bearer token signing, F03 AES-256-GCM vault & legacy Fernet encryption, secret rotation
9. **Exact evidence:** `.env.example:8` (`APP_SECRET=replace-with-a-random-secret-at-least-32-characters-long`), `setup_linux.sh:9`, `setup_windows.ps1:8`, `config.py:14,99-100`, `connectivity/security.py:25,72-151`, `core/security.py:41-52`; [SRC-002] ISO 27001 A.8.24, [SRC-009] CWE-798.
10. **Observed condition:** `config.py:99` rejects only exact string `"change-me-before-deployment"` and only when `environment == "production"` (case-sensitive). `setup_linux.sh` and `setup_windows.ps1` copy `.env.example` to `.env`, whose 56-character committed placeholder passes both `config.py:99` (even in `production`) and F03 `_resolve_master_key_material()` (`len >= 16`). When `DEVICE_CREDENTIAL_KEY` is unset, F03 silently falls back to `APP_SECRET` using a static salt, ignores `DeviceCredential.key_fingerprint`, and has zero key-rotation support.
11. **Reproduction/verification context:** Static inspection of `.env.example`, setup scripts, `config.py`, and `connectivity/security.py`.
12. **Technical impact:** Deployments bootstrapped with the provided setup scripts without manual editing use a publicly known git-committed secret to sign all access tokens and encrypt all camera credentials; rotating `DEVICE_CREDENTIAL_KEY` or `APP_SECRET` permanently breaks decryption of stored credentials.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Unauthenticated remote attackers can forge valid `admin` bearer tokens for any user UUID and decrypt captured credential blobs if `.env.example` defaults remain unchanged.
14. **Scope and prerequisites:** Any deployment initialized via `setup_linux.sh`/`setup_windows.ps1` without manually replacing `APP_SECRET`, and any deployment rotating secrets.
15. **Why existing evidence is insufficient:** N/A — confirmed defect.
16. **Related findings:** `VIMAS-AUD-SEC-010`, `VIMAS-AUD-SEC-013`, `VIMAS-AUD-DST-008`.

---

### VIMAS-AUD-SEC-007
1. **Finding ID:** `VIMAS-AUD-SEC-007`
2. **Short title:** Installed Vite `6.4.5` affected by critical RCE/arbitrary-file-read CVE-2026-140097 (CVSS 9.1) with `0.0.0.0` binding hardcoded in `package.json` and `vite.config.ts`
3. **Severity:** CRITICAL
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Architecture/dependency risk
7. **Affected component(s):** `frontend/package.json`, `frontend/package-lock.json`, `frontend/vite.config.ts`, `scripts/start_linux.sh`, `scripts/start_windows.ps1`
8. **Affected workflow(s):** Frontend runtime launch (`npm run dev` / `npx vite` / launcher scripts)
9. **Exact evidence:** `npm ls` confirms `vite@6.4.5`; `frontend/package.json:7` (`"dev": "vite --host 0.0.0.0"`), `frontend/vite.config.ts:7` (`host: '0.0.0.0'`), `scripts/start_linux.sh:9` & `start_windows.ps1:9` invoke `npm run dev`; [SRC-016] CVE-2026-140097 (CVSS 9.1 Critical; CWE-116; affects Vite `4.0.0–6.4.5` when exposed via `--host`/`server.host`; patched in `6.4.6`).
10. **Observed condition:** VIMAS installs vulnerable `vite@6.4.5`, relies on the Vite development server as its runtime frontend launcher, and hardcodes `0.0.0.0` binding in both `package.json` and `vite.config.ts`. While `start_linux.sh` appends `--host 127.0.0.1`, invoking `npm run dev`, `npm run preview`, or `npx vite` directly binds all network interfaces, satisfying CVE-2026-140097's exploitability precondition.
11. **Reproduction/verification context:** Verified installed version via `npm ls`, inspected `package.json`/`vite.config.ts`/`data/logs/frontend.log:3`, and cross-checked NVD/GitHub advisory CVE-2026-140097 (live exploit intentionally not executed).
12. **Technical impact:** Unauthenticated remote attackers on the network can bypass `server.fs` restrictions to read arbitrary host files (including `.env` and footage) and achieve remote code execution via virtual module escaping flaws.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Full compromise of the surveillance host machine on any shared LAN when `npm run dev` or `vite` is launched directly.
14. **Scope and prerequisites:** Any host running the Vite dev server on `0.0.0.0` (default of `npm run dev` and `vite.config.ts`) reachable from a network.
15. **Why existing evidence is insufficient:** N/A — confirmed version and configuration match advisory conditions.
16. **Related findings:** `VIMAS-AUD-DST-001`, `VIMAS-AUD-DST-008`, `VIMAS-AUD-DOC-001`.

---

### VIMAS-AUD-SEC-008
1. **Finding ID:** `VIMAS-AUD-SEC-008`
2. **Short title:** Installed Starlette `1.10.0` vulnerable to multipart charset DoS (CVE-2026-155725), plus outdated `cryptography 45.0.7` and `torchvision 0.22.1` CVE exposure
3. **Severity:** HIGH
4. **Evidence status:** PARTIALLY CONFIRMED
5. **Confidence:** High
6. **Defect type:** Security weakness
7. **Affected component(s):** `.venv` (`starlette 1.10.0`, `cryptography 45.0.7`), `/home/sadickgalole/.venvs/vimas-yolo-cpu` (`torch 2.7.1+cpu`, `torchvision 0.22.1+cpu`), `backend/app/api/routes/analysis.py`
8. **Affected workflow(s):** Multipart file uploads (`/api/analysis`, `/api/analysis/batch`), cryptographic operations, YOLO worker environment
9. **Exact evidence:** `.venv/bin/pip list` confirms `starlette 1.10.0` and `cryptography 45.0.7`; `vimas-yolo-cpu/bin/pip list` confirms `torch 2.7.1+cpu` and `torchvision 0.22.1+cpu`; [SRC-017] CVE-2026-155725 / GHSA-g2cf-gvmv-xqv6 (`starlette <= 1.10.0`), [SRC-018] CVE-2026-26007 / CVE-2026-39892 / CVE-2026-34073 (`cryptography < 46.0.7`), [SRC-019] CVE-2026-137507 (`torchvision < 0.29.2`), CVE-2026-65918 (`torchvision <= 0.28.0`), CVE-2025-63396 (`torch 2.7.1`).
10. **Observed condition:** Installed `starlette 1.10.0` (backing FastAPI `0.165.0`) is directly affected by CVE-2026-155725, in which a client-supplied `charset=punycode` in `multipart/form-data` triggers $\mathcal{O}(n^2)$ decoding on the ASGI event loop across VIMAS's multipart upload routes. Additionally, `cryptography 45.0.7` and `torchvision 0.22.1` / `torch 2.7.1` fall inside published CVE version ranges, though direct call-path reachability for SECT curves, non-contiguous buffers, tar extraction, or GIF decoding in VIMAS's current code paths was not established.
11. **Reproduction/verification context:** Exact installed versions read via `pip list` across all 4 venvs and verified against primary CVE/GHSA advisories (live DoS payload intentionally not sent).
12. **Technical impact:** Crafted multipart upload requests can freeze the single-process uvicorn event loop (blocking all API and WebSocket traffic); installed crypto and vision libraries carry known unpatched vulnerabilities.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Loss of monitoring/alerting availability via low-bandwidth DoS; elevated supply-chain risk for downstream deployments.
14. **Scope and prerequisites:** Any deployment exposing FastAPI multipart endpoints (`starlette 1.10.0`); `PARTIALLY CONFIRMED` because live DoS was not executed and `cryptography`/`torchvision` reachability is unconfirmed.
15. **Why existing evidence is insufficient:** Live Starlette DoS and transitive `cryptography`/`torchvision` reachability were not dynamically exploited under defensive audit rules.
16. **Related findings:** `VIMAS-AUD-SEC-007`, `VIMAS-AUD-DST-007`.

---

### VIMAS-AUD-SEC-009
1. **Finding ID:** `VIMAS-AUD-SEC-009`
2. **Short title:** Unauthenticated first-user auto-admin bootstrap with TOCTOU race, unauthenticated account enumeration, and absent login rate limiting / lockout / MFA
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Security weakness
7. **Affected component(s):** `backend/app/api/routes/auth.py`, `backend/app/api/routes/security.py`, `backend/app/core/security.py`
8. **Affected workflow(s):** Account registration, login, availability checking, admin management
9. **Exact evidence:** `auth.py:24,46-81,84-146,149-179`, `security.py:33,43,55-69`, `core/security.py:6-20`; [SRC-008] OWASP API2:2023 / ASVS 5.0, [SRC-009] CWE-287/CWE-307/CWE-362.
10. **Observed condition:** (1) `POST /api/auth/register` grants `role="admin"` to any unauthenticated request when `COUNT(users) == 0` with no bootstrap secret and no DB lock (TOCTOU allows concurrent requests to create multiple admins). (2) `POST /api/auth/check-availability` (unauthenticated) and pre-auth HTTP 409 checks in `register` disclose registered names/emails; `login` short-circuits `scrypt` on nonexistent/disabled users (timing oracle). (3) Zero rate limiting, lockout, progressive delay, or MFA exists anywhere; failed login audit entries omit client IP and attempted email (`auth.py:160-167`). (4) Password policy checks `min_length=10` only (allows whitespace/repeated characters), `scrypt` cost parameters are hardcoded rather than encoded in the hash, and `_ensure_not_last_admin` (`security.py:55-69`) uses an unlocked `COUNT(*)`.
11. **Reproduction/verification context:** Static inspection of `auth.py`, `security.py`, and `core/security.py`.
12. **Technical impact:** Initial admin takeover on fresh deployments, trivial username/email harvesting, unlimited online password guessing, and blind incident forensics for failed logins.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Unauthorized administrative compromise of surveillance cameras, footage, and user accounts.
14. **Scope and prerequisites:** Any network-reachable VIMAS backend; bootstrap race applies to newly initialized empty databases.
15. **Why existing evidence is insufficient:** N/A — confirmed defect.
16. **Related findings:** `VIMAS-AUD-SEC-006`, `VIMAS-AUD-SEC-010`, `VIMAS-AUD-PRV-005`.

---

### VIMAS-AUD-SEC-010
1. **Finding ID:** `VIMAS-AUD-SEC-010`
2. **Short title:** Stateless 12-hour custom HMAC tokens with no revocation, no-op logout, `localStorage` persistence, and confirmed live plaintext token leakage in URL logs
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Security weakness
7. **Affected component(s):** `backend/app/core/security.py`, `backend/app/core/config.py`, `backend/app/api/routes/auth.py`, `security.py`, `main.py`, `analysis.py`, `connectivity.py`, `monitoring.py`, `events.py`, `observations.py`, `frontend/src/services/api.ts`, `frontend/src/views/LiveMonitor.tsx`
8. **Affected workflow(s):** Login, logout, password reset, WebSocket telemetry, live MJPEG, video/thumbnail/evidence playback
9. **Exact evidence:** `core/security.py:25-39`, `config.py:15` (`access_token_minutes=720`), `auth.py:142-146,182-184`, `security.py:157-158`, `frontend/src/services/api.ts:922-946,1110-1130,3328`, `LiveMonitor.tsx:1047-1070`, **live runtime proof in `data/logs/frontend.log:55`** (`/api/analysis/4bab5475-eee3-4134-841d-866ab943ffdc/thumbnail?token=<REDACTED_TOKEN>`, world-readable `0644` file); [SRC-008] OWASP ASVS 5.0, [SRC-009] CWE-598/CWE-613.
10. **Observed condition:** Custom 2-part HMAC tokens lack `jti`/`iat`/`iss`/`aud`, refresh rotation, and server-side revocation. `POST /api/auth/logout` performs no server revocation; resetting a password via `PATCH /api/security/users/{id}` leaves existing 12-hour tokens valid; admin account creation returns the new user's live token to the admin. The SPA stores the full-privilege token in `window.localStorage` and appends it as `?token=` to all media, thumbnail (`Cache-Control: private, max-age=86400`), evidence, MJPEG, and WebSocket URLs, leaking live tokens into disk logs (`frontend.log:55`), browser history, and proxy logs.
11. **Reproduction/verification context:** Static inspection + direct observation of live leaked bearer token in `data/logs/frontend.log:55` (redacted in reports).
12. **Technical impact:** Stolen or logged tokens grant full account access for up to 12 hours and cannot be invalidated by logout or password reset.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Session hijacking from local log files, shared browsers, proxy logs, or any XSS vector.
14. **Scope and prerequisites:** All authenticated users across all deployments.
15. **Why existing evidence is insufficient:** N/A — confirmed live in `data/logs/frontend.log:55`.
16. **Related findings:** `VIMAS-AUD-SEC-006`, `VIMAS-AUD-SEC-011`, `VIMAS-AUD-SEC-015`.

---

### VIMAS-AUD-SEC-011
1. **Finding ID:** `VIMAS-AUD-SEC-011`
2. **Short title:** Deactivated and deleted users retain access to `/api/ws`, `/api/monitoring/stream/{id}`, and `/api/connectivity/cameras/{id}/stream/preview`
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Security weakness
7. **Affected component(s):** `backend/app/main.py`, `backend/app/api/routes/monitoring.py`, `backend/app/api/routes/connectivity.py`
8. **Affected workflow(s):** Account deactivation/deletion, live WebSocket telemetry, live MJPEG preview streams
9. **Exact evidence:** `main.py:429-458` (`websocket_endpoint` line 436), `monitoring.py:187-232` (`line 208`), `connectivity.py:519-536` (`line 525`); contradicts `docs/13-security-and-privacy.md:12`; [SRC-008] OWASP API2:2023.
10. **Observed condition:** All three real-time streaming endpoints validate only `read_access_token(token)` (HMAC signature and expiration) without querying the `users` table or checking `user.is_active`. Once connected, `/api/ws` never re-validates token expiration or user status for the lifetime of the socket.
11. **Reproduction/verification context:** Direct comparison of `current_user` (`dependencies.py:15-16`) against `main.py:436`, `monitoring.py:208`, and `connectivity.py:525`.
12. **Technical impact:** Deactivated or deleted users holding an unexpired 12-hour token continue opening and viewing live camera video streams and real-time detection/plate/event WebSockets.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Terminated employees or revoked accounts maintain live surveillance access despite administrative disablement, contradicting documented security guarantees.
14. **Scope and prerequisites:** Any deactivated or deleted user possessing a previously issued unexpired token (up to 12 hours, or indefinitely on an already-open WebSocket).
15. **Why existing evidence is insufficient:** N/A — confirmed defect.
16. **Related findings:** `VIMAS-AUD-SEC-010`, `VIMAS-AUD-PRV-001`, `VIMAS-AUD-DOC-001`, `VIMAS-AUD-DOC-002`.

---

### VIMAS-AUD-SEC-012
1. **Finding ID:** `VIMAS-AUD-SEC-012`
2. **Short title:** Complete absence of multi-site authorization / tenant isolation and `viewer` exposure of host, settings, path, and camera internals
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Security weakness
7. **Affected component(s):** `backend/app/database/models.py`, `backend/app/core/permissions.py`, `backend/app/api/routes/system.py`, `models.py`, `cameras.py`, `sites.py`, `rules.py`, `vehicles.py`, `reports.py`
8. **Affected workflow(s):** Multi-site operations, `viewer` read access, infrastructure & model inspection
9. **Exact evidence:** `models.py:42-83` (`User` has no site link), `permissions.py:10-49`, `system.py:46-100`, `models.py:70-96,199-205`, `cameras.py:63-85,128,211`, `vehicles.py:157-166`, `reports.py:31-76`; [SRC-008] OWASP API1/API5:2023.
10. **Observed condition:** RBAC implements only 3 global roles (`admin`, `operator`, `viewer`) with zero site-level scoping. Every `operator` has global create/modify/delete permissions across all sites, cameras, PTZ controls, rules, cases, and watchlists. Every `viewer` can read host OS/kernel/CPU/GPU/disk specs (`/api/system/health`), all `app_settings` (`/api/settings`), absolute server `weights_path` (`/api/models`), AI worker host paths (`/api/vehicles/worker/status`), internal camera URIs/local file paths/usernames/unredacted errors (`/api/cameras`), and operational retrieval/outage/case backlog telemetry (`/api/reports/*`). Additionally, `security.py` bypasses declared `users.manage`/`security_logs.read` permission keys (`permissions.py:28-29`).
11. **Reproduction/verification context:** Route-by-route RBAC matrix audit across all 20 route modules.
12. **Technical impact:** No horizontal isolation between sites; low-privilege `viewer` accounts can fingerprint host OS, hardware, filesystem layout, and internal camera topology.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Unsuitable for multi-site institutions, multi-branch businesses, or multi-tenant deployments requiring site-boundary access control.
14. **Scope and prerequisites:** Any deployment with more than one site or any `viewer` account.
15. **Why existing evidence is insufficient:** N/A — confirmed defect.
16. **Related findings:** `VIMAS-AUD-SEC-004`, `VIMAS-AUD-SEC-013`, `VIMAS-AUD-PRV-001`, `VIMAS-AUD-PRV-006`.

---

### VIMAS-AUD-SEC-013
1. **Finding ID:** `VIMAS-AUD-SEC-013`
2. **Short title:** Plaintext camera/NVR credentials exposed in `ffmpeg`/`ffprobe` process argv (`/proc/<pid>/cmdline`), unredacted error fields, and legacy Fernet key-separation downgrade
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Security weakness
7. **Affected component(s):** `backend/app/services/connectivity/rtsp.py`, `nvr.py`, `service.py`, `bulk_import.py`, `backend/app/services/cameras/source.py`, `backend/app/api/routes/cameras.py`, `backend/app/core/security.py`
8. **Affected workflow(s):** F03 RTSP probe/preview, NVR retrieval, F09 health probes, legacy camera add/test/sync, bulk import
9. **Exact evidence:** `rtsp.py:254,289,530,719,733`, `nvr.py:464,474,546`, `connectivity/service.py:441-461`, `cameras.py:88-96,125,152,170,200`, `cameras/source.py:76,163`, `bulk_import.py:652-656,1532`, `core/security.py:41-52`; [SRC-009] CWE-214/CWE-532.
10. **Observed condition:** (1) Plaintext `rtsp://<user>:<pass>@...` URIs are passed on command lines of `ffprobe` and long-running `ffmpeg` subprocesses (visible via `ps aux` / `/proc/<pid>/cmdline`). (2) `sync_runtime_camera=True` re-encrypts F03 passwords with legacy Fernet derived from unsalted `SHA256(APP_SECRET)` (ignoring `DEVICE_CREDENTIAL_KEY`) and leaves stale passwords on later rotation/clear. (3) `_redact_uri` (`cameras.py:88-96`) leaves query-string secrets unredacted and returns raw URI on `ValueError`; `test_source` (`cameras.py:125,170`) persists raw OpenCV exceptions into `cameras.last_error` (exposed to `viewer`); `OpenCVCameraSource` and `bulk_import.py:1532` leak unredacted URIs/errors; `bulk_import.py:652` double-encodes percent-encoded passwords.
11. **Reproduction/verification context:** Static trace of credential flow from `DeviceCredential` and `Camera` into `subprocess.Popen`, `cameras.last_error`, and bulk import error responses.
12. **Technical impact:** Local host processes/users and `viewer`-role API clients can recover plaintext RTSP/ONVIF device credentials.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Direct compromise of IP cameras, PTZ units, and NVR recorders on the organization's security VLAN.
14. **Scope and prerequisites:** Any deployment using authenticated RTSP/ONVIF cameras or recorders.
15. **Why existing evidence is insufficient:** N/A — confirmed defect.
16. **Related findings:** `VIMAS-AUD-SEC-006`, `VIMAS-AUD-SEC-012`, `VIMAS-AUD-SEC-015`.

---

### VIMAS-AUD-SEC-014
1. **Finding ID:** `VIMAS-AUD-SEC-014`
2. **Short title:** CSV formula injection in F11 vehicle export and leading-whitespace/CR/LF bypass in F06/F07 `escape_csv_cell`
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Security weakness
7. **Affected component(s):** `backend/app/services/vehicles/service.py`, `backend/app/services/search/service.py`, `backend/app/services/reports/service.py`
8. **Affected workflow(s):** `POST /api/vehicles/sightings/export.csv`, `POST /api/search/export.csv`, `POST /api/reports/export.csv`
9. **Exact evidence:** `vehicles/service.py:869-943` (`export_vehicle_sightings_csv` performs zero formula escaping), `search/service.py:114-124` (`escape_csv_cell` replaces `\r\n`/`\n`/`\r` with `" "` before checking `text[0] in _CSV_FORMULA_PREFIXES`), `reports/service.py:1032`; [SRC-009] CWE-1236.
10. **Observed condition:** F11 CSV export writes `site_name`, `camera_name`, `effective_plate`, `raw_ocr_text`, `effective_make`, `effective_model`, and `watchlist_label` directly into `csv.writer` without any formula prefix neutralization (`=`, `+`, `-`, `@`, `\t`, `\r`). F06 and F07 share `escape_csv_cell`, which converts leading `\n`/`\r` to `" "` before inspecting `text[0]`, allowing values beginning with space or newline followed by `=`, `+`, `-`, or `@` to bypass escaping.
11. **Reproduction/verification context:** Static inspection of CSV generation functions in `vehicles/service.py`, `search/service.py`, and `reports/service.py`.
12. **Technical impact:** Crafted watchlist labels, site/camera/report titles, or review strings export unescaped spreadsheet formulas.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Arbitrary formula/DDE execution or data exfiltration on an operator's or administrator's workstation when exported CSVs are opened in Excel or LibreOffice Calc.
14. **Scope and prerequisites:** Any operator/admin exporting CSVs containing user-supplied or OCR-derived strings and opening them in spreadsheet software.
15. **Why existing evidence is insufficient:** N/A — confirmed defect.
16. **Related findings:** `VIMAS-AUD-FNC-008`, `VIMAS-AUD-FNC-009`.

---

### VIMAS-AUD-SEC-015
1. **Finding ID:** `VIMAS-AUD-SEC-015`
2. **Short title:** Missing HTTP security headers, unauthenticated `/docs`/`/openapi.json`, `target="_blank"` without `noopener`, and world-readable `.env` (`0644`)
3. **Severity:** MEDIUM
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Security weakness
7. **Affected component(s):** `backend/app/main.py`, `frontend/index.html`, `frontend/src/views/{CameraWall,EventSearch,Events,VideoAnalysis}.tsx`, `.env`
8. **Affected workflow(s):** All HTTP responses, browser rendering, external evidence links, local host filesystem security
9. **Exact evidence:** Live `curl -D - http://127.0.0.1:8000/api/health` returned zero security headers (`CSP`, `X-Frame-Options`, `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy`); `/docs`, `/redoc`, `/openapi.json` returned HTTP `200` unauthenticated; `frontend/index.html` has no CSP and includes inline scripts + `onload`; 5 `target="_blank"` anchors omit `rel="noopener noreferrer"` (`CameraWall.tsx:2551`, `EventSearch.tsx:517,609`, `Events.tsx:988`, `VideoAnalysis.tsx:3583`); `ls -la .env` shows `-rw-r--r--` (`0644`) and weak 7-char `POSTGRES_PASSWORD`; [SRC-008] OWASP ASVS 5.0.
10. **Observed condition:** Defense-in-depth HTTP/browser security headers are completely absent; complete API documentation (185 endpoints, 114 schemas) is exposed unauthenticated; new-tab links allow `window.opener` access; `.env` secrets are readable by any local OS account.
11. **Reproduction/verification context:** Live read-only `curl` header/status probe on `127.0.0.1:8000`, `ls -la .env`, and automated scan of `frontend/src/`.
12. **Technical impact:** Increased clickjacking, MIME-sniffing, XSS blast radius (amplified by `localStorage` bearer token storage), reverse tabnabbing, API reconnaissance, and local secret disclosure.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Weakened client and host hardening on multi-user workstations or shared networks.
14. **Scope and prerequisites:** All deployments; `.env` permissions affect multi-user Linux/macOS hosts.
15. **Why existing evidence is insufficient:** N/A — confirmed directly on running server and filesystem.
16. **Related findings:** `VIMAS-AUD-SEC-010`, `VIMAS-AUD-SEC-006`, `VIMAS-AUD-INF-002`.

---

### VIMAS-AUD-SEC-016
1. **Finding ID:** `VIMAS-AUD-SEC-016`
2. **Short title:** Input & parser hardening gaps: unescaped SQL `LIKE` wildcards, regex-only ONVIF XML guard, FFmpeg missing `-protocol_whitelist`, TLS verification skip on recorder `PATCH`, and raw path disclosure
3. **Severity:** MEDIUM
4. **Evidence status:** POTENTIAL
5. **Confidence:** Medium
6. **Defect type:** Security weakness
7. **Affected component(s):** `backend/app/services/search/service.py`, `backend/app/api/routes/security.py`, `backend/app/services/analysis/wall_query.py`, `media.py`, `thumbnails.py`, `observations/timestamps.py`, `connectivity/onvif.py`, `routes/connectivity.py`, `routes/analysis.py`, `observations/exporter.py`
8. **Affected workflow(s):** Search/log/wall queries, ONVIF XML parsing, video upload FFmpeg probing, recorder TLS updates, API/export responses
9. **Exact evidence:** Unescaped `LIKE` in `search/service.py:467-497`, `security.py:216,255`, `wall_query.py:373`; ASCII regex XML check (`rb"<!\s*(?:DOCTYPE|ENTITY)\b"`) without `defusedxml` or depth limit in `onvif.py:61,112-128`; FFmpeg/FFprobe without `-protocol_whitelist file` in `analysis/media.py:112,166,296,404`, `thumbnails.py:72-93`, `timestamps.py:299-316`; `PATCH /api/connectivity/recorders/{id}` (`connectivity.py:772-826`) omits the `tls_verify=False` fingerprint check enforced on create (`725-729`); `Content-Disposition` only strips `"` (`analysis.py:1551,1574,1605`, `observations.py:884`); raw server filesystem paths leaked in `analysis.py:189-209,567,617,1688`, `engine.py:785-806`, `monitoring/manager.py:424,443`, `exporter.py:46`; [SRC-008], [SRC-009] CWE-20/CWE-611/CWE-200.
10. **Observed condition:** Multiple input parsers and update endpoints lack consistent hardening: wildcard injection into unindexed `LIKE` scans, UTF-16/UTF-32 DTD bypass potential in ONVIF SOAP responses, FFmpeg container sniffing without protocol allowlist, missing TLS pinning validation on recorder `PATCH`, and widespread leakage of host paths including `/home/sadickgalole/...` into API responses and F02 results JSON.
11. **Reproduction/verification context:** Static inspection across all cited modules; live UTF-16 XML/FFmpeg playlist/LIKE-DoS payloads were intentionally not executed under defensive audit rules.
12. **Technical impact:** Potential query-performance degradation, XML parser DoS from rogue ONVIF devices, FFmpeg SSRF/local-read on crafted media containers, inconsistent TLS enforcement, and host path disclosure.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Expanded attack surface when processing untrusted videos or interacting with untrusted LAN devices.
14. **Scope and prerequisites:** Authenticated users (for uploads/search/recorder edits) or malicious LAN ONVIF responders; classified `POTENTIAL` because active exploit payloads were not executed.
15. **Why existing evidence is insufficient:** Live exploitability of UTF-16 Expat expansion and FFmpeg 9.0.3 playlist demuxing in this exact build was not dynamically executed.
16. **Related findings:** `VIMAS-AUD-SEC-004`, `VIMAS-AUD-SEC-012`, `VIMAS-AUD-PRF-002`.

---

### VIMAS-AUD-PRV-001
1. **Finding ID:** `VIMAS-AUD-PRV-001`
2. **Short title:** Four independent backend bypasses of `viewer` license-plate masking (`vehicles.read_full`)
3. **Severity:** CRITICAL
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Privacy/data-protection gap
7. **Affected component(s):** `backend/app/services/vehicles/service.py`, `pipeline.py`, `backend/app/api/routes/observations.py`, `monitoring.py`, `events.py`, `search.py`, `backend/app/main.py`, `monitoring/manager.py`, `ai/overlay.py`, `search/service.py`, `cases/service.py`, `tracks/service.py`, `analysis/contextual_feed.py`, `wall_query.py`
8. **Affected workflow(s):** F11 plate viewing/crops, live WebSocket broadcasts, live MJPEG viewing, F02/F06/F08/F10 watchlist event reading & CSV export
9. **Exact evidence:** (1) `vehicles/service.py:451-452` + `observations.py:869-898` serve raw plate crop JPEGs without checking `vehicles.read_full`; (2) `pipeline.py:187-190` + `manager.py:720-738,1212` + `main.py:86` broadcast unmasked `plate_text` over `/api/ws` to all roles; (3) `overlay.py:648-680` + `monitoring.py:182-232` burn unmasked plates into live MJPEG frames served to `viewer`; (4) `vehicles/service.py:194-235` writes unmasked plates into `Event.title`/`explanation`/`metadata_json`, returned unmasked to `viewer` by `/api/events`, `/api/observations/events`, `/api/search/events`, `/api/search/export.csv` (no `vehicles.export` check), `/api/cases/{id}`, `/api/tracks/{id}`, `contextual_feed.py:267-285`, and `wall_query.py:337-342`; [SRC-012], [SRC-014].
10. **Observed condition:** Although documentation (`docs/02-system-architecture.md:128`, `docs/14-developer-guide.md:18`, `docs/F11_VEHICLE_INTELLIGENCE_AND_ANPR.md:54-56`) claims strict backend `T *** ABC` masking for `viewer`, four separate server endpoints/channels deliver full unmasked license plates and raw plate images directly to `viewer` accounts.
11. **Reproduction/verification context:** Static end-to-end trace across all plate serialization, streaming, broadcasting, and event-search paths.
12. **Technical impact:** Complete circumvention of the `vehicles.read_full` and `vehicles.export` RBAC controls.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Low-privilege `viewer` accounts obtain identifiable vehicle registration marks and raw plate images in violation of data-minimization and role-restriction claims under PDPA 2022 and GDPR/EDPB 3/2019.
14. **Scope and prerequisites:** Any deployment using F11 ANPR with `viewer` accounts.
15. **Why existing evidence is insufficient:** N/A — confirmed defect.
16. **Related findings:** `VIMAS-AUD-SEC-002`, `VIMAS-AUD-SEC-003`, `VIMAS-AUD-SEC-011`, `VIMAS-AUD-DOC-001`.

---

### VIMAS-AUD-PRV-002
1. **Finding ID:** `VIMAS-AUD-PRV-002`
2. **Short title:** `RETENTION_DAYS` is completely unimplemented for surveillance media/events/tracks; startup-only pruners omit `full_frame_evidence_id` and leave orphan files
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Privacy/data-protection gap
7. **Affected component(s):** `backend/app/core/config.py`, `backend/app/main.py`, `backend/app/services/security_logs.py`, `backend/app/services/vehicles/service.py`, `backend/app/api/routes/system.py`
8. **Affected workflow(s):** Data retention, automated storage/database purging, vehicle sighting expiry
9. **Exact evidence:** `config.py:53` (`retention_days=30`, zero references anywhere in `backend/app/`), `.env.example:21`, `main.py:151-170`, `security_logs.py:32-85,113-127`, `vehicles/service.py:101-142,187-188`, `docs/15-backup-and-maintenance.md:49`; live `./data/uploads/` is `520 MiB`; [SRC-012], [SRC-014], [SRC-015].
10. **Observed condition:** No automatic deletion exists for `data/uploads/`, `data/snapshots/`, `data/recordings/`, `events`, `detections`, `object_tracks`, `evidence_assets`, or `video_analysis_jobs`. Security-log and vehicle-sighting pruners execute only on startup or manual call (never scheduled). Vehicle sightings freeze `expires_at` at creation time (shortening `vehicle_retention_days` ignores existing rows), omit `full_frame_evidence_id`, delete shared assets without reference checks, swallow unlink `OSError`, and leak crops written before transaction rollback.
11. **Reproduction/verification context:** Repo-wide grep for `retention_days` plus static inspection of `main.py`, `security_logs.py`, and `vehicles/service.py`.
12. **Technical impact:** Unbounded disk and database growth; expired personal surveillance/ANPR records persist indefinitely on continuously running servers.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Direct conflict with storage-limitation requirements under Tanzania PDPA 2022, EDPB 3/2019 ("few days" automatic deletion), and UK ICO guidance; eventual disk exhaustion.
14. **Scope and prerequisites:** All VIMAS deployments.
15. **Why existing evidence is insufficient:** N/A — confirmed defect.
16. **Related findings:** `VIMAS-AUD-PRV-003`, `VIMAS-AUD-DB-001`, `VIMAS-AUD-FNC-003`.

---

### VIMAS-AUD-PRV-003
1. **Finding ID:** `VIMAS-AUD-PRV-003`
2. **Short title:** Absence of PDPA 2022 / GDPR / UK ICO privacy governance artefacts, camera privacy masking, DSAR redaction, and encryption-at-rest for surveillance media
3. **Severity:** HIGH
4. **Evidence status:** PARTIALLY CONFIRMED
5. **Confidence:** High
6. **Defect type:** Compliance evidence gap
7. **Affected component(s):** Repository documentation, `data/` storage layer, camera/video processing pipelines
8. **Affected workflow(s):** Institutional CCTV/ANPR deployment governance, public notice, data subject requests, storage protection
9. **Exact evidence:** Full repository inventory confirms zero Privacy Policy, DPIA, ROPA, PDPC RCMIS registration guidance, CCTV signage/notice templates, DSAR/face-blur redaction tools, or privacy-mask polygon overlays; `docs/13-security-and-privacy.md:35` & `PRESENTATION_IN_ENGLISH.md:77` confirm media is unencrypted at rest; contradicts `presentatio_script.md:58,131`; [SRC-003], [SRC-012], [SRC-014], [SRC-015].
10. **Observed condition:** Despite claiming alignment with Tanzania's PDPA 2022 and targeting offices, schools, hospitals, retail, and public facilities, the product ships zero privacy-governance artefacts, zero privacy-zone masking to avoid capturing neighboring property/public walkways, zero face/plate redaction for DSAR disclosures, and stores all footage/crops unencrypted on disk.
11. **Reproduction/verification context:** Exhaustive repository file search and legal cross-check against Tanzania PDPA 2022 / PDPC 2023 regulations, EDPB 3/2019, and UK ICO guidance.
12. **Technical impact:** Absence of technical privacy-by-design controls (masking, encryption-at-rest, redaction export) and compliance documentation.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Deploying organizations face regulatory non-compliance risk (PDPC directives/fines/civil claims in Tanzania; GDPR/ICO enforcement if deployed in EU/UK). Classified `PARTIALLY CONFIRMED` because exact statutory applicability depends on deployment jurisdiction and residential vs organizational status.
14. **Scope and prerequisites:** Institutional, commercial, and public-facility deployments in Tanzania and any EU/UK deployments.
15. **Why existing evidence is insufficient:** Missing technical controls and documents are confirmed; customer-specific legal exemptions (e.g., private homeowner exemption) cannot be determined from code alone.
16. **Related findings:** `VIMAS-AUD-PRV-001`, `VIMAS-AUD-PRV-002`, `VIMAS-AUD-PRV-004`, `VIMAS-AUD-DOC-001`.

---

### VIMAS-AUD-PRV-004
1. **Finding ID:** `VIMAS-AUD-PRV-004`
2. **Short title:** Undisclosed external network egress and third-party telemetry (Google Fonts, Ultralytics sync, OpenVINO telemetry, runtime GitHub/HF downloads)
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Privacy/data-protection gap
7. **Affected component(s):** `frontend/index.html`, `backend/app/services/ai/yolo.py`, `vehicle_worker.py`, `vehicle_runtime.py`, `backend/app/api/routes/analysis.py`, `scripts/ai/setup_vehicle_intelligence.py`, host `~/.config/Ultralytics/settings.json`, `vimas-vehicle-ai` venv
8. **Affected workflow(s):** Page load, YOLO inference, F11 ANPR worker startup & offline job configuration
9. **Exact evidence:** `frontend/index.html:44-59` (`fonts.googleapis.com`, `fonts.gstatic.com`), `~/.config/Ultralytics/settings.json` (`"sync": true`), `vimas-vehicle-ai` installs `openvino-telemetry 2026.5.1` without opt-out [SRC-026], `yolo.py:116-120` allows auto-download, `vehicle_worker.py:124-131` + `open_image_models/detection/core/hub.py:19` download from GitHub [SRC-027], `analysis.py:740,900` accept unvalidated `vehicle_ocr_model`, `setup_vehicle_intelligence.py:48-169` skips expected SHA-256 verification; contradicts `docs/MIDSEMESTER_PPT_PROMPT.md:97` & `VIMAS_VISUAL_ASSET_LIBRARY_HANDOVER.md:11`.
10. **Observed condition:** VIMAS initiates undisclosed outbound network connections on every browser page load (Google Fonts), runs with Ultralytics telemetry active and `openvino-telemetry` installed without opt-out, and downloads unverified AI model weights from GitHub/model hubs at runtime when `~/.cache/` is missing or alternate OCR model names are submitted.
11. **Reproduction/verification context:** Static inspection of HTML, AI worker code, installed packages, and host Ultralytics config file.
12. **Technical impact:** Violates offline/air-gapped operation and leaks client/host IP and telemetry metadata to third-party servers while permitting unverified runtime downloads.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Misleads privacy-sensitive operators claiming "100% local on-premise / zero external CDN URLs"; breaks air-gapped deployments; creates GDPR/PDPA third-party transfer exposure.
14. **Scope and prerequisites:** All deployments with internet access (egress/telemetry) and all air-gapped deployments (runtime model/font failures).
15. **Why existing evidence is insufficient:** N/A — confirmed directly in code and host configuration.
16. **Related findings:** `VIMAS-AUD-DOC-001`, `VIMAS-AUD-DST-004`, `VIMAS-AUD-PRV-003`.

---

### VIMAS-AUD-PRV-005
1. **Finding ID:** `VIMAS-AUD-PRV-005`
2. **Short title:** Incomplete surveillance read/export audit trail, HTTP GET side-effect log deletion, mutable audit logs, and unthrottled audit-log flooding
3. **Severity:** MEDIUM
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Privacy/data-protection gap
7. **Affected component(s):** `backend/app/main.py`, `backend/app/api/routes/security.py`, `observations.py`, `backend/app/services/vehicles/service.py`, `security_logs.py`
8. **Affected workflow(s):** Plate/watchlist/evidence viewing, security log reading, user administration, screen navigation logging
9. **Exact evidence:** `main.py:296-355` (audits write methods only; case-sensitive `"Bearer "` misses `bearer `; deleted-user `actor_id` FK failure drops logs), `vehicles/service.py:678-695,708-780,972-982`, `observations.py:869-898`, `security.py:98-192,205,279,288-332`; [SRC-002] ISO 27001 A.8.15, [SRC-014] EDPB 3/2019.
10. **Observed condition:** (1) Viewing plate details, reading watchlists, downloading raw video/plate-crop evidence, and running unfiltered or date/site-filtered vehicle searches produce zero vehicle-domain access audit entries. (2) Admin user CRUD emits no structured before/after audit record (role changes, password resets, status changes). (3) `GET /api/security/logs` permanently deletes expired audit/system logs during a `GET` request, and `audit_logs` have no DB append-only protection or tamper-evident chaining. (4) Any `viewer` can flood `audit_logs` via unthrottled `POST /api/security/activity` (`254` `navigation.viewed` rows already in live DB).
11. **Reproduction/verification context:** Static inspection of audit middleware, security routes, and vehicle routes plus live DB `audit_logs` action distribution check.
12. **Technical impact:** Silent blind spots for surveillance data access and privilege changes; audit records can be dropped, deleted on read, or drowned in synthetic noise.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Inability to detect insider misuse of CCTV/ANPR data or prove chain-of-access accountability in investigations or regulatory audits.
14. **Scope and prerequisites:** All deployments.
15. **Why existing evidence is insufficient:** N/A — confirmed defect.
16. **Related findings:** `VIMAS-AUD-SEC-009`, `VIMAS-AUD-PRF-005`, `VIMAS-AUD-PRV-001`.

---

### VIMAS-AUD-PRV-006
1. **Finding ID:** `VIMAS-AUD-PRV-006`
2. **Short title:** Case privacy declassification on source unlink, unrestricted `viewer` access to internal case notes & staff roster, and unreviewed AI alerts resolvable as confirmed action
3. **Severity:** MEDIUM
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Privacy/data-protection gap
7. **Affected component(s):** `backend/app/api/routes/cases.py`, `backend/app/services/cases/service.py`
8. **Affected workflow(s):** F10 case viewing, source unlinking, case resolution, human-in-the-loop oversight
9. **Exact evidence:** `cases.py:57,66,125,156`, `cases/service.py:85-99,229-236,518,926-935,1043-1049`; [SRC-004], [SRC-007], [SRC-015].
10. **Observed condition:** (1) Unlinking a private event from an `IncidentCase` immediately exposes the case and all historical `CaseActivity` notes to all operators and `viewer`s; linking Operator B's private event into Operator A's case can lock Operator A out with 404. (2) All `GET /api/cases*` routes expose internal investigation notes, escalation/resolution summaries, `prior_resolutions_json`, and active admin/operator staff roster (`assignable_users`) to `viewer` accounts. (3) `transition_case` allows closing an `OPEN` case as `CONFIRMED_ACTION_TAKEN` even when every linked F02 event is `UNREVIEWED`, `MODEL_PROPOSED`, `UNCERTAIN`, or `HUMAN_REJECTED`.
11. **Reproduction/verification context:** Static code review of `cases.py` and `cases/service.py`.
12. **Technical impact:** Loss of confidentiality on private investigation notes and conversion of unreviewed probabilistic AI proposals into confirmed operational outcomes.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Exposure of sensitive HR/security notes to read-only viewers and automation-bias risk in incident reporting.
14. **Scope and prerequisites:** Any deployment utilizing F10 cases with `viewer` accounts or private video analyses.
15. **Why existing evidence is insufficient:** N/A — confirmed defect.
16. **Related findings:** `VIMAS-AUD-SEC-003`, `VIMAS-AUD-FNC-012`, `VIMAS-AUD-PRV-001`.

---

### VIMAS-AUD-AI-001
1. **Finding ID:** `VIMAS-AUD-AI-001`
2. **Short title:** VehicleDINO INT8 postprocessing unconditionally reads arbitrary DETR query index `0` (`arr[0, 0]`), ignoring detection scores and boxes
3. **Severity:** CRITICAL
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** AI/model-validity weakness
7. **Affected component(s):** `backend/app/services/ai/vehicle_worker.py`, `models/weights/vehicle_intelligence/vehicledino/`
8. **Affected workflow(s):** F11 experimental vehicle make/model/type inference (Stage 4)
9. **Exact evidence:** `backend/app/services/ai/vehicle_worker.py:356-415`, `models/weights/vehicle_intelligence/manifest.json:87-150`, `vehicledino_makes.json`, `vehicledino_models.json`; [SRC-028] HuggingFace `wms2537/VehicleDINO` model card (300 RT-DETR queries requiring `det_classes`/`det_boxes` selection).
10. **Observed condition:** `vehicle_worker.py:372-404` completely ignores `det_classes [B,300,5]` and `det_boxes [B,300,4]`, indexing `arr[0, 0]` (arbitrary query slot 0) for `makes`, `models`, and `vehicle_types`, while non-uniformly stretching tight vehicle crops to `560×560` into a full-scene detector and passing literal `"Unknown"` class labels through unnormalized — all while consuming **7,775.55 ms** (~7.8s) per crop on CPU.
11. **Reproduction/verification context:** Static inspection of `vehicle_worker.py` output tensor indexing verified against `manifest.json` tensor shapes and upstream VehicleDINO specification [SRC-028].
12. **Technical impact:** Make/model outputs reflect an arbitrary DETR query slot rather than the detected vehicle, rendering Stage 4 predictions scientifically invalid while imposing extreme CPU latency.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Operators enabling experimental make/model receive arbitrary vehicle brand/model attributions while live monitoring stalls.
14. **Scope and prerequisites:** Active whenever `vehicle_make_model_enabled=True` (and worker reloaded — see `AI-007`).
15. **Why existing evidence is insufficient:** N/A — confirmed deterministic decoding defect.
16. **Related findings:** `VIMAS-AUD-AI-005`, `VIMAS-AUD-AI-007`, `VIMAS-AUD-PRF-001`.

---

### VIMAS-AUD-AI-002
1. **Finding ID:** `VIMAS-AUD-AI-002`
2. **Short title:** Severe `fire_only` split collapse in `dfire_grouped` (`val=0`, `test=6` vs `train=1,158`), negative skew, zero hard negatives, and exact-dHash-only leakage checks
3. **Severity:** CRITICAL
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** AI/model-validity weakness
7. **Affected component(s):** `scripts/ai/remediate_dfire_leakage.py`, `/home/sadickgalole/datasets/dfire_grouped/leakage_remediation_report.json`, `/home/sadickgalole/datasets/dfire_prepared/preparation_metadata.json`, `models/weights/fire_smoke_yolo26n_fp32_640.onnx`
8. **Affected workflow(s):** Fire/smoke model training, early stopping, validation, ONNX parity selection, and held-out test evaluation
9. **Exact evidence:** `remediate_dfire_leakage.py:72-76,176-248`, `leakage_remediation_report.json` (`train=1,158`, `val=0`, `test=6` `fire_only`; `largest_group_size=1,119`; negative share `train=35.7%`, `val=66.6%`, `test=58.0%`), `preparation_metadata.json` (`hard_negatives_added=0`); [SRC-004] ISO 42001, [SRC-007] NIST AI RMF.
10. **Observed condition:** Greedy assignment of a 1,119-image connected component to `train` left **zero** standalone `fire_only` images in `val` and only **6** in `test`, severely skewed negative ratios across splits, added zero hard negatives (steam/fog/glare/welding), and checked only exact 64-bit dHash collisions (Hamming distance 0) with narrow sequential filename grouping.
11. **Reproduction/verification context:** Direct read-only inspection of dataset remediation JSON reports and Python grouping logic on host.
12. **Technical impact:** Model checkpoint selection (epoch 82) and validation parity never evaluated standalone flames without smoke; held-out test metrics cannot statistically verify standalone fire recall or confounder resistance.
13. **User, operational, safety, privacy, legal, security or distribution impact:** High safety risk of missed standalone fire incidents or excessive false alarms on real-world environmental confounders.
14. **Scope and prerequisites:** All deployments relying on `models/weights/fire_smoke_yolo26n_fp32_640.onnx`.
15. **Why existing evidence is insufficient:** N/A — confirmed directly in dataset split reports.
16. **Related findings:** `VIMAS-AUD-AI-003`, `VIMAS-AUD-AI-004`, `VIMAS-AUD-AI-006`.

---

### VIMAS-AUD-AI-003
1. **Finding ID:** `VIMAS-AUD-AI-003`
2. **Short title:** Zero reproducible training logs, held-out accuracy metrics (mAP/P/R/F1), or 60/60 ONNX parity artefacts exist on disk; all three Colab notebooks have 0 executed cells
3. **Severity:** CRITICAL
4. **Evidence status:** NOT VERIFIED
5. **Confidence:** High
6. **Defect type:** Test/verification gap
7. **Affected component(s):** `notebooks/colab_fire_smoke_{training,evaluation,export}.ipynb`, `models/weights/fire_smoke_yolo26n_fp32_640.onnx`, `docs/FIRE_SMOKE_*.md`, `docs/07-yolo-model-management.md`
8. **Affected workflow(s):** Fire/smoke model assurance, accuracy claim traceability, ONNX deployment verification
9. **Exact evidence:** All 3 Colab `.ipynb` files have `executed_cells=0, cells_with_outputs=0`; zero `results.csv`, `evaluation_summary.json`, `prediction_parity.json`, or `export_verification.json` exist in repo or host benchmark dirs; `docs/MIDSEMESTER_PPT_PROMPT.md:125` contains `[INSERT HELD-OUT TEST METRICS...]`; `FIRE_SMOKE_EVALUATION.md:97` & `FIRE_SMOKE_EXPORT.md:116` state Colab runs are still pending; [SRC-004], [SRC-007].
10. **Observed condition:** Not a single reproducible accuracy metric or PyTorch-vs-ONNX parity report exists anywhere on disk for the deployed safety-relevant Fire/Smoke ONNX model, while multiple docs simultaneously assert verified `60/60 (100%)` parity and completed Phase 5C evaluation.
11. **Reproduction/verification context:** Exhaustive file inspection of `notebooks/`, `docs/`, `models/`, `/home/sadickgalole/datasets/`, and `/home/sadickgalole/vimas-benchmarks/`.
12. **Technical impact:** Deployed fire/smoke detection accuracy, precision/recall trade-off, confidence threshold calibration (`0.25`/`0.35`), and FP32 ONNX numerical parity are completely unsubstantiated.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Deploying a fire/smoke alerting product without verifiable accuracy evidence creates severe life-safety and product-liability exposure.
14. **Scope and prerequisites:** All deployments using fire/smoke detection.
15. **Why existing evidence is insufficient:** Training, evaluation, and parity artefacts reside solely on an unverified external Google Drive or were never generated; committed notebooks contain zero outputs.
16. **Related findings:** `VIMAS-AUD-AI-002`, `VIMAS-AUD-AI-004`, `VIMAS-AUD-DOC-001`.

---

### VIMAS-AUD-AI-004
1. **Finding ID:** `VIMAS-AUD-AI-004`
2. **Short title:** Phase 5F temporal fire/smoke video validation is completely unexecuted (`manifests/` & `test/` empty, 0 `FA/hr` data, non-surveillance YouTube clips in calibration)
3. **Severity:** CRITICAL
4. **Evidence status:** NOT VERIFIED
5. **Confidence:** High
6. **Defect type:** Test/verification gap
7. **Affected component(s):** `scripts/ai/validate_fire_smoke_videos.py`, `/home/sadickgalole/datasets/vimas_fire_smoke_videos/`, `docs/FIRE_SMOKE_TEMPORAL_VALIDATION.md`, `docs/11-testing-and-limitations.md`
8. **Affected workflow(s):** Temporal fire/smoke alarm calibration, false-alarm-per-hour (`FA/hr`) assurance
9. **Exact evidence:** `/home/sadickgalole/datasets/vimas_fire_smoke_videos/manifests/` has `0` files; `test/` has `0` videos across all 5 subdirs; `calibration/{negative,hard_negative,smoke}/` are empty; `calibration/fire/` contains 4 YouTube aesthetic fireplace/particle clips; `/home/sadickgalole/vimas-benchmarks/phase5f/` does not exist; `docs/MIDSEMESTER_PPT_PROMPT.md:139` confirms temporal annotation/evaluation is incomplete; [SRC-004], [SRC-007].
10. **Observed condition:** Phase 5F temporal validation has never been executed. The `87/87` video validation cited across docs measures FFprobe/OpenCV decoding compatibility only, not fire/smoke detection recall, onset latency, or false-alarm rate under real surveillance scenes and confounders.
11. **Reproduction/verification context:** Direct filesystem inspection of `/home/sadickgalole/datasets/vimas_fire_smoke_videos/` and `/home/sadickgalole/vimas-benchmarks/`.
12. **Technical impact:** Temporal alarm suppression thresholds (`fire_smoke_interval=2.0s`, consecutive-frame logic) are uncalibrated against video evidence.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Unknown real-world false-alarm fatigue rate and unmeasured time-to-detect on actual fire/smoke video sequences.
14. **Scope and prerequisites:** All live and recorded fire/smoke alerting workflows.
15. **Why existing evidence is insufficient:** Zero ground-truth event timelines, zero test videos, zero negative/confounder video runs, and zero `FA/hr` reports exist.
16. **Related findings:** `VIMAS-AUD-AI-002`, `VIMAS-AUD-AI-003`, `VIMAS-AUD-DOC-001`.

---

### VIMAS-AUD-AI-005
1. **Finding ID:** `VIMAS-AUD-AI-005`
2. **Short title:** Zero labelled accuracy evaluation for Tanzanian license plates, OpenVINO attributes, or VehicleDINO; FastPlateOCR includes 0 African countries and distorts two-line plates
3. **Severity:** CRITICAL
4. **Evidence status:** NOT VERIFIED
5. **Confidence:** High
6. **Defect type:** AI/model-validity weakness
7. **Affected component(s):** `backend/app/services/ai/vehicle_worker.py`, `scripts/ai/setup_vehicle_intelligence.py`, `~/.cache/fast-plate-ocr/cct-s-v2-global-model/cct_s_v2_global_plate_config.yaml`, `models/weights/vehicle_intelligence/manifest.json`
8. **Affected workflow(s):** F11 ANPR license plate recognition, vehicle colour/type classification, experimental make/model classification
9. **Exact evidence:** `cct_s_v2_global_plate_config.yaml` lists 65 `plate_regions` with **0 African nations** and `keep_aspect_ratio: false` (`64×128` single-line resize); `setup_vehicle_intelligence.py:194-224` runs timing only on one synthetic OpenCV rectangle `"T 123 ABC"` without checking OCR correctness; `docs/11-testing-and-limitations.md:49` & `docs/F11_VEHICLE_INTELLIGENCE_AND_ANPR.md:20` acknowledge zero real-plate benchmarks; live DB shows 210 sightings (`190` no plate, `14` format-valid, `6` format-invalid, `0` reviewed); [SRC-026], [SRC-027], [SRC-007].
10. **Observed condition:** No labelled evaluation (CER, WER, exact-plate accuracy, day/night/angle/motion-blur recall, colour/type accuracy — note OpenVINO `barrier-0039` upstream bus accuracy is 68.57% [SRC-026]) exists on representative Tanzanian or East African vehicle data. Furthermore, the deployed global OCR model omits all African countries and squashes two-line Tanzanian rear/commercial/motorcycle plates into single-line `64×128` tensors.
11. **Reproduction/verification context:** Inspection of OCR config YAML, setup script, docs, host `/home/sadickgalole/datasets/`, and read-only live DB `vehicle_sightings` statistics.
12. **Technical impact:** Unknown and structurally disadvantaged ANPR accuracy on local Tanzanian/EAC plate fonts, layouts, dust, glare, and nighttime scenes.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Risk of missed watchlist vehicles or false watchlist matches accusing innocent motorists, especially given unverified accuracy and disconnected review workflows.
14. **Scope and prerequisites:** All deployments using F11 Vehicle Intelligence / ANPR.
15. **Why existing evidence is insufficient:** Zero labelled ground-truth evaluation datasets or reproducible benchmark metrics exist.
16. **Related findings:** `VIMAS-AUD-AI-001`, `VIMAS-AUD-AI-007`, `VIMAS-AUD-AI-008`, `VIMAS-AUD-DOC-003`.

---

### VIMAS-AUD-AI-006
1. **Finding ID:** `VIMAS-AUD-AI-006`
2. **Short title:** Silent AI worker and stage failures masquerade as "no detection" across live fire/smoke monitoring and F11 vehicle intelligence
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Safety/reliability weakness
7. **Affected component(s):** `backend/app/services/monitoring/manager.py`, `backend/app/services/ai/vehicle_worker.py`, `vehicle_runtime.py`, `backend/app/services/vehicles/pipeline.py`
8. **Affected workflow(s):** Live dual-model hazard monitoring, live & offline F11 vehicle enrichment
9. **Exact evidence:** `manager.py:445-456,986-1020,1132-1134`, `vehicle_worker.py:90-105,298-300,344-345,415-416,488`, `vehicle_runtime.py:278-279,318-320,332-335`, `vehicles/pipeline.py:110-131`; [SRC-001] ISO 25010 Safety, [SRC-004].
10. **Observed condition:** (1) If `FireSmokeDetector.load()` fails while a general model exists, monitoring starts silently without fire/smoke detection. (2) If `fire_detector.predict_frame()` crashes at runtime, `any_ok = general_ok or fire_ok` remains `True`, keeping `pipeline.status = "online"` and `pipeline.last_error = None` while reporting zero fire/smoke detections. (3) In `vehicle_worker.py`, failed stage loads/inferences still return `ok: True` with error keys never inspected by `pipeline.py`, and worker failure returns `{"vehicles_processed": 0, "plates_read": 0}` with no error surfaced.
11. **Reproduction/verification context:** Static inspection of exception handling and status propagation in `manager.py`, `vehicle_worker.py`, `vehicle_runtime.py`, and `vehicles/pipeline.py`.
12. **Technical impact:** Operators and downstream APIs cannot distinguish a genuinely clear frame from a crashed hazard detector or broken ANPR/OCR pipeline.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Critical safety blind spot where a site displays "online / healthy / zero hazards" while fire/smoke inference is completely dead.
14. **Scope and prerequisites:** Any live monitoring or F11 analysis experiencing worker failure, missing venv, or model load error.
15. **Why existing evidence is insufficient:** N/A — confirmed defect.
16. **Related findings:** `VIMAS-AUD-PRF-002`, `VIMAS-AUD-PRF-005`, `VIMAS-AUD-AI-007`.

---

### VIMAS-AUD-AI-007
1. **Finding ID:** `VIMAS-AUD-AI-007`
2. **Short title:** Unlabeled ONNX models silently default to `{0: "fire", 1: "smoke"}`, end-to-end truncation drops valid detections, JPEG recompression degrades plate crops, and `make_model_enabled` wiring is inert
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** AI/model-validity weakness
7. **Affected component(s):** `backend/app/services/ai/onnx_worker.py`, `pt_worker.py`, `yolo.py`, `vehicle_runtime.py`, `vehicle_worker.py`, `monitoring/manager.py`
8. **Affected workflow(s):** ONNX model registration/inference, YOLO device selection, F11 crop IPC & runtime toggling
9. **Exact evidence:** `onnx_worker.py:216-235,345-357`, `pt_worker.py:194`, `yolo.py:246`, `vehicle_runtime.py:124-127,272-294`, `vehicle_worker.py:47-54,349`, `manager.py:173-195`.
10. **Observed condition:** (1) `create_ort_cpu_session` silently assigns `DEFAULT_FIRE_SMOKE_CLASSES = {0: "fire", 1: "smoke"}` to any ONNX model lacking `names` metadata whose output is `[1,6,A]` or outside `[1,5..256,A]` (including arbitrary `[1,300,6]` end-to-end models). (2) End-to-end Layout A truncates `[:max_det]` before confidence sorting and before `allowed_classes` filtering. (3) `pt_worker.py:194` hardcodes `device="cpu"` ignoring configured `device`. (4) `vehicle_runtime.py:283-294` lossy-JPEG-compresses (`Q=92`) and base64-encodes vehicle crops before plate detection/OCR. (5) Enabling `make_model_enabled=True` per analysis job or via `POST /api/monitoring/vehicle-intelligence` never restarts `vehicle_intelligence_session` to load `dino_sess`, silently returning `make_model: None`, while switching `vehicle_ocr_model` in one job resets the shared global singleton worker used by live monitoring.
11. **Reproduction/verification context:** Static inspection across all AI worker/runtime modules.
12. **Technical impact:** Misclassified arbitrary ONNX models, degraded OCR input fidelity, silent no-op make/model toggles, and cross-feature worker resets.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Operators can mistakenly register an unrelated ONNX model as a fire/smoke detector or toggle vehicle features that silently do nothing.
14. **Scope and prerequisites:** All AI inference workflows using custom ONNX models or F11 configuration toggles.
15. **Why existing evidence is insufficient:** N/A — confirmed defect.
16. **Related findings:** `VIMAS-AUD-AI-001`, `VIMAS-AUD-AI-006`, `VIMAS-AUD-SEC-005`.

---

### VIMAS-AUD-AI-008
1. **Finding ID:** `VIMAS-AUD-AI-008`
2. **Short title:** Tanzanian/EAC plate regex gaps, overlapping-traffic plate misassociation, lost live tracks on stop, and disconnected F11 review vs watchlist alert lifecycle
3. **Severity:** MEDIUM
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** AI/model-validity weakness
7. **Affected component(s):** `backend/app/services/vehicles/plates.py`, `pipeline.py`, `service.py`, `backend/app/services/ai/vehicle_worker.py`, `backend/app/services/monitoring/manager.py`
8. **Affected workflow(s):** F11 plate classification, vehicle-to-plate matching, live vehicle flushing, human review & watchlist alerts
9. **Exact evidence:** `plates.py:21-40,109-231`, `pipeline.py:90-106`, `vehicle_worker.py:284`, `manager.py:1164-1208,1463-1467`, `vehicles/service.py:231-256,364-370,798-840`.
10. **Observed condition:** (1) `plates.py` contains dead buggy regex `_TZ_ORDINARY_STRICT_RE` (matches `T 100 AAA`), omits Tanzanian `SMZ`/Zanzibar forces/`IT`/non-`T` diplomatic (`CD`/`UN`/`CMD`)/`EAC`/dealer/vanity plates, misattributes foreign `Z###AA` plates to Zanzibar, and recognizes zero neighboring EAC country formats (Kenya/Uganda/Rwanda/Zambia/Malawi/DRC). (2) Zero-margin cropping without cross-vehicle deduplication assigns one vehicle's plate to adjacent overlapping vehicles; missing `track_id` generates per-frame duplicate sightings; stopping live monitoring discards the last 10s of active vehicle tracks; updating existing `source_scope_key` drops sharper crops/observations. (3) `action="CORRECT"` never re-evaluates or clears watchlist matches; `action="REJECT"` leaves the linked watchlist `Event` active; `verified_plate=""` silently reverts display to uncorrected OCR; `ADD_NOTE` stamps `reviewed_by_id`/`reviewed_at` while staying `UNREVIEWED`.
11. **Reproduction/verification context:** Static inspection of `plates.py`, `pipeline.py`, `manager.py`, and `vehicles/service.py`.
12. **Technical impact:** Misattributed plates in dense traffic, missed/false watchlist alerts after human review, and lost live sightings on stop/reconnect.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Inaccurate vehicle records, false alarms remaining active after rejection, and misclassified legitimate Tanzanian/EAC traffic.
14. **Scope and prerequisites:** All deployments operating F11 ANPR on live or recorded traffic.
15. **Why existing evidence is insufficient:** N/A — confirmed defect.
16. **Related findings:** `VIMAS-AUD-AI-005`, `VIMAS-AUD-PRV-001`, `VIMAS-AUD-PRF-003`.

---

### VIMAS-AUD-FNC-001
1. **Finding ID:** `VIMAS-AUD-FNC-001`
2. **Short title:** `POST /api/monitoring/start` unconditionally crashes with `RuntimeError: no running event loop`
3. **Severity:** CRITICAL
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Functional defect
7. **Affected component(s):** `backend/app/api/routes/monitoring.py`
8. **Affected workflow(s):** Starting live AI monitoring from the UI or API
9. **Exact evidence:** `backend/app/api/routes/monitoring.py:59-66` (`@router.post("/start")` synchronous `def start(...)` calls `loop = asyncio.get_running_loop()` unconditionally on line 66 outside `try:` at line 94); zero tests invoke `/api/monitoring/start`; [SRC-001] ISO 25010 Functional Suitability.
10. **Observed condition:** FastAPI dispatches synchronous route functions (`def`, not `async def`) into an AnyIO worker thread where no asyncio event loop is running. Calling `asyncio.get_running_loop()` raises `RuntimeError: no running event loop` on every single HTTP invocation before `monitoring_service.start()` is reached.
11. **Reproduction/verification context:** Static inspection confirmed via Python `asyncio.to_thread(asyncio.get_running_loop)` verification.
12. **Technical impact:** HTTP `500 Internal Server Error` on 100% of calls to `POST /api/monitoring/start`.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Core live camera AI monitoring cannot be started through the HTTP API or frontend UI at all.
14. **Scope and prerequisites:** Every deployment attempting to start live monitoring via HTTP API.
15. **Why existing evidence is insufficient:** N/A — confirmed deterministic crash.
16. **Related findings:** `VIMAS-AUD-DOC-002`, `VIMAS-AUD-PRF-003`.

---

### VIMAS-AUD-FNC-002
1. **Finding ID:** `VIMAS-AUD-FNC-002`
2. **Short title:** Undefined `logger` in `observations/service.py:2224-2230` crashes F02 video-analysis ingestion whenever F05 derives events or errors, rolling back all rows silently
3. **Severity:** CRITICAL
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Functional defect
7. **Affected component(s):** `backend/app/services/observations/service.py`, `backend/app/services/analysis/jobs.py`
8. **Affected workflow(s):** Video analysis job completion, F02 observation ingestion, F05 auto-evaluation, F11 vehicle sighting persistence, F02 backfill
9. **Exact evidence:** `backend/app/services/observations/service.py:1-55` (never imports `logging` or defines `logger`), `2224-2233` (calls `logger.info(...)` and `logger.exception(...)`), `2268-2288` (`backfill_unindexed_completed_jobs`), `jobs.py:1711-1760` (swallows exception in `finally:`).
10. **Observed condition:** Whenever a completed `VideoAnalysisJob` linked to a `camera_inventory_id` triggers any F05 analytics event (or raises any exception during F05 evaluation), `observations/service.py:2224` or `2230` raises `NameError: name 'logger' is not defined`. Because `jobs.py:1735-1760` catches all exceptions in `finally:`, the entire F02/F05/F11 DB transaction rolls back silently, leaving `f02_ingested_at=None` and zero detections, tracks, events, evidence assets, or vehicle sightings persisted.
11. **Reproduction/verification context:** Static inspection + repo-wide grep confirming `logger` is never defined in `observations/service.py`.
12. **Technical impact:** Silent total loss of canonical F02/F05/F11 database records for camera-linked video analyses and rollback of up to 100 jobs in backfill batches.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Analysis jobs appear `COMPLETED` in the UI while producing zero searchable events, tracks, reports, or vehicle sightings.
14. **Scope and prerequisites:** Any completed video analysis job linked to a `camera_inventory_id` that triggers an F05 event or F05 error.
15. **Why existing evidence is insufficient:** N/A — confirmed deterministic `NameError`.
16. **Related findings:** `VIMAS-AUD-FNC-006`, `VIMAS-AUD-DOC-002`.

---

### VIMAS-AUD-FNC-003
1. **Finding ID:** `VIMAS-AUD-FNC-003`
2. **Short title:** System Settings UI (`Settings.tsx`) is permanently non-functional (scalar-only filter vs nested API) and 4 of 5 backend setting sections are unread dead config
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Functional defect
7. **Affected component(s):** `frontend/src/views/Settings.tsx`, `backend/app/api/routes/system.py`
8. **Affected workflow(s):** Administrator system configuration (`Settings` view, `GET/PUT /api/settings`)
9. **Exact evidence:** `backend/app/api/routes/system.py:22-28,79-137` (`GET /api/settings` returns nested dicts `vehicle_intelligence`, `site`, `inference`, `recording`, `appearance`; 4 of 5 never read by backend; silently coerces invalid values), `frontend/src/views/Settings.tsx:161-171,390-396,514-564` (filters `editable` to top-level scalars only).
10. **Observed condition:** Because `GET /api/settings` returns zero top-level scalar fields, `Settings.tsx` always evaluates `editable.length === 0` and displays `"No editable settings returned"`. Structured fields (`vehicle_intelligence`) are rendered read-only inside `<pre>` only when `advancedMode` is enabled. Even when `PUT /api/settings` is called directly via API, `site`, `inference`, `recording`, and `appearance` are never read anywhere in the backend.
11. **Reproduction/verification context:** Direct cross-check of `system.py` response structure against `Settings.tsx` rendering logic and repo-wide grep for `AppSetting` keys.
12. **Technical impact:** Complete functional breakdown of the Settings UI and misleading persistence of inert configuration keys.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Administrators cannot configure retention, ANPR, inference, or recording parameters from the Settings screen.
14. **Scope and prerequisites:** All `admin` users opening the Settings screen.
15. **Why existing evidence is insufficient:** N/A — confirmed defect.
16. **Related findings:** `VIMAS-AUD-PRV-002`, `VIMAS-AUD-DOC-002`.

---

### VIMAS-AUD-FNC-004
1. **Finding ID:** `VIMAS-AUD-FNC-004`
2. **Short title:** Deterministic functional crashes & broken filters: F05 `event_type` always 422, bulk import crashes on `SiteZone.code=None`, `seed_demo.py` crashes on `Site.code NOT NULL`, and F01 archive/hierarchy drift
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Functional defect
7. **Affected component(s):** `backend/app/api/routes/analytics.py`, `backend/app/services/connectivity/bulk_import.py`, `scripts/seed_demo.py`, `backend/app/api/routes/sites.py`, `cameras.py`, `rules.py`, `models.py`
8. **Affected workflow(s):** F05 event filtering, F03 bulk camera import, demo seeding, F01 site/zone/camera lifecycle, legacy `PATCH` routes
9. **Exact evidence:** `analytics.py:662-666` vs `analytics/service.py:49` (`.lower()` vs uppercase `F05_EVENT_TYPES`), `bulk_import.py:602,1242` (`z.code.upper()` on nullable `SiteZone.code`), `seed_demo.py:17,22-24` vs `models.py:114`, `sites.py:457-485,779-805,1022,1037-1052`, `rules.py:41,60`, `cameras.py:48,52,176-203`, `models.py:255-322`.
10. **Observed condition:** (1) `GET /api/analytics/events?event_type=...` lowercases the parameter and compares against uppercase `F05_EVENT_TYPES`, returning HTTP 422 for every valid type. (2) Creating any `SiteZone` with `code=None` breaks `bulk-import/validate` and `apply` globally with `AttributeError`. (3) `seed_demo.py` crashes with `IntegrityError` on `Site.code NOT NULL`. (4) F01 `archive_site`/`archive_camera` ignore operational `Camera`/recorders/connections/regions/streams; `update_zone` breaks `cam.area_id == zone.area_id`; editing `camera_type` downgrades F03 capability certainty; `PATCH` on `/api/rules`, `/api/zones`, and `/api/cameras` overwrites omitted fields with defaults (and `/api/cameras` breaks IPv6 brackets and uppercase `RTSP://`); `/api/models/{id}/load` returns `class_names` as a `dict` instead of `list[str]` and never loads models into `monitoring_service`.
11. **Reproduction/verification context:** Static inspection across all cited routes and scripts.
12. **Technical impact:** Guaranteed HTTP 422/500 crashes and silent metadata corruption across core administrative workflows.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Broken filtering, unusable bulk import whenever optional zone codes are omitted, broken demo setup, and orphaned operational devices on archival.
14. **Scope and prerequisites:** All deployments invoking these standard administrative endpoints or scripts.
15. **Why existing evidence is insufficient:** N/A — confirmed defects.
16. **Related findings:** `VIMAS-AUD-DB-003`, `VIMAS-AUD-DOC-002`.

---

### VIMAS-AUD-FNC-005
1. **Finding ID:** `VIMAS-AUD-FNC-005`
2. **Short title:** Legacy `RuleEngine` fails open to whole-frame triggers on missing/disabled/deleted zones, self-matches same-class proximity, clobbers multi-line state, and leaks memory
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Functional defect
7. **Affected component(s):** `backend/app/services/rules/engine.py`, `backend/app/api/routes/rules.py`
8. **Affected workflow(s):** Live monitoring rule evaluation (`restricted_zone`, `proximity`, `line_crossing`, `time_schedule`)
9. **Exact evidence:** `rules/engine.py:19-108` (`lines 22-23,42-51,56,61-66,71-78,84-98,105-106`), `rules.py:37-71`.
10. **Observed condition:** (1) `applies` defaults to `True`; if `zone` is missing, disabled, or deleted (`monitoring_rules.zone_id` lacks FK), `restricted_zone` rules trigger on every detection anywhere in the frame; `zone_by_id` ignores `zone.camera_id`. (2) `proximity` with `class_a == class_b` matches each detection against itself (`hypot(0, 0) <= threshold`). (3) `line_crossing` tests the infinite line instead of finite segment `[a, b]`, misses points landing on the line (`side == 0`), and keys `_previous_centers` by `(camera_id, track)` without `rule_id`, clobbering multi-line rules. (4) `class_a` picks arbitrarily from an unordered `set`; `time_schedule` is inert; malformed unvalidated JSON crashes the monitoring thread; `_last_trigger` and `_previous_centers` grow unboundedly and lack thread synchronization across camera threads (`manager.py:114`).
11. **Reproduction/verification context:** Full line-by-line inspection of `rules/engine.py` and `rules.py`.
12. **Technical impact:** False-positive alert floods, missed multi-line crossings, thread crashes, and unbounded RAM growth.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Disabling or deleting a restricted zone silently converts it into a whole-frame alert storm; operator alert fatigue and unreliable alerting.
14. **Scope and prerequisites:** Any deployment using legacy monitoring rules/zones.
15. **Why existing evidence is insufficient:** N/A — confirmed defects.
16. **Related findings:** `VIMAS-AUD-DB-003`, `VIMAS-AUD-DB-004`, `VIMAS-AUD-PRF-003`.

---

## 3. Detailed Findings Entries (36–70)

---

### VIMAS-AUD-FNC-006
1. **Finding ID:** `VIMAS-AUD-FNC-006`
2. **Short title:** F05 empty live frames freeze occupancy and report `STALE_OBSERVATIONS`, dead-band misses line crossings, and `SpatialAnalyticsEngine` leaks memory unboundedly
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Functional defect
7. **Affected component(s):** `backend/app/services/analytics/engine.py`, `geometry.py`, `service.py`, `regions.py`, `backend/app/api/routes/analytics.py`, `monitoring/manager.py`
8. **Affected workflow(s):** F05 live occupancy/entry/exit/dwell/line-crossing analytics, recorded job evaluation, analytics event query
9. **Exact evidence:** `analytics/service.py:163-292,355-468` (`if not obs_batch: return []` at line 451), `analytics/engine.py:179,190,231,338-372,583,760-780`, `analytics/geometry.py:72,313,322-352,396`, `analytics.py:391,583-628,670-678`.
10. **Observed condition:** (1) `process_live_frame()` returns early on empty frames without updating `last_observed_at` or expiring departed tracks, freezing occupancy at its previous non-zero count and then marking healthy empty live cameras `STALE_OBSERVATIONS` (`current_occupancy=None`) instead of `0`. (2) `evaluate_line_crossing()` rejects steps landing inside `[-dead_band, +dead_band]` while `engine.py:364` unconditionally overwrites `last_anchor`, causing missed `LINE_CROSSING` events. (3) `_cooldowns` and `unique_tracks_seen` grow unboundedly in live monitoring. (4) Dwell timers use wall-clock UTC (vulnerable to NTP shifts), reset on continuity gaps, and operate in unscaled aspect-distorted `[0,1]×[0,1]` coordinates. (5) Live F05 events lack `source_id`/`EventTrack`/`EventDetection`/snapshot links; `evaluate_recorded_job_analytics` re-evaluates `SUPERSEDED` tracks; `GET /api/analytics/events?region_id=...` ignores indexed `Event.analytics_region_id` and filters 1,000 unscoped rows in Python; `_load_rules_cached()` races with `invalidate_region`.
11. **Reproduction/verification context:** Static inspection across `analytics/` and `routes/analytics.py`.
12. **Technical impact:** False stale status on empty rooms, silent missed line crossings, unbounded memory growth, and truncated region queries.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Unreliable occupancy counts, missed perimeter/entrance crossings, and degraded long-running stability.
14. **Scope and prerequisites:** Any deployment utilizing F05 spatial analytics regions on live or recorded video.
15. **Why existing evidence is insufficient:** N/A — confirmed defects.
16. **Related findings:** `VIMAS-AUD-FNC-002`, `VIMAS-AUD-FNC-004`, `VIMAS-AUD-PRF-005`.

---

### VIMAS-AUD-FNC-007
1. **Finding ID:** `VIMAS-AUD-FNC-007`
2. **Short title:** F03 NVR search & retrieval ignore requested `start_time_utc`, lack FFmpeg timeouts/size caps/restart recovery, leak preview stream slots, and omit PTZ shutdown stop
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Functional defect
7. **Affected component(s):** `backend/app/services/connectivity/onvif.py`, `nvr.py`, `rtsp.py`, `ptz.py`, `state_machine.py`, `backend/app/api/routes/connectivity.py`, `backend/app/main.py`
8. **Affected workflow(s):** F03 live preview streaming, ONVIF Profile G NVR search & clip download, manual PTZ control
9. **Exact evidence:** `rtsp.py:433,537-543,625-647,733-835`, `onvif.py:133-143,916-968`, `nvr.py:322,449-490,546-600`, `ptz.py:68-79,219-284`, `connectivity.py:345,368,519,868,1168`, `main.py:194-262`.
10. **Observed condition:** (1) `ManagedStreamSession.last_consumer_released_at` defaults to `None`, so starting a preview via `/stream/start` without opening/closing `/stream/preview` permanently leaks 1 of 4 preview slots; `latest_jpeg` is never cleared on disconnect (stale frames); active sessions ignore updated credentials/host. (2) `OnvifClient.find_recordings()` never includes `start_time_utc`/`end_time_utc` in `<tse:FindRecordings>` and never sends `<tse:EndSearch>`; `_default_ffmpeg_downloader()` omits `start_time_utc`, lacks `-rw_timeout`, wall-clock timeout, and `-fs` cap, spawns untracked daemon threads (`connectivity.py:1168`), strands `downloading` tasks and `.mp4.part` files on restart, and reads nonexistent `nominal_fps`/`video_codec` keys (`nvr.py:597-598`). Zero vendor adapters exist in `ADAPTER_REGISTRY`. (3) PTZ `_safe_auto_stop()` swallows exceptions silently (`except Exception: pass`), reports `auto_stop_issued=True` before running, lacks per-camera mutexes, and is never triggered on backend shutdown. (4) `build_wsse_header()` ignores device clock skew; `force=True` bypasses state-machine validation across routes; blocking `iter_mjpeg()` runs in FastAPI's AnyIO threadpool.
11. **Reproduction/verification context:** Static inspection across all F03 connectivity modules.
12. **Technical impact:** Permanent preview slot exhaustion, wrong time-window NVR downloads, hung downloads, disk exhaustion, and physical PTZ movement left running after shutdown or failed stop.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Broken evidence retrieval from NVRs, live wall stream lockouts, and uncontrolled physical camera movement.
14. **Scope and prerequisites:** Any deployment using F03 RTSP preview, ONVIF/NVR retrieval, or PTZ cameras.
15. **Why existing evidence is insufficient:** N/A — confirmed defects (and physical devices remain `NOT_HARDWARE_VERIFIED`).
16. **Related findings:** `VIMAS-AUD-PRF-002`, `VIMAS-AUD-SEC-013`, `VIMAS-AUD-DOC-003`.

---

### VIMAS-AUD-FNC-008
1. **Finding ID:** `VIMAS-AUD-FNC-008`
2. **Short title:** F06 search maps NVR recordings to nonexistent `RETRIEVED_RECORDING`, collides Swahili clock times with relative durations, drops time-of-day/multi-day clauses, defaults to UTC, and returns `f05_rule_type=null`
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Functional defect
7. **Affected component(s):** `backend/app/services/search/parser.py`, `service.py`, `schemas.py`, `backend/app/api/routes/search.py`
8. **Affected workflow(s):** F06 English/Swahili natural-language event search, structured search, CSV export
9. **Exact evidence:** `parser.py:8-11,114-120,303-320,378-379,483-509,540,641-652,669-676,720-745,874-1064`, `search/service.py:75-93,275-386,405-513,697-796,943,1032-1065`, `search/schemas.py:65,166`.
10. **Observed condition:** (1) Maps NVR/retrieved recording queries to nonexistent `source_type="RETRIEVED_RECORDING"` instead of canonical `"NVR_RECORDING"`, always returning 0 results. (2) `EVENT_TYPE_TO_F05_RULE` looks up lowercase keys against uppercase persisted F05 event types, always returning `f05_rule_type=null`. (3) Swahili `m_rel_sw` makes `zilizopita` optional, misparsing clock times (`"saa 09:00 hadi 11:00 tarehe 12 Desemba"`) as `now - 9 hours` and dropping explicit dates. (4) Time-of-day modifiers (`"yesterday morning"`, `"last night"`) are silently stripped via `_STOP_WORDS`; multi-day ranges silently truncate to day 1; default timezone is `"UTC"` instead of site timezone (`Africa/Dar_es_Salaam`); naive `reference_time` uses host OS timezone; `"left"`/`"juu"`/`"chini"`/`"taarifa"` trigger spurious filters; `"daladala"` omitted from `has_vehicle_context`. (5) Track-linked vehicle sightings match filters but return `vehicle_sighting: null`; `has_evidence` ignores job-level assets/disk presence; `export_search_results_csv` uses non-atomic multi-query `OFFSET` pagination; `unsupported_nl_note` contradicts F11; 403-vs-404 creates a private-event existence oracle; `func.lower()`/`upper()` defeats B-tree indexes.
11. **Reproduction/verification context:** Static inspection across `search/parser.py`, `service.py`, and `schemas.py`.
12. **Technical impact:** Silent zero-result NVR searches, shifted/truncated time filters, null F05 rule metadata, and slow/non-atomic CSV exports.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Investigators relying on English/Swahili natural-language search silently miss critical surveillance incidents during incident response.
14. **Scope and prerequisites:** All users executing F06 event search or CSV exports.
15. **Why existing evidence is insufficient:** N/A — confirmed defects.
16. **Related findings:** `VIMAS-AUD-SEC-014`, `VIMAS-AUD-SEC-016`, `VIMAS-AUD-PRV-001`.

---

### VIMAS-AUD-FNC-009
1. **Finding ID:** `VIMAS-AUD-FNC-009`
2. **Short title:** F07 analytics biases `f09_probe_success_rate` up to 15× via heartbeat compaction, truncates top-30 COCO classes & un-ordered 50k/5k caps, hardcodes `360s` staleness, and lacks any PDF export endpoint
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Functional defect
7. **Affected component(s):** `backend/app/services/reports/service.py`, `schemas.py`, `backend/app/api/routes/reports.py`, `backend/pyproject.toml`
8. **Affected workflow(s):** F07 operational dashboard, period report generation, CSV & PDF reporting
9. **Exact evidence:** `reports/service.py:100-193,223-227,262-282,329-336,366-425,461-466,540-570,657-825,1017-1093`, `reports/schemas.py:14,48,135-147,341-374`, `routes/reports.py:1-77`, `health_monitoring/service.py:258-271`; verified `.venv` has no `reportlab` and zero `/export.pdf` route exists.
10. **Observed condition:** (1) `f09_probe_success_rate` divides persisted healthy observations (compacted to 1,800s) by total persisted observations (every 120s failure persisted), understating true success rate by up to 15×. (2) `detections_by_class` and `tracks_by_class` apply `.limit(30)` before computing totals, silently dropping COCO classes #31–80; un-ordered caps at `50,000` (timeseries/tracks/F05/turnaround) and `5,000` (F10 cases) truncate silently; `events_by_camera` drops legacy `camera_id`; `reviews_total_in_period` omits backlog reviews of prior events; F10 open-backlog metrics mix live `now_utc` into historical reports and reopened cases erase prior resolutions. (3) Hardcodes `360.0s` staleness instead of reading F09 policy, counts archived devices, and omits unprobed active devices. (4) No `/api/reports/export.pdf` route or PDF renderer exists, while `get_reports_meta` misleads operators into thinking installing `reportlab` enables it; `export_report_csv` omits F09/F10/site/area/zone/F05/review sections and ignores `MAX_CSV_EXPORT_ROWS`. (5) DST fall-back hours collapse into one bucket; naive `reference_time` uses host OS timezone; `UNAVAILABLE_METRICS` contradicts included F09 data.
11. **Reproduction/verification context:** Static inspection + `.venv` `find_spec('reportlab')` runtime verification.
12. **Technical impact:** Silent mathematical distortion of operational KPIs, cross-module metric discrepancies (F07 vs F08/F09/F10), and non-existent PDF reporting.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Management and institutional compliance reports contain systematically biased uptime figures and truncated counts.
14. **Scope and prerequisites:** All deployments generating F07 dashboards, reports, or exports.
15. **Why existing evidence is insufficient:** N/A — confirmed defects.
16. **Related findings:** `VIMAS-AUD-SEC-014`, `VIMAS-AUD-FNC-010`, `VIMAS-AUD-FNC-011`.

---

### VIMAS-AUD-FNC-010
1. **Finding ID:** `VIMAS-AUD-FNC-010`
2. **Short title:** F08 track proximity & trajectory distort geometry by aspect ratio (1.78× on 16:9), starve tracks via global SQL `LIMIT`, expose O(N²·M²) CPU DoS, and contradict F11 in `/api/tracks/capabilities`
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Functional defect
7. **Affected component(s):** `backend/app/services/tracks/proximity.py`, `trajectory.py`, `service.py`, `capabilities.py`, `schemas.py`, `backend/app/api/routes/tracks.py`
8. **Affected workflow(s):** F08 track search, trajectory visualization, same-source proximity analysis, capability reporting
9. **Exact evidence:** `proximity.py:37-105,155-201`, `trajectory.py:27,50-71,252-254,293-305,331`, `tracks/service.py:77-83,108,126-156,349-380,469,528-545,685,719,732,854-899`, `capabilities.py:41-72,107-170,183-184`.
10. **Observed condition:** (1) Normalized `[0,1]×[0,1]` coordinates are evaluated isotropically without frame aspect ratio (`MediaSource.width/height`), distorting 16:9 horizontal vs vertical distances and angles by 1.78× while ignoring bounding-box scale. (2) `query_same_source_proximity` uses one global SQL `.limit(len(track_ids)*300)` ordered by `(track_id, sequence_index)`; one long track (>300 obs) starves all subsequent tracks, which `proximity.py:158` falsely classifies as `tracks_abstained_uncertain_ts`; `_match_track_pair` is order-dependent, midpoints can be non-monotonic, and worst-case `1,225 × 300 × 300` (~110M loop iterations) enables single-request CPU exhaustion. (3) `/api/tracks/capabilities` hardcodes ANPR/colour/make-model as unsupported despite F11 and ignores `ModelConfig.metadata_json["class_map"]`. (4) `compute_track_stats` ignores `track_scope` in detections and caps snapshot joins at `100`; `get_track_intelligence_detail` truncates at 5,000 obs (distorting duration/direction) and leaks cross-user `EvidenceAsset` rows when `tr.job_id is None`.
11. **Reproduction/verification context:** Static inspection of all F08 modules.
12. **Technical impact:** Missed or skewed proximity/trajectory analytics, misleading abstention explanations, CPU exhaustion DoS, and contradictory capability metadata.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Unreliable investigative trajectory/co-occurrence conclusions and single-request API freeze on the 2-core host.
14. **Scope and prerequisites:** Any deployment using F08 track intelligence on 16:9/9:16 cameras or multi-track videos.
15. **Why existing evidence is insufficient:** N/A — confirmed defects.
16. **Related findings:** `VIMAS-AUD-SEC-003`, `VIMAS-AUD-FNC-009`, `VIMAS-AUD-DOC-001`.

---

### VIMAS-AUD-FNC-011
1. **Finding ID:** `VIMAS-AUD-FNC-011`
2. **Short title:** F09 health monitoring flips sustained outages to `UNKNOWN` (480s backoff > 360s stale threshold), breaks hysteresis (`recovery>=3`), blocks past `cycle_budget_seconds`, and lacks multi-worker failover/locks
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Functional defect
7. **Affected component(s):** `backend/app/services/health_monitoring/classifier.py`, `probes.py`, `service.py`, `worker.py`, `schemas.py`, `backend/app/main.py`, `connectivity/nvr.py`
8. **Affected workflow(s):** F09 automated & manual camera/recorder health monitoring, outage incident lifecycle
9. **Exact evidence:** `classifier.py:150-185,280-335`, `health_monitoring/service.py:132-214,303-350,395-429,536-625,775,939`, `worker.py:90-173,201-280,304,347`, `probes.py:96-109,283-360,432-457`, `nvr.py:177-189`, `main.py:197-202,227`, `models.py:2442`.
10. **Observed condition:** (1) Default exponential backoff reaches `480s` at failure #4, exceeding default `stale_threshold_seconds = 360s` and flipping sustained `OFFLINE` outages into `UNKNOWN` (stale). (2) `DEGRADED` increments `consecutive_failures` (single timeout after `DEGRADED` opens incident); with `recovery_threshold >= 3`, Probe #2 flips status to `HEALTHY` while leaving the incident `OPEN`. (3) `with ThreadPoolExecutor(...) as pool:` blocks on `shutdown(wait=True)` past `cycle_budget_seconds`; single slow cameras/NVRs run 58s–88s because `OnvifProfileGRecorderAdapter` ignores `probe_timeout_seconds`. (4) Local `fcntl.flock` provides zero cross-container coordination and zero leader failover if the leader uvicorn worker exits; `/meta` lies (`running: false`) on non-leader workers; SQLite skips worker completely. (5) Unlocked selects + missing partial unique index allow duplicate permanently unresolvable `OPEN` incidents; manual-check cooldown is written *after* probing (burst bypass); SDP-only FFprobe marks frozen streams `HEALTHY`; `first_failure_at` is overwritten before incident creation; vault decryption errors misclassify as remote auth failure; archiving devices strands `OPEN` incidents; F09 never syncs `CameraConnection.connection_state`.
11. **Reproduction/verification context:** Static inspection of all F09 modules and `main.py`.
12. **Technical impact:** Oscillating outage states, duplicate stranded incidents, stalled monitoring cycles, and silent monitoring death on leader worker restart.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Operators lose trustworthy visibility into whether surveillance cameras are genuinely recording or down.
14. **Scope and prerequisites:** All deployments running F09 camera/recorder health monitoring.
15. **Why existing evidence is insufficient:** N/A — confirmed defects (and zero physical devices tested).
16. **Related findings:** `VIMAS-AUD-SEC-004`, `VIMAS-AUD-DST-006`, `VIMAS-AUD-FNC-009`, `VIMAS-AUD-DB-003`.

---

### VIMAS-AUD-FNC-012
1. **Finding ID:** `VIMAS-AUD-FNC-012`
2. **Short title:** F10 case management has non-atomic optimistic concurrency (TOCTOU lost updates), traps reopened escalated cases, lets operators close escalated cases, and drifts on ghost links/stale F09 health
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Functional defect
7. **Affected component(s):** `backend/app/services/cases/service.py`, `lifecycle.py`, `schemas.py`, `backend/app/api/routes/cases.py`, `backend/app/database/models.py`
8. **Affected workflow(s):** F10 incident case creation, concurrent updates, escalation/de-escalation/reopen lifecycle, source linking
9. **Exact evidence:** `cases/service.py:81-82,142-182,338-341,398,443-493,576,759-1095`, `cases/lifecycle.py:23-38,63-67`, `cases/schemas.py:44-56,142-149`, `routes/cases.py:240-245`, `models.py:2513,2600-2603`.
10. **Observed condition:** (1) All case mutations read `IncidentCase` with an unlocked `SELECT` and check `c.version == req.expected_version` in Python without `FOR UPDATE` or SQL `WHERE version = :expected`, allowing concurrent silent lost updates; `add_case_note` skips version checks and `AuditLog` writes; `_generate_reference_code` uses 16-bit `token_hex(2)` without collision retry. (2) `resolve`/`reopen` never reset `escalation_level`, permanently trapping reopened escalated cases so neither `escalate` nor `deescalate` succeeds; meanwhile operators who cannot `deescalate` (hardcoded `actor.role != "admin"`) can unilaterally `resolve` an `ESCALATED` case directly. (3) Deleted sources leave ghost `CaseSourceLink` rows counted in `list_cases` but dropped in `get_case_detail`; `get_case_detail` displays stale F09 devices as `HEALTHY`; `acknowledge_case` silently discards `req.note` on repeat call; `create_case`/source links accept archived sites/events; detail caps evidence/tracks at 100; no `F11` sighting link type; `DELETE .../sources/{link_id}` requires a JSON body (RFC 9110 incompatibility); `case_activities` lacks DB append-only triggers.
11. **Reproduction/verification context:** Static inspection across all F10 routes, lifecycle rules, and services.
12. **Technical impact:** Lost updates, permanently broken escalation workflow after reopen, governance bypass, and misleading case detail counts/health.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Compromised incident-response accountability and broken escalation oversight in security operations teams.
14. **Scope and prerequisites:** Any deployment operating F10 incident case workflows.
15. **Why existing evidence is insufficient:** N/A — confirmed defects.
16. **Related findings:** `VIMAS-AUD-PRV-006`, `VIMAS-AUD-DB-003`, `VIMAS-AUD-DOC-001`.

---

### VIMAS-AUD-DB-001
1. **Finding ID:** `VIMAS-AUD-DB-001`
2. **Short title:** 94.7% of live `evidence_assets` (392/414) lack SHA-256 integrity hashes, hashes are never verified on download, and 13 live records reference external developer dataset paths
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Data-integrity/evidence weakness
7. **Affected component(s):** `backend/app/services/observations/service.py`, `backend/app/api/routes/observations.py`, `events.py`, live PostgreSQL `evidence_assets` & `model_snapshots`
8. **Affected workflow(s):** Evidence registration, evidence download/export, chain-of-custody verification
9. **Exact evidence:** Live PostgreSQL query on `2026-12-24`: `evidence_assets` total `414`, **`null_sha256=392`** (`230/230` `SNAPSHOT_IMAGE`, `131/131` `ANALYZED_VIDEO`, `22/22` `ANALYSIS_JSON_EXPORT`, `4/4` `NORMALIZED_PROCESSING_VIDEO`, `5/18` uploaded `ORIGINAL_VIDEO`), `13` rows reference `phase5f_dataset` under `/home/sadickgalole/datasets/...`; `observations/service.py:1519-1589,2069-2118,2450`, `observations.py:867-898`, `events.py:246-270`; live `model_snapshots` row `de4a0abf...` has `model_sha256=None`, `class_map={}`; [SRC-005] ISO/IEC 27037, [SRC-013] Tanzania ETA §18.
10. **Observed condition:** `register_evidence_asset()` does not compute SHA-256 on disk when `sha256=None`, blindly accepts caller-supplied hashes, and download endpoints never verify stored SHA-256 against disk bytes before serving. Almost all evidence persisted in the live database has no cryptographic digest.
11. **Reproduction/verification context:** Read-only SQLAlchemy inspection of live PostgreSQL `evidence_assets` and `model_snapshots` plus static code review.
12. **Technical impact:** Silent file corruption, truncation, or post-capture tampering of video clips, snapshots, and plate crops cannot be detected.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Severely undermines digital evidence chain-of-custody and evidentiary weight under ISO/IEC 27037 and Tanzania Electronic Transactions Act §18.
14. **Scope and prerequisites:** All deployments relying on VIMAS evidence assets.
15. **Why existing evidence is insufficient:** N/A — confirmed directly in live database and source code.
16. **Related findings:** `VIMAS-AUD-DB-003`, `VIMAS-AUD-DB-005`, `VIMAS-AUD-PRF-003`.

---

### VIMAS-AUD-DB-002
1. **Finding ID:** `VIMAS-AUD-DB-002`
2. **Short title:** Substantial schema drift (73 Alembic autogenerate diffs) between `models.py` and migrations `0001`–`0013`, including missing live PostgreSQL indexes
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Data-integrity/evidence weakness
7. **Affected component(s):** `backend/app/database/models.py`, `backend/migrations/versions/0003`–`0013`, `backend/migrations/env.py`
8. **Affected workflow(s):** Schema migration, production indexing, test-vs-production schema parity
9. **Exact evidence:** Live PostgreSQL `18.3` introspection + in-memory Alembic `compare_metadata` (`compare_type=True, compare_server_default=True`) yielded **73 diffs**: 8 ORM indexes absent in migrations/live PG (all 3 on `device_capability_snapshots`, `camera_analytics_regions.{enabled,status}`, `camera_connections.connection_state`, `recording_retrieval_tasks.{state,created_at}`), 4 F06 indexes in `0010` missing in `models.py` (`Event`), 20+ index naming diffs & 3 redundant duplicate indexes (`camera_connections`, `recorder_channels`, `incident_cases`), and 16+ `server_default` mismatches.
10. **Observed condition:** Alembic-migrated PostgreSQL databases diverge materially from `Base.metadata.create_all()` test schemas in indexes, constraints, and defaults.
11. **Reproduction/verification context:** Verified simultaneously via read-only `sqlalchemy.inspect(engine)` against live PostgreSQL `18.3` and in-memory Alembic `compare_metadata`.
12. **Technical impact:** Missing indexes on production tables degrade query plans; future `alembic revision --autogenerate` runs propose dropping F06 search indexes and recreating dozens of objects.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Migration instability on upgrades and unexpected performance degradation in production compared to test runs.
14. **Scope and prerequisites:** All PostgreSQL deployments migrated via Alembic `0001`–`0013`.
15. **Why existing evidence is insufficient:** N/A — confirmed on live PostgreSQL and Alembic metadata check.
16. **Related findings:** `VIMAS-AUD-DB-004`, `VIMAS-AUD-DOC-002`.

---

### VIMAS-AUD-DB-003
1. **Finding ID:** `VIMAS-AUD-DB-003`
2. **Short title:** Destructive `ON DELETE CASCADE` paths and split-transaction user deletion sever evidentiary provenance and case links
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Data-integrity/evidence weakness
7. **Affected component(s):** `backend/app/database/models.py`, `backend/app/api/routes/security.py`, `backend/app/services/analysis/jobs.py`
8. **Affected workflow(s):** User offboarding (`DELETE /api/security/users/{id}`), camera/recorder/zone deletion
9. **Exact evidence:** `models.py:471,859,931,1895,2091-2095,2177,2249,2321-2324,2393-2396,2448-2451` (25 `CASCADE` FKs), `security.py:185-191`, `jobs.py:1304-1342` (`delete_for_user` opens separate `SessionLocal`, commits job deletions & unlinks video files *before* `db.delete(user)` commits); [SRC-005].
10. **Observed condition:** Deleting a user irreversibly deletes their analysis jobs and source video files in a separate pre-commit transaction while detaching (`SET NULL`) downstream events, detections, tracks, evidence, reviews, and sightings. Deleting a camera inventory or recorder cascades erasure of historical outage incidents (turning F10 `case_source_links.health_incident_id` to `NULL`), capability snapshots, retrieval tasks, and analytics regions. Deleting a `Zone` leaves dangling `monitoring_rules.zone_id` references.
11. **Reproduction/verification context:** Automated ORM FK metadata inspection and static review of `security.py` and `jobs.py`.
12. **Technical impact:** Partial deletion corruption on transaction failure, loss of historical outage/capability/retrieval audit trails, ghost case source links, and dangling rules.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Routine staff offboarding or hardware retirement destroys operational history and breaks forensic/case evidence linkage.
14. **Scope and prerequisites:** Any PostgreSQL deployment where users, cameras, recorders, or zones are deleted.
15. **Why existing evidence is insufficient:** N/A — confirmed defect.
16. **Related findings:** `VIMAS-AUD-SEC-003`, `VIMAS-AUD-DB-001`, `VIMAS-AUD-FNC-005`, `VIMAS-AUD-FNC-012`.

---

### VIMAS-AUD-DB-004
1. **Finding ID:** `VIMAS-AUD-DB-004`
2. **Short title:** Zero DB `CHECK` constraints across 42 tables, 64 non-`JSONB` columns, 5 missing FKs, 36 unindexed FKs, mixed-case live job states, unconfigured DB pool, and SQLite FK non-enforcement
3. **Severity:** MEDIUM
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Data-integrity/evidence weakness
7. **Affected component(s):** `backend/app/database/models.py`, `backend/app/database/session.py`, `backend/migrations/versions/0003,0004,0006`, `backend/alembic.ini`
8. **Affected workflow(s):** All database writes, query scaling, migrations, SQLite test/local execution
9. **Exact evidence:** ORM metadata inspection: `0` `CheckConstraint`s across 42 tables (835 columns), `64` `sa.JSON` (0 `JSONB`), `5` missing relational FKs (`monitoring_rules.zone_id`, `camera_connections/recorder_devices.current_capability_snapshot_id`, `video_analysis_{batches,jobs}.model_id`), `36` unindexed FKs (incl. `audit_logs.user_id`, `review_records.audit_log_id`), case-sensitive `users.email` unique, no DB `server_default` on timestamps; live PostgreSQL `video_analysis_jobs.state`: `('completed', 5)`, `('COMPLETED', 22)`, `('CANCELLED', 1)`; `session.py:7-10` sets only `pool_pre_ping=True` and omits `PRAGMA foreign_keys=ON`; `0006:46` downgrade irreversible; `alembic.ini:4` triggers 29 deprecation warnings.
10. **Observed condition:** Database relies exclusively on Python code for domain/enum/range/XOR invariants (already resulting in mixed-case `completed`/`COMPLETED` rows in live PostgreSQL), lacks indexes on 36 FK columns causing sequential scans during `ON DELETE` cascades/pruning, lacks pool/statement timeout configuration, and leaves SQLite FK enforcement disabled.
11. **Reproduction/verification context:** Automated ORM inspection, live PostgreSQL query, and isolated `pytest` warning capture.
12. **Technical impact:** Data corruption/inconsistency (already observed in `video_analysis_jobs.state`), sequential scans on deletes/joins, potential pool exhaustion under multi-worker concurrency, and silent FK violation in SQLite.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Degraded data integrity and query latency as deployment history grows.
14. **Scope and prerequisites:** All deployments.
15. **Why existing evidence is insufficient:** N/A — confirmed in ORM and live PostgreSQL.
16. **Related findings:** `VIMAS-AUD-DB-002`, `VIMAS-AUD-DB-003`, `VIMAS-AUD-DOC-002`.

---

### VIMAS-AUD-DB-005
1. **Finding ID:** `VIMAS-AUD-DB-005`
2. **Short title:** Timestamp provenance distortions (`pts`-to-`dts` mislabeled `EXACT_PTS`, dropped packets shifting `frame_index`, synthetic wall-clock `occurred_at`, and VFR drift)
3. **Severity:** MEDIUM
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Data-integrity/evidence weakness
7. **Affected component(s):** `backend/app/services/observations/timestamps.py`, `observations/service.py`, `analysis/media.py`, `analysis/engine.py`, `monitoring/manager.py`
8. **Affected workflow(s):** Video frame PTS extraction, F02 detection/event ingestion, annotated video rendering, live monitoring timestamping
9. **Exact evidence:** `observations/timestamps.py:130-156,194-230,293-330`, `observations/service.py:2010-2023`, `analysis/media.py:283-336`, `analysis/engine.py:385-391`, `monitoring/manager.py:1138`; [SRC-005], [SRC-013].
10. **Observed condition:** (1) `parse_ffprobe_pts_payload()` falls back to `dts` while still stamping `TimestampQuality.EXACT_PTS`. (2) Packets lacking PTS are dropped before `enumerate()`, shifting all subsequent `frame_index` mappings. (3) `extract_frame_pts_seconds()` (`media.py:331-334`) uses a different start-offset rule (`> 0.5s`) than `observations/timestamps.py:194-213` (`stream_start_pts`), drifting timestamps between `job.results` and F02 DB rows; OpenCV writes constant-FPS annotated outputs that drift on VFR videos. (4) Uploaded videos without `recording_started_at` receive synthetic wall-clock `Event.occurred_at` derived from `job.started_at`/`created_at` without flagging `occurred_at` as synthetic. (5) Live monitoring stamps post-inference wall-clock UTC rather than camera/RTP capture time.
11. **Reproduction/verification context:** Static comparison of timestamp extraction and persistence functions across `timestamps.py`, `media.py`, `observations/service.py`, and `manager.py`.
12. **Technical impact:** Misaligned frame indices, shifted video-vs-DB event times, and overstated `EXACT_PTS` timestamp provenance quality.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Weakens forensic timeline reproducibility and synchronization of alerts with original video frames.
14. **Scope and prerequisites:** B-frame/VFR videos, videos with missing PTS packets, uploads lacking capture metadata, and live RTSP streams.
15. **Why existing evidence is insufficient:** N/A — confirmed in code.
16. **Related findings:** `VIMAS-AUD-DB-001`, `VIMAS-AUD-FNC-006`, `VIMAS-AUD-PRF-004`.

---

### VIMAS-AUD-DST-001
1. **Finding ID:** `VIMAS-AUD-DST-001`
2. **Short title:** Current product is strictly a multi-process browser-hosted dev SPA: zero desktop shell, no static UI serving by FastAPI, and hardcoded `API_BASE = '/api'`
3. **Severity:** CRITICAL
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Desktop/platform compatibility blocker
7. **Affected component(s):** `backend/app/main.py`, `frontend/src/services/api.ts`, `frontend/vite.config.ts`, `frontend/package.json`, `scripts/start_linux.sh`
8. **Affected workflow(s):** Desktop application packaging, launch, local browser/webview communication
9. **Exact evidence:** Complete repo tree contains zero Electron, Tauri, Qt/PyQt, WebView, PyInstaller, or PWA files; `backend/app/main.py:1-458` never mounts `frontend/dist`; `frontend/src/services/api.ts:888` hardcodes `const API_BASE = '/api'`; `frontend/vite.config.ts:8-13` proxies `/api` to `localhost:8000`; `start_linux.sh:9-11` runs `npm run dev` + `xdg-open http://127.0.0.1:5173`.
10. **Observed condition:** VIMAS cannot launch or function as a standalone desktop application. Even built `frontend/dist` cannot communicate with FastAPI without an external reverse proxy routing `/api` and `/api/ws`.
11. **Reproduction/verification context:** Full repository tree inspection and code review of `main.py`, `api.ts`, `vite.config.ts`, and `start_linux.sh`.
12. **Technical impact:** Complete absence of a desktop runtime container and inability to serve the built frontend standalone.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Absolute blocker to distributing VIMAS as installable Linux/macOS desktop software to non-developer end users.
14. **Scope and prerequisites:** All target desktop end-user deployments (Linux and macOS).
15. **Why existing evidence is insufficient:** N/A — confirmed absence of desktop architecture.
16. **Related findings:** `VIMAS-AUD-DST-002`, `VIMAS-AUD-DST-004`, `VIMAS-AUD-DST-005`, `VIMAS-AUD-DST-008`.

---

### VIMAS-AUD-DST-002
1. **Finding ID:** `VIMAS-AUD-DST-002`
2. **Short title:** Hardcoded developer home paths (`/home/sadickgalole/...`), four fragmented Python virtual environments (~2.85 GiB across 3.15 + 3.12), and missing `PyYAML`/`numpy` declarations
3. **Severity:** CRITICAL
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Distribution/release blocker
7. **Affected component(s):** `backend/app/core/config.py`, `backend/requirements.txt`, `backend/pyproject.toml`, `scripts/setup_linux.sh`, `scripts/setup_windows.ps1`, `models/weights/vehicle_intelligence/manifest.json`
8. **Affected workflow(s):** Clean installation, AI worker spawning, backend startup
9. **Exact evidence:** `config.py:20-23` hardcodes `/home/sadickgalole/datasets/vimas_fire_smoke_videos` and three `/home/sadickgalole/.venvs/{vimas-phase5e-bench,vimas-yolo-cpu,vimas-vehicle-ai}/bin/python` interpreters; `du -sh` shows `.venv` `372M` (Python `3.15.2`) + `vimas-yolo-cpu` `1.6G` + `vimas-vehicle-ai` `563M` + `vimas-phase5e-bench` `326M` (all Python `3.12.16`); `main.py:21 → connectivity.py:32 → bulk_import.py:31` unconditionally runs `import yaml`, omitted from `requirements.txt` and `pyproject.toml`; `numpy` (13 modules) also undeclared; [SRC-024] PEP 790 Python 3.15 binary ML wheel lag.
10. **Observed condition:** Fresh installation via `setup_linux.sh`/`setup_windows.ps1` fails immediately on `import yaml`, creates none of the three external Python 3.12 AI environments, and points all AI workers at a single developer's hardcoded Linux home directory.
11. **Reproduction/verification context:** Inspection of `config.py`, `requirements.txt`, `pyproject.toml`, `setup_linux.sh`, `manifest.json`, and all 4 venvs on host.
12. **Technical impact:** Total startup and AI inference failure on every machine other than the developer's workstation; ~2.85 GiB dual-CPython runtime sprawl blocks clean bundling.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Impossible for external users or testers to install and run VIMAS cleanly.
14. **Scope and prerequisites:** Every clean machine installation on Linux, macOS, or Windows.
15. **Why existing evidence is insufficient:** N/A — confirmed in source and manifests.
16. **Related findings:** `VIMAS-AUD-DST-001`, `VIMAS-AUD-DST-004`, `VIMAS-AUD-DST-005`, `VIMAS-AUD-DOC-001`.

---

### VIMAS-AUD-DST-003
1. **Finding ID:** `VIMAS-AUD-DST-003`
2. **Short title:** Redistribution licensing & copyright blockers: non-distributable placeholder `LICENSE`, AGPL-3.0 `ultralytics`/YOLO26 weights, GPLv3+ FFmpeg codecs, CompCars lineage, and zero SBOM/notices
3. **Severity:** CRITICAL
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Distribution/release blocker
7. **Affected component(s):** `LICENSE`, `models/weights/yolo26n.pt`, `models/weights/fire_smoke_yolo26n_fp32_640.onnx`, `models/weights/vehicle_intelligence/vehicledino/`, `backend/pyproject.toml`, system FFmpeg
8. **Affected workflow(s):** Legal software distribution, binary bundling, commercial/institutional deployment
9. **Exact evidence:** `LICENSE:1-3` grants no redistribution license; `fire_smoke_yolo26n_fp32_640.onnx` embedded metadata declares `AGPL-3.0 License (https://ultralytics.com/license)`; `vimas-yolo-cpu` installs `ultralytics 8.4.225` (AGPL-3.0) [SRC-020]; host `ffmpeg 9.0.3` built with `--enable-gpl --enable-version3 --enable-libx264 --enable-libx265 --enable-libfdk-aac` [SRC-021]; `VehicleDINO` trained on CompCars [SRC-028]; D-Fire `PublicDataset*` non-CC0 subsets (`docs/FIRE_SMOKE_TRAINING.md:38-45`); zero `NOTICE`, `THIRD_PARTY_LICENSES`, or SPDX/CycloneDX SBOM [SRC-011].
10. **Observed condition:** VIMAS lacks a valid distribution license and depends on strong network-copyleft (AGPL-3.0), GPLv3+/patent-encumbered codecs, and academic/non-commercial dataset derivatives without required third-party attributions or commercial clearances.
11. **Reproduction/verification context:** Direct inspection of `LICENSE`, ONNX embedded metadata, `ffmpeg -version`, `pyproject.toml`, and upstream license documentation.
12. **Technical impact:** Bundling current binaries/weights triggers AGPL-3.0/GPLv3+ source-disclosure and codec patent-pool obligations incompatible with proprietary or undocumented redistribution.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Direct legal and commercial distribution blocker for shipping desktop installers to external users or organizations.
14. **Scope and prerequisites:** Any distribution of VIMAS binaries, weights, or networked deployments outside private academic evaluation.
15. **Why existing evidence is insufficient:** N/A — confirmed in repository license and model metadata (exact commercial obligations require IP legal counsel).
16. **Related findings:** `VIMAS-AUD-DST-004`, `VIMAS-AUD-DST-005`, `VIMAS-AUD-DST-007`.

---

### VIMAS-AUD-DST-004
1. **Finding ID:** `VIMAS-AUD-DST-004`
2. **Short title:** Zero Linux desktop packaging (`.AppImage`/`.deb`/`.rpm`/Flatpak), no XDG Base Directory compliance, root-directory runtime writes, and untested glibc/distro/ARM64 portability
3. **Severity:** CRITICAL
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Desktop/platform compatibility blocker
7. **Affected component(s):** Repository root, `backend/app/core/config.py`, `scripts/*_linux.sh`, `.venv` OpenCV build
8. **Affected workflow(s):** Linux end-user installation, desktop launch, sandboxed execution, multi-distro compatibility
9. **Exact evidence:** Zero `.AppImage`, `.deb`, `.rpm`, Flatpak manifest, `.desktop`, icon, systemd unit, or SELinux/AppArmor policy files exist; `config.py:17` and `start_linux.sh:8-9` write `./data/`, `.env`, `f09_health_worker.lock`, and `.vimas-*.pid` inside the application install root rather than `$XDG_DATA_HOME`/`$XDG_CONFIG_HOME` [SRC-023]; host is bleeding-edge Fedora 45 (`x86_64`, GCC 16, kernel `7.3.8`, Python `3.15.2`); `.venv` OpenCV reports `GStreamer: NO` and omits V4L; zero Ubuntu/Debian/ARM64 testing.
10. **Observed condition:** VIMAS has zero Linux desktop packaging artefacts, assumes a writable application directory (breaking `/usr`, `/opt`, AppImage, and Flatpak), and has never been built or tested against conservative glibc baselines, Ubuntu/Debian, or ARM64 Linux.
11. **Reproduction/verification context:** Repository inspection, OpenCV build inspection, and cross-check against AppImage/Flatpak/XDG specifications [SRC-023].
12. **Technical impact:** Cannot be installed or run cleanly on standard Linux desktops without developer tooling and manual multi-venv configuration.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Blocks Linux desktop distribution to non-technical end users.
14. **Scope and prerequisites:** All Linux desktop distribution targets (Ubuntu, Debian, Fedora, ARM64).
15. **Why existing evidence is insufficient:** N/A — confirmed absence of packaging and XDG compliance; cross-distro compatibility is unverified.
16. **Related findings:** `VIMAS-AUD-DST-001`, `VIMAS-AUD-DST-002`, `VIMAS-AUD-DST-003`, `VIMAS-AUD-DOC-003`.

---

### VIMAS-AUD-DST-005
1. **Finding ID:** `VIMAS-AUD-DST-005`
2. **Short title:** Complete absence of macOS support and verification (no Intel/Apple Silicon builds, `.app`/`.dmg`/`.pkg`, Developer ID signing, Hardened Runtime, Notarization, or Local Network Privacy)
3. **Severity:** CRITICAL
4. **Evidence status:** NOT VERIFIED
5. **Confidence:** High
6. **Defect type:** Desktop/platform compatibility blocker
7. **Affected component(s):** Repository-wide, `scripts/`, `backend/app/core/config.py`, `backend/app/services/system_info.py`
8. **Affected workflow(s):** macOS installation, Gatekeeper launch, local camera/ONVIF discovery, Intel & Apple Silicon execution
9. **Exact evidence:** Zero macOS docs, scripts, `.app`/`Info.plist`/`.dmg`/`.pkg` configs, signing/entitlements/notarization workflows, or macOS CI runners exist; `start_linux.sh:11` invokes Linux-only `xdg-open`; `system_info.py:32-55,256-278` handles only Linux and Windows (no `Darwin` OS/CPU/Metal GPU support); `config.py:7,17` writes into `ROOT` (breaks under macOS App Translocation); [SRC-022] Apple Notarization/Hardened Runtime/Gatekeeper/Local Network Privacy docs; [SRC-026] OpenVINO Apple Silicon constraints.
10. **Observed condition:** macOS support does not exist in code, scripts, build tooling, or documentation, and zero macOS build/install/run verification has ever occurred on Intel or Apple Silicon hardware.
11. **Reproduction/verification context:** Exhaustive repository search and cross-check against Apple Developer distribution requirements [SRC-022].
12. **Technical impact:** Unsigned/unnotarized macOS bundles are blocked by Gatekeeper; relative-path writes fail under App Translocation; missing `NSLocalNetworkUsageDescription` blocks LAN ONVIF/RTSP discovery; missing universal/arm64 packaging blocks Apple Silicon users.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Complete blocker for macOS desktop distribution.
14. **Scope and prerequisites:** All Intel (`x86_64`) and Apple Silicon (`arm64`) macOS targets.
15. **Why existing evidence is insufficient:** Zero macOS packaging artefacts exist and no macOS hardware or CI runner was available to test runtime compatibility.
16. **Related findings:** `VIMAS-AUD-DST-001`, `VIMAS-AUD-DST-002`, `VIMAS-AUD-DST-003`, `VIMAS-AUD-DOC-003`.

---

### VIMAS-AUD-DST-006
1. **Finding ID:** `VIMAS-AUD-DST-006`
2. **Short title:** Mandatory external PostgreSQL server dependency without embedded lifecycle (`PG 16` compose vs `18.3` host) and unconditional Unix `import fcntl` crashing Windows
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Architecture/dependency risk
7. **Affected component(s):** `docker-compose.yml`, `backend/app/database/session.py`, `backend/app/main.py`, `backend/app/services/health_monitoring/worker.py`, `backend/alembic.ini`
8. **Affected workflow(s):** End-user desktop database provisioning/upgrades, Windows backend startup
9. **Exact evidence:** `docker-compose.yml:3` pins `postgres:16-alpine` while host runs `PostgreSQL 18.3`; `main.py:124-182` aborts startup if PostgreSQL is unreachable or migrations were not manually run; `main.py:47 → health_monitoring/worker.py:17` unconditionally executes `import fcntl` (Unix-only); [SRC-025] PostgreSQL desktop bundling constraints (client-server only, `initdb`, port management, `pg_upgrade`).
10. **Observed condition:** VIMAS assumes an externally installed and managed PostgreSQL server with no automated `initdb`, local port/socket lifecycle, or major-version upgrade workflow (`PG 16 → 18` format change). Meanwhile, unconditionally importing `fcntl` at startup crashes the backend immediately on Windows despite documented Windows 10/11 support.
11. **Reproduction/verification context:** Static review of `main.py`, `worker.py`, `docker-compose.yml`, and host PostgreSQL version inspection.
12. **Technical impact:** End users must install/administer PostgreSQL or Docker manually; Windows backend fails to import; SQLite disables both FK enforcement (`DB-004`) and F09 health worker (`FNC-011`).
13. **User, operational, safety, privacy, legal, security or distribution impact:** Prohibitive installation complexity for non-technical desktop users and complete breakage on Windows.
14. **Scope and prerequisites:** All desktop installations lacking pre-configured PostgreSQL and all Windows hosts.
15. **Why existing evidence is insufficient:** N/A — confirmed in source and configuration.
16. **Related findings:** `VIMAS-AUD-DST-001`, `VIMAS-AUD-DB-004`, `VIMAS-AUD-DOC-001`.

---

### VIMAS-AUD-DST-007
1. **Finding ID:** `VIMAS-AUD-DST-007`
2. **Short title:** Complete absence of release engineering (zero CI/CD, Dockerfiles, Python lockfile, SBOM, signing, update/rollback channel) and 1-commit Git history with 188 uncommitted entries
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Distribution/release blocker
7. **Affected component(s):** Repository root, `.git`, `backend/requirements.txt`, `backend/pyproject.toml`, `docker-compose.yml`
8. **Affected workflow(s):** Reproducible builds, release verification, vulnerability scanning, version control, software updates
9. **Exact evidence:** `.github/` absent (zero CI/CD); zero backend/frontend `Dockerfile`s; zero Python lockfile (unpinned ranges in `requirements.txt` & `pyproject.toml`); zero SBOM (`SPDX`/`CycloneDX`) [SRC-011], zero `CHANGELOG.md`/release notes, zero code/artifact signing or hash manifests, zero update/rollback channels; `git log` has 1 commit (`25f3a12`), while `git status --short` lists **188** modified/untracked files encompassing all F01–F11 code/migrations/tests; [SRC-006] NIST SSDF.
10. **Observed condition:** No repeatable build, automated test gate, vulnerability scanner, signed release pipeline, or committed version history exists for the current platform state.
11. **Reproduction/verification context:** Direct `git` history/status inspection and repository directory listing.
12. **Technical impact:** Builds are non-reproducible; dependencies float across installs; regressions and CVEs (`SEC-007`, `SEC-008`) enter undetected; uncommitted F01–F11 work has zero commit traceability or rollback safety.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Cannot safely release, verify integrity of, or update distributed software on customer machines.
14. **Scope and prerequisites:** Entire repository and release lifecycle.
15. **Why existing evidence is insufficient:** N/A — confirmed directly in repository state.
16. **Related findings:** `VIMAS-AUD-SEC-007`, `VIMAS-AUD-SEC-008`, `VIMAS-AUD-DST-003`, `VIMAS-AUD-INF-002`.

---

### VIMAS-AUD-DST-008
1. **Finding ID:** `VIMAS-AUD-DST-008`
2. **Short title:** Fragile launcher lifecycle: serves Vite dev server, ignores `.env` `HOST`/`PORT`, blindly kills stale PIDs, and mutates DB on duplicate launch before port-bind failure
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Operational/supportability gap
7. **Affected component(s):** `scripts/start_linux.sh`, `stop_linux.sh`, `setup_linux.sh`, `start_windows.ps1`, `stop_windows.ps1`, `migrate.{sh,ps1}`, `check_environment.py`, `backend/app/main.py`
8. **Affected workflow(s):** Application startup, restart, duplicate-instance handling, shutdown, environment diagnostics
9. **Exact evidence:** `start_linux.sh:1-14` (`npm run dev`, never loads `.env`, hardcodes `127.0.0.1:8000/api/health`, captures `npm` PID, no `nohup`, exits `0` on startup timeout), `stop_linux.sh:4-8` (blind `kill "$pid"` without process-name check, unescaped `pkill -f`), `data/logs/backend.log:1-16` (live proof: PID `17371` ran full `lifespan` DB startup/recovery before failing with `[Errno 98] address already in use`), `check_environment.py:1-20` (always exits `0`, ignores `.env`/PG/AI venvs/`PyYAML`).
10. **Observed condition:** Launchers run development servers in production mode, ignore configured host/port variables, overwrite PIDs on duplicate launches, risk killing unrelated OS processes via stale PID reuse, and execute DB startup side-effects before checking port availability.
11. **Reproduction/verification context:** Static inspection of all 9 scripts + direct evidence in `data/logs/backend.log:1-16`.
12. **Technical impact:** Unreliable service start/stop, silent startup failure masking, orphaned processes, and accidental process termination.
13. **User, operational, safety, privacy, legal, security or distribution impact:** High operational support burden and unsafe desktop/workstation process management.
14. **Scope and prerequisites:** All Linux and Windows deployments using the repository scripts.
15. **Why existing evidence is insufficient:** N/A — confirmed in scripts and runtime log.
16. **Related findings:** `VIMAS-AUD-SEC-007`, `VIMAS-AUD-DST-001`, `VIMAS-AUD-DST-002`.

---

### VIMAS-AUD-PRF-001
1. **Finding ID:** `VIMAS-AUD-PRF-001`
2. **Short title:** CPU/RAM oversubscription on 2-core i5-6300U: duplicate isolated AI workers, uncapped OpenVINO threads, synchronous global vehicle lock (~38.9s stall), and uncoordinated dual decoder pools
3. **Severity:** HIGH
4. **Evidence status:** PARTIALLY CONFIRMED
5. **Confidence:** High
6. **Defect type:** Performance/scalability weakness
7. **Affected component(s):** `backend/app/services/monitoring/manager.py`, `analysis/engine.py`, `ai/vehicle_runtime.py`, `vehicle_worker.py`, `connectivity/rtsp.py`, `monitoring/wall.py`
8. **Affected workflow(s):** Concurrent live monitoring + video analysis, multi-camera decoding, F11 vehicle inference
9. **Exact evidence:** `manager.py:92,409-437,1148-1158`, `analysis/engine.py:109-197`, `vehicle_runtime.py:271,395` (global `RLock`), `vehicle_worker.py:165-167` (OpenVINO omits `INFERENCE_NUM_THREADS`), `rtsp.py:490` (`monitoring_owned=True` never passed), `manifest.json:145-150` (`fast_alpr` `131.44 ms`, `vehicledino_int8` `7,775.55 ms`), Phase 5E report (`~855 MiB` RSS per ONNX worker, `58.9%` CPU standalone); host `lscpu` = 2 cores / 4 threads.
10. **Observed condition:** Live monitoring and offline analysis spawn duplicate PT and ONNX subprocesses (`~1.7 GiB` RSS for two ONNX workers alone), OpenVINO spawns uncapped threads across all 4 logical cores, F03 FFmpeg and F04 OpenCV maintain independent decoder pools (up to 8 decoders), and live monitoring synchronously acquires `vehicle_intelligence_session`'s global `RLock` inside the camera inference loop (`~657 ms` for 5 vehicles with FastALPR; `~38.9s` with VehicleDINO).
11. **Reproduction/verification context:** Static architecture/thread inspection combined with measured standalone host timings (`manifest.json` and Phase 5E report); full combined live multi-camera soak test not executed.
12. **Technical impact:** Severe thread contention, duplicated gigabyte-scale RAM footprint, multi-second live camera loop freezes, and breached 4-decoder hardware limits.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Delayed fire/smoke hazard alerts, choppy/frozen previews, and system unresponsiveness on CPU-constrained local machines.
14. **Scope and prerequisites:** Multi-camera or overlapping live + offline workloads on CPU-constrained hardware; `PARTIALLY CONFIRMED` because combined live multi-model soak latency was not empirically run.
15. **Why existing evidence is insufficient:** Architecture/duplication and per-stage timings are confirmed; exact combined end-to-end FPS under live cameras awaits physical/load benchmarking.
16. **Related findings:** `VIMAS-AUD-AI-001`, `VIMAS-AUD-PRF-006`, `VIMAS-AUD-FNC-007`.

---

### VIMAS-AUD-PRF-002
1. **Finding ID:** `VIMAS-AUD-PRF-002`
2. **Short title:** Un-timeouted AI worker IPC & FFmpeg calls, undrained `stderr=subprocess.PIPE` deadlocks, IPC stream desynchronization, and zombie/FD leaks
3. **Severity:** HIGH
4. **Evidence status:** POTENTIAL
5. **Confidence:** High
6. **Defect type:** Safety/reliability weakness
7. **Affected component(s):** `backend/app/services/ai/{pt,onnx,vehicle}_{runtime,worker}.py`, `connectivity/{rtsp,nvr}.py`, `analysis/media.py`
8. **Affected workflow(s):** All AI inference workers, RTSP live previews, NVR recording downloads, video analysis FFmpeg processing
9. **Exact evidence:** `pt_runtime.py:203-226,305-315`, `onnx_runtime.py:251-271,392-403`, `vehicle_runtime.py:157-189,224-243,307-316`, `pt_worker.py:167-175`, `onnx_worker.py:482-490`, `rtsp.py:625-647,733-761`, `nvr.py:474-490`, `analysis/media.py:40,112,166,404`.
10. **Observed condition:** (1) All three AI workers plus F03 preview and NVR download open `stderr=subprocess.PIPE` without draining it while alive (>64 KiB pipe-buffer deadlock). (2) AI worker `stdout.readline()` holds `self._lock` with zero timeout; `analysis/media.py` and NVR download invoke FFmpeg/FFprobe with zero timeout. (3) Validation errors in `pt_worker.py`/`onnx_worker.py` return before reading `raw_bytes`, permanently desynchronizing stdin. (4) `VehicleIntelligenceSession` omits `proc.wait()` after `terminate()`/`kill()` and leaves pipes open; `rtsp.py:733-741` assigns `session.process` unlocked; AI runtimes lack `__del__`/`atexit` cleanup.
11. **Reproduction/verification context:** Full static review of subprocess IPC loops; live pipe deadlock and zombie exhaustion were intentionally not induced on host.
12. **Technical impact:** Permanent hangs of inference locks, video analysis queue, or camera preview threads, plus progressive zombie process and file-descriptor exhaustion.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Unrecoverable monitoring or analysis stalls requiring manual backend restart.
14. **Scope and prerequisites:** Triggered by verbose FFmpeg/ML library stderr warnings, malformed media/IPC headers, or stalled network streams; classified `POTENTIAL` because deadlock was not live-triggered.
15. **Why existing evidence is insufficient:** Code defect is statically clear; dynamic pipe-buffer exhaustion was not induced under non-destructive audit rules.
16. **Related findings:** `VIMAS-AUD-AI-006`, `VIMAS-AUD-PRF-004`, `VIMAS-AUD-FNC-007`.

---

### VIMAS-AUD-PRF-003
1. **Finding ID:** `VIMAS-AUD-PRF-003`
2. **Short title:** Live monitoring lacks camera reconnect (`camera_reconnect_seconds` unused), races model `unload()`, fabricates repeated cached fire detections, overwrites same-second evidence, and misranks `"attention"` below `"low"`
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Safety/reliability weakness
7. **Affected component(s):** `backend/app/services/monitoring/manager.py`, `wall.py`, `tracking.py`, `backend/app/services/cameras/worker.py`, `backend/app/core/config.py`
8. **Affected workflow(s):** Live camera monitoring, hazard alerting, wall priority triage, evidence capture
9. **Exact evidence:** `config.py:50` (`camera_reconnect_seconds` unused), `manager.py:470-509,598-603,1012-1015,1085-1095,1160,1303,1463-1471,1597-1635`, `wall.py:49-56,272,404,559-606`, `monitoring/tracking.py`, `routes/wall.py:67-88`.
10. **Observed condition:** (1) After 10 consecutive read failures (~1s), `CameraWorker` exits permanently with zero reconnect. (2) `configure_models()` unloads `old_det` outside `_model_swap_lock` while camera threads may still run `predict()`; `stop()` waits only 1s before unloading. (3) Between 2.0s fire/smoke ticks, cached fire boxes are re-injected verbatim into `normalized`, fabricating detections on non-inferred frames. (4) `self._rules`/`self._zones` never refresh after `start()`; snapshot/clip filenames (`{YYYYMMDDTHHMMSS}_{cam[:8]}`) overwrite prior evidence within the same second; clips use `mp4v` (non-H.264); `stop()` drops pending post-event clips and unflushed vehicle tracks. (5) Wall `SEVERITY_WEIGHTS` omits `"attention"`, ranking smoke/attention alerts (`15.0`) below `"low"` (`20.0`), and truncates DB query to `.limit(500)` newest events *before* ranking.
11. **Reproduction/verification context:** Static inspection across `monitoring/manager.py`, `wall.py`, `tracking.py`, and `cameras/worker.py`.
12. **Technical impact:** Permanent camera drops on transient LAN glitches, use-after-unload crashes, fabricated duplicate detections, overwritten evidence files, and missed high-priority smoke alerts in wall triage.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Unreliable 24/7 monitoring, silent evidence overwrite, and distorted operator alert prioritization.
14. **Scope and prerequisites:** All live monitoring and multi-camera wall deployments.
15. **Why existing evidence is insufficient:** N/A — confirmed defects.
16. **Related findings:** `VIMAS-AUD-FNC-001`, `VIMAS-AUD-AI-006`, `VIMAS-AUD-DB-001`.

---

### VIMAS-AUD-PRF-004
1. **Finding ID:** `VIMAS-AUD-PRF-004`
2. **Short title:** Video analysis queue memory, I/O & concurrency hazards: 3 GB frame buffer, unbounded `_jobs` RAM cache, O(N²) DB checkpoints, sync HTTP preview temp-file race, non-cancellable transcode, and ignored concurrency setting
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Performance/scalability weakness
7. **Affected component(s):** `backend/app/services/analysis/engine.py`, `jobs.py`, `media.py`, `video_tracker.py`, `wall_query.py`, `contextual_feed.py`, `dataset_import.py`, `backend/app/api/routes/analysis.py`
8. **Affected workflow(s):** Video upload, batch queuing, analysis execution, cancellation, preview playback, job deletion, restart recovery
9. **Exact evidence:** `analysis/engine.py:428,619,709,785-822`, `jobs.py:194,329-400,882-917,1115-1155,1230-1340,1414-1495,1601-1616`, `media.py:434,466,491`, `analysis.py:488,727-872,926-965,1015-1055,1224-1315,1556-1565`, `video_tracker.py:182,287-305`, `wall_query.py:378-385`.
10. **Observed condition:** (1) `pending_unsampled` holds up to 120 uncompressed BGR frames (~3 GB at 4K); `AnalysisManager._jobs` never evicts completed jobs from RAM; `_on_progress` rewrites the full `results` JSON blob to PostgreSQL every 2s. (2) `GET /api/analysis/{id}/source-video` runs synchronous FFmpeg transcoding with fixed temp filename `{stem}.preview_tmp.mp4` (corrupting concurrent requests and blocking FastAPI threads). (3) `analysis_worker_concurrency` is ignored (strictly 1 dispatcher thread); transcode ignores `cancel()`; any non-admin operator can pause the global queue; `delete_job`/`delete_for_user` race with `_dispatcher_loop`, leave cached thumbnails, and break `MediaSource`/`EvidenceAsset` links; `recover_pending()` auto-starts `auto_start=False` `PENDING` jobs; disk space checks ignore incoming upload/output sizes; `POST /api/analysis` uploads up to 500 MB before validating F01 IDs. (4) `reanalyze` drops F01 links and vehicle settings; `wall_query` truncates to 250 newest jobs before filtering; `MultiObjectVideoTracker` emits duplicate same-frame fire/smoke `TrackObservation`s; `analysis.py` denies `admin` access to other users' job thumbnails linked by F04 priority events.
11. **Reproduction/verification context:** Static inspection across `routes/analysis.py` and all 10 `services/analysis/*` modules.
12. **Technical impact:** OOM crashes on 4K/long uploads, heavy PostgreSQL WAL/write amplification, corrupted preview files under concurrency, queue hangs, and broken admin forensic views.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Analysis service instability and cross-user queue disruption under multi-operator usage.
14. **Scope and prerequisites:** Offline video analysis workflows, especially with HD/4K footage or concurrent operators.
15. **Why existing evidence is insufficient:** N/A — confirmed defects.
16. **Related findings:** `VIMAS-AUD-PRF-002`, `VIMAS-AUD-FNC-002`, `VIMAS-AUD-SEC-003`.

---

### VIMAS-AUD-PRF-005
1. **Finding ID:** `VIMAS-AUD-PRF-005`
2. **Short title:** Degraded observability & supportability: `/api/health` returns HTTP 200 on DB outage and hardcodes `model_ready: false`, uncached subprocess DoS endpoints, `POST` audit write amplification, missing log rotation/redaction, and live unhandled `/api/analytics/meta` `AttributeError`
3. **Severity:** MEDIUM
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Operational/supportability gap
7. **Affected component(s):** `backend/app/api/routes/system.py`, `vehicles.py`, `backend/app/services/system_info.py`, `backend/app/main.py`, live `system_logs` & `data/logs/`
8. **Affected workflow(s):** Health/readiness probing, system diagnostics, logging, monitoring observability
9. **Exact evidence:** Live `curl http://127.0.0.1:8000/api/health` returned HTTP `200` with `{"status":"ok","database":"connected","demo_mode":false,"model_ready":false}`; `system.py:31-76` returns HTTP `200` on `degraded` DB, hardcodes `model_ready: False`, loads all `Camera` ORM rows, calls uncached `nvidia-smi`/`lspci` (`system_info.py:70-215`, `_linux_sysfs_gpus` aborts loop on first virtual card at `225-244`); `vehicles.py:157-166` spawns uncached Python subprocess per request for any `viewer`; `main.py:331-365` writes an `AuditLog` transaction on every read-only `POST` query (82+ live rows); live PostgreSQL `system_logs` contains 2 unhandled `AttributeError` rows on `GET /api/analytics/meta`; no log rotation, correlation IDs, redaction, or diagnostics bundle.
10. **Observed condition:** Health checks fail to reflect real database or model readiness; status endpoints trigger expensive uncached subprocesses callable by `viewer`; read-only `POST` queries amplify DB writes; logs lack rotation, structure, and secret redaction (live bearer token in `frontend.log:55`); live `system_logs` evidences unhandled `AttributeError` crashes.
11. **Reproduction/verification context:** Live read-only `curl` check, live PostgreSQL `system_logs`/`audit_logs` query, and static review.
12. **Technical impact:** Load balancers/launchers misread failed services as healthy; repeated health/worker-status requests exhaust CPU; unbounded log files expose secrets.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Difficult troubleshooting, silent degradation, and disk exhaustion over long uptime.
14. **Scope and prerequisites:** All deployments.
15. **Why existing evidence is insufficient:** N/A — confirmed live and in source.
16. **Related findings:** `VIMAS-AUD-SEC-010`, `VIMAS-AUD-PRV-005`, `VIMAS-AUD-AI-006`.

---

### VIMAS-AUD-PRF-006
1. **Finding ID:** `VIMAS-AUD-PRF-006`
2. **Short title:** Zero combined multi-model throughput, sustained multi-camera soak, thermal throttling, large-database scale, or backup/restore verification evidence
3. **Severity:** MEDIUM
4. **Evidence status:** NOT VERIFIED
5. **Confidence:** High
6. **Defect type:** Test/verification gap
7. **Affected component(s):** `scripts/ai/benchmark_detection.py`, `docs/15-backup-and-maintenance.md`, whole runtime stack
8. **Affected workflow(s):** Capacity planning, sustained 24/7 operation, disaster recovery
9. **Exact evidence:** `scripts/ai/benchmark_detection.py:137-138` measures parent `psutil.Process(os.getpid())` only (omitting isolated worker CPU/RSS); Phase 5E benchmark covers standalone ONNX only; zero combined multi-model, multi-camera, thermal, large-table (100k+ events), or restore-drill artefacts exist; `docs/15-backup-and-maintenance.md:17-23` omits `data/analysis/thumbnails` and `data/evidence/vehicles`.
10. **Observed condition:** Operational capacity limits, multi-hour thermal/memory stability, large-site query plans, and backup recoverability are completely unmeasured.
11. **Reproduction/verification context:** Inspection of benchmark scripts, host benchmark folder, and backup documentation.
12. **Technical impact:** Unknown safe camera/site/retention envelope and unverified recovery procedure.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Organizations deploying VIMAS on local workstations cannot rely on documented throughput or disaster-recovery expectations.
14. **Scope and prerequisites:** All production-like deployments.
15. **Why existing evidence is insufficient:** No combined benchmark, soak test, scale test, or restore test records exist, and executing destructive/heavy load tests against the live workstation was outside non-destructive audit bounds.
16. **Related findings:** `VIMAS-AUD-PRF-001`, `VIMAS-AUD-DOC-001`, `VIMAS-AUD-DOC-003`.

---

### VIMAS-AUD-UX-001
1. **Finding ID:** `VIMAS-AUD-UX-001`
2. **Short title:** Brittle whole-DOM `MutationObserver` Kiswahili translator (`I18nProvider.tsx`); 21/22 views omit `useI18n`, leaving 331+ English strings untranslated, 35+ unlocalized date calls, and breaking `/` shortcut
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Functional defect
7. **Affected component(s):** `frontend/src/components/I18nProvider.tsx`, `frontend/src/services/i18n.ts`, `shortcuts.ts`, all 22 `frontend/src/views/*.tsx`
8. **Affected workflow(s):** Kiswahili localization across all screens, keyboard search shortcut
9. **Exact evidence:** `I18nProvider.tsx:55-190` (`MutationObserver` runs `document.body.querySelectorAll('*')` + `TreeWalker` on every DOM mutation in `sw`); automated scan across 22 views: `21/22` views do not import `useI18n`, **331+ multi-word JSX strings** absent from `i18n.ts` (690 mappings) — e.g. `VideoAnalysis.tsx` (42), `ObjectTracks.tsx` (39), `CameraConnectivityPanels.tsx` (33), `ReportsAnalytics.tsx` (26), `Resources.tsx` (24), `CameraHealth.tsx` (22); **35+ `toLocale*String()` calls** omit locale argument; `shortcuts.ts:143` matches English `"Search"` only.
10. **Observed condition:** Kiswahili localization relies on mutating React-owned DOM text nodes via a global `MutationObserver` rather than component-level i18n, incurring continuous full-DOM scans on live updates while leaving hundreds of strings and dates in English and breaking the `/` shortcut.
11. **Reproduction/verification context:** Direct reading of `I18nProvider.tsx` and `shortcuts.ts` plus automated AST/regex scan across all 22 view files and `i18n.ts`.
12. **Technical impact:** Main-thread DOM traversal overhead during live updates, React text-node reconciliation risk, broken `/` shortcut in Swahili, and widespread mixed-language UI rendering.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Degraded usability and comprehension for Tanzanian Kiswahili-speaking operators across critical workflows.
14. **Scope and prerequisites:** All users selecting Kiswahili (`sw`) language mode.
15. **Why existing evidence is insufficient:** N/A — confirmed in source code.
16. **Related findings:** `VIMAS-AUD-UX-003`, `VIMAS-AUD-FNC-008`, `VIMAS-AUD-DOC-001`.

---

### VIMAS-AUD-UX-002
1. **Finding ID:** `VIMAS-AUD-UX-002`
2. **Short title:** WCAG 2.2 accessibility defects: `Modal` lacks focus trap & focus restoration, 25+ clickable non-interactive `<div/span/tr>` elements, 23 `outline: none` CSS rules, and missing `aria-modal`
3. **Severity:** MEDIUM
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Functional defect
7. **Affected component(s):** `frontend/src/components/ui.tsx`, `Disclosure.tsx`, `ThemePicker.tsx`, `frontend/src/App.tsx`, `frontend/src/styles.css`, 8 view files (`VideoAnalysis.tsx`, `AnalysisVideoWall.tsx`, `CameraHealth.tsx`, `CameraWall.tsx`, `Cases.tsx`, `LiveMonitor.tsx`, `ObjectTracks.tsx`, `SitesCameras.tsx`)
8. **Affected workflow(s):** Keyboard navigation, modal dialogs, screen-reader interaction, focus visibility
9. **Exact evidence:** `ui.tsx:891-994` (`Modal` listens for `Escape` only — no `Tab` focus trap or focus restoration); static scan found **25 clickable `<div/span/tr onClick=...>`** across 8 views (`VideoAnalysis.tsx`: 13, `AnalysisVideoWall.tsx`: 5, `CameraHealth.tsx`: 2, etc.); `styles.css` has **23 `outline: none`** vs `9 :focus-visible`; `App.tsx`, `Disclosure.tsx`, `ThemePicker.tsx` set `role="dialog"` without `aria-modal="true"`; [SRC-010] WCAG 2.2 SC 2.1.1, 2.1.2, 2.4.3, 2.4.7, 4.1.2.
10. **Observed condition:** Core dialog and list/card interactions violate keyboard-only and screen-reader accessibility requirements; visual contrast across 28 themes and assistive-tech walkthroughs remain unverified.
11. **Reproduction/verification context:** Direct read of `ui.tsx` and automated static scan across `frontend/src/`.
12. **Technical impact:** Keyboard users tab outside open modals into obscured controls, lose focus position on dialog close, and cannot activate non-button click targets via keyboard.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Excludes keyboard-only and assistive-technology users; contradicts WCAG/ISO 9241 accessibility claims.
14. **Scope and prerequisites:** All frontend users relying on keyboard navigation or screen readers.
15. **Why existing evidence is insufficient:** Static WCAG violations are confirmed; live browser contrast/screen-reader testing was not performed.
16. **Related findings:** `VIMAS-AUD-UX-003`, `VIMAS-AUD-DOC-001`, `VIMAS-AUD-DOC-002`.

---

### VIMAS-AUD-UX-003
1. **Finding ID:** `VIMAS-AUD-UX-003`
2. **Short title:** SPA resilience & desktop UX weaknesses: zero React Error Boundaries, no URL routing/deep-linking, no default fetch timeout, 1.10 MB single JS chunk, browser-conflicting shortcuts, and UI-only role hiding
3. **Severity:** MEDIUM
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Functional defect
7. **Affected component(s):** `frontend/src/main.tsx`, `App.tsx`, `services/api.ts`, `services/shortcuts.ts`, `components/ui.tsx`, `frontend/dist/assets/`
8. **Affected workflow(s):** Error recovery, page refresh/navigation, network hangs, desktop shortcuts, role navigation
9. **Exact evidence:** Zero `ErrorBoundary`/`componentDidCatch` in `frontend/src/`; `App.tsx:100` uses React `useState` instead of URL routing; `api.ts:955-1102` has no default `AbortController` timeout; `frontend/dist/assets/index-B95T70sF.js` is `1,100,509` bytes (single chunk) + `316.8 KB` CSS; `shortcuts.ts:13-30,109-111` binds `Alt+1..6`, `Ctrl+S`, `Ctrl+K` (conflicting with Linux/macOS browsers); `ui.tsx:145` & `App.tsx:801` hide `Legacy cameras` from `operator` despite backend `cameras.manage` permission (`permissions.py:34`); `LiveMonitor` & `VideoAnalysis` stay permanently mounted once visited (`App.tsx:853-880`).
10. **Observed condition:** Unhandled view exceptions crash the entire SPA; browser Back/Forward/refresh loses navigation context; hanging API calls hang UI loaders indefinitely; shortcut bindings collide with host browser tab navigation; role gating in the sidebar disagrees with backend RBAC.
11. **Reproduction/verification context:** Direct read of `App.tsx`, `main.tsx`, `api.ts`, `shortcuts.ts`, `ui.tsx`, and `frontend/dist/` size inspection.
12. **Technical impact:** Fragile client failure handling, large initial parse/load payload, persistent background WS/pollers, and inconsistent operator UX.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Disruptive workflow loss on refresh/crash and confusing browser shortcut collisions.
14. **Scope and prerequisites:** All browser SPA users.
15. **Why existing evidence is insufficient:** N/A — confirmed in source and build output.
16. **Related findings:** `VIMAS-AUD-DST-001`, `VIMAS-AUD-UX-001`, `VIMAS-AUD-SEC-004`.

---

### VIMAS-AUD-UX-004
1. **Finding ID:** `VIMAS-AUD-UX-004`
2. **Short title:** Wrong environment variable `VIMAS_DEVICE_CREDENTIAL_KEY` displayed in UI, leaked internal `Phase 5F`/`F02` labels in `VideoAnalysis.tsx`, and 12 ungenerated site/scenario visual assets
3. **Severity:** LOW
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Documentation/claim mismatch
7. **Affected component(s):** `frontend/src/views/BulkCameraImportPanel.tsx`, `VideoAnalysis.tsx`, `frontend/public/assets/vimas/sites/`, `docs/BULK_CAMERA_IMPORT.md`, `docs/HCI_USABILITY_EVALUATION.md`, `docs/visual-assets/VIMAS_VISUAL_ASSET_LIBRARY_HANDOVER.md`
8. **Affected workflow(s):** Bulk camera credential setup, video analysis exports, site-type visual asset presentation
9. **Exact evidence:** `BulkCameraImportPanel.tsx:444` & `docs/BULK_CAMERA_IMPORT.md:233` instruct `VIMAS_DEVICE_CREDENTIAL_KEY` (actual backend env var is `DEVICE_CREDENTIAL_KEY`, `config.py:55`); `VideoAnalysis.tsx:1420,2147,3277,3454,3463,4324` renders `Import Phase 5F (87)`, `Phase 5F JSON`, `Export F02 JSON/JSONL`, contradicting `docs/HCI_USABILITY_EVALUATION.md:106` (`0` leaked internal labels); `frontend/public/assets/vimas/sites/` contains only `.gitkeep` (12 planned WebP assets ungenerated).
10. **Observed condition:** Operator-facing UI displays an incorrect secret variable name (causing operators who follow the prompt to leave F03 falling back to `APP_SECRET`), exposes internal engineering nomenclature, and omits planned site-type imagery.
11. **Reproduction/verification context:** Direct source inspection and filesystem listing of `frontend/public/assets/vimas/`.
12. **Technical impact:** Misconfigured credential key env var and UI/documentation inconsistency.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Operators following on-screen instructions fail to configure a dedicated F03 vault key; confusing jargon in operator UI.
14. **Scope and prerequisites:** Operators using Bulk Camera Import or Video Analysis.
15. **Why existing evidence is insufficient:** N/A — confirmed in source and asset directory.
16. **Related findings:** `VIMAS-AUD-SEC-006`, `VIMAS-AUD-DOC-001`.

---

### VIMAS-AUD-DOC-001
1. **Finding ID:** `VIMAS-AUD-DOC-001`
2. **Short title:** Pervasive documentation-vs-code and internal doc contradictions across 44 documents (Windows/PyYAML/Node 20, Fire/Smoke eval/parity/benchmarks, F08/F10/WS APIs, encryption/env names, counts, and unverified HCI claims)
3. **Severity:** HIGH
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Documentation/claim mismatch
7. **Affected component(s):** `README.md`, `docs/*.md`, `models/README.md`, `VIMAS — *.md`, presentation Markdown files
8. **Affected workflow(s):** Installation, operator/admin setup, API integration, compliance & academic/commercial evaluation
9. **Exact evidence:** 24-row Traceability Matrix in `11_DOCUMENTATION_AND_PRODUCT_CLAIMS_AUDIT.md` — key confirmed contradictions include Windows support (`import fcntl`), clean install (`PyYAML` absent), Node 20 LTS (`--experimental-strip-types` needs Node 22.6+), JWT vs custom 2-part HMAC, Fernet vs AES-256-GCM, `VIMAS_DEVICE_CREDENTIAL_KEY` vs `DEVICE_CREDENTIAL_KEY`, Phase 5C/5D/5E mutual contradictions, F10 invalid enum names/fields & fake test names, WS `vehicle.watchlist` vs `vehicle.watchlist_match`, stale counts (`38` vs `42` tables, `12` vs `13` migrations, `19` vs `20` routes, `46` vs `86` FE tests, `149` vs `172` BE tests), `models/README.md` omitting F11 weights, unverified ISO 9241 HCI claims, broken test filenames in `BILINGUAL_I18N_AND_SWAHILI_SEARCH.md:78`, and missing `docs/01-*`, `05-*`, `12-*`.
10. **Observed condition:** Core technical documentation, setup guides, feature handovers, and presentation materials contain extensive factual inaccuracies, stale figures, and mutually contradictory claims relative to the actual codebase.
11. **Reproduction/verification context:** Exhaustive cross-verification of all 44 Markdown docs against source code, DB schema, and filesystem artefacts.
12. **Technical impact:** Integrators, administrators, and evaluators following the docs encounter broken installs, HTTP 422 API errors, wrong env vars, and misleading assurance claims.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Severe commercial, institutional, and evaluation credibility risk when stated product claims cannot be substantiated.
14. **Scope and prerequisites:** All readers, deployers, and evaluators relying on repository documentation.
15. **Why existing evidence is insufficient:** N/A — confirmed across 44 files.
16. **Related findings:** `VIMAS-AUD-AI-003`, `VIMAS-AUD-AI-004`, `VIMAS-AUD-DST-002`, `VIMAS-AUD-UX-004`.

---

### VIMAS-AUD-DOC-002
1. **Finding ID:** `VIMAS-AUD-DOC-002`
2. **Short title:** Systemic test verification blind spots: 0 PostgreSQL tests, 0 real AI/worker tests, 0 React/API/browser/a11y tests, missing critical security tests, and tests writing into live `./data/`
3. **Severity:** CRITICAL
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Test/verification gap
7. **Affected component(s):** `backend/tests/*` (34 files), `frontend/tests/*` (20 files), `frontend/package.json`
8. **Affected workflow(s):** Automated regression testing, migration safety, security & UI assurance
9. **Exact evidence:** `conftest.py:2,16` forces SQLite for all 172 backend tests (0 PostgreSQL tests; bypasses Alembic; `main.py:197` skips F09 worker); `test_phase5_ai_tooling.py:402` permanently skipped (0 real model/subprocess worker tests); 0 tests invoke `POST /api/monitoring/start` (missed `FNC-001`), `/api/ws` (missed `SEC-011`/`PRV-001`), `POST /api/observations/evidence` file read (`SEC-001`), or job-delete `SET NULL` (`SEC-003`); `test_f06_event_search.py:129-137` & `test_analysis_thumbnails.py:113-121` write into live `settings.storage_dir`; all 86 frontend tests are Node helper units (0 React component, `Settings.tsx`, `api.ts`, E2E, or axe-core tests; no `npm test` script); `0001`/`0002`/`0003`/`0005` lack downgrade tests.
10. **Observed condition:** Despite 172 passing backend tests and 86 passing frontend tests, passing suites failed to detect unconditional crashes (`FNC-001`, `FNC-002`, `FNC-003`, `FNC-004`), critical security bypasses (`SEC-001`..`005`, `PRV-001`), PostgreSQL schema drift (`DB-002`), and broken AI postprocessing (`AI-001`).
11. **Reproduction/verification context:** Full code review of all 54 test files + isolated execution of both suites.
12. **Technical impact:** False confidence from green mocked SQLite/Node helper test runs while critical runtime, DB, AI, security, and UI workflows are broken.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Severe defect escape rate into any real deployment.
14. **Scope and prerequisites:** Entire backend and frontend verification pipeline.
15. **Why existing evidence is insufficient:** N/A — confirmed directly in test code and execution logs.
16. **Related findings:** `VIMAS-AUD-FNC-001`, `VIMAS-AUD-FNC-002`, `VIMAS-AUD-FNC-003`, `VIMAS-AUD-DOC-003`.

---

### VIMAS-AUD-DOC-003
1. **Finding ID:** `VIMAS-AUD-DOC-003`
2. **Short title:** Physical surveillance hardware (`NOT_HARDWARE_VERIFIED`), interactive browser workflows (F05–F11), and clean-OS Linux/macOS/Windows installations are completely unverified
3. **Severity:** HIGH
4. **Evidence status:** NOT VERIFIED
5. **Confidence:** High
6. **Defect type:** Test/verification gap
7. **Affected component(s):** F03/F04/F09 camera/ONVIF/PTZ/NVR stack, all frontend views (F05–F11), OS installation scripts
8. **Affected workflow(s):** Real IP camera/NVR onboarding & monitoring, interactive browser UX, clean-machine installation
9. **Exact evidence:** Explicitly acknowledged as `NOT_HARDWARE_VERIFIED` in `README.md:72`, `docs/06-camera-configuration.md:67`, `docs/11-testing-and-limitations.md:47`, `docs/F03_CAMERA_CONNECTIVITY.md:83-97`, `docs/F09_*`:241-244, and `PRESENTATION_IN_ENGLISH.md:77`; interactive browser walkthroughs explicitly marked `NOT_VERIFIED` across F05–F10 handovers (`F05:20`, `F06:252-267`, `F07:7`, `F08:8`, `F09:10`, `F10:8`).
10. **Observed condition:** No physical IP camera, ONVIF device, PTZ unit, or NVR/DVR has ever been tested against VIMAS; no formal interactive browser verification exists for F05–F11; no clean Linux, macOS, or Windows installation test has ever been verified.
11. **Reproduction/verification context:** Verification across repository docs, test suites, and live DB (0 physical cameras/recorders).
12. **Technical impact:** High probability of real-world protocol quirks (ONVIF vendor namespaces, RTSP digest auth, clock skew, VFR codecs, browser memory leaks) failing on real equipment.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Product claims around IP camera/NVR/PTZ compatibility and cross-platform usability remain unsubstantiated.
14. **Scope and prerequisites:** All real-world camera deployments and external OS installations.
15. **Why existing evidence is insufficient:** Only mocked/synthetic fixtures and single-host dev execution exist.
16. **Related findings:** `VIMAS-AUD-DOC-002`, `VIMAS-AUD-DST-004`, `VIMAS-AUD-DST-005`, `VIMAS-AUD-INF-001`.

---

### VIMAS-AUD-INF-001
1. **Finding ID:** `VIMAS-AUD-INF-001`
2. **Short title:** Live PostgreSQL database contains zero physical cameras, sites, recorders, health monitoring records, analytics regions, cases, or vehicle sighting reviews
3. **Severity:** INFORMATIONAL
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Test/verification gap
7. **Affected component(s):** Live PostgreSQL `vimas` database (23 empty tables out of 42 ORM tables)
8. **Affected workflow(s):** Operational readiness and live-environment verification across F01, F03, F04, F05, F09, F10, and F11 reviews
9. **Exact evidence:** Read-only PostgreSQL count check (`2026-12-24`): `sites=0`, `site_areas=0`, `site_zones=0`, `camera_inventory=0`, `cameras=0`, `camera_connections=0`, `recorder_devices=0`, `device_credentials=0`, `device_health_states=0`, `camera_analytics_regions=0`, `incident_cases=0`, `plate_watchlist_entries=0`, `vehicle_sighting_reviews=0`, `app_settings=0`; all live operational data comes solely from `28` `video_analysis_jobs` (`108/109` events `proposed`, `210/210` sightings `UNREVIEWED`).
10. **Observed condition:** Despite 42 database tables spanning F01–F11, the running local instance has only exercised offline uploaded/dataset video analysis jobs and has zero live operational records for sites, cameras, recorders, health monitoring, spatial analytics regions, watchlists, or incident cases.
11. **Reproduction/verification context:** Read-only SQL `SELECT COUNT(*)` across all 43 PostgreSQL tables.
12. **Technical impact:** Confirms that live PostgreSQL execution of F01, F03, F04, F05, F09, F10, and F11 review/watchlist workflows has not been exercised even on the developer's own running instance.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Explains why runtime bugs such as `POST /api/monitoring/start` (`FNC-001`), `observations/service.py` `NameError` (`FNC-002`), and `Settings.tsx` (`FNC-003`) remained undiscovered in the local environment.
14. **Scope and prerequisites:** Local developer PostgreSQL instance inspected on `2026-12-24`.
15. **Why existing evidence is insufficient:** N/A — confirmed factual baseline observation.
16. **Related findings:** `VIMAS-AUD-DOC-002`, `VIMAS-AUD-DOC-003`.

---

### VIMAS-AUD-INF-002
1. **Finding ID:** `VIMAS-AUD-INF-002`
2. **Short title:** Workspace & repository hygiene weaknesses: uncommitted binary presentations, misspelled filename (`presentatio_script.md`), incomplete `.gitignore` exposing 145 MiB weights & vehicle crops, and `0777` world-writable directories
3. **Severity:** LOW
4. **Evidence status:** CONFIRMED
5. **Confidence:** High
6. **Defect type:** Operational/supportability gap
7. **Affected component(s):** Repository root, `.gitignore`, `scripts/ai/__pycache__/`, `frontend/tests/`
8. **Affected workflow(s):** Source control hygiene, secret/media accidental-commit prevention, multi-user host file security
9. **Exact evidence:** Untracked root binary files (`PRESENTATION_IN_ENGLISH.pdf`, `presentatio_script.pdf`, `VIMAS_PRESENTATION_TEAM_PREPARATION_GUIDE.pdf`, `VIMAS_FYP_Mid_Semester_Presentation_Final (1).pptx`, `VIMAS_FYP_Mid_Semester_Presentation_Final_v2.pptx`, `VIMAS_Product_Roadmap_and_Feature_Implementation_Specification.docx`); misspelled `presentatio_script.md`; `.gitignore:48-69` misses `data/analysis/`, `data/evidence/` (230 vehicle/plate JPEGs), and nested `models/weights/vehicle_intelligence/` (`139 MiB` ONNX + `.cache/huggingface/`); `ls -la` shows `drwxrwxrwx` (`0777`) on `scripts/ai/__pycache__` and `frontend/tests/`.
10. **Observed condition:** Non-code binary presentations clutter the root directory, `.gitignore` fails to exclude sensitive plate crops and nested 139 MiB weights, and two project directories carry world-writable `0777` permissions.
11. **Reproduction/verification context:** Direct `ls -la`, `git status --short`, and `.gitignore` inspection.
12. **Technical impact:** High risk of accidentally committing private plate/vehicle evidence images or 139 MiB weight binaries into Git; local host users can tamper with world-writable directories.
13. **User, operational, safety, privacy, legal, security or distribution impact:** Privacy breach risk if `data/evidence/vehicles/` is accidentally pushed to a remote repository; weakened local filesystem security.
14. **Scope and prerequisites:** Current repository checkout on multi-user Linux host.
15. **Why existing evidence is insufficient:** N/A — confirmed directly on filesystem and Git status.
16. **Related findings:** `VIMAS-AUD-DST-007`, `VIMAS-AUD-SEC-015`, `VIMAS-AUD-DOC-001`.
