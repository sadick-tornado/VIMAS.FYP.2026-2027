# Bilingual English (`EN`) & Kiswahili (`SW`) Localization and Swahili Event Search

VIMAS provides full, instant bilingual support across **English (`en`)** and **Kiswahili (`sw`)**—spanning the isolated Login/Register portal, every workspace screen, modal dialogs, humanized error toasts, the integrated Help Center (`Help?` guides and `Help!` troubleshooting playbooks), and **backend F06 natural-language event search**.

---

## 1. Visible Language Switcher Locations

Operators can switch languages in **1 click** without reloading the page or losing unsaved navigation state:

1. **Login / Register Portal (`Auth.tsx`):** Fixed top-right utility bar (`🌐 EN | SW`) right beside the theme picker so first-time and returning users can choose English or Kiswahili before signing in.
2. **Primary Topbar (`ui.tsx`):** Persistent `🌐 EN | SW` pill mounted directly in the workspace header across all 22 views.
3. **Account Preferences (`Settings.tsx`):** Explicit language selector alongside Theme, Text Size, High-Contrast Boost, and Audio Feedback controls.
4. **Command Palette (`Ctrl+K`, `CommandPalette.tsx`):** Instant keyboard-accessible language toggle action (`Switch Language (EN / SW)`).

Language selection persists in `localStorage` (`vimas_language`) and is hydrated pre-paint in `index.html` and `main.tsx` so even the initial boot splash displays in Kiswahili when `sw` is saved (`<html lang="en|sw">`).

```mermaid
flowchart LR
  SW["Language Switcher (EN | SW)"] --> LS["localStorage (vimas_language)"]
  LS --> BOOT["index.html Pre-Paint Boot Splash"]
  LS --> PROV["I18nProvider (690 Exact Phrases + Dynamic Patterns)"]
  LS --> API["api.ts (Accept-Language: sw | en)"]
  API --> F06["F06 Natural-Language Event Search & Analysis Wall Query"]
```

---

## 2. Frontend Localization Architecture

| File | Responsibility |
|---|---|
| [`frontend/src/services/i18n.ts`](../frontend/src/services/i18n.ts) | Defines `Locale` (`"en" \| "sw"`), locale normalization, exact dictionary (`SW_EXACT_MAP`, `690` entries covering all views, Multi-Video Walls, Drag-and-Drop, Contextual Video Overlay, Play/Pause, and ANPR), dynamic parameterized phrase matchers (`SW_DYNAMIC_PATTERNS`), and `translateText()`. |
| [`frontend/src/components/I18nProvider.tsx`](../frontend/src/components/I18nProvider.tsx) | React context (`useI18n()`) plus a reversible `WeakMap`-backed DOM `MutationObserver` that translates text nodes and accessible attributes (`placeholder`, `title`, `aria-label`) across all screens and modal portals, restoring exact original English strings cleanly when toggling back to `EN`. |
| [`frontend/src/components/LanguageSwitcher.tsx`](../frontend/src/components/LanguageSwitcher.tsx) | Compact accessible `🌐 EN | SW` pill with clear active styling and `aria-pressed` semantics across all 28 themes. |
| [`frontend/src/services/errorMessages.ts`](../frontend/src/services/errorMessages.ts) | `humanizeError()` generates calm, actionable Kiswahili guidance and links directly to localized `Help!` recovery playbooks when `language === "sw"`. |
| [`frontend/src/services/helpTopics.ts`](../frontend/src/services/helpTopics.ts) | All **12 `Help?` operational guides** and **6 `Help!` troubleshooting playbooks** localized into natural Kiswahili and rendered inside [`HelpDrawer.tsx`](../frontend/src/components/HelpDrawer.tsx). |
| [`frontend/src/services/api.ts`](../frontend/src/services/api.ts) | Automatically attaches `Accept-Language: sw` or `Accept-Language: en` on every backend HTTP request. |

---

## 3. Backend Swahili Natural-Language Event Search (F06)

The deterministic F06 search parser in [`backend/app/services/search/parser.py`](../backend/app/services/search/parser.py) and [`backend/app/api/routes/search.py`](../backend/app/api/routes/search.py) parses **both English and Kiswahili queries** (as well as mixed EN/SW phrasing) into the exact same validated Pydantic `SearchFilterSpec`:

- **Language Resolution:** `POST /api/search/parse` and `POST /api/search/events` respect either the explicit `language` body field (`"en"` / `"sw"`) or the HTTP `Accept-Language` header, and `GET /api/search/meta` returns both `supported_nl_examples` (English) and `supported_nl_examples_sw` (Kiswahili).
- **Supported Kiswahili Vocabulary:**
  - **Objects & Hazards:** `moto` (`fire`), `moshi` (`smoke`), `mtu` / `watu` (`person`), `gari` / `magari` (`vehicle`), `baiskeli`, `pikipiki`, `lori`, `basi`, `mbwa`, `paka`, `begi`, `mkoba`
  - **Event Types & Spatial Actions:** `kuingia` / `aliyeingia` / `wanaoingia` (zone entry), `kutoka` / `aliyeondoka` (zone exit), `kuvuka mstari` / `alivuka mstari` (line crossing), `kukaa muda mrefu` / `kubaki` (dwell), `idadi ya vitu` (occupancy)
  - **Severity & Review States:** `hatari` / `muhimu sana` (`critical`), `juu` (`high`), `wastani` (`medium`), `chini` (`low`), `hajakaguliwa` / `hayajakaguliwa` (`UNREVIEWED`), `yamethibitishwa` / `imethibitishwa` (`HUMAN_VERIFIED`), `yamekataliwa` (`HUMAN_REJECTED`)
  - **Relative & Calendar Dates:** `leo` (`today`), `jana` (`yesterday`), `asubuhi hii` / `leo asubuhi` (`this morning`), `siku saba zilizopita` / `wiki iliyopita` (`last 7 days`), `mwezi huu` (`this month`), Swahili month names (`Januari`–`Desemba`), and `kati ya HH:MM na HH:MM`
  - **Entity Phrases:** `kamera za <site/area>`, `kamera <n>`, `eneo la <zone>`, `tovuti ya <site>`
- **Localized Safety & Clarification Guards:**
  - Vague time terms (e.g., `"hivi karibuni"` / `"recently"`) return a clear Kiswahili clarification prompt instead of silently widening the search window.
  - Unsupported biometric/attribute queries (e.g., `"shati nyekundu"`, `"uso"`, `"umri"`, `"jinsia"`) and SQL-like injection attempts are explicitly refused in Kiswahili with zero unsafe execution.

### Example Swahili Queries

```text
Onyesha matukio ya moshi kutoka kamera za ghala jana
Tafuta watu wanaoingia eneo lililozuiliwa asubuhi hii
Onyesha matukio ambapo gari lilivuka mstari wa lango la kaskazini
Tafuta matukio ya moto ambayo hayajakaguliwa kutoka Kamera 3 siku saba zilizopita
```

---

## 4. Automated Verification

Both backend and frontend bilingual behavior are covered by automated regression suites:

```bash
# Backend F06 + Swahili NLP parser & API tests
.venv/bin/pytest backend/tests/test_f06_event_search.py backend/tests/test_swahili_search_parser.py -q

# Frontend bilingual i18n, humanized errors & localized Help Center tests
node --test --experimental-strip-types frontend/tests/i18n.test.ts
```

- Verified backend search tests: **`7 passed, 0 failed`** (`test_f06_event_search.py` + `test_swahili_search_parser.py`).
- Verified frontend `i18n.test.ts`: **`4 passed, 0 failed`** (part of the **`86 passed`** frontend unit suite, alongside Kiswahili localization assertions in `analysisWallLayout.test.ts`, `seamlessWallLayout.test.ts`, `contextualOverlay.test.ts`, `liveContextualFeed.test.ts`, `wallDragDrop.test.ts`, `vehicleHelpers.test.ts`, and `bulkImportHelpers.test.ts`).

---

## 5. Adding Future Languages

To add another language (e.g., French or Arabic):
1. Add the locale code to `AppLanguage` and `SUPPORTED_LANGUAGES` in `frontend/src/services/i18n.ts` and supply its exact/regex maps.
2. Add localized error strings in `errorMessages.ts` and localized `Help?` / `Help!` articles in `helpTopics.ts`.
3. Add matching deterministic synonyms and refusal/clarification templates in `backend/app/services/search/parser.py`, plus dedicated pytest cases.
