# Developer Guide

Practical engineering conventions for extending VIMAS cleanly while preserving **F01–F11** invariants, CPU resource bounds, process safety, Zero-FOUC startup, HCI compliance, and bilingual `EN | SW` localization.

---

## 1. Backend Architecture, Media Safety & Persistence Rules

- **Reuse Canonical Entities (One Source of Truth):**
  - Site hierarchy & cameras: extend F01 (`Site`, `SiteArea`, `SiteZone`, `CameraInventory`) — never introduce a duplicate camera registry.
  - Observations, events, evidence & reviews: write into F02 (`MediaSource`, `ModelSnapshot`, `Detection`, `ObjectTrack`, `TrackObservation`, `Event`, `EvidenceAsset`, `ReviewRecord`) — never overwrite `MODEL_PROPOSED` predictions when recording human reviews.
- **Database Migrations:** Update [`backend/app/database/models.py`](../backend/app/database/models.py), append a sequential Alembic revision from current head **`c41b9e2d8a73`** under `backend/migrations/versions/`, and never edit an applied migration (`0001`–`0013`).
- **Process-Safe Media Decoding:**
  - Never spawn multi-threaded in-process `cv2.VideoCapture` bursts inside FastAPI worker threads for arbitrary user/dataset videos (legacy `.avi` codecs can trigger FFmpeg C-heap crashes under concurrent load). Follow [`thumbnails.py`](../backend/app/services/analysis/thumbnails.py): isolate decoding in a semaphore-bounded `ffmpeg` subprocess with atomic `.tmp` + `os.replace()` caching.
  - Keep raw live MJPEG encoding lazy (`raw_stream_subscribers > 0` in `monitoring/manager.py`) so unsubscribed features cost zero CPU.
- **AI Worker Isolation:** Keep heavy ML dependencies (`torch`, `ultralytics`, `onnxruntime`, `fast-alpr`) isolated in Python 3.12 worker subprocesses (`pt_worker.py`, `onnx_worker.py`, `vehicle_worker.py`) so the main Python 3.15 `.venv` remains clean and fast. Never modify `models/weights/yolo26n.pt` or `fire_smoke_yolo26n_fp32_640.onnx`.
- **RBAC & Anti-Enumeration:** Always enforce `get_owned_job()` / `get_stream_job()` on video, thumbnail, and contextual-feed routes, and mask license plates (`mask_plate_for_viewer` → `T *** ABC`) for `viewer` roles across REST, WebSocket, and CSV exports.

---

## 2. Frontend Architecture, Zero-FOUC Startup & Multi-Video Walls

- **Zero-FOUC Boot Readiness Invariants:**
  - **Never** add external `@import url('https://...')` rules inside [`frontend/src/styles.css`](../frontend/src/styles.css) — external `@import` holds the entire 430 KB stylesheet hostage until CDN resolution. Load web fonts non-blockingly from [`frontend/index.html`](../frontend/index.html) (`data-nonblocking-font="true"`).
  - **Always** keep `:root { --vimas-styles-ready: 1; }` at the **very bottom** of `frontend/src/styles.css` so [`bootReadiness.ts`](../frontend/src/services/bootReadiness.ts) only dismisses `#vimas-boot-splash` after the full stylesheet cascade, theme tokens, and target screen layout are genuinely computed (with bounded fallback timeouts so startup can never hang).
  - Keep theme, font scale, high contrast, and locale hydrated synchronously in [`frontend/src/main.tsx`](../frontend/src/main.tsx) before `ReactDOM.createRoot(...).render(...)`.
- **Persistent Workspace Views:** In [`frontend/src/App.tsx`](../frontend/src/App.tsx), keep `LiveMonitor` and `VideoAnalysis` mounted outside the animated `<div key={page}>` wrapper so live WebSockets and active job pollers survive tab switches.
- **Zero-Remount Multi-Video Walls:** Both `AnalysisVideoWall.tsx` and `CameraWall.tsx` share [`seamlessWallLayout.ts`](../frontend/src/services/seamlessWallLayout.ts) and [`wallDragDrop.ts`](../frontend/src/services/wallDragDrop.ts). Keep normal frameless view and full-screen mode (`F`) on a single unified `.swall-canvas` container with stable slot/tile React keys (`tile.slotId` / `tile.tileId`) so toggling Full-Screen or dropping a video into one cube never unmounts or interrupts other playing cubes.
- **28 Linear-Gradient Themes & CSS Hygiene:** Style every component with theme CSS variables defined in [`themes.ts`](../frontend/src/services/themes.ts) and `styles.css`. Avoid raw undefined variables, support `[data-contrast="high"]` and `@media (prefers-reduced-motion: reduce)`, and add dark readability scrims (`.wall-thumb-scrim`) over any thumbnail-backed list card.
- **Mandatory HCI Patterns:**
  - Never use browser-native `window.confirm()`, `window.alert()`, or `window.prompt()` — always use `useConfirm()` from [`ConfirmDialog.tsx`](../frontend/src/components/ConfirmDialog.tsx).
  - Guard dirty forms with `useUnsavedGuard()` ([`UnsavedChanges.tsx`](../frontend/src/components/UnsavedChanges.tsx)).
  - Route API errors through `humanizeError()` ([`errorMessages.ts`](../frontend/src/services/errorMessages.ts)) with direct `HelpDrawer` playbook links.

---

## 3. Bilingual English (`EN`) & Kiswahili (`SW`) Maintenance

- Register every new UI button, label, heading, or banner in `SW_EXACT_MAP` or `SW_DYNAMIC_PATTERNS` inside [`frontend/src/services/i18n.ts`](../frontend/src/services/i18n.ts) — verify zero duplicate object keys.
- Provide both `en` and `sw` text when adding entries to [`helpTopics.ts`](../frontend/src/services/helpTopics.ts), [`errorMessages.ts`](../frontend/src/services/errorMessages.ts), or F06 natural-language search (`backend/app/services/search/parser.py`).

---

## 4. Pre-Commit Verification Checklist

```bash
# Backend tests
PYTHONPATH=backend .venv/bin/pytest backend/tests -q

# Frontend strict TypeScript check, Vite production bundle & Node.js unit tests
npm --prefix frontend run typecheck
npm --prefix frontend run build
node --test --experimental-strip-types frontend/tests/*.test.ts
```
