# VIMAS Visual Asset Library — Implementation & Handover Report

**Date:** 2026-12-20  
**Scope:** Reusable local VIMAS visual asset library, split-screen Login visual storytelling carousel, and Sites & Cameras visual site-type integration (frontend-only; zero backend, API, permission, or database changes).

> **Capability Grounding Notice:** All imagery in this library is illustrative editorial photography representing the physical environments VIMAS is designed to help organise and monitor. An illustrated environment or scenario does **not** claim or prove that every depicted activity or detection capability is autonomously detected; real capabilities depend on configured cameras, active models (YOLO26n general detection + FP32 ONNX fire/smoke detection), and explicit operator rules.

---

## 1. Central Local Asset Structure

All approved assets live under the Vite public asset root (`frontend/public/assets/vimas/`), served locally at `/assets/vimas/...` with zero external CDN URLs, zero base64 data URIs in JSX/TSX, and zero duplicate binary copies:

```text
frontend/public/assets/vimas/
├── login/        (12 generated WebP files — 100% of Group 1 complete)
├── scenarios/    (2 generated WebP files — Prompts 13 & 15 complete; 14 & 16 pending quota reset)
└── sites/        (.gitkeep — 10 dedicated card-cropped files Prompts 17–26 pending quota reset;
                   site configuration currently reuses the verified library files by reference via manifest)
```

---

## 2. Generated & Verified Assets (14 WebP Files — Ready in Production)

Each asset below was generated individually via the image-generation provider (`1344×756` source JPEG), visually inspected for zero readable text/logos/watermarks/plates/identifiable faces, and converted locally via Pillow 12.3.0 to optimized **1280×720 (16:9) WebP** (`quality=84, method=6`, total **1,872.8 KiB** across all 14 images):

| # | Manifest Key | Local Path (`frontend/public/assets/vimas/...`) | Dimensions | Format | Size | Primary Uses |
|---|---|---|---|---|---:|---|
| 01 | `home-monitoring` | `login/home-monitoring.webp` | 1280×720 | WebP | 152.4 KiB | Login slide 1 (preloaded), `HOME` site type |
| 02 | `office-monitoring` | `login/office-monitoring.webp` | 1280×720 | WebP | 155.3 KiB | Login slide 2, `OFFICE` site type |
| 03 | `mall-monitoring` | `login/mall-monitoring.webp` | 1280×720 | WebP | 130.5 KiB | Login slide 4, `MALL` site type |
| 04 | `school-monitoring` | `login/school-monitoring.webp` | 1280×720 | WebP | 157.3 KiB | Login slide 5, `SCHOOL` site type |
| 05 | `hospital-monitoring` | `login/hospital-monitoring.webp` | 1280×720 | WebP | 81.3 KiB | Login slide 6, `HOSPITAL` site type |
| 06 | `industrial-safety` | `login/industrial-safety.webp` | 1280×720 | WebP | 142.4 KiB | Login slide 7, `FACTORY` site type |
| 07 | `warehouse-monitoring` | `login/warehouse-monitoring.webp` | 1280×720 | WebP | 159.6 KiB | Login slide 8, `WAREHOUSE` site type |
| 08 | `parking-monitoring` | `login/parking-monitoring.webp` | 1280×720 | WebP | 171.0 KiB | Login slide 9, `PARKING_FACILITY` site type |
| 09 | `apartment-monitoring` | `login/apartment-monitoring.webp` | 1280×720 | WebP | 198.5 KiB | Login slide 10, `APARTMENT` alias |
| 10 | `retail-monitoring` | `login/retail-monitoring.webp` | 1280×720 | WebP | 86.1 KiB | Login slide 11, `RETAIL` alias |
| 11 | `transport-terminal` | `login/transport-terminal.webp` | 1280×720 | WebP | 148.9 KiB | Login slide 12, `TRAFFIC_ROAD` / `TRANSPORT_HUB` |
| 12 | `security-operations` | `login/security-operations.webp` | 1280×720 | WebP | 53.1 KiB | Login slide 13 (human-in-the-loop operations) |
| 13 | `fire-smoke-awareness` | `scenarios/fire-smoke-awareness.webp` | 1280×720 | WebP | 73.9 KiB | Login slide 3 (early smoke awareness scenario) |
| 15 | `entrance-monitoring` | `scenarios/entrance-monitoring.webp` | 1280×720 | WebP | 162.4 KiB | Shared-access scenario & neutral generic-site fallback |

---

## 3. Pending Assets (Honest Quota Status — 12 Images Remaining)

During generation of Batch 2/3, the image-generation provider returned `HTTP 429 RESOURCE_EXHAUSTED` (model image-generation quota exhausted; reset window ~5 hours). In strict compliance with project rules, **no missing asset is referenced in `visualAssets.ts`**, and **no existing image was duplicated into `sites/`**. Instead, `SITE_TYPE_ASSET_KEYS` cleanly reuses the 14 verified library assets by reference.

| Prompt # | Target Filename (when generated) | Status | Current Manifest Behavior |
|---|---|---|---|
| 14 | `scenarios/zone-monitoring.webp` | **Pending (HTTP 429 quota)** | Not yet added to manifest |
| 16 | `scenarios/multi-camera-monitoring.webp` | **Pending (HTTP 429 quota)** | Not yet added to manifest |
| 17 | `sites/home.webp` | **Pending (HTTP 429 quota)** | `HOME` reuses `login/home-monitoring.webp` |
| 18 | `sites/office.webp` | **Pending (HTTP 429 quota)** | `OFFICE` reuses `login/office-monitoring.webp` |
| 19 | `sites/mall.webp` | **Pending (HTTP 429 quota)** | `MALL` reuses `login/mall-monitoring.webp` |
| 20 | `sites/school.webp` | **Pending (HTTP 429 quota)** | `SCHOOL` reuses `login/school-monitoring.webp` |
| 21 | `sites/hospital.webp` | **Pending (HTTP 429 quota)** | `HOSPITAL` reuses `login/hospital-monitoring.webp` |
| 22 | `sites/factory.webp` | **Pending (HTTP 429 quota)** | `FACTORY` reuses `login/industrial-safety.webp` |
| 23 | `sites/warehouse.webp` | **Pending (HTTP 429 quota)** | `WAREHOUSE` reuses `login/warehouse-monitoring.webp` |
| 24 | `sites/parking.webp` | **Pending (HTTP 429 quota)** | `PARKING_FACILITY` reuses `login/parking-monitoring.webp` |
| 25 | `sites/apartment.webp` | **Pending (HTTP 429 quota)** | `APARTMENT` alias reuses `login/apartment-monitoring.webp` |
| 26 | `sites/transport-hub.webp` | **Pending (HTTP 429 quota)** | `TRAFFIC_ROAD` reuses `login/transport-terminal.webp` |

*Optional future enhancement:* Backend `SiteType` also defines `STADIUM` and `FARM`; both currently resolve cleanly to the neutral generic-site fallback (`scenarios/entrance-monitoring.webp`) alongside `OTHER` and any unknown values, and can be assigned dedicated files in `sites/` later via a single manifest edit.

---

## 4. Actual Backend `SiteType` Mapping (Zero Backend Changes)

Inspected directly from `backend/app/services/site_registry.py` (`SiteType(StrEnum)`) and `frontend/src/views/siteRegistryLabels.ts`:

| Backend `SiteType` Value | Display Label | Resolved Asset Key | Fallback Flag |
|---|---|---|---|
| `HOME` | Home | `home-monitoring` | `false` |
| `OFFICE` | Office | `office-monitoring` | `false` |
| `WAREHOUSE` | Warehouse | `warehouse-monitoring` | `false` |
| `HOSPITAL` | Hospital | `hospital-monitoring` | `false` |
| `SCHOOL` | School | `school-monitoring` | `false` |
| `FACTORY` | Factory | `industrial-safety` | `false` |
| `MALL` | Mall | `mall-monitoring` | `false` |
| `PARKING_FACILITY` | Parking facility | `parking-monitoring` | `false` |
| `TRAFFIC_ROAD` | Traffic / road | `transport-terminal` | `false` |
| `STADIUM` | Stadium | `entrance-monitoring` (neutral generic) | `true` |
| `FARM` | Farm | `entrance-monitoring` (neutral generic) | `true` |
| `OTHER` / unknown / `null` | Other | `entrance-monitoring` (neutral generic) | `true` |

No backend enum, schema, migration, or site create/edit payload was altered (`api.createSite`, `api.updateSite`, and `api.updateSiteProfile` submit identical payloads).

---

## 5. Login Visual Storytelling Carousel Behaviour

Implemented in [`LoginVisualCarousel.tsx`](../../frontend/src/components/LoginVisualCarousel.tsx) and integrated alongside the unchanged authentication form in [`Auth.tsx`](../../frontend/src/views/Auth.tsx):

- **Split-screen layout:** Large visual panel on the left, untouched Sign In / Register card on the right; collapses into a compact banner below `980px` and hides below `600px` so the login form always remains primary on narrow viewports.
- **Smooth motionless crossfade:** 13 curated slides crossfade gently (`0.9s ease-in-out`) every **6 seconds** (`LOGIN_CAROUSEL_INTERVAL_MS = 6000`) using pure-opacity transitions with `transform: none` (subpixel-vibration-free; an earlier Ken Burns scale zoom was intentionally removed after visual QA). A subtle bottom slide-timer progress bar shows remaining slide time, paired with real-time form validation animations on the adjacent Sign In / Create Account card (sliding primary-gradient mode pill, live email validity badge, animated Password Strength Meter with 4 live requirement chips, and post-login Overview landing choreography).
- **Accessibility & reduced motion:** Dynamically respects `prefers-reduced-motion: reduce` (disables automatic advance, slide timer bar, form/landing choreography, and crossfade motion), pauses rotation on hover/focus or via the manual Pause/Play toggle, provides keyboard-accessible Previous/Next/Dot controls, never hijacks focus from login inputs or password managers, and renders real localized HTML captions (English & Kiswahili) over a high-contrast gradient scrim.
- **Performance & resilience:** First slide (`login/home-monitoring.webp`) is preloaded in `frontend/index.html` and eager-loaded; subsequent slides mount/lazy-load progressively (`idx === 0`, active, previous, next only). Explicit `width="1280" height="720"` prevents CLS, and `VimasImage` renders a clean theme-adaptive fallback card if any file fails to load. Zero autoplay video or sound.

---

## 6. Files Created & Modified

### Created
- `frontend/public/assets/vimas/login/*.webp` (12 files)
- `frontend/public/assets/vimas/scenarios/fire-smoke-awareness.webp`
- `frontend/public/assets/vimas/scenarios/entrance-monitoring.webp`
- `frontend/public/assets/vimas/sites/.gitkeep`
- [`frontend/src/services/visualAssets.ts`](../../frontend/src/services/visualAssets.ts) — Central typed manifest, `LOGIN_STORY_SLIDES`, `resolveSiteTypeAsset()`, and carousel helpers.
- [`frontend/src/components/VimasImage.tsx`](../../frontend/src/components/VimasImage.tsx) — Reusable local image renderer with explicit aspect dimensions and error fallback.
- [`frontend/src/components/LoginVisualCarousel.tsx`](../../frontend/src/components/LoginVisualCarousel.tsx) — Accessible crossfade storytelling carousel.
- [`frontend/src/components/SiteTypeImageCard.tsx`](../../frontend/src/components/SiteTypeImageCard.tsx) — Reusable site-type visual card (`card` and `thumb` variants).
- [`frontend/tests/visualAssets.test.ts`](../../frontend/tests/visualAssets.test.ts) — Automated disk/WebP integrity, mapping, fallback, and reduced-motion tests.
- [`docs/visual-assets/VIMAS_VISUAL_ASSET_LIBRARY_HANDOVER.md`](./VIMAS_VISUAL_ASSET_LIBRARY_HANDOVER.md) — This handover report.

### Modified
- [`frontend/index.html`](../../frontend/index.html) — Added `<link rel="preload" as="image" href="/assets/vimas/login/home-monitoring.webp" type="image/webp" />`.
- [`frontend/src/views/Auth.tsx`](../../frontend/src/views/Auth.tsx) — Mounted `<LoginVisualCarousel />` in the split-screen unauthenticated portal while keeping authentication logic and form controls unchanged.
- [`frontend/src/views/SitesCameras.tsx`](../../frontend/src/views/SitesCameras.tsx) — Integrated `<SiteTypeImageCard />` into `SiteFormModal` (create/edit), `ProfileModal` (primary environment), `SiteDetail` overview, and `SiteList` thumbnails with unchanged API payloads.
- [`frontend/src/styles.css`](../../frontend/src/styles.css) — Added theme-adaptive styles for the split-screen login carousel, reduced-motion rules, site-type cards, thumbnails, and responsive breakpoints.

---

## 7. Prompt Pack Reference (Shared Visual Style & 26 Prompts)

**Shared visual style appended to every prompt:**
> Premium photorealistic architectural and technology editorial photography for a professional intelligent video-monitoring platform. Contemporary believable environments, realistic materials and natural lighting, wide cinematic composition, refined neutral palette with restrained cool-blue accents, professional and trustworthy rather than dystopian. Use contemporary East African urban/commercial context where appropriate. A discreet CCTV camera may be naturally visible. No readable text, letters, numbers, logos, brand marks, watermarks, signatures, fake dashboards, UI overlays, borders or collages. No close-up identifiable faces, readable vehicle plates, private data, violence or disaster spectacle. One coherent photographic scene.

**Completed (14):** Prompts 01–12 (`login/`), Prompt 13 (`scenarios/fire-smoke-awareness.webp`), Prompt 15 (`scenarios/entrance-monitoring.webp`).  
**Pending regeneration after quota reset (12):** Prompt 14 (`scenarios/zone-monitoring.webp`), Prompt 16 (`scenarios/multi-camera-monitoring.webp`), Prompts 17–26 (`sites/home.webp`, `sites/office.webp`, `sites/mall.webp`, `sites/school.webp`, `sites/hospital.webp`, `sites/factory.webp`, `sites/warehouse.webp`, `sites/parking.webp`, `sites/apartment.webp`, `sites/transport-hub.webp`).

Once those remaining images are generated and saved as `1280×720` WebP files under `frontend/public/assets/vimas/sites/` and `scenarios/`, add their keys to `VIMAS_ASSETS` and point `SITE_TYPE_ASSET_KEYS` in `frontend/src/services/visualAssets.ts` directly to the new `sites/*.webp` entries.

---

## 8. Verification Commands & Measured Results

All verification checks were executed locally inside `/home/sadickgalole/VIMAS`:

```bash
npm --prefix frontend run typecheck
npm --prefix frontend run build
node --test --experimental-strip-types frontend/tests/*.test.ts
```

| Verification Gate | Measured Result |
|---|---|
| TypeScript (`tsc --noEmit`) | **Passed** (`0` errors) |
| Production build (`tsc -b && vite build`) | **Passed** (`1,629` modules transformed cleanly; all `14` WebP files emitted under `frontend/dist/assets/vimas/`) |
| Frontend unit tests (`node --test`) | **`46` passed, `0` failed, `0` skipped** (including `5` dedicated tests in `frontend/tests/visualAssets.test.ts` validating disk presence, RIFF/WEBP headers, site-type mapping, unknown fallback, and reduced-motion guard) |
| Static CSS & asset hygiene audit | **`0`** undefined CSS variables, **`0`** missing static CSS classes, **`0`** base64 data-URI images in `frontend/src/`, **`0`** `window.confirm`/`alert`/`prompt` calls |
| Backend / API / DB impact | **Zero backend files, routes, enums, or Alembic migrations modified** |

### Remaining Limitations & Next Steps
1. **12 Pending Images (Quota Limit):** Prompts 14, 16, and 17–26 hit the image-generation model's `HTTP 429 RESOURCE_EXHAUSTED` quota ceiling (~5h reset window). Until regenerated, site configuration reuses the verified library files in `login/` and `scenarios/` by reference through `visualAssets.ts` without duplicating binaries.
2. **Interactive Browser QA:** Automated unit/build/disk checks are complete; live browser visual review of crossfade cadence, `prefers-reduced-motion` emulation, and all 28 themes can be run anytime with the Vite dev server (`http://127.0.0.1:5173`).
