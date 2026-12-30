# VIMAS Audit Coverage & Evidence Register

This register records every repository area, feature, API surface, database structure, model asset, test suite, documentation group, and platform target considered during the `2026-12-24` whole-system audit, along with inspection depth, methods used, evidence obtained, and explicit reasons for any coverage gaps.

---

## 1. Top-Level Repository Directory Coverage

| Path / Area | Status | Methods Used | Evidence Obtained | Reason for Any Gap |
|---|---|---|---|---|
| `backend/app/core/` & `backend/app/main.py` & `api/dependencies.py` | **Inspected (100%)** | Full static source review | Exact auth, RBAC, config, security, middleware, lifespan, WS hub findings | None |
| `backend/app/api/routes/` (all 20 modules, 185 OpenAPI paths) | **Inspected (100%)** | Full static source review + live OpenAPI & header/auth probe | Route-by-route RBAC, validation, SSRF, crash, and contract drift evidence | Authenticated mutating probes intentionally skipped against live DB |
| `backend/app/services/` (all 14 service domains) | **Inspected (100%)** | Full static source review across core, AI, analysis, analytics, cameras, cases, connectivity, health_monitoring, monitoring, observations, reports, rules, search, tracks, vehicles | End-to-end data flows, concurrency races, memory/FD leaks, AI postprocessing bugs | None |
| `backend/app/database/` & `backend/migrations/` (42 tables, 13 migrations) | **Inspected (100%)** | Full static review + read-only PostgreSQL 18.3 introspection + in-memory Alembic `compare_metadata` & upgrade/downgrade | 73 schema diffs, 0 CHECKs, 36 unindexed FKs, live row/hash/orphan integrity stats | Live PostgreSQL migration downgrade intentionally not executed (destructive) |
| `backend/tests/` (34 files, 170 `test_*` funcs) | **Inspected (100%)** | Full static review + isolated `pytest` run (`STORAGE_DIR=<tmp>`, `DATABASE_URL=sqlite://`, `-p no:cacheprovider`) | `172 passed, 1 skipped, 29 warnings` (75.18s); mock-vs-real & isolation gaps | No isolated PostgreSQL test DB provisioned to avoid host DB mutation |
| `frontend/` core (`index.html`, `vite.config.ts`, `tsconfig.json`, `package*.json`, `main.tsx`, `App.tsx`, `api.ts`, `I18nProvider.tsx`, `ConfirmDialog.tsx`, `ui.tsx`, `shortcuts.ts`, `streamCoordinator.ts`, `Settings.tsx`, `styles.css`, `public/assets/`) | **Inspected (Full core + automated whole-frontend scan)** | Full read of core/shell/API/settings/i18n/modal/shortcut files + AST/regex scan across all 65 TS/TSX files + `tsc --noEmit` + `node --test` | Exact API contract diff, 5 `target="_blank"` flaws, 25+ clickable non-buttons, 331+ unmapped i18n strings, Settings UI failure, 86/86 helper tests | Line-by-line manual reading of all 22 view files (total >26,000 lines) was targeted to high-risk views/patterns after the dedicated frontend subagent hit provider HTTP 429 quota; live browser interactive walkthrough not performed |
| `models/` & external `.venvs/` (`vimas-yolo-cpu`, `vimas-phase5e-bench`, `vimas-vehicle-ai`) | **Inspected (100%)** | SHA-256 verification, ONNX metadata/shape inspection, `pip list` on all 4 venvs, `manifest.json`, `~/.cache/` & `~/.config/Ultralytics/` inspection | Exact hashes, package versions, CVEs, telemetry settings, model configs | Live inference accuracy testing on real Tanzanian plate/fire video ground truth impossible (no labelled datasets) |
| `scripts/` (10 root scripts + 15 `scripts/ai/` files) | **Inspected (100%)** | Full static review + `ffmpeg -version` / OpenCV build inspection | Launcher bugs, broken `seed_demo.py`, missing `PyYAML`, GPLv3+ FFmpeg, dataset leakage script defects | Scripts not executed (mutating) |
| `notebooks/` (3 Colab `.ipynb` files) | **Inspected (100%)** | Structural cell & execution-output inspection | Confirmed 0 executed cells / 0 saved outputs across all 3 notebooks | No Colab GPU access |
| `docs/` & root `.md` / `LICENSE` / `docker-compose.yml` / `.env.example` / `.gitignore` | **Inspected (100% of Markdown/config; `.pdf`/`.pptx`/`.docx` metadata/size only)** | Full read of all 44 Markdown docs + cross-check against source & live DB | 24-claim traceability matrix, pervasive drift & contradictions | Binary `.pptx`/`.docx`/`.pdf` slide decks inspected via companion Markdown sources and filesystem metadata only |
| `data/` & `data/logs/` | **Inspected (Read-only metadata & log sampling)** | Directory sizes, file counts, DB-to-disk evidence check, `backend.log`/`frontend.log`/`f09_health_worker.lock` | 522 MiB disk usage (520 MiB uploads), 230 vehicle crops, plaintext bearer token leaked in `frontend.log:55` | Raw user media/videos not inspected for PII protection |
| External host `/home/sadickgalole/datasets/` & `/home/sadickgalole/vimas-benchmarks/` | **Inspected (Reports & structure)** | Read-only inspection of `leakage_remediation_report.json`, `preparation_metadata.json`, `vimas_fire_smoke_videos/` layout, Phase 5E `benchmark_report.md` | Confirmed `fire_only` split collapse, empty Phase 5F manifests/test, external Phase 5E report | Raw training images not visually re-annotated |
| `.env` | **Inspected (Metadata & safe key-length/default check only)** | `ls -la`, safe Python boolean check (no secret printing) | Confirmed `0644` world-readable permissions, weak 7-char `POSTGRES_PASSWORD`, `ENVIRONMENT=development` | Secret values intentionally excluded from inspection output and reports |
| `.idea/` & `.vscode/` | **Partially Inspected (Directory listing)** | `ls -la` / tree inventory | Confirmed IDE metadata present in workspace root | Low risk; excluded by `.gitignore` |

---

## 2. Feature & Subsystem Coverage Summary

| Subsystem | Backend Code | DB/Migrations | Automated Tests | Live Runtime / Hardware |
|---|---|---|---|---|
| **Auth / RBAC / Security / System / Rules / Legacy Cameras** | Inspected (100%) | Inspected (100%) | Inspected & executed (SQLite) | Live HTTP header/auth probe; mutating endpoints not probed live |
| **F01 Site & Inventory** | Inspected (100%) | Inspected (100%) | Inspected & executed (SQLite) | Live DB has 0 rows |
| **F02 Detection/Track/Event/Evidence** | Inspected (100%) | Inspected (100%) | Inspected & executed (SQLite) | Live DB audited (48,785 dets, 109 events, 414 evidence assets) |
| **F03 Camera & Recorder Connectivity** | Inspected (100%) | Inspected (100%) | Inspected & executed (mocked) | **Not hardware verified** (0 physical cameras/ONVIF/PTZ/NVRs) |
| **F04 Multi-Camera Wall & Live Monitoring** | Inspected (100%) | Inspected (100%) | Inspected & executed (mocked) | **Not verified live** (0 cameras; `POST /monitoring/start` crashes) |
| **F05 Zone & Motion Intelligence** | Inspected (100%) | Inspected (100%) | Inspected & executed (SQLite) | Live DB has 0 regions; live `system_logs` shows 2 `/analytics/meta` `AttributeError`s |
| **F06 Event Search** | Inspected (100%) | Inspected (100%) | Inspected & executed (SQLite) | Code & parser verified; no interactive browser walkthrough |
| **F07 Operational Analytics & Reporting** | Inspected (100%) | Inspected (100%) | Inspected & executed (SQLite) | Confirmed `reportlab` absent in `.venv` & PDF route unimplemented |
| **F08 Object & Track Intelligence** | Inspected (100%) | Inspected (100%) | Inspected & executed (SQLite) | Live DB has 596 tracks / 5,353 obs (read-only counts verified) |
| **F09 Camera Health Monitoring** | Inspected (100%) | Inspected (100%) | Inspected & executed (mocked) | Live lockfile (`pid=34098`) verified; 0 devices in DB |
| **F10 Incident & Case Management** | Inspected (100%) | Inspected (100%) | Inspected & executed (SQLite) | Live DB has 0 cases |
| **F11 Vehicle Intelligence / ANPR** | Inspected (100%) | Inspected (100%) | Inspected & executed (mocked) | Live DB has 210 sightings (0 reviewed); **0 ground-truth accuracy data** |
| **Linux & macOS Desktop Distribution** | Inspected (100%) | N/A | None exist | **No clean Linux VMs or macOS hardware tested** |

---

## 3. Verification Commands Executed (All Non-Destructive)

| Timestamp (`+03:00`) | Command / Check | Outcome | State Preservation Verified |
|---|---|---|---|
| `08:55:28` | `git status --short`, `git rev-parse HEAD`, `git log`, `git diff --stat` | `25f3a12`, 188 uncommitted/untracked entries | Read-only |
| `08:55:28` | `uname -a`, `lscpu`, `free -h`, `df -h`, runtime versions, `ps aux`, `ss -tulpn` | Fedora 45, i5-6300U, Python 3.15.2, Node 22.23.4, PG 18.3, FFmpeg 9.0.3, uvicorn PID 34098 | Read-only |
| `08:57:00` | `pip list` across `.venv` and 3 `/home/sadickgalole/.venvs/*`, `sha256sum models/...`, `npm ls` | Complete package & model hash inventory | Read-only |
| `08:58:00` | `alembic heads`, `alembic current`, `alembic history`; read-only SQLAlchemy introspection of live PG 18.3 | Head `c41b9e2d8a73`, 42 ORM tables, 73 diffs, 392/414 null SHA-256, 2 live `AttributeError` logs | Read-only |
| `09:02:04` | `curl` GET/OPTIONS against `http://127.0.0.1:8000` (`/api/health`, `/docs`, `/openapi.json`, CORS preflight) | 185 paths, 0 security headers, `/docs` & `/openapi.json` unauthenticated, `model_ready: false` | Read-only |
| `09:02:05` | `cd frontend && npx tsc --noEmit && node --test tests/*.test.ts` | `TSC_OK`; `86 passed, 0 failed` (6.58s) | Read-only (`noEmit: true`) |
| `09:02:15` | `TMP_STORE=$(mktemp -d) ... PYTHONDONTWRITEBYTECODE=1 STORAGE_DIR="$TMP_STORE" DATABASE_URL="sqlite://" pytest -p no:cacheprovider` | `172 passed, 1 skipped, 29 warnings` (75.18s) | Isolated temp dir cleaned on exit; live DB & `./data/` untouched |
| `09:03:45` | `ffmpeg -version`, `cv2.getBuildInformation()`, `du -sh data/*` | GPLv3+ FFmpeg confirmed; 520 MiB in `data/uploads` | Read-only |
| `12:12:00` | Read-only Python static analysis of `frontend/src/` vs live `/openapi.json`, CSS/ARIA/i18n/token scans | 5 `target="_blank"`, 25+ clickable non-buttons, 23 `outline: none`, 331+ unmapped i18n strings | Read-only |
| `12:15:00` | Read-only `list_supported_model_classes(db)` + `git status --short \| wc -l` | Confirmed working tree unchanged (188 entries prior to writing `audit/` output directory) | Read-only |
