# VIMAS Multi-Model Video Analysis Platform

Comprehensive operational and architectural reference for the upgraded VIMAS Video Analysis platform:
- Verified **Fire/Smoke YOLO26n FP32 ONNX** integration (`role="fire_smoke"`) alongside **General YOLO26n** (`role="general"`)
- Isolated persistent CPU worker architecture for both `.onnx` (`ONNX_PYTHON_EXECUTABLE`) and `.pt` (`YOLO_PYTHON_EXECUTABLE`) models
- Multi-video batch upload with per-file FFprobe/OpenCV validation
- Controlled local Phase 5F 87-video dataset import (`raw/` preview + `normalized/mjpeg_rawvideo/` inference for the 6 normalized clips)
- Persistent single-worker FIFO queue and batch tracking (`video_analysis_batches` + `video_analysis_jobs`)
- Synchronized Dual Original / AI Analyzed Video Preview with true PTS timestamps, original-dimension assessment (`Fit` uncropped, `1:1 Actual`, `25%–300%` non-cropping zoom + drag/scroll pan), and `MultiObjectVideoTracker` spatial-temporal tracking
- Strictly separated `MODEL_PROPOSED` temporal events and `HUMAN_VERIFIED` human review annotations + Phase 5F JSON export

---

## 1. Installed Models & Registry Configuration

| Property | General Model (Preserved) | Fire/Smoke Model (Integrated) |
| :--- | :--- | :--- |
| **Registry Name** | `YOLO26 nano` | `Fire/Smoke YOLO26n ONNX` |
| **Role** | `general` | `fire_smoke` |
| **Format / Type** | `pt` (`ultralytics-yolo`) | `onnx` (`onnx-yolo`) |
| **Weights Path** | `models/weights/yolo26n.pt` | `models/weights/fire_smoke_yolo26n_fp32_640.onnx` |
| **SHA-256** | `9b09cc8bf347f0fc8a5f7657480587f25db09b34bf33b0652110fb03a8ad4fef` | `b9c6421f5666ce9f1664dc1d304f47d3be859552df87332226b99baa9deeffa9` |
| **Input / Precision** | `1x3x640x640` · `FP32` | Static `1x3x640x640` · `FP32` |
| **Classes** | 80 COCO classes | `{0: "fire", 1: "smoke"}` |
| **Live Monitoring Active** | `True` (unchanged) | Selectable individually or together via **Select All Models** in Live Monitor & Video Analysis |

---

## 1B. Simultaneous Multi-Model Execution (Real-Time Monitoring & Video Analysis)

Because **General YOLO (`YOLO26 nano`)** detects people, vehicles, and 80 COCO objects while **Fire/Smoke YOLO26n ONNX** detects `fire` and `smoke`, VIMAS supports running **individual models OR all models simultaneously**:

- **Live Monitor (`/api/monitoring/start` & `/api/monitoring/models`)**:
  - Operators can pick **`Select All Models (People/Objects + Fire & Smoke)`**, **`General Only`**, **`Fire & Smoke Only`**, or toggle individual model cards—both before starting monitoring and live via hot-swapping without dropping camera streams.
  - Between 2.0s Fire & Smoke intervals, active hazard tracks are held smoothly alongside 1.0s General YOLO frames so hazard overlays never blink off.
- **Video Analysis (`/api/analysis/batch`, `/api/analysis`, `/api/analysis/dataset/import`, `/api/analysis/{id}/reanalyze`)**:
  - Defaults to **`Select All Models`** (`model_ids` multi-select), snapshotting all selected models per job (`multi_model: true`, `selected_models: [...]`).
  - `CachedModelSessionManager` keeps warm persistent worker sessions for both `.pt` and `.onnx` models simultaneously so every sampled frame runs both detectors without reloading weights, merging all detections into `MultiObjectVideoTracker` with distinct colors (`person`/objects in emerald green, `smoke` in amber, `fire` in vivid red).

---

## 2. Inference Runtime Architecture

- **Main FastAPI Backend Environment (`.venv`)**: Runs on Fedora system Python `3.15.2` (FastAPI, SQLAlchemy, Alembic, Psycopg, OpenCV, NumPy, psutil). Because prebuilt `onnxruntime` and `torch`/`ultralytics` wheels are not published for Python `3.15`, `.venv` is kept clean and unmodified.
- **Persistent ONNX Runtime Worker (`app/services/ai/onnx_worker.py` + `onnx_runtime.py`)**:
  - When `onnxruntime` is directly importable in `sys.executable`, `ONNXDetectionSession` runs in-process.
  - When running under `.venv` (`Python 3.15.2`), `ONNXDetectionSession` spawns **one persistent worker subprocess per model session** using `ONNX_PYTHON_EXECUTABLE` (default `/home/sadickgalole/.venvs/vimas-phase5e-bench/bin/python`, `Python 3.12.16`, `onnxruntime 1.32.0`, `CPUExecutionProvider`).
  - Raw `uint8` BGR frames are streamed over an OS pipe (`stdin` -> JSON detections on `stdout`), preserving exact pixel parity with Phase 5D/5E (`preprocess_frame_letterbox_640` with `rect=False`, static `[1, 3, 640, 640]`, `[1, 6, 8400]` anchor-free decoding + class-aware NMS `postprocess_yolo_onnx_output`, and original-frame coordinate restoration).
- **Persistent General YOLO `.pt` Worker (`app/services/ai/pt_worker.py` + `pt_runtime.py`)**:
  - When `ultralytics` is directly importable in `sys.executable`, `YOLODetectionModel` runs in-process.
  - Under `.venv` (`Python 3.15.2`), `PTDetectionSession` spawns **one persistent worker subprocess per model session** using `YOLO_PYTHON_EXECUTABLE` (default `/home/sadickgalole/.venvs/vimas-yolo-cpu/bin/python`, `Python 3.12.16`, `torch 2.7.1+cpu`, `ultralytics 8.4.225`), making `YOLO26 nano` (`models/weights/yolo26n.pt`) `runtime_ready: true` for both Model Management activation and Video Analysis jobs without modifying `.venv` or `yolo26n.pt`.
  - Conservative CPU defaults tuned from Phase 5E benchmarks on the Intel Core i5-6300U (2 physical cores / 4 threads):
    - `ANALYSIS_WORKER_CONCURRENCY=1` (strictly 1 active video-analysis job at a time)
    - `ONNX_INTRA_OP_THREADS=2`
    - `ONNX_INTER_OP_THREADS=1`
    - `ANALYSIS_DEFAULT_SAMPLING_FPS=2.0`

---

## 3. Frame Sampling, PTS Accuracy & Dual Preview Synchronization

- **True Presentation Timestamps (PTS)**: Extracted via `ffprobe -select_streams v:0 -show_entries packet=pts_time,dts_time` (falling back to OpenCV `CAP_PROP_POS_MSEC` only if packet PTS is absent) rather than assuming `frame_index / FPS`.
- **Spatial-Temporal Multi-Object Tracking & Truthful Sampling (`app/services/analysis/video_tracker.py`)**:
  - Supported sampling rates are `0.5 FPS`, `1 FPS`, `2 FPS` (default), `5 FPS`, and `Full source frame rate` (`0`).
  - `consolidate_diffuse_detections` merges heavily nested duplicate sub-boxes inside diffuse `fire` / `smoke` plumes, while `MultiObjectVideoTracker` associates detections across samples with persistent track IDs (`#T1`, `#T2`, ...) and EMA bounding-box stabilization.
  - Between two consecutive inferenced samples `t_A` and `t_B`, `VideoAnalysisEngine` buffers intermediate unsampled frames and visually renders `interpolate_visual_tracks` (`[TRACKED (...)]` HUD badge) so continuous smoke, fire, or objects track smoothly without strobe blinking during 24–30 FPS playback, while stored `job.results`, Detections Table, and Phase 5F exports remain strictly limited to actual `inference_status: "analysed"` frames.
- **Assessed Native Dimensions & Non-Cropping Zoom/Pan**:
  - Every video viewer (`VideoAnalysis.tsx` Dual Preview, Expanded Video Modal, and `Events.tsx` clip/snapshot modal) assesses the intrinsic source dimensions (`videoWidth × videoHeight`, e.g., portrait `576×1024` `9:16` or landscape `640×424`) and renders `Fit (Uncropped)` with `0%` frame cropping, alongside `1:1 Actual`, Zoom Out (`-`), Zoom In (`+`), a `25%–300%` zoom slider, and synchronized dual-pane drag/scroll panning.
- **Dual Preview & Audio**:
  - **LEFT (Original Video)**: Streams the unmodified source file (`data/uploads/sources/...` or `raw/...`). For non-browser containers such as `.avi` (`msmpeg4v2`, `mjpeg`, `mpeg4`, `rawvideo`, `indeo5`), `GET /api/analysis/{job_id}/source-video` caches a PTS-exact H.264 stream copy (`-fps_mode passthrough`, zero overlays, retaining source audio) under `data/uploads/source_previews/`, while `?download_raw=true` downloads the untouched raw file.
  - **RIGHT (AI Analyzed Video)**: Separate generated H.264 MP4 artifact under `data/uploads/analysis_output/{job_id}_annotated.mp4` (muted in the dual player so Original Video audio plays without echo).

---

## 4. Storage Separation & Security Boundaries

- `data/uploads/sources/` — Untouched uploaded source videos (UUID filenames).
- `data/uploads/source_previews/` — Browser-playable H.264 stream caches for legacy `.avi` containers.
- `data/uploads/analysis_output/` — Generated `{job_id}_annotated.mp4` videos.
- `data/uploads/analysis_results/` — Complete `{job_id}_results.json` artifacts (including per-frame sampling audit).
- `PHASE5F_DATASET_DIR` (default `/home/sadickgalole/datasets/vimas_fire_smoke_videos`) — Strictly read-only, path-contained (`resolve_contained_dataset_path`), and never modified or deleted by queue removal or history cleanup.

---

## 5. Starting & Operating VIMAS

```bash
# 1. Ensure PostgreSQL is running and migrations are at head (f8a4c2d91b05)
docker compose up -d postgres
cd ~/VIMAS/backend
PYTHONPATH=. ../.venv/bin/alembic upgrade head

# 2. Start the FastAPI backend on http://127.0.0.1:8000
cd ~/VIMAS
PYTHONPATH=backend .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000

# 3. Start the Vite SPA frontend on http://127.0.0.1:5173
cd ~/VIMAS/frontend
npm run dev
```
