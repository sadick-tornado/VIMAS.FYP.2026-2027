# VIMAS — Vision-Based Intelligent Monitoring and Alert System

> **EXTERNAL DISTRIBUTION & PLATFORM-SUPPORT FREEZE (Phase 0 Containment — `VIMAS-AUD-DST-001`–`DST-005`, `AI-001`–`AI-005`):**
> - **Do NOT distribute external binaries, installers, or source bundles** until licensing and redistribution blockers (`VIMAS-AUD-DST-003`: formal project `LICENSE`, AGPL-3.0 `ultralytics`/YOLO26 weights, GPLv3+/nonfree FFmpeg codec build, CompCars/D-Fire dataset provenance, and CycloneDX SBOM) and desktop packaging gates (Phases 7–9) are resolved.
> - **Current product form:** Locally hosted FastAPI server + compiled React SPA (`http://127.0.0.1:8000` with `SERVE_FRONTEND_DIST=true`). **No standalone installable desktop application** (`.AppImage`, Flatpak, `.deb`, `.rpm`, `.app`, or `.dmg`) exists yet.
> - **Verified vs. Unverified platforms:** Tested only on developer Linux `x86_64` (Fedora). **macOS (Apple Silicon & Intel), Linux `ARM64`, clean Ubuntu/Debian/Fedora VM installs, Windows native deployment, and physical IP cameras / ONVIF / PTZ / NVR / DVR hardware are UNVERIFIED.**
> - **AI validation status (`UNVALIDATED_PROTOTYPE`):** Fire/Smoke and Tanzanian ANPR models have **not** yet completed leakage-free held-out accuracy, ONNX parity, CCTV temporal (`Phase 5F`), or labelled Tanzanian field-accuracy benchmarks and are **NOT certified for life-safety alerting or automated enforcement**. Human verification is mandatory. `VehicleDINO` make/model estimation is hard-disabled by default (`ENABLE_EXPERIMENTAL_VEHICLEDINO=false`).

VIMAS is a locally operated, privacy-preserving, CPU-efficient AI surveillance and video-forensics platform designed to run on standard desktop and workstation hardware (developed on a CPU-only **Intel Core i5-6300U**, 2 physical cores / 4 threads, ~15 GiB RAM, with no dedicated GPU).

It brings together a responsive **React/TypeScript SPA**, a modular **FastAPI** backend (**20 route modules**), **PostgreSQL** persistence (**27 sequential Alembic migrations**, head `a4e9d3b7c102`), isolated **Python 3.12** CPU AI inference workers, process-safe **FFmpeg/FFprobe** media pipelines, full operational modules **F01–F11**, **desktop HCI usability compliance**, and complete **English (`EN`) + Kiswahili (`SW`)** bilingual support.

---

## High-Level Platform Overview

```mermaid
flowchart LR
  subgraph Sources["Video & Camera Inputs"]
    CAM["IP Cameras (RTSP / ONVIF)"]
    NVR["NVR / DVR Archives"]
    VID["Uploaded & Batch Videos"]
  end

  subgraph Core["VIMAS Local Processing Engine"]
    AI["Simultaneous Multi-Model AI (General YOLO26n + Fire/Smoke ONNX + ANPR/Vehicle AI)"]
    MEDIA["FFmpeg / FFprobe Pipeline (True PTS · H.264 · Isolated Thumbnail Cache)"]
    DB[("PostgreSQL (42 Tables · Canonical F02 Evidence Chain)")]
  end

  subgraph Operator["Operator Desktop Workspace (EN / SW · 28 Themes)"]
    LIVE["Live Monitoring & Multi-Camera Wall (Drag-Drop · Play/Pause · Full-Screen F)"]
    WALL["Multi-Video Analysis Wall & Dual Uncropped Preview"]
    CTX["Contextual Video Information Overlay (Portrait Side-Rails & Landscape HUD)"]
    OPS["Search (F06) · Analytics (F07) · Tracks (F08) · Health (F09) · Cases (F10) · Vehicles (F11)"]
  end

  CAM --> AI
  NVR --> MEDIA
  VID --> MEDIA
  MEDIA --> AI
  AI --> DB
  DB --> LIVE
  DB --> WALL
  DB --> CTX
  DB --> OPS
```

---

## Core Platform Capabilities

### 1. Simultaneous Multi-Model CPU AI & Vehicle Intelligence
- **General + Fire/Smoke Dual Inference:** Run **General Object Detection** (`models/weights/yolo26n.pt`, 80 COCO classes) and **Specialized Fire & Smoke Detection** (`models/weights/fire_smoke_yolo26n_fp32_640.onnx`, FP32 static `640×640`, `{0: "fire", 1: "smoke"}`, measured `10.77 images/s` on 2 CPU threads) independently or simultaneously (**Select All Models**) in both Live Monitoring and Video Analysis via isolated persistent Python 3.12 workers.
- **F11 — Vehicle Intelligence & ANPR:** Modular CPU-safe vehicle pipeline (`FastALPR` + `FastPlateOCR` + vehicle colour/type attributes) with Tanzanian license-plate formatting, watchlist alerts, role-based plate masking (`T *** ABC` for `viewer` accounts), and human verification workflows.

### 2. Multi-Video Analysis Platform & Seamless Multi-Video Wall
- **Batch Upload & Persistent FIFO Queue:** Multi-file drag-and-drop uploads and read-only Phase 5F 87-video dataset imports backed by PostgreSQL (`video_analysis_batches` + `video_analysis_jobs`), surviving restarts cleanly.
- **Dual Synchronized Uncropped Preview:** Side-by-side Original vs. AI Analyzed playback with true packet PTS timestamps (`ffprobe`), smooth `MultiObjectVideoTracker` overlays, assessed native dimensions (`Fit` uncropped, `1:1 Actual`, `25%–300%` zoom & drag-pan), and strict `MODEL_PROPOSED` vs. `HUMAN_VERIFIED` separation.
- **Seamless Borderless Multi-Video Analysis Wall:**
  - Displays multiple completed videos edge-to-edge with zero borders or gaps by default, automatically packing mixed **landscape** and **portrait** clips without cropping or distortion.
  - **Slot-Locked `Analyzed ↔ Original` Toggle:** Keeps Box `k` locked to the exact same video while preserving timestamp and play state.
  - **Drag-and-Drop Video Assignment & Opening-Frame Thumbnails:** Browse analyzed videos with real cached opening-frame JPEG backgrounds (`GET /api/analysis/{job_id}/thumbnail`), dark readability scrims, and unique short ID badges (`#04BC`) to distinguish duplicate filenames, then drag any video directly into any wall cube without interrupting other playing cubes.
  - **Explicit Edit Mode & Full-Screen Wall (`F` / `Esc`):** Toggle editing frames on demand, expand any clip into a Spotlight review modal, or press **`F`** for a zero-chrome full-screen mosaic with `Space`/`P` (Play/Pause All), `A` (Analyzed/Original), `M` (Mute), and `Z` (0%-crop Full Frame vs. Fill Zoom).

### 3. Live Monitoring, Multi-Camera Wall & Feature Parity (F04)
- **Seamless Live Multi-Camera Wall + Priority Alerts Sidebar:** Configurable `1 / 4 / 6 / 9 / Custom (1–16)` layouts with capped concurrent RTSP streams (`maxActiveStreams=4`) and an explainable right-side **Priority Alerts** panel.
- **Drag-and-Drop Critical Videos & Cameras:** Priority alert cards display attached snapshots or linked video opening-frame thumbnails as card backgrounds and can be dragged directly into any wall cube (including an immediately drop-ready empty cube grid) to monitor live cameras and critical incident videos side by side.
- **Complete Play & Pause Mechanism:** Master **`Play All` / `Pause All`** button in the header, **`Space` / `P`** keyboard shortcut in both normal and full-screen views, hover-reveal per-cube Play/Pause pills on frameless wall tiles, and **Freeze-Frame `Pause` / `Resume`** on Single-Camera Live Streaming (freezing the inspected frame and overlay without stopping backend AI detection).
- **Single-Camera Live Parity:** Switch live between **AI Analyzed**, **Original Raw** (`?raw=true`, zero-overhead on demand), and **Dual View**, with native uncropped zoom/pan, Expanded + OS Fullscreen, Quick Multi-Model switching, Rolling Live Timeline + class filters, 1-click PNG Snapshot, and Live Session JSON Export.

### 4. Contextual Video Information Overlay (Recorded & Live)
- Transforms raw JSON/JSONL analysis records and real-time WebSocket detections into clear, human-readable scene descriptions synchronized to the exact video timestamp (with a persisted **`Context: On / Off`** toggle and `I` shortcut in full-screen).
- **Portrait Videos:** Uses the empty left and right sidebars for smooth bottom-to-top livestream-style scrolling commentary without covering a single pixel of video.
- **Landscape Videos:** Displays a non-obstructive translucent glass status chip and compact narrative overlay that preserves exact video dimensions.

### 5. Complete Security Operations Suite (F01–F11)
- **F01 — Site, Area, Zone & Camera Inventory:** Hierarchical installation registry with `SiteType` visual cards, cross-site integrity, and archive/restore controls.
- **F02 — Unified Detection, Track, Event & Evidence Chain:** Single auditable lineage from `MediaSource` and `ModelSnapshot` through `Detection`, `ObjectTrack`, `Event`, `EvidenceAsset`, and append-only `ReviewRecord`.
- **F03 — Camera Connectivity & Bulk Config Import:** Fernet-encrypted redacted credentials, RTSP/ONVIF discovery, capability-gated manual PTZ, NVR/DVR recording retrieval, and validated multi-camera YAML/JSON/CSV bulk configuration import.
- **F05 — Zone & Motion Intelligence:** Visual polygon and directional virtual-line editor for occupancy, entry/exit, line crossing, dwell thresholds, and distinct-track counts.
- **F06 — Bilingual Natural-Language Event Search:** Structured and natural-language queries in **English** and **Kiswahili** (e.g., `"Show smoke events from the warehouse cameras yesterday"` or `"Onyesha matukio ya moshi jana"`) with ambiguity clarifications and bounded CSV export.
- **F07 — Operational Analytics & Reporting:** Provenance-aware dashboards and daily/weekly/monthly/custom reports with explicit metric denominators.
- **F08 — Object & Track Intelligence:** Source-scoped track lifecycles, trajectory visualizations with gap disclosures, and pixel-relative proximity.
- **F09 — Camera Health & Reliability Monitoring:** Non-secret background probes distinguishing `UNKNOWN` / `NOT_MEASURED` honestly from `HEALTHY`.
- **F10 — Incident & Case Management:** Operator accountability workflow linking F02 events and F09 health incidents without mutating original AI evidence.

### 6. Polished Desktop UX, Zero-FOUC Startup & Bilingual `EN | SW` UI
- **Zero-FOUC Initial Boot Readiness:** Pre-paint theme hydration, non-blocking fonts, a self-contained inline boot loader, and real CSS/layout readiness verification (`--vimas-styles-ready` sentinel + computed layout checks + 2 paint frames + hard fallback timeouts) prevent unstyled flashes on first launch and reloads.
- **28 Linear-Gradient Themes & Visual Storytelling Portal:** Full-screen isolated Login/Register portal featuring 10 short local showcase videos (`<=10s` MP4s) with circular countdown ring and 14 verified local `1280×720` WebP visuals, plus 28 themes (14 light + 14 dark) with live hover preview.
- **HCI & Accessibility:** `🌐 EN | SW` instant language switching, `Ctrl+K` Command Palette, themed `<ConfirmDialog />` (`0` native browser `window.confirm()` calls), `UnsavedChanges` guards, Text Size (`100% / 110% / 120%`), High-Contrast Boost, monochrome-safe status icons, Web Audio alerts, and two-mode `HelpDrawer` (`Help?` + `Help!`).

> **Truthfulness & Hardware Boundary Notice:** VIMAS never fabricates detections, connectivity status, timestamps, uptime, or confirmed incidents. AI alerts are always separated from human verification (`MODEL_PROPOSED` vs. `HUMAN_VERIFIED`). Physical IP camera, ONVIF, PTZ, and NVR/DVR hardware were not attached to this development machine and require on-site verification on your LAN.

---

## Requirements

- **Python:** `3.10+` (verified on Fedora 45 Python `3.15.2` with isolated Python `3.12.16` CPU worker venvs for `onnxruntime` and `torch`/`ultralytics`)
- **Node.js:** `20+` LTS and `npm` (verified on Node `v22`)
- **PostgreSQL:** `14+` (native installation or local Docker Compose on `127.0.0.1:5432`)
- **FFmpeg & FFprobe:** On backend `PATH` (verified with FFmpeg `9.0.3` for H.264 encoding, PTS extraction, and isolated opening-frame thumbnail generation)

---

## Quick Start — Linux

```bash
cd ~/VIMAS
./scripts/setup_linux.sh
docker compose up -d postgres
./scripts/migrate.sh
./scripts/start_linux.sh
```

- **Web UI (served via FastAPI static SPA):** `http://127.0.0.1:8000` (Vite dev server `127.0.0.1:5173` is for local development only, never runtime distribution)
- **API Docs (Swagger UI):** `http://127.0.0.1:8000/docs`
- **Stop Services:** `./scripts/stop_linux.sh`

## Quick Start — Windows PowerShell

```powershell
cd VIMAS
.\scripts\setup_windows.ps1
.\scripts\migrate.ps1
.\scripts\start_windows.ps1
```

Open `http://127.0.0.1:5173`; stop with `.\scripts\stop_windows.ps1`.

---

## Verification & Automated Tests

```bash
# Backend unit, migration, API, thumbnail, contextual overlay, wall, F01–F11 & Swahili NLP tests
PYTHONPATH=backend .venv/bin/pytest backend/tests -q

# Frontend strict TypeScript check, Vite production bundle & Node.js unit tests (86 passing)
npm --prefix frontend run typecheck
npm --prefix frontend run build
node --test --experimental-strip-types frontend/tests/*.test.ts

# Check Alembic migration head (expected: a4e9d3b7c102)
(cd backend && ../.venv/bin/alembic current)
```

---

## Backups & Runtime Storage

Runtime artifacts live under `data/` (`uploads`, `source_previews`, `analysis_output`, `analysis_results`, `analysis/thumbnails`, `snapshots`, `recordings`, `logs`), and model weights live under `models/weights/`. Back up PostgreSQL and runtime media together while securing `.env` separately:

```bash
pg_dump --format=custom --file=vimas-backup.dump vimas
pg_restore --dbname=vimas --clean vimas-backup.dump
```

---

## Documentation Index

### Core System Guides
- [System Architecture](docs/02-system-architecture.md) · [Folder Structure](docs/03-folder-structure.md) · [Linux Installation](docs/04-installation-linux.md) · [Windows Installation](docs/04-installation-windows.md)
- [Camera Registry, Connectivity & Health](docs/06-camera-configuration.md) · [Bulk Camera Configuration Import](docs/BULK_CAMERA_IMPORT.md) · [AI Model Management (YOLO + ONNX)](docs/07-yolo-model-management.md) · [Rules, Zones, Events & Cases](docs/08-rules-and-events.md)
- [Database & Migrations (13 Revisions · 42 Tables)](docs/09-database-and-migrations.md) · [API Reference (20 Route Modules)](docs/10-api-reference.md) · [Testing & Verification Status](docs/11-testing-and-limitations.md)
- [Security & Privacy](docs/13-security-and-privacy.md) · [Developer Guide](docs/14-developer-guide.md) · [Backup & Maintenance](docs/15-backup-and-maintenance.md) · [Troubleshooting Guide](docs/TROUBLESHOOTING.md)

### Platform Features, Walls, UX & Bilingual Localization
- [Multi-Model Video Analysis Platform, Wall & Contextual Overlay](docs/VIDEO_ANALYSIS_PLATFORM.md)
- [F04 — Live Monitoring, Multi-Camera Wall, Drag-Drop & Play/Pause](docs/F04_MULTI_CAMERA_WALL_AND_PRIORITY_MONITORING.md)
- [F01 — Sites & Camera Inventory](docs/F01_SITES_AND_CAMERA_INVENTORY.md) · [F02 — Unified Detection, Event & Evidence Foundation](docs/F02_UNIFIED_DETECTION_EVENT_EVIDENCE.md) · [F03 — Camera Connectivity (RTSP/ONVIF/NVR/PTZ)](docs/F03_CAMERA_CONNECTIVITY.md)
- [F05 — Zone & Motion Intelligence](docs/F05_ZONE_AND_MOTION_INTELLIGENCE_HANDOVER.md) · [F06 — Event Search & Evidence Retrieval](docs/F06_INTELLIGENT_EVENT_SEARCH_AND_EVIDENCE_RETRIEVAL_HANDOVER.md) · [F07 — Operational Analytics & Reporting](docs/F07_OPERATIONAL_ANALYTICS_AND_REPORTING_HANDOVER.md)
- [F08 — Object & Track Intelligence](docs/F08_ADVANCED_OBJECT_INTELLIGENCE_AND_TRACK_ANALYTICS_HANDOVER.md) · [F09 — Camera Health & Reliability Monitoring](docs/F09_CAMERA_HEALTH_AND_RELIABILITY_MONITORING_HANDOVER.md) · [F10 — Incident & Case Management](docs/F10_INCIDENT_AND_CASE_MANAGEMENT_HANDOVER.md) · [F11 — Vehicle Intelligence & ANPR](docs/F11_VEHICLE_INTELLIGENCE_AND_ANPR.md)
- [Bilingual English / Kiswahili UI & Swahili NLP Search](docs/BILINGUAL_I18N_AND_SWAHILI_SEARCH.md) · [Desktop GUI HCI Usability Evaluation](docs/HCI_USABILITY_EVALUATION.md) · [Visual Asset Library Handover](docs/visual-assets/VIMAS_VISUAL_ASSET_LIBRARY_HANDOVER.md)

### Fire & Smoke AI Lifecycle (Phase 5B–5F) & FYP Artifacts
- [Phase 5B Training](docs/FIRE_SMOKE_TRAINING.md) · [Phase 5C Held-Out Test Evaluation](docs/FIRE_SMOKE_EVALUATION.md) · [Phase 5D ONNX Export & CPU Parity](docs/FIRE_SMOKE_EXPORT.md) · [Phase 5E CPU Benchmark](docs/FIRE_SMOKE_BENCHMARK.md) · [Phase 5F Temporal Video Validation](docs/FIRE_SMOKE_TEMPORAL_VALIDATION.md) · [Mid-Semester FYP Presentation Prompt](docs/MIDSEMESTER_PPT_PROMPT.md)
