# VIMAS Multi-Model Video Analysis Platform

Complete operational and architectural guide to the VIMAS offline video analysis workspace, covering multi-model CPU inference, persistent batch queueing, synchronized Dual Preview, the **Contextual Video Information Overlay**, the **Seamless Multi-Video Analysis Wall**, **Opening-Frame Thumbnail Identification**, and **Drag-and-Drop Cube Assignment**.

---

## 1. End-to-End Video Analysis & Playback Pipeline

```mermaid
flowchart LR
  IN["Uploaded Videos / Batch Drop / Phase 5F 87-Clip Dataset"] --> VAL["FFprobe & OpenCV Validation (True PTS Extraction)"]
  VAL --> Q[("PostgreSQL Persistent FIFO Queue (video_analysis_jobs)")]
  Q --> ENG["VideoAnalysisEngine (1 Active Job · CPU-Safe)"]

  subgraph Models["Simultaneous Isolated CPU Workers (Python 3.12)"]
    GEN["YOLO26n (80 COCO Classes)"]
    FS["Fire/Smoke YOLO26n ONNX (FP32 640x640)"]
    ANPR["Vehicle Intelligence & ANPR (F11)"]
  end

  ENG --> GEN
  ENG --> FS
  ENG --> ANPR

  ENG --> TRK["MultiObjectVideoTracker (Smooth Inter-Sample Visual Tracking)"]
  TRK --> OUT["H.264 Annotated MP4 + results.json + F02/F11 DB Records"]
  IN --> THUMB["Isolated FFmpeg Opening-Frame Thumbnail Cache (JPEG <= 480px)"]

  OUT --> DUAL["Dual Synchronized Uncropped Preview + Contextual Video Overlay"]
  OUT --> WALL["Seamless Multi-Video Analysis Wall (Drag-Drop · Full-Screen F · Spotlight)"]
  THUMB --> WALL
```

---

## 2. Installed Models & Simultaneous Multi-Model Execution

| Property | General Model (Preserved) | Fire/Smoke Model (Integrated) |
| :--- | :--- | :--- |
| **Registry Name** | `YOLO26 nano` | `Fire/Smoke YOLO26n ONNX` |
| **Role** | `general` | `fire_smoke` |
| **Format / Type** | `pt` (`ultralytics-yolo`) | `onnx` (`onnx-yolo`) |
| **Weights Path** | `models/weights/yolo26n.pt` | `models/weights/fire_smoke_yolo26n_fp32_640.onnx` |
| **SHA-256** | `9b09cc8bf347f0fc8a5f7657480587f25db09b34bf33b0652110fb03a8ad4fef` | `b9c6421f5666ce9f1664dc1d304f47d3be859552df87332226b99baa9deeffa9` |
| **Input / Precision** | `1x3x640x640` · `FP32` | Static `1x3x640x640` · `FP32` |
| **Classes** | 80 COCO classes (`person`, `car`, `truck`, ...) | `{0: "fire", 1: "smoke"}` |
| **Execution Mode** | Selectable alone or simultaneously (**Select All Models**) | Selectable alone or simultaneously (**Select All Models**) |

### Simultaneous Multi-Model Behavior
- Operators can run **General Only**, **Fire & Smoke Only**, or **Select All Models** simultaneously in both **Video Analysis** (`/api/analysis/batch`, `/api/analysis`, `/api/analysis/dataset/import`, `/api/analysis/{id}/reanalyze`) and **Live Monitoring** (`/api/monitoring/start`, `/api/monitoring/models`).
- `CachedModelSessionManager` keeps warm isolated **Python 3.12** worker subprocesses alive for both `.pt` (`YOLO_PYTHON_EXECUTABLE`) and `.onnx` (`ONNX_PYTHON_EXECUTABLE`) models so weights never reload between frames or queued clips.
- Conservative CPU defaults tuned from Phase 5E benchmarks on the Intel Core i5-6300U (2 cores / 4 threads): `ANALYSIS_WORKER_CONCURRENCY=1`, `ONNX_INTRA_OP_THREADS=2`, `ONNX_INTER_OP_THREADS=1`, `ANALYSIS_DEFAULT_SAMPLING_FPS=2.0`.

---

## 3. True PTS Timestamps, Smooth Tracking & Dual Uncropped Preview

- **True Container PTS:** Timestamps come from `ffprobe -select_streams v:0 -show_entries packet=pts_time,dts_time` (falling back to OpenCV `CAP_PROP_POS_MSEC` only if packet PTS is absent).
- **Smooth Tracking Without Data Fabrication (`video_tracker.py`):**
  - Supported sampling rates: `0.5 FPS`, `1 FPS`, `2 FPS` (default), `5 FPS`, and `Full frame rate (0)`.
  - `consolidate_diffuse_detections` merges overlapping sub-boxes inside diffuse fire/smoke plumes, while `MultiObjectVideoTracker` stabilizes boxes with persistent track IDs (`#T1`, `#T2`, ...) and smooth visual interpolation between sampled frames — eliminating strobe flickering while keeping stored detections and Phase 5F JSON exports strictly grounded in real `inference_status: "analysed"` frames.
- **Native Dimension Assessment & Non-Cropping Zoom/Pan:**
  - Every player measures true intrinsic dimensions (`videoWidth × videoHeight`, e.g., portrait `576×1024` or landscape `640×424`) and defaults to **`Fit (Uncropped)`** (`0%` cropped detail), alongside `1:1 Actual`, `-`/`+` zoom buttons, a `25%–300%` slider, and synchronized dual-pane click-and-drag panning.
- **Dual Preview & Legacy Container Normalization:**
  - **LEFT (Original Video):** Plays the untouched source recording (`data/uploads/sources/`). For non-HTML5 containers (e.g., `.avi` `rawvideo`/`indeo5`/`mjpeg`), `GET /api/analysis/{job_id}/source-video` caches a PTS-exact H.264 stream (`data/uploads/source_previews/`) preserving original audio, while `?download_raw=true` returns the raw file.
  - **RIGHT (AI Analyzed Video):** Plays the generated `{job_id}_annotated.mp4` (`data/uploads/analysis_output/`), muted during dual playback so source audio plays cleanly without echo.

---

## 4. Contextual Video Information Overlay

The **Contextual Video Information Overlay** (`GET /api/analysis/{job_id}/contextual-feed` + `ContextualVideoOverlay.tsx`) transforms raw JSON/JSONL analysis records, F02 events, and F11 vehicle sightings into clear, human-readable descriptions synchronized to the exact playback second — with an instant **`Context Overlay: On / Off`** toggle persisted in `localStorage`.

### Visual Layout: Portrait vs. Landscape Adaptation

```text
  PORTRAIT VIDEO (uses empty black side gutters)       LANDSCAPE VIDEO (non-obstructive HUD)
  ┌────────────┬─────────────────┬──────────────┐      ┌────────────────────────────────────────┐
  │ LIVE SCENE │                 │ ● MONITORING │      │ ● MONITORING · 00:18                   │
  │ (scrolling │   9:16 Video    │   00:18      │      │                                        │
  │  bottom -> │   100% Uncut    │              │      │          16:9 / 4:3 Video              │
  │   top)     │   Zero Overlap  │ ⚠ Fire alert │      │       Exact Native Dimensions          │
  │            │                 │ 🚗 T 123 ABC │      │ ┌──────────────────────────────┐       │
  │ • 2 people │                 │ 💨 Smoke     │      │ │ 00:18 · White truck entered  │       │
  │ • Car stop │                 │   detected   │      │ └──────────────────────────────┘       │
  └────────────┴─────────────────┴──────────────┘      └────────────────────────────────────────┘
```

- **Strict Synchronization:** Scrubbing forward or backward updates the visible window immediately without revealing future spoilers.
- **Role-Aware Privacy:** License plates in overlay commentary are automatically masked (`T *** ABC`) for `viewer` roles.
- **Works Everywhere:** Seamless across Dual Preview, Expanded Video Modal, true OS Fullscreen (`requestFullscreen()`), Multi-Video Wall Spotlight, and Live Monitoring.

---

## 5. Seamless Multi-Video Analysis Wall, Opening-Frame Thumbnails & Drag-and-Drop

The **Multi-Video Wall** tab (`AnalysisVideoWall.tsx`) turns completed analysis jobs into a synchronized forensic video wall:

```text
  ┌──────────────────────────┬─────────────────────────────────────────────────┐
  │ ANALYZED VIDEOS (22)     │  SEAMLESS MULTI-VIDEO WALL (Frameless Default)  │
  │ [Thumbnail BG + Scrim]   │  ┌─────────────────────┬───────────┬──────────┐ │
  │ ┌──────────────────────┐ │  │                     │           │          │ │
  │ │ ⠿ ☑ clip.mp4   #04BC │ │  │  Box 1 (Landscape)  │  Box 2    │  Box 3   │ │
  │ │   00:42 · 18 dets    │═╪══╪═► Drop into Box 1   │ (Portrait)│(Portrait)│ │
  │ └──────────────────────┘ │  │   (glowing target)  │           │          │ │
  │ ┌──────────────────────┐ │  ├─────────────────────┴───────────┴──────────┤ │
  │ │ ⠿ ☐ clip.mp4   #2A3E │ │  │  Box 4 (Landscape — playback undisturbed)  │ │
  │ │   00:19 · Fire alert │ │  └────────────────────────────────────────────┘ │
  │ └──────────────────────┘ │  Shortcut F: Full-Screen · Space: Play/Pause    │
  └──────────────────────────┴─────────────────────────────────────────────────┘
```

### Key Capabilities
- **Opening-Frame Thumbnail Backgrounds (`GET /api/analysis/{job_id}/thumbnail`):**
  - Every entry in the **Analyzed Videos** panel displays its real opening-frame JPEG as a full-bleed background behind a dark readability scrim (`wall-thumb-scrim`), preserving crisp text contrast on both light and dark themes.
  - Pure-black fade-in frames are automatically skipped to find the earliest visible opening frame, while genuinely dark nighttime videos safely keep frame 0.
  - Each card also displays a deterministic short ID badge (e.g., `#04BC` vs. `#2A3E`) so videos sharing the exact same filename are immediately distinguishable.
  - Thumbnails are extracted via **isolated `ffmpeg` subprocesses** (max 2 concurrent) and cached permanently under `data/analysis/thumbnails/` — zero impact on the FastAPI backend process and < 1 ms on repeat loads.
- **Direct Drag-and-Drop Assignment:**
  - The **Analyzed Videos** panel opens in both **Frameless View** and **Edit Mode**.
  - Drag any video directly onto any wall cube (empty or occupied) — valid drop targets glow with `"Drop into Box N"` / `"Drop to replace Box N"` overlays, and an open-cube drop bar appears whenever empty slots remain.
  - Dropping assigns only the target cube (`assignJobToSlot`), so playback on all other cubes continues without interruption.
- **Slot-Locked `Analyzed ↔ Original` Switching:**
  - Switching globally or per-box keeps **Box `k` locked to the same `jobId`**, preserving exact `currentTime`, play/pause state, and playback speed.
- **Mixed Portrait & Landscape Edge-to-Edge Packing (`seamlessWallLayout.ts`):**
  - Default **Frameless View** removes borders, gaps, and editing chrome and packs mixed landscape and portrait clips flush together with zero distortion.
  - **Edit Layout / Done Editing (`Esc`)** reveals slot frames, selection outlines, drag-to-swap handles, mini detection timelines, and layout presets (`1`, `2`, `4`, `6`, `9`, `Custom 1–12`).
- **Full-Screen Wall Mode (`F` / `Esc`) & Keyboard Shortcuts:**
  - Press **`F`** to hide the sidebar, topbars, and toolbars so videos fill `100vw × 100vh` (defaulting to **`0%` crop Full Frame**, toggleable to Fill Zoom with **`Z`**).
  - Full-screen hover HUD & shortcuts: **`Space` / `P`** (Play/Pause All), **`A`** (Analyzed ↔ Original), **`M`** (Mute/Unmute All), **`Z`** (Full Frame / Fill Zoom), **`F` / `Esc`** (Exit Full Screen).
- **Cross-Video Forensic Query (`POST /api/analysis/wall/query`) & Spotlight Modal:**
  - Filter by **Same Day**, **Same Week**, Today, Last 30 Days, Custom Range, Site, Review Status, Detected Classes, or Bilingual EN/SW search across filenames, F02 events, and F11 vehicle plates/colours.
  - Click any cube to expand it in the **Spotlight Modal** (`1×–4×` zoom/pan, Contextual Video Overlay, clickable match markers, inline Human Review, `←`/`→` navigation, and 1-click Dual Player handoff).

---

## 6. Storage Boundaries & Security

- `data/uploads/sources/` — Untouched uploaded original videos.
- `data/uploads/source_previews/` — PTS-exact H.264 browser preview caches for legacy `.avi` containers.
- `data/uploads/analysis_output/` — Generated `{job_id}_annotated.mp4` artifacts.
- `data/uploads/analysis_results/` — Complete `{job_id}_results.json` files powering the Contextual Overlay & Phase 5F export.
- `data/analysis/thumbnails/` — Cached opening-frame JPEG previews (`{job_id}_source.jpg` / `{job_id}_annotated.jpg`), strictly ownership-enforced (HTTP `401` unauthenticated, HTTP `404` non-owner anti-enumeration).
- `PHASE5F_DATASET_DIR` — Strictly read-only and path-contained; never written to or deleted by VIMAS.
