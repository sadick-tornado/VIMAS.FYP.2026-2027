# VIMAS Whole-System Independent Audit — Executive Audit Report

> **Audit Scope & Mandate Notice:** This report documents **shortcomings, verified defects, risk exposures, and assurance gaps only**. It intentionally contains **no remediation instructions, fixes, architectural redesigns, or improvement roadmap**. No application source file, database schema, dependency, configuration, credential, or runtime data was modified during this audit.

---

## 1. Audit Identity & Baseline Environment

| Attribute | Recorded Value |
|---|---|
| **Target System** | VIMAS (Vision-Based Intelligent Monitoring and Alert System) |
| **Audit Date & Timestamp** | `2026-12-24` (Baseline captured `2026-12-24T08:55:28+03:00`) |
| **Repository Root** | `/home/sadickgalole/VIMAS` |
| **Git Branch & Commit** | `main` @ `25f3a12243a96514e6a063d54d60784e184c4fae` (single commit in history) |
| **Working-Tree State** | Dirty: **188** modified/untracked entries (52 modified tracked files `+27,384 / -3,424` lines; entire F01–F11 backend/frontend/migration/test/model additions exist as uncommitted working-tree state) |
| **Audit Host OS & Kernel** | Fedora Linux 45 (Workstation Edition), kernel `7.3.8-300.fc45.x86_64` (`x86_64`) |
| **Audit Host Hardware** | Intel Core i5-6300U @ 2.40 GHz (2 physical cores / 4 logical threads), 15 GiB RAM, 237 GiB disk (75 GiB available), no discrete GPU |
| **Observed Runtimes** | System & `.venv` Python `3.15.2`; 3 external AI venvs on Python `3.12.16` (`/home/sadickgalole/.venvs/vimas-yolo-cpu`, `vimas-phase5e-bench`, `vimas-vehicle-ai`); Node `v22.23.4`, npm `10.9.9`; PostgreSQL `18.3` (`127.0.0.1:5432`); FFmpeg `9.0.3` (`--enable-gpl --enable-version3`); Docker `29.10.1` |
| **Live Local Processes Observed** | `uvicorn app.main:app --host 127.0.0.1 --port 8000` (PID `34098`, 5 idle connections to `vimas` DB); PostgreSQL daemon (`postgres`); Vite dev server was not running at audit start |
| **Audit Output Directory** | `/home/sadickgalole/VIMAS/audit/whole-system-audit-2026-12-24/` |

---

## 2. Scope, Exclusions & Overall Audit Coverage

### Scope Inspected
The audit inspected the entire VIMAS repository and local runtime environment non-destructively:
- **Backend (`backend/app/`):** All 20 FastAPI route modules (185 OpenAPI paths, 114 schemas), all 42 SQLAlchemy ORM models (`models.py`, 2,879 lines), all 13 Alembic migrations (`0001`–`0013`), core config/security/permissions/session, all feature services (F01–F11, legacy rules/cameras/monitoring, offline video analysis), and all AI worker/runtime modules.
- **Frontend (`frontend/`):** `index.html`, `vite.config.ts`, `tsconfig.json`, `package.json`, `package-lock.json`, `main.tsx`, `App.tsx`, `api.ts` (5,139 lines), `styles.css` (24,349 lines / 450 KB), `i18n.ts`, `I18nProvider.tsx`, `ui.tsx`, `ConfirmDialog.tsx`, `shortcuts.ts`, `streamCoordinator.ts`, and static/automated inspection across all 65 TS/TSX files and `public/assets/`.
- **AI Assets & Tooling:** `models/weights/` (SHA-256 verification and ONNX metadata inspection), all 15 files in `scripts/ai/`, all 3 Colab notebooks, external benchmark/dataset artefacts on host (`/home/sadickgalole/datasets/`, `/home/sadickgalole/vimas-benchmarks/`), and 4 Python virtual environments.
- **Database & Runtime Evidence:** Read-only PostgreSQL 18.3 schema/table/index/count/integrity introspection, Alembic head/history inspection, live HTTP header/auth/CORS checks on `127.0.0.1:8000`, and runtime log inspection (`data/logs/`).
- **Tests & Documentation:** All 34 backend test files (isolated run: `172 passed, 1 skipped, 29 warnings`), all 20 frontend test files (`tsc --noEmit` + `86 passed`), all 44 Markdown documentation files, `LICENSE`, `docker-compose.yml`, and all setup/launch/seed scripts.
- **External Research:** 28 primary/authoritative sources covering ISO/IEC, NIST, OWASP, WCAG 2.2, Tanzania PDPA 2022/PDPC/ETA/Cybercrimes/Evidence laws, GDPR/EDPB 3/2019, UK ICO, EU AI Act, exact-version CVE advisories, licensing (AGPL-3.0, FFmpeg GPL/LGPL, Apache-2.0, MIT), and Linux/macOS desktop distribution specifications.

### Explicit Exclusions & Coverage Boundaries
- **No physical IP cameras, ONVIF devices, PTZ cameras, or NVR/DVR hardware** were available.
- **No macOS hardware (Intel or Apple Silicon), clean Linux VMs (Ubuntu/Debian/Fedora/ARM64), or Windows hosts** were available.
- **No authenticated live browser walkthrough** was performed against the live PostgreSQL database to preserve state and avoid mutating accounts/sessions.
- **No destructive load, DoS, fuzzing, or exploit execution** was performed. Full boundaries are documented in [`14_AUDIT_COVERAGE_AND_EVIDENCE_REGISTER.md`](./14_AUDIT_COVERAGE_AND_EVIDENCE_REGISTER.md) and [`15_AUDIT_LIMITATIONS_AND_UNVERIFIED_CLAIMS.md`](./15_AUDIT_LIMITATIONS_AND_UNVERIFIED_CLAIMS.md).

---

## 3. Concise Description of the Actual System Inspected

Contrary to the intended direction of a standalone installable Linux/macOS desktop application, VIMAS in its current state is a **locally hosted, multi-process browser-based Single-Page Application (SPA)** coupled to a FastAPI backend, an external PostgreSQL server, system FFmpeg/FFprobe binaries, and **three additional external Python 3.12 virtual environments** spawned as long-lived stdio subprocesses from a Python 3.15 backend venv.

All historical capabilities F01–F10 **and F11 (Vehicle Intelligence / ANPR using FastALPR + FastPlateOCR + OpenVINO vehicle attributes + experimental VehicleDINO INT8)** have code present in the uncommitted working tree. However, read-only introspection of the live PostgreSQL database confirms **zero physical cameras, zero sites, zero areas/zones, zero recorders, zero health records, zero analytics regions, zero cases, and zero vehicle sighting reviews** (`VIMAS-AUD-INF-001`); all live operational rows derive from 28 offline video analysis jobs.

---

## 4. Findings Summary — By Severity, Evidence Status & Defect Type

> Totals below match [`01_COMPLETE_FINDINGS_REGISTER.md`](./01_COMPLETE_FINDINGS_REGISTER.md) and [`findings_register.csv`](./findings_register.csv) exactly (**70 total findings**).

### 4.1 Findings by Severity

| Severity | Count | Percentage |
|---|---:|---:|
| **CRITICAL** | **21** | 30.0% |
| **HIGH** | **35** | 50.0% |
| **MEDIUM** | **11** | 15.7% |
| **LOW** | **2** | 2.9% |
| **INFORMATIONAL** | **1** | 1.4% |
| **Total** | **70** | **100.0%** |

### 4.2 Findings by Evidence Status

| Evidence Status | Count | Finding IDs |
|---|---:|---|
| **CONFIRMED** | **59** | SEC-001..007, SEC-009..015; PRV-001..002, PRV-004..006; AI-001..002, AI-006..008; FNC-001..012; DB-001..005; DST-001..004, DST-006..008; PRF-003..005; UX-001..004; DOC-001..002; INF-001..002 |
| **PARTIALLY CONFIRMED** | **3** | `VIMAS-AUD-SEC-008`, `VIMAS-AUD-PRV-003`, `VIMAS-AUD-PRF-001` |
| **POTENTIAL** | **2** | `VIMAS-AUD-SEC-016`, `VIMAS-AUD-PRF-002` |
| **NOT VERIFIED** | **6** | `VIMAS-AUD-AI-003`, `VIMAS-AUD-AI-004`, `VIMAS-AUD-AI-005`, `VIMAS-AUD-DST-005`, `VIMAS-AUD-PRF-006`, `VIMAS-AUD-DOC-003` |
| **NOT APPLICABLE** | **0** | — |
| **Total** | **70** | |

### 4.3 Findings by Defect Type

| Defect Type Label | Count |
|---|---:|
| Security weakness | 15 |
| Functional defect | 15 |
| Test/verification gap | 6 |
| Privacy/data-protection gap | 5 |
| AI/model-validity weakness | 5 |
| Data-integrity/evidence weakness | 5 |
| Desktop/platform compatibility blocker | 3 |
| Distribution/release blocker | 3 |
| Safety/reliability weakness | 3 |
| Operational/supportability gap | 3 |
| Architecture/dependency risk | 2 |
| Performance/scalability weakness | 2 |
| Documentation/claim mismatch | 2 |
| Compliance evidence gap | 1 |
| **Total** | **70** |

---

## 5. Critical & High-Impact Concerns

### 5.1 Critical Security & Privacy Exposures
- **Cross-user data & file read breaches:** Any `operator` can read arbitrary files under `settings.storage_dir` or `phase5f_dataset_dir` (including other users' private videos/results/logs) by registering a `job_id=None` `EvidenceAsset` (`VIMAS-AUD-SEC-001`). `/api/events/*` and `/api/observations/*` leak and allow mutation of other users' private job events, evidence metadata, reviews, and exports (`VIMAS-AUD-SEC-002`). Deleting a private `VideoAnalysisJob` triggers `ON DELETE SET NULL` and silently declassifies all retained events, detections, tracks, evidence assets, vehicle sightings, plate crops, and linked cases to every user (`VIMAS-AUD-SEC-003`).
- **Four complete bypasses of `viewer` license-plate masking:** `viewer` accounts without `vehicles.read_full` can obtain raw unmasked license plates via `/api/observations/evidence/{id}/content` (plate crop JPEGs), `/api/ws` broadcasts, annotated live MJPEG streams, and F02/F06/F10 watchlist event titles and CSV exports (`VIMAS-AUD-PRV-001`).
- **SSRF, arbitrary local file access & pickle RCE:** `resolve_dns=False` across all F03/F09 callers completely defeats SSRF checks via DNS, `is_test_source=True` bypasses `ALLOW_LOOPBACK_TEST_SOURCES=False`, and legacy `/api/cameras` has zero SSRF or local-directory confinement (`VIMAS-AUD-SEC-004`). Registering `.pt` weights deserializes PyTorch pickle with `weights_only=False` *before* checking `expected_sha256` (`VIMAS-AUD-SEC-005`).
- **Secret, auth & dependency CVEs:** `.env.example`'s committed 56-char placeholder `APP_SECRET` bypasses both production and F03 vault checks (`VIMAS-AUD-SEC-006`). Installed **Vite `6.4.5`** is affected by **CVE-2026-140097 (CVSS 9.1 Critical RCE/file-read)** while `package.json` and `vite.config.ts` both bind `--host 0.0.0.0` (`VIMAS-AUD-SEC-007`). Installed **Starlette `1.10.0`** is affected by **CVE-2026-155725** multipart charset DoS (`VIMAS-AUD-SEC-008`). Live 12-hour bearer tokens leaked in plaintext in `data/logs/frontend.log:55` due to `?token=` media/WS URLs (`VIMAS-AUD-SEC-010`), and deactivated users keep live stream/WS access (`VIMAS-AUD-SEC-011`).

### 5.2 Critical Runtime & Functional Failures
- **Live monitoring start crashes unconditionally:** Synchronous `POST /api/monitoring/start` calls `asyncio.get_running_loop()` in a worker thread, raising `RuntimeError: no running event loop` (`VIMAS-AUD-FNC-001`).
- **F02 video-analysis ingestion crashes on F05 events:** `observations/service.py` calls undefined `logger` at lines 2224–2230, causing `NameError` that silently rolls back all detections, tracks, events, evidence, and vehicle sightings whenever F05 derives an event or errors (`VIMAS-AUD-FNC-002`).
- **Non-functional Settings UI & broken filters/scripts:** `Settings.tsx` always displays `"No editable settings returned"` because `GET /api/settings` returns nested dicts while the UI renders scalars only (`VIMAS-AUD-FNC-003`). `GET /api/analytics/events?event_type=...` always returns HTTP 422; bulk import crashes when any `SiteZone.code` is `None`; `seed_demo.py` crashes on `Site.code NOT NULL` (`VIMAS-AUD-FNC-004`). High-severity defects also affect legacy `RuleEngine`, F05 occupancy/line crossing, F03 NVR/PTZ/stream slots, F06 Swahili/NVR search, F07 metrics/PDF, F08 proximity/aspect-ratio, F09 backoff/hysteresis/leases, and F10 concurrency/escalation (`VIMAS-AUD-FNC-005` through `VIMAS-AUD-FNC-012`).

### 5.3 Critical AI Validity, Evidence Integrity & Assurance Gaps
- **Broken VehicleDINO postprocessing:** Reads arbitrary DETR query slot `arr[0, 0]`, ignoring detection boxes/scores while consuming ~7.78s/crop (`VIMAS-AUD-AI-001`).
- **Invalidated Fire/Smoke split & zero accuracy evidence:** `dfire_grouped` has `0` `fire_only` images in `val` and `6` in `test` vs `1,158` in `train` (`VIMAS-AUD-AI-002`). Zero training logs, held-out mAP/P/R/F1 reports, or 60/60 ONNX parity files exist on disk; all 3 Colab notebooks have 0 executed cells (`VIMAS-AUD-AI-003`). Phase 5F video validation has never run (`VIMAS-AUD-AI-004`). Zero labelled Tanzanian plate or vehicle-attribute accuracy evaluation exists, and FastPlateOCR covers 0 African countries (`VIMAS-AUD-AI-005`).
- **Silent hazard blindness & missing evidence hashes:** Fire/smoke worker failures leave camera status `online` with `last_error=None` (`VIMAS-AUD-AI-006`). 94.7% of live `evidence_assets` (392/414) have `sha256 IS NULL`, and hashes are never verified on download (`VIMAS-AUD-DB-001`).

---

## 6. Major Unverified Product Claims

Detailed in [`11_DOCUMENTATION_AND_PRODUCT_CLAIMS_AUDIT.md`](./11_DOCUMENTATION_AND_PRODUCT_CLAIMS_AUDIT.md) and [`15_AUDIT_LIMITATIONS_AND_UNVERIFIED_CLAIMS.md`](./15_AUDIT_LIMITATIONS_AND_UNVERIFIED_CLAIMS.md):
1. **Fire & Smoke accuracy, 60/60 ONNX parity, and Phase 5F temporal false-alarm rates** — unsubstantiated on disk (`VIMAS-AUD-AI-003`, `VIMAS-AUD-AI-004`, `VIMAS-AUD-DOC-001`).
2. **Tanzanian ANPR / Vehicle Attributes / VehicleDINO accuracy** — zero labelled evaluation data (`VIMAS-AUD-AI-005`).
3. **Physical IP camera, RTSP, ONVIF, PTZ, and NVR/DVR interoperability** — `NOT_HARDWARE_VERIFIED` (`VIMAS-AUD-DOC-003`).
4. **PostgreSQL runtime test compatibility** — zero automated tests run against PostgreSQL (`VIMAS-AUD-DOC-002`).
5. **Tanzania PDPA 2022 alignment & "100% local on-premise / zero external URLs"** — contradicted by Google Fonts egress, telemetry packages, missing governance docs, and unimplemented media retention (`VIMAS-AUD-PRV-002`, `VIMAS-AUD-PRV-003`, `VIMAS-AUD-PRV-004`).
6. **ISO 9241 HCI usability evaluation & "0 leaked internal labels"** — no user study data; internal labels rendered in `VideoAnalysis.tsx` (`VIMAS-AUD-UX-004`, `VIMAS-AUD-DOC-001`).
7. **Windows 10/11 & clean-Linux installability** — contradicted by unconditional Unix `import fcntl`, missing `PyYAML` in `requirements.txt`, and hardcoded `/home/sadickgalole/...` paths (`VIMAS-AUD-DST-002`, `VIMAS-AUD-DST-006`, `VIMAS-AUD-DOC-001`).
8. **Multi-model / multi-camera capacity & backup/restore recoverability** — unmeasured (`VIMAS-AUD-PRF-006`).

---

## 7. Major Desktop, Linux & macOS Distribution Blockers

Detailed in [`08_DESKTOP_LINUX_MACOS_DISTRIBUTION_READINESS_AUDIT.md`](./08_DESKTOP_LINUX_MACOS_DISTRIBUTION_READINESS_AUDIT.md):
1. **No desktop shell or static UI serving** (`VIMAS-AUD-DST-001`): Strictly a Vite+FastAPI browser SPA with hardcoded `API_BASE = '/api'`.
2. **Four fragmented Python venvs (~2.85 GiB) + hardcoded `/home/sadickgalole/...` paths + missing `PyYAML`/`numpy` declarations** (`VIMAS-AUD-DST-002`).
3. **Redistribution licensing blockers** (`VIMAS-AUD-DST-003`): Placeholder `LICENSE`, AGPL-3.0 `ultralytics`/YOLO26 weights, GPLv3+ FFmpeg codecs (`libx264`/`libx265`/`libfdk-aac`), CompCars non-commercial dataset lineage, zero SBOM/third-party notices.
4. **Zero Linux distribution artifacts** (`VIMAS-AUD-DST-004`): No `.AppImage`, `.deb`, `.rpm`, Flatpak, XDG dirs, glibc baseline, ARM64 support, or offline weights bundle.
5. **Zero macOS support or verification** (`VIMAS-AUD-DST-005`): No macOS scripts/builds, Intel/Apple Silicon binaries, `.app`/`.dmg`/`.pkg`, Developer ID code signing, Hardened Runtime, Notarization, Gatekeeper/App Translocation handling, or Local Network Privacy declarations.
6. **External PostgreSQL server dependency** (`VIMAS-AUD-DST-006`): No embedded cluster lifecycle (`initdb`, port management, version upgrades).
7. **Zero release engineering & fragile launcher scripts** (`VIMAS-AUD-DST-007`, `VIMAS-AUD-DST-008`): No CI/CD, no Dockerfiles, no Python lockfile, no artifact signing/update channel, 188 uncommitted working-tree changes on 1 commit, and launcher runs Vite dev server.

---

## 8. External Research Coverage & Audit Limitations

- **External Research (`13_EXTERNAL_RESEARCH_AND_SOURCE_REGISTER.md`):** 28 primary/authoritative sources verified and mapped to exact installed VIMAS versions and target deployment regimes (ISO/IEC 25010:2023, 27001:2022, 27701:2025, 27037, 42001:2023, 23894:2023; NIST CSF 2.0, SSDF SP 800-218, AI RMF 1.0; OWASP ASVS 5.0, API Security Top 10 2023; WCAG 2.2; CWE Top 25; CVSS 4.0; SPDX/CycloneDX; Tanzania PDPA 2022/PDPC/ETA/Cybercrimes/Evidence; GDPR/EDPB 3/2019; UK ICO; EU AI Act 2024/1689; Apple macOS notarization/privacy docs; Linux AppImage/Flatpak/XDG docs; CVE advisories for Vite, Starlette, cryptography, PyTorch/Torchvision; Ultralytics/FFmpeg/OpenVINO/FastALPR/VehicleDINO/PostgreSQL/Python 3.15 docs).
- **Key Audit Limitations (`15_AUDIT_LIMITATIONS_AND_UNVERIFIED_CLAIMS.md`):** Single developer x86_64 Fedora 45 workstation without physical cameras/NVRs, without macOS/clean-Linux/Windows test hosts, without executed AI evaluation datasets/logs, without live browser session walkthroughs, and without destructive security/load testing.

---

## 9. Complete Suite of Audit Deliverables

| File | Description |
|---|---|
| [`00_EXECUTIVE_AUDIT_REPORT.md`](./00_EXECUTIVE_AUDIT_REPORT.md) | Executive summary, counts, critical concerns, blockers, and limitations |
| [`01_COMPLETE_FINDINGS_REGISTER.md`](./01_COMPLETE_FINDINGS_REGISTER.md) | Authoritative master register of all 70 findings (full 15-field schema) |
| [`02_SYSTEM_ARCHITECTURE_AND_DATA_FLOW_AUDIT.md`](./02_SYSTEM_ARCHITECTURE_AND_DATA_FLOW_AUDIT.md) | Current-state architecture, processes, data flows, trust boundaries & diagrams |
| [`03_FEATURE_AND_WORKFLOW_AUDIT.md`](./03_FEATURE_AND_WORKFLOW_AUDIT.md) | Feature-by-feature audit of F01–F11, legacy modules, and video analysis |
| [`04_SECURITY_AND_THREAT_MODEL_AUDIT.md`](./04_SECURITY_AND_THREAT_MODEL_AUDIT.md) | Asset inventory, STRIDE threat model, auth/RBAC/input/network/supply-chain audit |
| [`05_PRIVACY_LEGAL_AND_RESPONSIBLE_AI_AUDIT.md`](./05_PRIVACY_LEGAL_AND_RESPONSIBLE_AI_AUDIT.md) | Personal data inventory, Tanzania PDPA/GDPR/ICO/EU AI Act analysis, oversight |
| [`06_AI_MODELS_DATASETS_AND_EVALUATION_AUDIT.md`](./06_AI_MODELS_DATASETS_AND_EVALUATION_AUDIT.md) | Model inventory, SHA-256/licenses, D-Fire/Phase 5F/ANPR evaluation validity |
| [`07_DATABASE_EVIDENCE_AND_DATA_INTEGRITY_AUDIT.md`](./07_DATABASE_EVIDENCE_AND_DATA_INTEGRITY_AUDIT.md) | Schema/migrations (42 tables, 73 diffs), live DB integrity, evidence chain-of-custody |
| [`08_DESKTOP_LINUX_MACOS_DISTRIBUTION_READINESS_AUDIT.md`](./08_DESKTOP_LINUX_MACOS_DISTRIBUTION_READINESS_AUDIT.md) | Desktop form, Linux & macOS distribution blockers, licensing, release engineering |
| [`09_PERFORMANCE_RELIABILITY_AND_SCALE_AUDIT.md`](./09_PERFORMANCE_RELIABILITY_AND_SCALE_AUDIT.md) | Measured metrics, CPU/RAM contention, deadlocks, failure paths, scale limits |
| [`10_FRONTEND_ACCESSIBILITY_AND_USER_EXPERIENCE_AUDIT.md`](./10_FRONTEND_ACCESSIBILITY_AND_USER_EXPERIENCE_AUDIT.md) | SPA workflows, WCAG 2.2 accessibility, EN/SW i18n, visual assets, desktop UX |
| [`11_DOCUMENTATION_AND_PRODUCT_CLAIMS_AUDIT.md`](./11_DOCUMENTATION_AND_PRODUCT_CLAIMS_AUDIT.md) | 44-document review and full claim-to-evidence traceability matrix |
| [`12_TEST_COVERAGE_AND_VERIFICATION_GAPS.md`](./12_TEST_COVERAGE_AND_VERIFICATION_GAPS.md) | Exact test runs (172 BE + 86 FE), mock-vs-real distinction, blind spots |
| [`13_EXTERNAL_RESEARCH_AND_SOURCE_REGISTER.md`](./13_EXTERNAL_RESEARCH_AND_SOURCE_REGISTER.md) | Consolidated register of all 28 external authoritative sources (`SRC-001`–`SRC-028`) |
| [`14_AUDIT_COVERAGE_AND_EVIDENCE_REGISTER.md`](./14_AUDIT_COVERAGE_AND_EVIDENCE_REGISTER.md) | Complete repository/route/table/asset coverage register and methods |
| [`15_AUDIT_LIMITATIONS_AND_UNVERIFIED_CLAIMS.md`](./15_AUDIT_LIMITATIONS_AND_UNVERIFIED_CLAIMS.md) | Explicit inventory of environment limits, legal uncertainties & unverified claims |
| [`findings_register.csv`](./findings_register.csv) | Machine-readable register of all 70 findings |
