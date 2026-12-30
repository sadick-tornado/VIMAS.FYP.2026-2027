# System Architecture

VIMAS (**Vision-Based Intelligent Monitoring and Alert System**) is a local-first, CPU-efficient modular monolith engineered for standard desktop and workstation hardware (benchmarked on a CPU-only **Intel Core i5-6300U**, 2 physical cores / 4 threads, ~15 GiB RAM).

It integrates a **React 18 / TypeScript / Vite SPA** (**22 views**, **14 shared components**, **26 frontend services**), a **FastAPI** backend (**20 route modules**), **PostgreSQL** persistence (**42 ORM tables** across **13 Alembic migrations**, head `c41b9e2d8a73`), isolated **Python 3.12** CPU AI inference workers, process-safe **FFmpeg/FFprobe** media pipelines, and end-to-end operator capabilities spanning **F01–F11**.

---

## 1. End-to-End Platform Architecture

```mermaid
flowchart TB
  subgraph Client["Frontend SPA (React 18 · TypeScript · Vite)"]
    BOOT["Zero-FOUC Boot Gate (index.html + bootReadiness.ts)"]
    UI["22 Views · 28 Linear-Gradient Themes · Bilingual EN / SW"]
    WALLS["Seamless Multi-Video Walls (Analysis + Live · Drag-Drop · Play/Pause · Full-Screen F)"]
    CTX["Contextual Video Information Overlay (Portrait Side-Rails + Landscape HUD)"]
    HCI["HCI Layer (Ctrl+K · ConfirmDialog · HelpDrawer · Web Audio)"]
  end

  subgraph API["FastAPI Backend (Python 3.15 .venv · 20 Route Modules)"]
    AUTH["Auth (scrypt + HMAC JWT) & RBAC (admin / operator / viewer)"]
    REG["F01 Site / Area / Zone / Camera Inventory"]
    CONN["F03 RTSP / ONVIF / NVR-DVR · Bulk Config Import · StreamSessionManager"]
    WALL["F04 Multi-Camera Wall & Explainable Priority Ranking"]
    MON["Live Multi-Model Monitoring · Raw/AI MJPEG · Live Context Ring Buffer · WS Hub"]
    ANA["Persistent FIFO Video Analysis Queue · Multi-Video Wall Query · Contextual Feed"]
    THUMB["Process-Safe Opening-Frame Thumbnail Cache (Isolated FFmpeg Subprocess)"]
    OBS["F02 Canonical Observations, Tracks, Events, Evidence & Append-Only Reviews"]
    INTEL["F05 Spatial Zones · F06 EN/SW Search · F07 Reports · F08 Tracks · F09 Health · F10 Cases · F11 ANPR"]
  end

  subgraph Workers["Isolated Persistent CPU AI Workers (Python 3.12.16)"]
    PT["PTDetectionSession (PyTorch CPU + Ultralytics 8.4.225 · YOLO26n 80 COCO)"]
    ORT["ONNXDetectionSession (ONNX Runtime CPU · Fire/Smoke FP32 640x640)"]
    VEH["VehicleWorker (FastALPR + FastPlateOCR + Colour/Type Attributes)"]
  end

  subgraph Storage["Local Persistence & Media Pipelines"]
    PG[("PostgreSQL 14+ (42 Tables · Alembic Head c41b9e2d8a73)")]
    FS["Managed Storage (uploads · source_previews · analysis_output · thumbnails · evidence)"]
    FF["System FFmpeg / FFprobe (H.264 Normalization · True PTS · Opening-Frame JPEGs)"]
  end

  BOOT --> UI
  UI --> WALLS
  WALLS --> CTX
  UI -->|"REST + Bearer Token + Accept-Language"| API
  WALLS <-->|"Authenticated WebSocket (/api/ws)"| MON
  WALLS -->|"MJPEG Preview / Raw Stream / Cached Thumbnails"| CONN

  MON --> PT
  MON --> ORT
  MON --> VEH
  ANA --> PT
  ANA --> ORT
  ANA --> VEH
  ANA --> FF
  THUMB --> FF

  MON --> OBS
  ANA --> OBS
  OBS --> INTEL
  CONN --> INTEL
  WALL --> OBS
  API --> PG
  OBS --> FS
  ANA --> FS
  THUMB --> FS
```

---

## 2. Core Architectural Principles

1. **Single Source of Truth (F01–F11):** All physical locations and camera metadata live in F01 (`sites`, `site_areas`, `site_zones`, `camera_inventory`). All detections, session-scoped tracks, candidate events, evidence assets, and human reviews flow into F02 canonical tables. Higher modules (F04–F11) query and reference these tables rather than maintaining competing registries.
2. **Strict AI vs. Human Provenance Separation:** Automated AI alerts are always tagged `MODEL_PROPOSED`. Append-only `review_records` and `vehicle_sighting_reviews` record operator decisions (`HUMAN_VERIFIED`, `HUMAN_REJECTED`, `UNCERTAIN`) without overwriting original AI outputs.
3. **Truthful Hardware & Capability Reporting:** Configured cameras, regions, or rules never imply live connectivity or active detection. Unmeasured or stale states are reported explicitly as `UNKNOWN` or `NOT_MEASURED`.
4. **CPU-First & Process-Isolated Media Safety:**
   - `ANALYSIS_WORKER_CONCURRENCY=1`, ONNX intra-op `2` threads / inter-op `1` thread, and `maxActiveStreams=4` prevent CPU saturation on dual-core machines.
   - Raw live MJPEG frames (`?raw=true`) are only JPEG-encoded while a subscriber is connected (zero idle overhead).
   - Opening-frame video thumbnails run in short-lived, semaphore-bounded (`2` concurrent) isolated `ffmpeg` subprocesses so malformed codecs or legacy `.avi` bitstreams can never corrupt or crash the FastAPI backend process.

---

## 3. Zero-FOUC Initial Boot & Real Readiness Gate

To prevent any flash of unstyled content (FOUC) on first launch or slow/offline networks without adding fake fixed delays, VIMAS uses a four-stage readiness handshake:

```mermaid
sequenceDiagram
  participant B as Browser (index.html)
  participant H as Pre-Paint Hydration
  participant R as React SPA (main.tsx + App.tsx)
  participant G as bootReadiness.ts
  participant API as FastAPI (/api/auth/me)

  B->>H: Parse head synchronously (< 1 ms)
  H->>B: Apply saved theme gradient, font scale, contrast, locale + show inline #vimas-boot-splash
  B->>B: Load Google Fonts asynchronously (media=print -> all, never blocks app CSS)
  B->>R: Load JS + local styles.css (sentinel --vimas-styles-ready: 1 at EOF)
  R->>R: Hydrate full 38 theme CSS variables synchronously before first React render
  alt Saved access token exists
    R->>API: GET /api/auth/me (4.5s abort timeout guard)
    API-->>R: User profile (or 401/timeout -> Auth screen)
  end
  R->>R: Mount target screen (Auth or Dashboard) behind #vimas-boot-splash
  R->>G: waitForBootReadiness(targetScreen, maxWaitMs=5000)
  G->>G: Verify --vimas-styles-ready=1, critical CSS links, theme tokens & target computed layout
  G->>G: Wait capped local fonts (<=180 ms) + 2 paint animation frames
  G-->>R: Ready (or safe 5s fallback)
  R->>B: Smoothly fade out & remove #vimas-boot-splash
```

- **No External CSS Locks:** `styles.css` contains zero external `@import url(...)` rules; Google Fonts load non-blockingly from `index.html`.
- **Anti-Stuck Safeguards:** Three independent safety nets guarantee startup can never loop or freeze: a `4.5s` `AbortController` timeout on `/api/auth/me`, a `5.0s` readiness fallback timeout in `bootReadiness.ts`, and an `8.0s` failsafe timer + `<noscript>` override directly in `index.html`.

---

## 4. Isolated Simultaneous Multi-Model CPU Inference

The main FastAPI backend `.venv` runs on Fedora's system **Python 3.15.2**, while prebuilt `torch`, `ultralytics`, and `onnxruntime` wheels target Python 3.12. VIMAS bridges them cleanly via persistent subprocess workers:

| Model Role | Default Artifact | Runtime Bridge | Isolated Worker Environment | Output |
|---|---|---|---|---|
| `general` | `models/weights/yolo26n.pt` | `PTDetectionSession` (`pt_runtime.py` + `pt_worker.py`) | `YOLO_PYTHON_EXECUTABLE` (PyTorch CPU + `ultralytics 8.4.225`) | 80 COCO classes (`person`, `car`, `truck`, etc.) |
| `fire_smoke` | `models/weights/fire_smoke_yolo26n_fp32_640.onnx` | `ONNXDetectionSession` (`onnx_runtime.py` + `onnx_worker.py`) | `ONNX_PYTHON_EXECUTABLE` (`onnxruntime 1.32.0`, `CPUExecutionProvider`) | `{0: "fire", 1: "smoke"}` |
| `vehicle_anpr` | `models/weights/vehicle_intelligence/` | `VehicleWorkerSession` (`vehicle_runtime.py` + `vehicle_worker.py`) | Isolated ONNX CPU worker (`FastALPR` + `FastPlateOCR` + attributes) | Plate text, region/format, vehicle colour, type & optional make/model |

`CachedModelSessionManager` keeps workers warm across frames and batch jobs so weights are loaded once rather than per video.

---

## 5. Unified Contextual Video Information Pipeline (Recorded + Live)

Both **Recorded Video Analysis** and **Live Streaming** feed the exact same `<ContextualVideoOverlay />` UI contract (`ContextualFeedResponse`), guaranteeing consistent presentation everywhere:

```mermaid
flowchart LR
  subgraph Recorded["Recorded Video Analysis"]
    JSON["results.json / JSONL + F02 Events + F11 Plates"]
    CF["GET /api/analysis/{job_id}/contextual-feed"]
    JSON --> CF
  end

  subgraph Live["Real-Time Live Monitoring"]
    BUF["CameraPipeline Ring Buffer (last 60 frames)"]
    WS["WebSocket detection.update & event"]
    MC["GET /api/monitoring/context/{camera_id}"]
    LCF["liveContextualFeed.ts (Real-Time Narrator)"]
    BUF --> MC
    MC --> LCF
    WS --> LCF
  end

  subgraph Overlay["Shared ContextualVideoOverlay.tsx"]
    GEOM{"Frame Orientation Check"}
    PORT["Portrait Video: Left & Right Black Side-Gutter Livestream Scroll"]
    LAND["Landscape Video: Non-Obstructive Translucent Glass HUD"]
    GEOM -->|"Height > Width + side gutters"| PORT
    GEOM -->|"Width >= Height"| LAND
  end

  CF --> GEOM
  LCF --> GEOM
```

- Enforces strict `viewer` license-plate masking (`T *** ABC`) in both backend APIs and live WebSocket narration.
- Synchronizes forward and backward during recorded scrubbing/seeking with zero future spoilers, and freezes at the exact paused timestamp when Live Freeze-Frame Pause is active.

---

## 6. Seamless Multi-Video Walls, Drag-and-Drop & Play/Pause Architecture

Both **Video Analysis → Multi-Video Wall** (`AnalysisVideoWall.tsx`) and **Live Monitoring → Multi-Camera Wall** (`CameraWall.tsx`) share one layout & interaction foundation:

- **Unified Zero-Remount Canvas (`seamlessWallLayout.ts`):** Normal Frameless View and Full-Screen Wall Mode (`F` / `Esc`) share the exact same React canvas node (`flattenSeamlessRowsToRects` vs. `computeFullscreenUncroppedLayout` / `computeFullscreenCoverageLayout`), so toggling Full-Screen never unmounts `<video>` elements or restarts RTSP previews.
- **Explicit Edit Mode:** Default view is frameless and borderless; clicking **Edit Layout** displays tile headers, selection borders, layout presets, resize controls, and slot assignments.
- **Opening-Frame Thumbnail Cards & Drag-and-Drop (`wallDragDrop.ts` + `thumbnails.py`):** Side-panel video and priority alert cards display cached opening-frame JPEGs (`GET /api/analysis/{job_id}/thumbnail`) or event snapshots with dark readability scrims and unique `#XXXX` ID codes. Dropping an item onto any cube updates only that target slot (`assignJobToSlot` / `assignCameraToTile` / `assignVideoToTile`), leaving all other playing cubes undisturbed.
- **Play & Pause Everywhere:** Both walls provide master **Play All / Pause All** controls + `Space`/`P` shortcuts and per-cube controls; Single-Camera Live Monitor adds canvas-backed **Freeze-Frame Pause/Resume**.

---

## 7. Operational Modules (F05–F11) & Bilingual Localization

- **F05–F11 Services:** Spatial polygons & virtual lines (`analytics/`), bilingual EN/SW natural-language search (`search/`), operational dashboards & CSV reports (`reports/`), source-scoped track trajectories (`tracks/`), non-secret camera health probes (`health_monitoring/`), operator incident cases (`cases/`), and vehicle ANPR/watchlist workflows (`vehicles/`).
- **Bilingual `EN | SW` UI:** `I18nProvider` + `i18n.ts` (`690` verified exact Kiswahili mappings + dynamic regex templates) translate all chrome, modals, humanized errors, Help Center playbooks, and natural-language search seamlessly between English and Kiswahili. See [Bilingual i18n & Swahili Search](BILINGUAL_I18N_AND_SWAHILI_SEARCH.md).
