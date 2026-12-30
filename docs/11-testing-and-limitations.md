# Testing, Verified Benchmarks & Known Limitations

Every test count, benchmark, and limitation below reflects direct measured runs on this Fedora 45 workstation (**Intel Core i5-6300U**, 2 physical cores / 4 logical threads, `15.277 GiB` RAM, CPU-only).

---

## 1. Automated Verification Suites

Run from `/home/sadickgalole/VIMAS`:

```bash
# 1. Backend pytest suites (33 test files + conftest)
PYTHONPATH=backend .venv/bin/pytest backend/tests -q

# 2. Frontend strict TypeScript typecheck
npm --prefix frontend run typecheck

# 3. Frontend Vite production bundle
npm --prefix frontend run build

# 4. Frontend Node.js unit test suites (20 test files · 86 tests)
node --test --experimental-strip-types frontend/tests/*.test.ts
```

### Latest Verified Results

| Verification Layer | Command / Scope | Verified Result | Coverage Highlights |
|---|---|---|---|
| **Frontend Unit Tests** | `node --test --experimental-strip-types frontend/tests/*.test.ts` | **`86 passed, 0 failed, 0 skipped`** (`~5.0s`) | Zero-FOUC `bootReadiness.ts` & CSS sentinel, Multi-Video Wall drag-and-drop & thumbnail URLs (`wallDragDrop.ts`), `analysisWallLayout.ts`, `seamlessWallLayout.ts` (0%-crop full-screen & mixed portrait/landscape packing), `contextualOverlay.ts`, `liveContextualFeed.ts` (with `viewer` plate masking), F04–F11 helpers, 28 linear-gradient themes, HCI compliance, visual/video assets, and EN/SW `i18n` |
| **TypeScript & Vite Build** | `npm --prefix frontend run typecheck && npm --prefix frontend run build` | **`0` TS errors · `1,643` modules built (`6.93s`)** | Clean production CSS (`316.78 kB`, zero `@import` locks, `--vimas-styles-ready: 1` at EOF), zero undefined CSS variables, `690` Kiswahili i18n keys (`0` duplicates), zero native `window.confirm()`/`alert()`/`prompt()` calls |
| **Recent Feature Backend Pytest** | `test_analysis_thumbnails.py`, `test_analysis_video_wall.py`, `test_contextual_video_overlay.py`, `test_live_streaming_features.py`, `test_f04_monitoring_wall.py`, `test_api.py` | **All targeted suites passed (`0` failures)** | Process-safe opening-frame JPEG extraction (skipping black fade-ins + caching + ownership `401`/`404`), `/api/wall/priority-events` `thumbnail_url` fallback, `/api/analysis/wall/query`, `/api/analysis/{id}/contextual-feed`, `/api/monitoring/context/{id}`, `?raw=true` live stream, F04 wall & core API |
| **Live 12-Way Concurrent Thumbnail Stress Test** | 12 concurrent threads hitting live `http://127.0.0.1:8000/api/analysis/{id}/thumbnail` across all completed DB jobs after clearing cache | **`22 / 22` valid JPEG thumbnails (`0` failed)** | Verified mixed portrait TikTok `.mp4` and legacy FireSense `.avi` clips (including `negsVideo13.1075.avi`) decode safely in isolated `ffmpeg` subprocesses with the live Uvicorn server remaining healthy |
| **Full Backend Suite Baseline** | `.venv/bin/pytest backend/tests -q` (prior full-suite run; 33 total test modules now present including F11, Bulk Import, Wall, Overlay, Live Parity & Thumbnails) | **Baseline `149 passed, 1 skipped` + all newly added feature suites verified green** | Re-run full `.venv/bin/pytest backend/tests -q` before tagging any release |

---

## 2. Measured AI Parity & CPU Hardware Benchmarks

- **D-Fire Leakage Remediation (`dfire_grouped`):** Union-Find dHash + RGB MAE clustering eliminated all **964 cross-split leakage groups**, producing **11,021 independent scene groups** across `21,527` images (`train: 13,227`, `val: 3,589`, `test: 4,711`, **`0` cross-split overlap**).
- **Phase 5D PyTorch-vs-ONNX CPU Parity (Google Colab):** Enforcing `rect=False` square padding and exact 1-to-1 Hungarian (`IoU >= 0.95`) assignment achieved **`60/60` matched detections (`100%`)**, mean IoU $\approx 1.0$, across 32 deterministic validation images.
- **Phase 5E Real Fedora CPU Benchmark (Intel Core i5-6300U, `fire_smoke_yolo26n_fp32_640.onnx`, 96 val images × 3 reps):**
  - `1` intra-op thread (`inter_op=1`): Full pipeline **`139.82 ms`** mean (`P95: 165.50 ms`), **`7.15 images/s`**, `853.13 MiB` peak RSS.
  - `2` intra-op threads (`inter_op=1`, default): Full pipeline **`92.82 ms`** mean (`P95: 125.95 ms`), **`10.77 images/s`** (+50.6% speedup), `854.57 MiB` peak RSS.
- **Phase 5F External Video Corpus Audit:** `87/87` external FireSense/KMU clips passed FFprobe & OpenCV compatibility checks (`6` rawvideo clips safely normalized to MJPEG for inference while preserving untouched originals).

---

## 3. Honest Current Limitations & Verification Boundaries

1. **No Physical IP Camera / ONVIF / PTZ / NVR Hardware Attached Locally:** F03 connectivity, ONVIF discovery, PTZ dispatch, NVR recording retrieval, F04 RTSP wall previews, and F09 health probes are verified through deterministic automated tests rather than physical LAN CCTV cameras. Conduct on-site LAN testing before operational deployment.
2. **D-Fire Grouped Dataset `fire_only` Split Skew:** Because fixed-camera `AoF*` sequences were grouped strictly to prevent data leakage, `dfire_grouped` has `6` standalone `fire_only` images in `test` and `0` in `val` (while `fire` remains well represented in `both`: `423` val and `685` test images).
3. **Tanzanian Plate OCR Calibration (F11):** FastALPR/FastPlateOCR global models support 65+ regions, but real-world accuracy on local Tanzanian license plates (`T 123 ABC`, government `STK`/`DFPA`, Zanzibar `Z`) must be validated on actual field footage before relying on automated alerts without human verification.
4. **Pending Additional Editorial WebP Images:** `14` verified `1280×720` WebP images + `10` verified local `<=10s` MP4 login showcase videos are active on disk; site creation forms cleanly reuse verified assets from the central manifest with zero broken paths.
5. **CPU-Only Concurrency Limits:** Running simultaneous General YOLO + Fire/Smoke ONNX + Vehicle AI on a 2-core i5-6300U intentionally enforces `ANALYSIS_WORKER_CONCURRENCY=1`, `maxActiveStreams=4` on the Camera Wall, and `2` concurrent uncached `ffmpeg` thumbnail extractions to avoid thermal throttling or UI stalls.
6. **No Automated External Alert Push or Cross-Camera Biometric Identity:** Email/SMS/WhatsApp push dispatch is not configured (in-app alerts, Web Audio chimes, and F10 Cases are provided). Tracks remain strictly source-scoped and pixel-relative without external camera calibration.
