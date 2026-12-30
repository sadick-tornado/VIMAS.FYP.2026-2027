# F04 — Live Monitoring, Multi-Camera Wall & Explainable Priority Sidebar

Complete guide to VIMAS live monitoring across both the **Multi-Camera Wall** (`CameraWall.tsx`) and **Single-Camera Live Monitoring** (`LiveMonitor.tsx`), including **Drag-and-Drop Critical Video Assignment**, **Opening-Frame Thumbnail Cards**, **Play & Pause Controls**, **Contextual Video Information Overlays**, and **CPU-Safe Stream Coordination**.

---

## 1. Architecture & Reused VIMAS Foundations

Live Monitoring reuses F01, F02, F03, and Video Analysis infrastructure cleanly with zero duplicate registries or extra database migrations:

```mermaid
flowchart TB
  subgraph Backend["Backend Live & Priority Services"]
    INV["GET /api/wall/cameras (F01 Inventory + F03 Connection States)"]
    PRI["GET /api/wall/priority-events (Explainable F02 Ranking + Thumbnail URLs)"]
    RTSP["F03 StreamSessionManager (Shared RTSP -> MJPEG, maxActiveStreams=4)"]
    LIVE["MonitoringService (AI Annotated & ?raw=true MJPEG + 60-Frame Context Ring Buffer)"]
    THM["GET /api/analysis/{job_id}/thumbnail (Opening-Frame JPEGs for Critical Videos)"]
  end

  subgraph Frontend["Live Monitoring Workspace"]
    WALL["Multi-Camera Wall (Frameless Default · Edit Mode · Full-Screen F)"]
    SIDE["Collapsible Priority Alerts Sidebar (Thumbnails + Drag Handles)"]
    SINGLE["Single-Camera Live Monitor (AI / Raw / Dual · Freeze-Frame Pause · Zoom/Pan)"]
    CTX["ContextualVideoOverlay (WebSocket + Warm-Start Buffer · Portrait & Landscape)"]
  end

  INV --> WALL
  PRI --> SIDE
  THM --> SIDE
  SIDE -->|"Drag-and-Drop Camera or Critical Video"| WALL
  RTSP --> WALL
  LIVE --> SINGLE
  LIVE -->|"WebSocket detection.update & event"| CTX
  CTX --> WALL
  CTX --> SINGLE
```

---

## 2. Multi-Camera Wall Layouts, Seamless View & Drag-and-Drop

```text
  ┌───────────────────────────────────────────────┬────────────────────────────┐
  │  MULTI-CAMERA WALL  [▶ Play All / ⏸ Pause All]│  PRIORITY ALERTS (Side)    │
  │  ┌─────────────────────┬────────────────────┐ │  ┌────────────────────────┐│
  │  │                     │                    │ │  │[Opening-Frame Thumb BG]││
  │  │  Cube 1: Live Cam   │ Cube 2: Critical   │◄┼══╡⠿ CRITICAL  #04BC       ││
  │  │  (RTSP Preview)     │ Video (Dropped!)   │ │  │  Fire activity (clip)  ││
  │  │  [⏸ Pause] (hover)  │ [⏸ Pause][◫][✕]    │ │  │  Rank 131 · 2m ago     ││
  │  ├─────────────────────┴────────────────────┤ │  └────────────────────────┘│
  │  │  Cube 3 (Drop-Ready Open Cube)           │ │  ┌────────────────────────┐│
  │  └──────────────────────────────────────────┘ │  │[Event Snapshot BG]     ││
  │  Shortcuts: Space/P (Play/Pause) · F (Full)   │  │⠿ HIGH      #2A3E       ││
  └───────────────────────────────────────────────┴────────────────────────────┘
```

### Core Multi-Camera Wall Capabilities
- **Configurable Layouts & Persistence (`wallLayout.ts`):** Supports `1`, `4` (2×2), `6` (3×2), `9` (3×3), and `Custom (1–16)` tiles persisted per user in `localStorage` (`vimas.f04.wall_layout.v1` — stores only non-sensitive tile IDs, camera/video references, spans, and stream profiles; never credentials or tokens).
- **Frameless View Mode (Default) vs. Explicit Edit Mode:**
  - By default, active cameras and pinned critical videos sit edge-to-edge with zero frames, gaps, or neon borders, adapting dynamically to each feed's detected landscape (`16:9`, `4:3`) or portrait (`9:16`) aspect ratio (`seamlessWallLayout.ts`).
  - Clicking **Edit Layout** displays tile frames, selection outlines, Site/Area/Zone filters, layout presets, camera dropdowns, `Sub`/`Main` stream profile switchers, reorder arrows, and `W+`/`W-`/`H+`/`H-` / drag-resize (`⤡`) handles. Pressing **`Esc`** or **Done Editing** immediately restores the seamless wall.
- **Drag-and-Drop Critical Videos & Cameras into Any Cube:**
  - Every card in **Priority Alerts** displays its attached F02 evidence snapshot or linked analyzed video's opening-frame JPEG (`/api/analysis/{job_id}/thumbnail`) as its background behind a dark readability scrim, paired with a unique short ID badge (`#04BC`) and drag grip.
  - Dragging any priority card highlights every valid wall cube with glowing drop overlays (`"Drop into Cube N"` / `"Drop to replace Cube N"`).
  - **Camera-linked alerts** assign that live camera to the target cube (`assignCameraToTile`).
  - **Video-linked critical alerts** pin and play the analyzed video (`PinnedPriorityVideoPlayer`) directly inside the target cube (`assignVideoToTile`), with automatic fallback from annotated to source video, native aspect-ratio packing, and Contextual Video Information Overlay support — without interrupting any other active live stream or cube.
  - Even when `0` physical cameras are registered, an interactive **drop-ready empty cube grid** lets operators drop critical videos straight into Cube 1..N immediately.
- **Full-Screen Zero-Black-Space Wall (`F` / `Esc`):** Hides sidebar and topbars so live streams and pinned videos fill `100vw × 100vh` (default `0%`-crop Full Frame; toggle Fill Zoom with **`Z`**), with an auto-hiding top-edge hover HUD.

---

## 3. Complete Play & Pause Mechanism (Wall + Single-Camera Live)

| Workspace | Control | Scope & Behavior |
|---|---|---|
| **Multi-Camera Wall Header** | **`Play All` / `Pause All`** button | Pauses or resumes all active live camera previews and pinned critical videos in one click. |
| **Multi-Camera Wall Keyboard** | **`Space` / `P`** shortcut | Works in both **Normal View** and **Full-Screen Mode** (safely ignored while typing in inputs or when a modal is open). |
| **Multi-Camera Wall Cubes** | Hover-reveal **`.f04-cube-playbar`** pill | Pauses or resumes a single live camera or pinned video without disrupting other cubes or triggering Focus Mode; paused videos show a translucent **`Paused`** badge. |
| **Single-Camera Live Monitor** | **`Pause` / `Play` (Resume)** button & **`Space` / `P`** | Captures the exact displayed frame(s) via offscreen canvas and freezes the preview (inline and expanded/fullscreen, across AI Analyzed, Original Raw, and Dual View) while pausing the Contextual Overlay timestamp — **without stopping backend AI monitoring or alerting**. Clicking **Resume** reconnects immediately to the live edge. |

---

## 4. Single-Camera Live Monitoring Feature Parity (`LiveMonitor.tsx`)

Single-Camera Live Streaming matches Video Analysis with full operator inspection tools:
- **View Modes:** Switch seamlessly between **AI Analyzed**, **Original Raw** (`GET /api/monitoring/stream/{camera_id}?raw=true`, zero JPEG encoding cost when no raw subscriber is connected), and **Dual View** (Original + AI Analyzed side by side).
- **Assessed Native Dimensions & Non-Cropping Zoom/Pan:** Defaults to `Fit (Uncropped)` with `1:1 Actual`, `-`/`+` & `25%–300%` zoom slider, and click-and-drag panning.
- **Expanded Inspector & True OS Fullscreen:** Keeps the live **Contextual Video Information Overlay** active even in OS fullscreen (`requestFullscreen()`).
- **Always-Visible Quick Multi-Model Bar:** Hot-swap between `All Models`, `General Only`, and `Fire & Smoke Only` live without restarting streams.
- **Rolling Live Timeline + Class Filter Chips, 1-Click PNG Snapshot & Live Session JSON Export:** Filter live observations (`All`, `Fire`, `Smoke`, `Vehicles`, `Person`, `Plates`), download annotated PNG snapshots, or export structured live session JSON.

---

## 5. Shared Stream Coordinator & CPU Resource Bounds

Logical tile count (`1..16`) is decoupled from active RTSP decoding to stay responsive on dual-core CPUs (Intel Core i5-6300U):
- Enforces `max_active_preview_streams=4`, `stream_preview_max_fps=8.0`, `-threads 1` per preview process, and `30s` idle auto-stop.
- **Priority Allocation Order:** (1) Focused/fullscreen tile -> (2) Visible wall tiles -> (3) Sidebar previews if spare capacity exists.
- `StreamSubscriptionCoordinator` shares `(cameraInventoryId, profile)` references across tiles and releases idle previews via `POST /api/wall/streams/release-batch` on exit.

---

## 6. Explainable AI-Priority Ranking Policy

Priority cards are **explainable operator-attention recommendations only — never proof of danger or an autonomous threat verdict.**

Deterministic score (`compute_attention_rank` in `backend/app/services/monitoring/wall.py`):
- **Severity:** `critical` (`+100`), `high` (`+75`), `medium` (`+45`), `low` (`+20`), `informational` (`+10`).
- **Lifecycle / Review:** `unreviewed`/`new`/`proposed` (`+25`), active `HUMAN_VERIFIED` (`+12`), `acknowledged` (`-10`), `reviewed` (`-12`), closed/rejected (`-60`, hidden unless `include_closed=true`).
- **Origin & Recency:** `rule_engine` (`+12`), `model_proposed` (`+6`), `manual_human` (`+4`); `<=5m` (`+25`), `<=30m` (`+18`), `<=2h` (`+10`), `<=12h` (`+4`).
- **Zone Priority & Evidence:** F01 zone priority `CRITICAL` (`+12`) / `HIGH` (`+8`) / `LOW` (`-3`), plus `confidence * 10` (up to `+10`) and `+4` when linked evidence exists.
- **Grouping & Dismissal:** Events within `300s` sharing `(source, type, severity, is_closed)` group cleanly while preserving all `event_ids` and thumbnail references. Dismissing a card hides it only in the sidebar session and never modifies the underlying F02 event.
