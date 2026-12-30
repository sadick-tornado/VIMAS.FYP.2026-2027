# VIMAS Frontend, Accessibility & User Experience Audit

> **Scope Note:** Audited via full static inspection of frontend core (`index.html`, `vite.config.ts`, `tsconfig.json`, `package.json`, `main.tsx`, `App.tsx`, `api.ts`, `ui.tsx`, `I18nProvider.tsx`, `ConfirmDialog.tsx`, `shortcuts.ts`, `streamCoordinator.ts`, `Settings.tsx`), automated code/DOM/CSS/i18n/contract scans across all 65 TS/TSX files and `styles.css` (24,349 lines), plus `tsc --noEmit` and `node --test` execution (`86/86` passing helper tests). No interactive browser walkthrough against live PostgreSQL was performed (`VIMAS-AUD-DOC-003`). No remediation advice is included.

---

## 1. Frontend Architecture & Inspected Surfaces

- **Codebase Scope:** 65 TypeScript/TSX files (`22` view components in `frontend/src/views/`, `15` components in `frontend/src/components/`, `26` services in `frontend/src/services/`, `main.tsx`, `App.tsx`), `frontend/src/styles.css` (`450,115` bytes / `24,349` lines), `frontend/public/assets/vimas/` (`4.3 MiB`: 14 WebP images + 10 MP4 login showcase clips; `sites/` empty except `.gitkeep`).
- **Built Bundle (`frontend/dist/`):** Single monolithic JS bundle `index-B95T70sF.js` (`1.10 MB`, zero route/view code splitting) + `index-CHb20Bnf.css` (`316.8 KB`).

---

## 2. Functional Usability & Frontend-to-Backend Contract Defects

### 2.1 Completely Non-Functional System Settings Screen (`VIMAS-AUD-FNC-003`)
- `GET /api/settings` (`backend/app/api/routes/system.py:79-100`) returns only nested JSON objects (`vehicle_intelligence`, plus optional `site`, `inference`, `recording`, `appearance`, `f09_health_monitoring_policy`) and **zero** top-level scalar fields.
- `frontend/src/views/Settings.tsx:161-171,390-396` filters for top-level scalar fields (`string | number | boolean | null`) to build its editable form.
- Result: `editable.length === 0` always; the Settings screen unconditionally renders `"No editable settings returned — The backend responded, but returned no scalar configuration fields to edit."` Nested objects (`vehicle_intelligence`) appear only as read-only JSON `<pre>` blocks when `advancedMode` is toggled on (`Settings.tsx:514-564`). Administrators cannot modify any system setting through the UI.

### 2.2 SPA Resilience, Navigation & Desktop Interaction Defects (`VIMAS-AUD-UX-003`, `UX-004`)
- **Zero React Error Boundaries:** Neither `main.tsx` nor `App.tsx` (nor any component in `frontend/src/`) implements an `ErrorBoundary` (`componentDidCatch` / `getDerivedStateFromError`). Any unhandled render exception in any of the 22 views crashes the entire workspace to an unrecoverable blank screen.
- **No URL Routing / Deep Linking / History:** `App.tsx:100` manages navigation strictly in React state (`useState<PageKey>('overview')`). Browser Back/Forward navigates completely away from VIMAS; page refresh always resets to `Overview`; operators cannot bookmark or share URLs to specific cases, events, cameras, or sightings.
- **No HTTP Request Timeouts:** `request<T>()` in `frontend/src/services/api.ts:955-1102` invokes `fetch()` without a default `AbortController` timeout (only `api.me()` on initial boot has a 4.5s timeout in `App.tsx:461-466`). Hanging backend routes (e.g., FFmpeg transcodes or deadlocked AI workers) leave UI spinners stuck indefinitely.
- **Hardcoded Proxy API Base:** `api.ts:888` hardcodes `const API_BASE = '/api'` with no configurable base URL, breaking standalone static/desktop-webview execution (`VIMAS-AUD-DST-001`).
- **Browser-Conflicting Keyboard Shortcuts (`shortcuts.ts:13-30,90-136`):**
  - `Alt+1..6` conflicts with standard Linux browser tab switching (Chrome/Firefox) and macOS Option-key character input.
  - `Ctrl+S` / `Ctrl+K` intercept native browser actions.
  - `focusActiveSearchInput()` (`shortcuts.ts:138-152`) queries `input[placeholder*="Search" i], input[aria-label*="Search" i]` — **English-only**, so pressing `/` stops working in Kiswahili mode (`UX-001`).
- **UI-Only Role Gating Mismatch (`ui.tsx:145`, `App.tsx:801`):** `Sidebar` and `App.tsx` hide `Legacy cameras` (`page === 'cameras'`) behind `user.role === 'admin'`, while backend `permissions.py:34` grants `cameras.manage` to `operator` (including the unvalidated SSRF/file-access `/api/cameras` endpoints, `SEC-004`).
- **Wrong Environment Variable Name & Leaked Engineering Labels (`UX-004`):**
  - `frontend/src/views/BulkCameraImportPanel.tsx:444` tells operators to configure `VIMAS_DEVICE_CREDENTIAL_KEY`, whereas the backend reads `DEVICE_CREDENTIAL_KEY` (`config.py:55`, `connectivity/security.py:60`).
  - `frontend/src/views/VideoAnalysis.tsx:1420,2147,3277,3454,3463,4324` renders raw internal labels (`Import Phase 5F (87)`, `Phase 5F JSON`, `Export F02 JSON`, `Export F02 JSONL`, `Phase 5F dataset recordings`), contradicting `docs/HCI_USABILITY_EVALUATION.md:106` ("0 leaked internal labels").
- **Incomplete Visual Asset Library (`UX-004`):** `frontend/public/assets/vimas/sites/` contains only `.gitkeep`; the 12 planned dedicated site/scenario WebP assets documented in `VIMAS_VISUAL_ASSET_LIBRARY_HANDOVER.md:42-59` remain ungenerated.
- **Persistent Hidden Views & Memory Retention:** Once visited, `LiveMonitor` and `VideoAnalysis` stay mounted permanently (`App.tsx:853-880`) even when hidden, maintaining background WebSocket connections and pollers across navigation.
- **Client-Side Security Exposure (`SEC-010`, `SEC-015`):** Bearer token stored in `window.localStorage` (`api.ts:922-946`), appended as `?token=` to all media/WS URLs (`api.ts:1110-1130,3328`), zero CSP in `index.html`, external Google Fonts calls (`index.html:44-59`, `PRV-004`), and 5 `target="_blank"` anchors lacking `rel="noopener noreferrer"` (`CameraWall.tsx:2551`, `EventSearch.tsx:517,609`, `Events.tsx:988`, `VideoAnalysis.tsx:3583`).

---

## 3. Localization (English / Kiswahili) Audit (`VIMAS-AUD-UX-001`)

- **Brittle Whole-DOM `MutationObserver` Translation Architecture (`frontend/src/components/I18nProvider.tsx:55-190`):**
  - **21 of 22 view files** never import `useI18n` (only `EventSearch.tsx` imports `useI18n`).
  - Instead, in Kiswahili mode (`locale === 'sw'`), `I18nProvider` attaches a `MutationObserver` to `document.body` (`{ subtree: true, childList: true, characterData: true }`) that triggers `document.body.querySelectorAll('*')` AND a full `TreeWalker(document.body, SHOW_TEXT)` on `requestAnimationFrame` after **every** DOM mutation (live WebSocket telemetry updates, video progress ticks, overlay narration ticks, clock ticks).
  - Directly mutating `Text.nodeValue` on React-owned DOM nodes risks reconciliation desynchronization when React updates adjacent conditional expressions, and imposes continuous main-thread DOM traversal overhead on the dual-core host.
- **Incomplete Swahili Coverage (331+ Untranslated English Strings):**
  - `frontend/src/services/i18n.ts` contains `690` exact-match phrase mappings. Static JSX scan across the 22 views identified **331+ multi-word English UI strings** absent from `i18n.ts`, including `VideoAnalysis.tsx` (`42`), `ObjectTracks.tsx` (`39`), `CameraConnectivityPanels.tsx` (`33`), `ReportsAnalytics.tsx` (`26`), `Resources.tsx` (`24`), `CameraHealth.tsx` (`22`), `Cases.tsx` (`19`), `Events.tsx` (`18`), `ZoneAnalytics.tsx` (`18`), `LiveMonitor.tsx` (`17`), `VehicleSightings.tsx` (`17`), `Settings.tsx` (`12`), and `EventSearch.tsx` (`12`).
- **Unlocalized Dates & Times (35+ Calls):** 35+ calls to `.toLocaleString()`, `.toLocaleDateString()`, and `.toLocaleTimeString()` across 16 views pass **no locale argument** (e.g., `ObjectTracks.tsx` 7, `CameraHealth.tsx` 5, `CameraConnectivityPanels.tsx` 3, `EventSearch.tsx` 3, `VideoAnalysis.tsx` 3, `LiveMonitor.tsx:249`), ignoring the user's selected `en`/`sw` language and rendering host-browser locale formats.
- **Broken `/` Shortcut in Swahili:** `focusActiveSearchInput()` (`shortcuts.ts:143`) matches English `"Search"` only.

---

## 4. Accessibility (WCAG 2.2) Audit (`VIMAS-AUD-UX-002`) [SRC-010]

| WCAG 2.2 Criterion | Observed Code Evidence | Status |
|---|---|---|
| **SC 2.1.2 / 2.4.3 — Modal Focus Trap & Focus Restoration** | `Modal` (`frontend/src/components/ui.tsx:891-994`) handles `Escape` and body scroll lock, but implements **no keyboard focus trap** (`Tab` / `Shift+Tab` escapes into background page controls behind the modal backdrop) and **never restores focus** to the triggering button on close. | **CONFIRMED DEFECT** |
| **SC 2.1.1 / 4.1.2 — Keyboard & Button Semantics** | Automated scan across `frontend/src/views/` identified **25 clickable non-interactive `<div/span/tr onClick=...>` elements** across 8 views: `VideoAnalysis.tsx` (`13`), `AnalysisVideoWall.tsx` (`5`), `CameraHealth.tsx` (`2`), `CameraWall.tsx` (`1`), `Cases.tsx` (`1`), `LiveMonitor.tsx` (`1`), `ObjectTracks.tsx` (`1`), `SitesCameras.tsx` (`1`). | **CONFIRMED DEFECT** |
| **SC 2.4.7 — Focus Visible** | `frontend/src/styles.css` contains **23 `outline: none` declarations** alongside only **9 `:focus-visible` rules** across 24,349 lines of CSS. | **CONFIRMED DEFECT** |
| **ARIA Dialog Semantics** | `App.tsx`, `Disclosure.tsx`, and `ThemePicker.tsx` declare `role="dialog"` without `aria-modal="true"`. | **CONFIRMED DEFECT** |
| **SC 1.4.3 / 1.4.11 — Visual Contrast, Responsive Clipping, Charts & Motion** | `prefers-reduced-motion` has 10 CSS blocks and high-contrast/font-scale controls exist, **but** live visual contrast ratios across all 28 themes (`themes.ts`), responsive multi-monitor clipping, SVG chart screen-reader announcements, and real assistive-technology walkthroughs are **not verified** (zero axe/browser tests, zero human usability tests; `VIMAS-AUD-DOC-002`, `DOC-003`). | **NOT VERIFIED** |
