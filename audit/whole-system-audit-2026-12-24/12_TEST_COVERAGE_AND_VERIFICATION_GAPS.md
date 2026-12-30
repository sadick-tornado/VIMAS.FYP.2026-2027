# VIMAS Test Coverage & Verification Gaps Audit

> **Scope Note:** All 34 backend test files (`backend/tests/`) and all 20 frontend test files (`frontend/tests/`) were statically reviewed and safely executed in isolated mode without touching the live PostgreSQL database or live `./data/` directory. Passing automated suites do not close findings where coverage is mocked or assertions are incomplete (`VIMAS-AUD-DOC-002`, `VIMAS-AUD-DOC-003`).

---

## 1. Exact Test Execution Results (`2026-12-24`)

| Suite | Exact Command Run | Environment | Result | Runtime | Persistent Data Touched? |
|---|---|---|---|---|---|
| **Backend (`pytest`)** | `TMP_STORE=$(mktemp -d) && trap 'rm -rf "$TMP_STORE"' EXIT && (cd backend && PYTHONDONTWRITEBYTECODE=1 STORAGE_DIR="$TMP_STORE" DATABASE_URL="sqlite://" ../.venv/bin/pytest -p no:cacheprovider -q --tb=short)` | `.venv` Python `3.15.2`, `pytest 8.4.2`, isolated SQLite + temp `STORAGE_DIR` | **`172 passed, 1 skipped, 29 warnings`** | `75.18s` | **No** (isolated via temp `STORAGE_DIR` & SQLite; note default `pytest` without `STORAGE_DIR` override *does* write into live `./data/`!) |
| **Frontend Typecheck** | `cd frontend && npx tsc --noEmit` | Node `v22.23.4`, TypeScript `5.7.3` | **`0 errors` (`TSC_OK`)** | `<29s` | **No** (`noEmit: true`) |
| **Frontend Unit Tests** | `cd frontend && node --test tests/*.test.ts` | Node `v22.23.4` built-in runner | **`86 passed, 0 failed, 0 skipped`** | `6.58s` | **No** |

### Skipped Test & Warning Details
- **1 Skipped Backend Test:** `backend/tests/test_phase5_ai_tooling.py:402` (`test_real_fire_smoke_model_loads_and_runs_with_general_model`) — permanently skipped because its `@pytest.mark.skipif` checks for nonexistent `models/weights/fire_smoke.pt` and in-venv `ultralytics` (`.venv` has no `ultralytics`; the deployed model is `.onnx` via an external Python 3.12 worker).
- **29 Warnings:** `alembic/config.py:604 DeprecationWarning: No path_separator found in configuration` triggered across 9 Alembic test modules.

---

## 2. Mock-vs-Real Verification Breakdown

| Subsystem | Automated Tests Present | What Is Actually Exercised | What Is Mocked / Synthetic / Uncovered |
|---|---|---|---|
| **Database & Migrations** | 33 backend test files + 9 migration tests | Per-test SQLite file via `Base.metadata.create_all` (`conftest.py:2,16`); SQLite Alembic tests | **0 PostgreSQL tests anywhere in repo**; API tests bypass Alembic (missing 4 F06 indexes); migrations `0001`, `0002`, `0003`, `0005` lack downgrade tests; `0013` lacks post-downgrade re-upgrade test; `main.py:197` skips F09 worker on SQLite (`DOC-002`). |
| **AI Models & Subprocess Workers** | `test_fire_smoke.py`, `test_dual_monitoring.py`, `test_phase5*`, `test_colab_*`, `test_vehicle_intelligence_anpr.py` | Stubs (`_FakeYOLO`, `_StubFireDetector`, `FakeVehicleSession`), synthetic MJPG clips, numpy tensor math, notebook AST checks | **0 real model weight loads or inferences** (`yolo26n.pt`, `fire_smoke_yolo26n_fp32_640.onnx`, `fast-alpr`, `openvino`, `vehicledino`) and **0 tests of `pt_worker.py`, `onnx_worker.py`, or `vehicle_worker.py` subprocess IPC** (`DOC-002`, `AI-001`, `PRF-002`). |
| **Live Monitoring & Video Media** | `test_dual_monitoring.py`, `test_live_streaming_features.py`, `test_analysis_media.py`, `test_f03_camera_connectivity.py` | Mocked `subprocess.run` for FFmpeg/FFprobe (`test_analysis_media.py`), synthetic `lavfi testsrc` FFmpeg pipe, mocked ONVIF SOAP + 1 loopback HTTP mock | **0 tests invoke `POST /api/monitoring/start`** (missed unconditional HTTP 500 crash `FNC-001`); **0 physical IP cameras, ONVIF devices, PTZ cameras, or NVRs tested** (`DOC-003`). |
| **Security, WebSockets & Isolation** | `test_api.py`, `test_core.py`, `test_f06_event_search.py`, `test_f10_*`, `test_vehicle_intelligence_anpr.py` | Basic auth/login, `viewer` 403 on select endpoints, F06/F10 happy-path isolation | **0 tests for `/api/ws`** (missed deactivated-user access `SEC-011` and unmasked `viewer` plate broadcast `PRV-001`); **0 tests for deactivated users on MJPEG streams**; **0 tests for `POST /api/observations/evidence` arbitrary file read** (`SEC-001`); **0 tests for private-job deletion `SET NULL` declassification** (`SEC-003`); **0 tests for cross-operator IDOR or `viewer` crop/watchlist access in `test_vehicle_intelligence_anpr.py`**; **0 tests for `/api/cameras` SSRF/local file access** (`SEC-004`). |
| **Frontend UI, API Client & Accessibility** | 20 `frontend/tests/*.test.ts` (86 cases) | Pure TypeScript helper/layout/formatting functions + 2 static file checks | **0 React component tests** (no `@testing-library/react`, `vitest`, `jsdom`); **0 tests of `Settings.tsx`** (missed completely broken Settings UI `FNC-003`); **0 tests of `api.ts`**; **0 browser E2E, visual regression, or axe-core accessibility tests**; **0 `npm test` script** in `package.json`; F05–F11 manual browser walkthroughs marked `NOT_VERIFIED` (`DOC-002`, `DOC-003`). |

---

## 3. Test Hygiene & Isolation Defects (`VIMAS-AUD-DOC-002`)

1. **Tests mutate live `./data/` storage when run normally:**
   - `backend/tests/test_f06_event_search.py:129-137` writes `f06_smoke_snap.jpg` and `f06_gate_clip.mp4` directly into `settings.storage_dir` (`data/snapshots/` and `data/recordings/`) without `monkeypatch` to `tmp_path` and without cleanup.
   - `backend/tests/test_analysis_thumbnails.py:113-121` resolves live `settings.storage_dir` (`data/analysis/`) rather than an isolated temp directory.
2. **Production code contains test-stub workarounds:** `backend/app/api/routes/models.py:149-160` catches `(ModelDependencyError, ModelLoadError)` and synthesizes dummy metadata specifically to allow unit tests using stub weight files to pass.
3. **Weak assertions & missing test coverage for confirmed live crashes:**
   - `backend/tests/test_f01_sites_registry.py:366` asserts `status_code in (200, 404)`.
   - Zero tests catch `POST /api/monitoring/start` `RuntimeError` (`FNC-001`), `observations/service.py` undefined `logger` `NameError` (`FNC-002`), `GET /api/analytics/events?event_type=...` HTTP 422 (`FNC-004`), `bulk_import` `SiteZone.code=None` `AttributeError` (`FNC-004`), `Settings.tsx` empty scalar filter (`FNC-003`), or `seed_demo.py` `Site.code NOT NULL` crash (`FNC-004`).
4. **Zero platform, scale, or operational test coverage:** Zero CI/CD test execution, zero clean-Linux/macOS/Windows install tests, zero multi-camera soak tests, zero backup/restore tests (`DST-007`, `PRF-006`, `DOC-003`).
