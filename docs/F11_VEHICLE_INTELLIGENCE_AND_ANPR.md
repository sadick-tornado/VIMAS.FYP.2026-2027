# F11 — Vehicle Intelligence & Automatic Number Plate Recognition (ANPR)

VIMAS F11 introduces a modular, privacy-aware **Vehicle Intelligence & ANPR** pipeline integrated directly into **Video Analysis**, **Live Monitoring**, **F06 Bilingual Event Search**, **VIMAS Pro video overlays**, and the dedicated **Vehicles & ANPR** workspace.

---

## 1. Modular Computer-Vision Architecture

VIMAS deliberately separates vehicle detection, license plate localization/OCR, lightweight appearance classification, and experimental make/model identification into specialized, independently toggleable models running inside an isolated Python `3.12` worker (`~/.venvs/vimas-vehicle-ai`) so the main Python `3.15` backend and existing `yolo26n.pt` / `fire_smoke_yolo26n_fp32_640.onnx` weights remain untouched.

| Stage | Model / Package | License | Runtime | Measured i5-6300U CPU Smoke Latency | Default |
|---|---|---|---|---|---|
| **1. Vehicle Detection & Tracking** | Existing `yolo26n.pt` + VIMAS Tracker | — | Python 3.12 YOLO worker | Existing baseline | On |
| **2a. Plate Detection** | FastALPR `yolo-v9-t-384-license-plate-end2end` | MIT | ONNX Runtime CPU | Combined below | On |
| **2b. Plate OCR (Default)** | FastPlateOCR `cct-s-v2-global-model` | MIT | ONNX Runtime CPU | **131.44 ms / crop** | **Default** |
| **2c. Plate OCR (Fast CPU)** | FastPlateOCR `cct-xs-v2-global-model` | MIT | ONNX Runtime CPU | **94.65 ms / crop** | Selectable |
| **3. Vehicle Colour & Body Type** | OpenVINO `vehicle-attributes-recognition-barrier-0039` | Apache 2.0 | OpenVINO `2026.5.1` CPU | **4.43 ms / crop** | On (`>= 72 px` crop width) |
| **4. Make & Model (Experimental)** | `wms2537/VehicleDINO` (`vehicledino_dinov2_int8.onnx`, 138.8 MiB) | Apache 2.0 | ONNX Runtime CPU | **7,775.55 ms / crop** | Toggleable (off by default to protect dual-core CPU) |

> **Local Accuracy Boundary:** Published FastPlateOCR global accuracy and VehicleDINO CompCars accuracy do **not** prove accuracy on real Tanzanian plates or local vehicles. Operators must benchmark real Tanzanian vehicle imagery before relying on automated readings. All sightings therefore start as `MODEL_PROPOSED` / `Awaiting Human Verification`.

---

## 2. Provisioning & Reproducible Setup

Provision or re-verify the isolated Python `3.12` worker and pretrained weights:

```bash
/usr/bin/python3.12 -m venv ~/.venvs/vimas-vehicle-ai
~/.venvs/vimas-vehicle-ai/bin/pip install "fast-alpr[onnx]" openvino opencv-python-headless huggingface-hub
~/.venvs/vimas-vehicle-ai/bin/python scripts/ai/setup_vehicle_intelligence.py
```

Weights and SHA-256 digests are recorded in `models/weights/vehicle_intelligence/manifest.json`. Existing `models/weights/yolo26n.pt` and `models/weights/fire_smoke_yolo26n_fp32_640.onnx` are never modified.

---

## 3. Tanzanian Plate Format Validation & Multi-Frame Track Consensus

Implemented in `backend/app/services/vehicles/plates.py` and `consensus.py`:

- **Non-Destructive Policy:** Raw OCR output (`raw_ocr_text`) is stored verbatim and **never silently mutated** (e.g., never silently replacing `O↔0` or `I↔1`).
- **Tanzanian Road Traffic Series Classification:**
  - `TZ_ORDINARY`: `T 101 AAA` through `T 999 ZZZ` excluding letters `I` and `O`.
  - `TZ_ORDINARY_SUSPECT`: Matches `T ### AAA` structure but contains excluded `I`/`O` or numeric `< 101` — emits an explicit human-verification warning while preserving raw OCR.
  - `TZ_MOTORCYCLE`: `MC 101 AAA` – `MC 999 ZZZ`.
  - `TZ_GOVERNMENT`: `DFPA`, `DFP`, `STK`, `STJ`, `STL`, `STM`, `SU`, `SM`, `PT`, `JW`.
  - `TZ_DIPLOMATIC`: `T ## CD ##`, `T ## CC ##`, `CD ####`.
  - `TZ_ZANZIBAR`: `Z ### AB` / `Z #### AB`.
  - `GENERIC_INTERNATIONAL` / `UNRECOGNIZED_FORMAT` / `NO_PLATE_READ`.
- **Track Consensus Voting:** Sampled frames belonging to one source-scoped vehicle track are aggregated via `confidence × Laplacian sharpness × format-validity` weighting, preserving Top-5 alternative candidates (`plate_candidates_json`) and up to 16 sharpest frame observations (`vehicle_sighting_observations`).

---

## 4. Database Schema, Privacy, RBAC & Retention

- **Alembic Migration:** `0013_f11_vehicle_intelligence_anpr.py` (`revision = c41b9e2d8a73`, `down_revision = a93d4e7c2b15`) adds `vehicle_sightings`, `vehicle_sighting_observations`, `vehicle_sighting_reviews`, and `plate_watchlist_entries`.
- **Role-Based Access Control (`backend/app/core/permissions.py`):**
  - `admin` & `operator`: `vehicles.read_full`, `vehicles.review`, `vehicles.export`, `vehicles.watchlist.manage` (all searches, reviews, exports, and watchlist changes are audited in `audit_logs`).
  - `viewer`: Read-only access with masked registration plates (e.g., `T *** ABC`), no full-plate search (`403`), no export (`403`), and no review/watchlist mutations.
- **Retention:** Configurable `vehicle_retention_days` (default `90` days, range `7–365`) in Settings; expired sightings and their on-disk evidence crops under `data/evidence/vehicles/` are automatically pruned at startup and via `POST /api/vehicles/retention/prune`.
- **Identity Disclaimer:** Every API response and UI workspace discloses that a recognized registration plate is **not** proof of a vehicle owner's identity.

---

## 5. Bilingual Search (F06) & Watchlist Alerts

- **Bilingual EN/SW Search (`POST /api/search/parse` & `POST /api/search/events`):** Supports English (`"Show license plate T 123 ABC at Site A"`, `"white Toyota truck yesterday"`) and Kiswahili (`"Tafuta gari jeupe lenye namba T 123 ABC leo"`), while keeping unsupported personal-attribute refusals (clothing, facial identity, demographics, physical speed) strictly enforced.
- **Operator Plate Watchlist (`/api/vehicles/watchlist`):** Supports `AUTHORIZED`, `VISITOR`, and `ATTENTION_ALERT` entries with optional site scope. Matches emit explainable F02 candidate events (`event_type = "vehicle_watchlist_match"`, `provenance_status = "MODEL_PROPOSED"`) linked to the track and crop evidence — requiring human verification, never automated enforcement.
