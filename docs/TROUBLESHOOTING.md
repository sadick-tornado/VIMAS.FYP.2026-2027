# VIMAS Troubleshooting Guide

> A living record of real engineering and deployment issues encountered during VIMAS development, with confirmed root causes, verified fixes, and prevention steps.
>
> **To add a new entry:** copy the [template](#template-for-new-entries) at the bottom of this file and increment the entry number.

---

## Table of Contents

| # | Error / Issue | Category | Date |
|---|---|---|---|
| 1 | [`ModuleNotFoundError: No module named 'alembic'`](#1-modulenotfounderror-no-module-named-alembic) | Python / venv | 2026-11-26 |
| 2 | [Colab Training `FileNotFoundError: missing path '/content/images/val'`](#2-colab-training-filenotfounderror-missing-path-contentimagesval) | AI Training / Ultralytics YAML | 2026-12-03 |
| 3 | [PyTorch vs. Static ONNX Parity Failure (`88.89%` vs. `100%`)](#3-pytorch-vs-static-onnx-parity-failure-8889-vs-100) | AI Export / ONNX Parity | 2026-12-05 |
| 4 | [CPU Benchmark `ModuleNotFoundError: No module named 'pydantic'`](#4-cpu-benchmark-modulenotfounderror-no-module-named-pydantic) | CPU Benchmark / Optional Imports | 2026-12-06 |
| 5 | [No `torch`/`onnxruntime` Wheels on Fedora Python 3.15.2](#5-no-torchonnxruntime-wheels-on-fedora-python-3152) | Inference Runtime / Python 3.15 | 2026-12-08 |
| 6 | [Multi-Video Wall Black Screen & Cropping in Full-Screen (`F`) Mode](#6-multi-video-wall-black-screen--cropping-in-full-screen-f-mode) | Frontend CSS / Video Wall | 2026-12-23 |
| 7 | [~2-Second Unstyled Screen Flash (FOUC) on Initial Load](#7-2-second-unstyled-screen-flash-fouc-on-initial-load) | Frontend Boot / CSS Loading | 2026-12-24 |
| 8 | [Concurrent Thumbnail Requests Crashing Uvicorn (`SIGABRT` / `SIGBUS 135`) on Legacy `.avi` Clips](#8-concurrent-thumbnail-requests-crashing-uvicorn-sigabrt--sigbus-135-on-legacy-avi-clips) | Backend Media / FFmpeg Process Isolation | 2026-12-24 |

---

## Resolved Issues

### 1. `ModuleNotFoundError: No module named 'alembic'`

| Field | Detail |
|---|---|
| **Date** | 2026-11-26 |
| **Category** | Python / Virtual Environment |
| **Script** | `scripts/start_linux.sh` |
| **Severity** | Blocking — application cannot start |

#### Symptom

Running `./scripts/start_linux.sh` fails immediately with `ModuleNotFoundError: No module named 'alembic'`.

#### Root Cause

1. A Fedora system update upgraded Python from `3.14` to `3.15.2`, leaving `.venv/bin/python3` pointing to an interpreter without matching `site-packages/`.
2. A restrictive `sqlalchemy>=2.0,<2.1` constraint excluded Python 3.15-compatible SQLAlchemy `2.1.x` wheels.

#### Fix Applied

- Widened SQLAlchemy to `sqlalchemy>=2.0,<3` in [`backend/requirements.txt`](../backend/requirements.txt) and [`backend/pyproject.toml`](../backend/pyproject.toml).
- Recreated `.venv`, upgraded `pip`, and reinstalled with generous timeouts (`--timeout 60 --retries 15`).

#### Prevention

Recreate `.venv` after major OS Python upgrades and always upgrade `pip` before installing `backend/requirements.txt`.

---

### 2. Colab Training `FileNotFoundError: missing path '/content/images/val'`

| Field | Detail |
|---|---|
| **Date** | 2026-12-03 |
| **Category** | AI Training / Ultralytics YAML Resolution |
| **Files** | `scripts/ai/train_fire_smoke.py`, `notebooks/colab_fire_smoke_training.ipynb` |
| **Severity** | Blocking — Colab Phase 5B training aborted before epoch 1 |

#### Symptom

```text
FileNotFoundError: Dataset '/content/dfire_grouped/data.yaml' images not found, missing path '/content/images/val'
```

#### Root Cause

The portable dataset archive's `data.yaml` specifies `path: .`. Ultralytics `8.4.225` `check_det_dataset()` resolves a relative `path` against the current working directory (`/content`) when that directory exists, yielding `/content/images/val` instead of `/content/dfire_grouped/images/val`.

#### Fix Applied

- Kept the portable archive and its `data.yaml` unchanged (preserving its SHA-256).
- Updated `train_fire_smoke.py` and the Colab notebooks to generate an external runtime YAML (`/content/vimas_fire_smoke_runtime.yaml`) with an absolute `path: /content/dfire_grouped`, preflight-verified via `check_det_dataset(..., autodownload=False)`.

#### Prevention

Never pass a `path: .` dataset YAML directly to Ultralytics from a different working directory. Covered by `backend/tests/test_colab_training_notebook.py`.

---

### 3. PyTorch vs. Static ONNX Parity Failure (`88.89%` vs. `100%`)

| Field | Detail |
|---|---|
| **Date** | 2026-12-05 |
| **Category** | AI Export / ONNX Validation |
| **Files** | `scripts/ai/export_fire_smoke.py`, `notebooks/colab_fire_smoke_export.ipynb` |
| **Severity** | Major — Phase 5D parity gate rejected valid ONNX export |

#### Symptom

```text
ParityCheckError: PyTorch vs. ONNX prediction equivalence FAILED: matched_detection_rate 0.8889 < required min_matched_rate 0.9800 (matched=56, pt=63, onnx=60)
```

#### Root Cause

Static ONNX export uses full square `640×640` letterboxing (`dynamic=False`), whereas native Ultralytics PyTorch prediction defaults to minimum-rectangle padding (`rect=True`), altering box geometry and borderline confidence scores.

#### Fix Applied

- Enforced identical square preprocessing (`rect=False`) on PyTorch CPU prediction inside `run_pytorch_onnx_parity()`.
- Upgraded `match_image_detections()` to exact 1-to-1 class-aware Hungarian assignment (`IoU >= 0.95`). Re-running Colab Cell 8 achieved **`60/60` (`100%`) matched detections**.

#### Prevention

Always specify `rect=False` when comparing PyTorch `.pt` predictions against static square ONNX exports. Covered by `backend/tests/test_colab_export_notebook.py`.

---

### 4. CPU Benchmark `ModuleNotFoundError: No module named 'pydantic'`

| Field | Detail |
|---|---|
| **Date** | 2026-12-06 |
| **Category** | CPU Benchmark / Optional Dependencies |
| **Files** | `scripts/ai/benchmark_fire_smoke_cpu.py` |
| **Severity** | Major — isolated CPU benchmark aborted before Tier 1/2 measurements |

#### Symptom

Running the Phase 5E benchmark in the minimal `~/.venvs/vimas-phase5e-bench` environment failed with `ModuleNotFoundError: No module named 'pydantic'` when importing `app.services.ai.base`.

#### Fix Applied

Made Tier 3 (optional VIMAS interface benchmark) dependency-aware so missing backend packages record `status: "skipped"` while Tier 1 (raw ORT) and Tier 2 (full CPU pipeline) complete cleanly and save all reports. Added `--skip-vimas-interface` and `--require-vimas-interface` flags.

#### Prevention

Keep standalone AI benchmark tools decoupled from full web-framework imports. Covered by `backend/tests/test_phase5e_cpu_benchmark.py`.

---

### 5. No `torch`/`onnxruntime` Wheels on Fedora Python 3.15.2

| Field | Detail |
|---|---|
| **Date** | 2026-12-08 |
| **Category** | Inference Runtime / Python Compatibility |
| **Files** | `backend/app/services/ai/onnx_runtime.py`, `onnx_worker.py`, `pt_runtime.py`, `pt_worker.py` |
| **Severity** | Major — model loading failed if run strictly in Python 3.15 `.venv` |

#### Symptom

Installing `onnxruntime` or `torch` directly into Fedora 45's Python `3.15.2` `.venv` fails because upstream wheels are not published for Python 3.15.

#### Fix Applied

Implemented persistent isolated worker subprocess bridges (`ONNXDetectionSession` -> `ONNX_PYTHON_EXECUTABLE` and `PTDetectionSession` -> `YOLO_PYTHON_EXECUTABLE`) pointing to Python `3.12.16` CPU environments (`onnxruntime 1.32.0` and `torch 2.7.1+cpu` + `ultralytics 8.4.225`).

#### Prevention

Verify `ONNX_PYTHON_EXECUTABLE` and `YOLO_PYTHON_EXECUTABLE` in `.env` whenever migrating hosts or recreating virtual environments.

---

### 6. Multi-Video Wall Black Screen & Cropping in Full-Screen (`F`) Mode

| Field | Detail |
|---|---|
| **Date** | 2026-12-23 |
| **Category** | Frontend CSS / Multi-Video Wall |
| **Files** | `frontend/src/styles.css`, `frontend/src/services/seamlessWallLayout.ts`, `frontend/src/views/AnalysisVideoWall.tsx`, `frontend/src/views/CameraWall.tsx` |
| **Severity** | Major — pressing `F` displayed a black screen or cropped video edges |

#### Symptom

Pressing `F` on the Multi-Video Wall hid the sidebar and topbars but rendered a black viewport, and subsequent full-screen mosaic packing cropped parts of mixed portrait/landscape videos.

#### Root Cause

1. On persistent pages (`VideoAnalysis`), the empty `.page-view-stage` sibling held `height: 100vh !important`, pushing `.persistent-page` off-screen.
2. `.persistent-page` had `animation: vimas-page-enter both` leaving an active `transform` containing block that trapped `position: fixed` descendants.
3. Rendering separate JSX branches for normal vs. full-screen unmounted `<video>` elements, and default `object-fit: cover` cropped frames.

#### Fix Applied

- Added `.page-view-stage:empty { display: none !important; }` and cleared transforms/animations during `.is-wall-fullscreen`.
- Unified Normal and Full-Screen views onto a single zero-remount `.swall-canvas` (`flattenSeamlessRowsToRects`) and defaulted full-screen to `computeFullscreenUncroppedLayout` + `object-fit: contain` (`0%` crop, toggleable to Fill Zoom with `Z`, plus `Space`/`P` Play/Pause All).

#### Prevention

Covered by automated layout and shortcut assertions in `frontend/tests/seamlessWallLayout.test.ts`.

---

### 7. ~2-Second Unstyled Screen Flash (FOUC) on Initial Load

| Field | Detail |
|---|---|
| **Date** | 2026-12-24 |
| **Category** | Frontend Boot / CSS Loading |
| **Files** | `frontend/index.html`, `frontend/src/main.tsx`, `frontend/src/App.tsx`, `frontend/src/styles.css`, `frontend/src/services/bootReadiness.ts` |
| **Severity** | Major — Auth or Dashboard briefly rendered completely unstyled for ~2 seconds on first launch |

#### Symptom

When opening VIMAS (`http://127.0.0.1:5173`) for the first time, the initial loading indicator finished while the Authentication or Dashboard screen briefly displayed raw unstyled HTML before all CSS snapped in ~2 seconds later.

#### Root Cause

1. Line 1 of `frontend/src/styles.css` contained `@import url('https://fonts.googleapis.com/...')`. In Chromium, a `<style>` or stylesheet containing an external `@import` withholds **all** CSS rules in that sheet until the external font request completes or times out.
2. `applyThemeToDocument()` ran inside React `useEffect()` (after first paint), and `index.html` had no self-contained boot loader or CSS readiness check.

#### Fix Applied

- Removed `@import url(...)` from `styles.css` and loaded Google Fonts non-blockingly in `index.html` (`data-nonblocking-font="true"`).
- Added pre-paint saved-theme hydration and a self-contained `#vimas-boot-splash` loader in `index.html`, synchronous theme hydration in `main.tsx`, and `:root { --vimas-styles-ready: 1; }` at the very end of `styles.css`.
- Built [`bootReadiness.ts`](../frontend/src/services/bootReadiness.ts) to verify actual stylesheet cascade activation, critical CSS links, theme tokens, target screen computed layout, and 2 painted frames before smoothly dismissing the loader — guarded by a `4.5s` `api.me()` abort timeout, `5.0s` readiness fallback, and `8.0s` HTML failsafe so startup can never stick.

#### Prevention

Never add external `@import url(...)` rules to `styles.css` and keep `--vimas-styles-ready: 1` at the end of `styles.css`. Enforced automatically by `frontend/tests/bootReadiness.test.ts`.

---

### 8. Concurrent Thumbnail Requests Crashing Uvicorn (`SIGABRT` / `SIGBUS 135`) on Legacy `.avi` Clips

| Field | Detail |
|---|---|
| **Date** | 2026-12-24 |
| **Category** | Backend Media / FFmpeg Process Isolation |
| **Files** | `backend/app/services/analysis/thumbnails.py` |
| **Severity** | Blocking — opening the Multi-Video Wall sidebar terminated the FastAPI server process |

#### Symptom

When the browser fetched 11–12 uncached `/api/analysis/{job_id}/thumbnail` URLs simultaneously, Uvicorn exited with `corrupted double-linked list` (`exit code 134`) or `SIGBUS` (`exit code 135`) on legacy FireSense `.avi` clips (`negsVideo13.1075.avi`).

#### Root Cause

Running concurrent `cv2.VideoCapture` calls across FastAPI's thread pool triggered an in-process OpenCV/FFmpeg C-heap race and codec fault inside the main Python 3.15 Uvicorn process.

#### Fix Applied

Refactored [`thumbnails.py`](../backend/app/services/analysis/thumbnails.py) to extract opening-frame JPEGs in short-lived, isolated `ffmpeg` subprocesses bounded by a `BoundedSemaphore(2)` (keeping cached JPEG hits completely lock-free) and atomic temp-file writes (`os.replace()`). Verified with a 12-way concurrent stress test across all `22/22` live completed videos (`0` failures, server healthy).

#### Prevention

Always isolate arbitrary video-container decoding for thumbnails/transcoding in bounded subprocesses rather than running concurrent `cv2.VideoCapture` calls in-process inside Uvicorn. Covered by `backend/tests/test_analysis_thumbnails.py`.

---

<!-- ============================================================ -->
<!-- ADD NEW ISSUES ABOVE THIS LINE, BELOW THE LAST RESOLVED ISSUE -->
<!-- ============================================================ -->

## Template for New Entries

> Copy everything inside the comment block below, paste it **above** this template section, increment the entry number, and fill in the details.

<!--
### N. `<Short error message or title>`

| Field | Detail |
|---|---|
| **Date** | YYYY-MM-DD |
| **Category** | Python / Database / Frontend / AI / Networking |
| **Files** | `path/to/file` |
| **Severity** | Blocking / Major / Minor |

#### Symptom
...

#### Root Cause
...

#### Fix Applied
...

#### Prevention
...
-->

---

## Quick Diagnostic Commands

```bash
# Check main venv Python and core backend imports
.venv/bin/python --version
.venv/bin/python -c "import alembic, fastapi, uvicorn, sqlalchemy, pydantic, psycopg, cv2, psutil; print('BACKEND OK')"

# Verify Alembic schema head (expected: c41b9e2d8a73)
(cd backend && ../.venv/bin/alembic current && ../.venv/bin/alembic heads)

# Verify system FFmpeg & FFprobe (used for H.264 previews, PTS & isolated thumbnails)
ffmpeg -version | head -n 1 && ffprobe -version | head -n 1

# Verify isolated CPU worker environments (if configured)
/home/sadickgalole/.venvs/vimas-phase5e-bench/bin/python -c "import onnxruntime, cv2, numpy; print('ONNX WORKER OK', onnxruntime.__version__)"
/home/sadickgalole/.venvs/vimas-yolo-cpu/bin/python -c "import torch, ultralytics; print('YOLO WORKER OK', ultralytics.__version__)"

# Full environment check
.venv/bin/python scripts/check_environment.py
```
