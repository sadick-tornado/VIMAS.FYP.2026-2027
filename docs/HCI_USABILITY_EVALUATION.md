# VIMAS Desktop GUI — HCI Engineering & Usability Evaluation Report

> **Document Purpose:** Formal Human-Computer Interaction (HCI) usability evaluation appendix for the **VIMAS (Vision-Based Intelligent Monitoring and Alert System)** Final Year Project (FYP) report and academic assessment panel defense.

---

## 1. Executive Summary & The Three Usability Pillars

VIMAS was audited and engineered against formal desktop GUI HCI directives covering human perceptual/motor/memory factors, **Dix et al.**, **Shneiderman's 8 Golden Rules**, **Nielsen's 10 Usability Heuristics**, **Don Norman's 7 Design Principles**, and **ISO 9241-11 / 171 / 210**.

| Usability Pillar | Engineering Realization in VIMAS |
|---|---|
| **Useful** *(Functional completeness & accuracy)* | Supports isolated authenticated access, multi-camera live wall, simultaneous General Object (YOLO26n) + Fire/Smoke (FP32 ONNX CPU) analysis, batch persistent video queue, spatial zone/line analytics, natural-language evidence search, operational reporting, camera health reliability diagnostics, and operator incident case management—without fabricating detections, timestamps, or metrics. |
| **Usable** *(Intuitive operation without a manual)* | 6 core workspace destinations (within Miller's Law $7 \pm 2$), progressive disclosure (`Simple view` vs. `Technical view`), docked primary/secondary navigation chrome, monochrome-safe geometric status icons, explicit-verb themed confirmations (`0` browser-native `window.confirm` popups), keyboard command palette (`Ctrl+K`), unsaved-changes protection, Undo recovery toasts, integrated two-mode in-app help (`Help?` guides + `Help!` troubleshooting), and 1-click **English (`EN`) / Kiswahili (`SW`)** bilingual UI & Event Search localization. |
| **Used** *(Trustworthy, responsive & engaging experience)* | Isolated split-screen Login portal with motionless pure-opacity visual storytelling carousel + real-time form validation animations (fully neutralized under `prefers-reduced-motion: reduce`), 28 light and dark linear-gradient themes with instant cursor-hover live preview, user-selectable Text Size scaling (`100% / 110% / 120%`), optional High-Contrast Boost across all themes, subtle Web Audio multimodal alerts (~150 ms attention cue with 1-click mute), elapsed/ETA progress indicators with Cancel controls, and honest provenance labeling (`AI Detected` vs. `Confirmed`). |

---

## 2. Before vs. After Heuristic Evaluation & Severity Rating Log

Severity scale: **0** = Not a usability problem, **1** = Catastrophic, **2** = Severe (Panel Blocker), **3** = Minor, **4** = Cosmetic.

| ID | Defect Identified in Pre-Upgrade Audit | Pre-Upgrade Measured Evidence | Violated Framework / Standard | Pre-Upgrade Severity | Engineering Remediation Implemented | Post-Upgrade Status |
|---|---|---|---|---|---|---|
| **HCI-01** | Browser-native `window.confirm()` dialogs with vague `"OK / Cancel"` labels | 13 calls across `CameraManager.tsx`, `Cases.tsx` (5×), `SecurityLogs.tsx`, `SecurityUsers.tsx`, `VideoAnalysis.tsx`, `ZoneAnalytics.tsx` (4×) | Shneiderman #1 & #5, Norman #6, Explicit Action Verbs | **2 – Severe** | Built themed [`ConfirmDialog.tsx`](../frontend/src/components/ConfirmDialog.tsx) (`useConfirm()`) with explicit action verbs (`"Delete Camera"`, `"Resolve Case"`, `"Discard Changes"`, `"Sign Out"`), consequence callouts, and safe Cancel default focus for destructive actions. Replaced all 13 calls + Topbar Sign Out. | **Resolved (0 remaining)** |
| **HCI-02** | Microscopic font sizes (`8px`–`11px`) reducing desktop legibility | 204 declarations `< 12px` in `styles.css` | Human Visual Channel (9–12 pt / 13–15 px desktop body), ISO 9241-171 | **2 – Severe** | Enforced readable desktop typography floor (`14px` body, `13px` buttons/cells, `≥12px` captions/eyebrows/badges) via `--font-scale`, added persisted **Text Size** (`100% / 110% / 120%`), and added **High-Contrast Boost** (`[data-contrast="high"]`) atop all 28 themes. | **Resolved** |
| **HCI-03** | Color-only status dots failing monochrome / color-blind legibility | `StatusBadge` (`.badge-dot` circle only), API connection pill, `.f08-badge` / `.f09-badge` / `.f10-badge` | Color-Blindness Accessibility, Monochrome-First Design, ISO 9241-171 | **2 – Severe** | Upgraded `StatusBadge` with distinct geometric icons (`CheckCircle2`, `AlertTriangle`, `OctagonAlert`, `Info`, `CircleDot`), upgraded API pill with `Wifi` / `WifiOff` / `LoaderCircle`, and paired all `.f08`/`.f09`/`.f10` badge tones with distinct geometric glyphs (`✓`, `▲`, `■`, `◆`, `●`). | **Resolved** |
| **HCI-04** | Absence of desktop keyboard shortcuts and command accelerators | Only `Esc` modal close and canvas vertex arrows existed | Shneiderman #2 (Shortcuts), Nielsen #7 (Flexibility & Efficiency) | **2 – Severe** | Built [`shortcuts.ts`](../frontend/src/services/shortcuts.ts) with editable-target guards and [`CommandPalette.tsx`](../frontend/src/components/CommandPalette.tsx): `Ctrl+K`, `Shift+?`, `Alt+1..6`, `/`, `Ctrl+S`, `Esc`, surfaced via compact Topbar `Ctrl+K` button and `<kbd>` chips. | **Resolved** |
| **HCI-05** | Missing two-mode in-app Help & Troubleshooting system | `0` searchable help or recovery modules | Nielsen #10 (Help & Documentation), Two-Mode Help (`Help?` + `Help!`) | **2 – Severe** | Built [`helpTopics.ts`](../frontend/src/services/helpTopics.ts) (12 task-focused `Help?` guides covering all 18 screens + 6 `Help!` recovery playbooks) and slide-over [`HelpDrawer.tsx`](../frontend/src/components/HelpDrawer.tsx) with search, screen-aware recommendations, breadcrumbs, and shortcut reference. | **Resolved** |
| **HCI-06** | System-oriented raw error strings without recovery paths | `api.ts` emitted `"Cannot reach the VIMAS API. Failed to fetch"` and `"Request failed (500)"` | Nielsen #9 (Recognize, Diagnose & Recover) | **2 – Severe** | Built [`errorMessages.ts`](../frontend/src/services/errorMessages.ts) (`humanizeError()`) translating HTTP `0/401/403/404/409/422/500+` and stripping tracebacks into polite guidance, wired into [`notifications.tsx`](../frontend/src/components/notifications.tsx) and `Auth.tsx` with direct **`Troubleshoot`** links to `Help!`. | **Resolved** |
| **HCI-07** | Missing unsaved-changes guards & Undo recovery | Unprotected edits in `Settings.tsx` & `Cases.tsx` New Case draft; dismissing Priority cards in `CameraWall.tsx` lacked immediate Undo toast | Shneiderman #6 (Reversal), Nielsen #3 & #5, Dix Recoverability | **3 – Minor** | Built [`UnsavedChanges.tsx`](../frontend/src/components/UnsavedChanges.tsx) (`useUnsavedGuard()` + `beforeunload` + navigation interception) guarding Settings, Zone Analytics, and New Case drafts, plus **Undo** toast action when dismissing Priority alerts in `CameraWall.tsx`. | **Resolved** |
| **HCI-08** | No configurable non-speech auditory alerts | `0` Web Audio modules | Multimodal Reaction (~150 ms audio vs ~200 ms visual) with User Mute | **3 – Minor** | Built zero-dependency Web Audio synthesizer [`audioFeedback.ts`](../frontend/src/services/audioFeedback.ts) enabled by default for critical fire/smoke alerts, errors, destructive prompts, and completed video analyses, with 1-click Mute in Account & `Ctrl+K`. | **Resolved** |
| **HCI-09** | Tables lacked tabular numeral alignment and horizontal row guides | 1 `tabular-nums` rule; 0 `tr:nth-child` row-striping rules | Alignment & White Space Row Scanning | **3 – Minor** | Applied `font-variant-numeric: tabular-nums` globally across tables, KPIs, and timers, added theme-safe subtle zebra row striping (`tbody tr:nth-child(even)`), `.num-col` right-alignment, and `.chunked-id` monospace spacing. | **Resolved** |
| **HCI-10** | Small icon targets (`28–31px`) and Sign Out directly adjacent to Account | `.toast-close: 28px`, `.info-hint-trigger: 28px`, `.icon-button: 31px`; no divider before Sign Out | Fitts's Law & Destructive Slip Prevention | **3 – Minor** | Raised interactive targets to `34–36px`, added `.topbar-divider` separating Sign Out from Account, and gated Sign Out behind explicit-verb confirmation. | **Resolved** |
| **HCI-11** | Long upload/analysis progress bars lacked elapsed/ETA & explicit Cancel clarity | Upload bar displayed `%` only; active queue rows lacked elapsed/ETA | Shneiderman #3 (Progress + ETA), Nielsen #3 (Cancel >10s ops) | **3 – Minor** | Added live `Elapsed` and `Est. remaining` (ETA) telemetry on upload and active processing progress bars in `VideoAnalysis.tsx`, keeping explicit **Cancel** controls directly alongside active work. | **Resolved** |

**Post-Upgrade Gate Result:** `0` Catastrophic (Sev 1) and `0` Severe (Sev 2) defects remain.

---

## 3. Mandatory 4-Question Cognitive Walkthrough Matrix

Every primary user workflow was walked through against the 4 cognitive walkthrough gates:
- **Q1 (Goal Formation):** Will the user realistically want to achieve this effect?
- **Q2 (Action Visibility):** Is the correct control clearly visible and recognizable?
- **Q3 (Action-Effect Association):** Will the user clearly associate the label/icon with the expected outcome?
- **Q4 (Progress Feedback):** After acting, will the user understand the system's response?

| # | Operator Workflow | Q1 | Q2 | Q3 | Q4 | Supporting VIMAS Mechanisms |
|---|---|---|---|---|---|---|
| 1 | **Authenticate on isolated Sign In / Register portal** | YES | YES | YES | YES | Full-screen isolated portal with API status icon (`Wifi`/`WifiOff`), password visibility toggle, inline validation auto-clear, and polite error alert with `Troubleshoot` link. |
| 2 | **Navigate rapidly via keyboard (`Ctrl+K`, `Alt+1..6`, `/`)** | YES | YES | YES | YES | Visible Topbar `Ctrl+K` pill, inline `<kbd>` hints in Command Palette & Help Shortcuts tab, editable-target guard preventing input conflicts, clear active-page highlight. |
| 3 | **Perform consequential actions safely (Delete Camera, Resolve Case, Sign Out)** | YES | YES | YES | YES | Visual `.topbar-divider` separation, themed `<ConfirmDialog />` with explicit action verbs (`"Delete Camera"`, `"Resolve Case"`, `"Sign Out"`), consequence box, safe Cancel focus, confirmation toast. |
| 4 | **Interpret system & alert statuses in grayscale / color-vision deficiency** | YES | YES | YES | YES | Distinct geometric shapes (`CheckCircle2`, `AlertTriangle`, `OctagonAlert`, `Info`, `CircleDot`; `✓`, `▲`, `■`, `◆`, `●`) paired with clear text labels on all badges and pills, plus High-Contrast Boost. |
| 5 | **Diagnose and recover from an offline backend API or stream error** | YES | YES | YES | YES | `humanizeError()` replaces raw status codes with plain English + recovery hint + one-click **`Troubleshoot`** button opening `HelpDrawer` directly to the exact `Help!` recovery playbook. |
| 6 | **Upload and analyze recorded video (>10s CPU operation)** | YES | YES | YES | YES | Persistent FIFO queue, live percentage + `Elapsed` + `Est. remaining` (ETA), explicit **Cancel** button beside active jobs, non-blocking screen switching, and soft Web Audio completion chime. |

---

## 4. Canonical HCI Standards & Framework Traceability Matrix

| Framework / Standard | Principle / Criterion | Concrete Implementation in VIMAS |
|---|---|---|
| **Human Factors (Perception, Motor, Memory)** | Readable typography, ~150 ms multimodal audio, Fitts's Law targets, Miller's Law ($7 \pm 2$) | `14px` body / `≥12px` floor + `100/110/120%` scale; Web Audio chimes (default ON, 1-click mute); `34–36px` interactive targets + `.topbar-divider`; 6 top-level workspace nav items + 2 collapsible groups. |
| **Dix et al. Usability Principles** | Learnability, Flexibility, Robustness (Observability & Recoverability) | Contextual `Help?` guides per screen, Simple/Technical view toggle, `Ctrl+K` + mouse parity, `UnsavedChanges` guard (`beforeunload` + modal), Priority dismiss **Undo** toast. |
| **Shneiderman's 8 Golden Rules** | #1 Consistency, #2 Shortcuts, #3 Informative Feedback, #4 Closure, #5 Error Prevention, #6 Reversal, #7 Locus of Control, #8 Reduce Memory Load | Docked primary/secondary topbar across all 18 screens; `Ctrl+K`/`Alt+1..6`/`Ctrl+S`/`Shift+?`; progress + ETA + audio chimes; explicit-verb dialogs; unsaved-changes guards; Undo toast; manual Save/Mute/Theme control; visible context on screen. |
| **Nielsen's 10 Usability Heuristics** | #1 Visibility, #2 Real-World Match, #3 User Control, #5 Prevention, #6 Recognition, #7 Flexibility, #8 Minimalist Design, #9 Error Recovery, #10 Help | Live API/model/job status indicators; plain English labels (`displayLabels.ts`, zero internal `F01–F10` leaks); Cancel + Undo + Discard confirmations; Command Palette + Shortcuts; progressive disclosure; `humanizeError()` + `HelpDrawer` (`Help?` + `Help!`). |
| **Don Norman's 7 Principles** | Visibility, Feedback, Affordance, Mapping, Constraints, Consistency, Error Design | Explicit button elevation/hover states, icon+text affordances, role-based UI constraints (viewer read-only vs. admin), disabled states with reasons, forgiving confirmations and Undo recovery. |
| **ISO 9241-11 / 171 / 210** | Effectiveness, Efficiency, Satisfaction, Accessibility, Human-Centered Design | Measured task completion across 6 workflows; keyboard + mouse efficiency; 28 live-preview gradient themes + High-Contrast Boost + 100–120% Text Scale + monochrome-safe status icons; iterative audit & automated regression tests. |

---

## 5. Five-Attribute Academic Panel Defense Summary

1. **Learnability:** New operators see only 6 plain-English Workspace screens, receive contextual **Recommended for this screen** `Help?` guides, and encounter zero cryptic engineering codes (`F01`–`F10`, raw backend enums, or stack traces).
2. **Efficiency:** Experienced operators navigate instantaneously using `Ctrl+K` Quick Command Palette, `Alt+1..6` workspace jumps, `/` search focus, and `Ctrl+S` form saving—without lifting hands from the keyboard.
3. **Memorability:** Consistent docked dual-tier topbar chrome, stable left-hand grouping, visible `<kbd>` cues, and recognizable geometric status icons minimize reliance on recall after idle periods.
4. **Error Tolerance & Recovery:** All 13 browser popups and Sign Out are guarded by explicit-verb themed dialogs; unsaved edits in Settings, Zone Analytics, and New Case drafts are protected against accidental navigation or tab closure; Priority dismissals support 1-click **Undo**; and every error toast links directly to its corresponding `Help!` recovery playbook.
5. **Subjective Satisfaction:** Operators personalize the workspace with 28 linear-gradient themes featuring instant hover live preview, adjustable Text Size (`100% / 110% / 120%`), High-Contrast Boost, and configurable Web Audio cues.

---

## 6. Automated Verification & Reproducible Audit Evidence

All automated frontend checks and static HCI regression gates are reproducible from `~/VIMAS`:

```bash
# 1. Strict TypeScript check
npm --prefix frontend run typecheck

# 2. Production Vite bundle verification
npm --prefix frontend run build

# 3. Frontend unit test suites (including HCI compliance tests)
node --test --experimental-strip-types frontend/tests/*.test.ts
```

Verified automated results (latest measured run):
- **TypeScript (`tsc --noEmit`):** `0` errors.
- **Production Build (`tsc -b && vite build`):** `1,629` modules transformed cleanly.
- **Automated Frontend Unit Tests (`node --test`):** **`46` passed, `0` failed, `0` skipped** (including 6 dedicated tests in `frontend/tests/hciCompliance.test.ts`, 5 in `visualAssets.test.ts`, 4 in `i18n.test.ts`, and 31 feature/theme regression tests).
- **Automated Backend Pytest Suite:** **`149` passed, `1` skipped, `0` failed** (including bilingual Swahili NLP search tests in `backend/tests/test_swahili_search_parser.py`).
- **Static HCI Regression Audit:**
  - `window.confirm` / `window.alert` / `window.prompt` in `frontend/src/`: **`0`**
  - Undefined CSS custom properties: **`0`**
  - Missing static CSS classes referenced in JSX: **`0`**
  - Base64 data-URI images in `frontend/src/`: **`0`**
  - Leaked internal engineering labels (`F01`–`F10`, `Phase 5F`, `alembic`) in rendered JSX text: **`0`**
