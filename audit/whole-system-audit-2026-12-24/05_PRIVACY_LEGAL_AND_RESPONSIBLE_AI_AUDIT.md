# VIMAS Privacy, Legal & Responsible AI Audit

> **Legal Disclaimer & Audit Scope:** This document evaluates technical controls, data flows, and governance evidence against applicable privacy, surveillance, electronic-evidence, and responsible-AI frameworks. It does **not** constitute legal advice or compliance certification, and includes **no remediation recommendations**.

---

## 1. Personal & Sensitive Surveillance Data Inventory

Even where national statutes classify specific fields differently, VIMAS processes high-risk operational personal data across the following stores:

| Data Category | Exact Tables / Filesystem Locations | Sensitivity & Identification Risk | Observed Technical Privacy Controls | Observed Gaps |
|---|---|---|---|---|
| **Identifiable Scene Video & Snapshots** | `data/uploads/sources/` (520 MiB), `data/uploads/analysis_output/`, `data/snapshots/`, `data/recordings/`, `data/analysis/thumbnails/` | Captures faces, gait, clothing, visitors, staff behavior, property interiors | Local storage (no cloud upload of video) | **Unencrypted at rest**; **no privacy masking zones**; **`RETENTION_DAYS` unimplemented** (`PRV-002`, `PRV-003`); cross-user read bypass (`SEC-001`, `SEC-003`) |
| **Vehicle Registration Plates & Crop Images (ANPR)** | `vehicle_sightings` (210 rows), `vehicle_sighting_observations` (1,452 rows), `plate_watchlist_entries`, `data/evidence/vehicles/` (230 JPEGs: 210 `veh_*`, 20 `plt_*`), `events` (`title`, `explanation`, `metadata_json`) | Directly/indirectly identifies vehicle keepers and builds historical movement/presence logs | `vehicles.read_full` permission masking in REST sighting search & `/api/monitoring/context`; 90-day `expires_at` field | **4 independent `viewer` masking bypasses** (`PRV-001`); deletion of private job **declassifies sightings & crops** (`SEC-003`); startup-only pruner omits `full_frame_evidence_id` (`PRV-002`); unaudited views/downloads (`PRV-005`) |
| **Movement Trajectories, Occupancy & Dwell Records** | `detections` (48,785), `object_tracks` (596), `track_observations` (5,353), `events` (109), `camera_analytics_regions` | Tracks presence, entry/exit, dwell duration, and co-occurrence (staff/visitor monitoring risk) | Single-camera scope disclaimer in F08 | Never automatically pruned (`PRV-002`); cross-user leakage on `/api/events` & `/api/observations/*` (`SEC-002`, `SEC-003`) |
| **Operator & Staff Records / Investigation Notes** | `users`, `audit_logs` (497), `review_records` (3), `case_activities`, `incident_cases` | Staff identities, emails, navigation activity (`254` `navigation.viewed` logs), investigation notes | `require_admin` on `/api/security/*` | `viewer` sees all `case_activities` notes and `assignable_users` staff directory (`PRV-006`); audit logs mutable/hard-deletable (`PRV-005`) |
| **Browser/Host Network Metadata** | Outbound HTTP to `fonts.googleapis.com`, `fonts.gstatic.com`; Ultralytics `sync: true`; `openvino-telemetry`; GitHub/HuggingFace model caches | Exposes client/host IP and usage telemetry to third parties | None implemented | Directly contradicts "100% local on-premise / zero external URLs" claims (`PRV-004`) |

---

## 2. Surveillance & ANPR Privacy Control Failures

### 2.1 Four Complete Bypasses of `viewer` Plate Masking (`VIMAS-AUD-PRV-001`)
Although `core/permissions.py` restricts `vehicles.read_full` and `vehicles.export` to `admin`/`operator` and documentation asserts strict backend masking (`T *** ABC`) across REST, WebSocket, and exports, four independent server-side bypasses expose unmasked plates to `viewer` accounts:
1. **Raw Plate Crop JPEG Download:** `vehicles/service.py:451-452` returns `plate_crop_evidence_id` and `vehicle_crop_evidence_id` even when `can_read_full_plate=False`, and `GET /api/observations/evidence/{id}/content` (`observations.py:869-898`) checks only authentication (never `vehicles.read_full`), serving the raw plate JPEG directly.
2. **Global Unscoped WebSocket Broadcast:** `monitoring/manager.py:1148-1156,1212` broadcasts `detection.update` containing unmasked `plate_text` and `vehicle.watchlist_match` through `WebSocketHub.broadcast()` (`main.py:86`) to every connected socket, including `viewer`. Live narration masking exists only client-side (`liveContextualFeed.ts`).
3. **Annotated Live MJPEG Stream:** `overlay.py:648-680` renders unmasked `plate_text` directly into live JPEG frames served to `viewer` via `/api/monitoring/stream/{camera_id}` (`monitoring.py:182-232`).
4. **Watchlist F02 Events, F06 Search, F10 Cases & CSV Exports:** `vehicles/service.py:194-235` writes unmasked plates into `Event.title`, `Event.explanation`, and `Event.metadata_json["plate_compact"]`. `GET /api/events`, `GET /api/observations/events`, `POST /api/search/events`, `POST /api/search/export.csv` (requires only `current_user`, not `vehicles.export`), `GET /api/cases/{id}`, `GET /api/tracks/{id}`, and `contextual_feed.py` return those unmasked fields to `viewer`.

### 2.2 Broken Retention, Deletion & Declassification (`VIMAS-AUD-PRV-002`, `VIMAS-AUD-SEC-003`)
- `settings.retention_days` (`30`, `.env.example:21`, `config.py:53`) is **completely unread anywhere in the codebase**. Zero automated deletion exists for `data/uploads/` (currently 520 MiB), `data/snapshots/`, `data/recordings/`, `events`, `detections`, `object_tracks`, `evidence_assets`, or `video_analysis_jobs`.
- `prune_expired_vehicle_sightings()` and `prune_expired_security_logs()` execute only at backend startup (`main.py:151-170`) or manual API trigger — never on a background schedule. Reducing `vehicle_retention_days` in settings does not retroactively shorten frozen `expires_at` values on existing rows (`security_logs.py:40-43`); pruning omits `full_frame_evidence_id`, fails to check shared asset references, and swallows `OSError` leaving orphan disk files.
- Deleting a private `VideoAnalysisJob` sets `job_id = NULL` on `VehicleSighting`, `Event`, `Detection`, `ObjectTrack`, and `EvidenceAsset`, converting private data and plate crops into globally visible records (`VIMAS-AUD-SEC-003`).
- Zero privacy-masking / face-blurring / pixelation / DSAR redaction export tools exist anywhere in VIMAS.

### 2.3 External Network Egress & Unsuppressed Telemetry (`VIMAS-AUD-PRV-004`)
- `frontend/index.html:44-59` requests `https://fonts.googleapis.com` and `https://fonts.gstatic.com` on every browser load.
- Host `~/.config/Ultralytics/settings.json` has `"sync": true` (telemetry active) and `vimas-vehicle-ai` installs `openvino-telemetry 2026.5.1` without opt-out (`OPENVINO_TELEMETRY_ENABLED=0` never set) [SRC-026].
- `yolo.py:116-120` allows runtime downloads for unqualified weight names; `vehicle_worker.py:124-131` triggers live GitHub/model-hub fetches when `~/.cache/` is empty or when unvalidated `vehicle_ocr_model` is passed via `/api/analysis` (`analysis.py:740,900`).

### 2.4 Audit Trail & Case Privacy Weaknesses (`VIMAS-AUD-PRV-005`, `VIMAS-AUD-PRV-006`)
- `GET /api/vehicles/sightings/{id}`, `GET /api/vehicles/watchlist`, `GET /api/observations/evidence/{id}/content`, and unfiltered `POST /api/vehicles/sightings/search` create no vehicle-domain access audit records (`main.py:345` audits HTTP write methods only).
- `GET /api/security/logs` mutates the database by pruning expired audit logs during a `GET` request (`security.py:205,279`); `audit_logs` have no append-only DB protection or hash chaining; `POST /api/security/activity` allows unthrottled log flooding by `viewer`.
- F10 `CaseActivity` investigation notes and `assignable_users` staff rosters are readable by `viewer`, and unlinking a private event from a case declassifies all historical case notes (`PRV-006`).

---

## 3. Jurisdiction-Specific Legal & Regulatory Research Analysis

### 3.1 Primary Target Jurisdiction: United Republic of Tanzania
Tanzania is explicitly targeted in product docs (`presentatio_script.md:58,131`), Kiswahili localization, and Tanzanian license-plate parsing (`backend/app/services/vehicles/plates.py`).

| Legal Framework [Source] | Relevant Requirement (Paraphrased) | Observed VIMAS Evidence | Observed Gap / Legal Uncertainty |
|---|---|---|---|
| **Tanzania Personal Data Protection Act, 2022 (Act No. 11 of 2022)** & **Collection and Processing Regulations, 2023 (GN 449/2023)** / **PDPC Guidance** [SRC-012] | Organizational CCTV/ANPR processes personal data; institutions/businesses/offices/schools/hospitals must register with PDPC (RCMIS) as Data Controllers/Processors (residential-only private homeowners generally exempt); mandatory clear public surveillance signage; cameras must not capture public streets/neighbor property unlawfully; purpose limitation, security safeguards, and limited retention apply. | Zero PDPC registration guidance, zero privacy notice/signage templates, zero privacy-zone masking (to block neighboring property/streets), unimplemented media `RETENTION_DAYS` (`PRV-002`), unencrypted video/crop storage (`PRV-003`), `viewer` plate bypasses (`PRV-001`), cross-user data leaks (`SEC-001`..`003`), undisclosed external font/telemetry requests (`PRV-004`). | **Observed mismatch** against technical security, minimization, retention, and transparency prerequisites (`PRV-001`..`004`). **Legal uncertainty:** Exact statutory exemption/registration obligation depends on whether an installer is a residential homeowner vs institutional/commercial controller. |
| **Tanzania Electronic Transactions Act (Cap. 442 R.E. 2023) §18** & **Cybercrimes Act (Cap. 443 R.E. 2023)** & **Law of Evidence Act (Cap. 6)** [SRC-013] | Electronic/CCTV records are admissible (§18(1)), but evidentiary foundation and weight (§18(2)) depend on proving recording-system reliability, unbroken chain of custody, and integrity against tampering/manipulation. | 94.7% of live `evidence_assets` (392/414) have `sha256 IS NULL` (`DB-001`); zero SHA-256 verification on download; `pts`-to-`dts` fallback labeled `EXACT_PTS` (`DB-005`); mutable/deletable audit logs (`PRV-005`); `ON DELETE CASCADE` severs provenance (`DB-003`). | **Observed evidence-integrity gap** weakening reliability and chain-of-custody proof (`DB-001`, `DB-003`, `DB-005`). **Legal uncertainty:** Court admissibility vs evidentiary weight is determined case-by-case. |

### 3.2 Contemplated International Jurisdictions (EU/EEA & UK)
VIMAS documentation describes general deployment across homes, offices, institutions, and public facilities without territorial restriction; `fast-plate-ocr` targets 65 global (predominantly European/American/Asian) plate regions.

| Legal Framework [Source] | Relevant Requirement (Paraphrased) | Observed VIMAS Evidence | Observed Gap / Legal Uncertainty |
|---|---|---|---|
| **GDPR (Reg (EU) 2016/679)** & **EDPB Guidelines 3/2019** [SRC-014] | Video & ANPR plates are personal data (Art. 4(1)); documented per-camera lawful basis & specific purpose (Arts. 5–6); layered signage (Art. 13); short routine retention ("few days") with automated deletion; mandatory DPIA for large-scale public-area monitoring/ANPR (Art. 35); DSAR third-party face/plate redaction; strict ANPR access logging. | Zero Privacy Policy, DPIA, ROPA, or layered notice templates (`PRV-003`); no automated media retention (`PRV-002`); 90-day default ANPR retention with startup-only pruning; zero third-party face/plate redaction export; incomplete ANPR read audit trail (`PRV-005`); external Google Fonts egress (`PRV-004`). | **Observed mismatch** if deployed in EU/EEA (`PRV-001`..`005`). **Legal uncertainty:** Applies only when EU/EEA establishment or targeting triggers GDPR territorial scope (Art. 3). |
| **UK GDPR / DPA 2018** & **ICO Video Surveillance Guidance** [SRC-015] | Mirrors GDPR transparency, purpose limitation, minimization, automated deletion, DPIA, and ANPR access restriction controls. | Same gaps as above (`PRV-001`..`005`). | **Observed mismatch** if deployed in UK. **Legal uncertainty:** Territorial scope dependent. |
| **EU AI Act (Reg (EU) 2024/1689)** [SRC-015] | Art. 5 bans untargeted facial scraping, biometric categorization of sensitive traits, and workplace/school emotion recognition. High-risk AI systems require accuracy/robustness documentation, risk management, cybersecurity, and effective human oversight (Art. 14). | VIMAS does **not** perform facial recognition, biometric categorization, or emotion inference (no Art. 5 biometric-ban trigger observed). However, accuracy documentation is completely absent (`AI-003`–`005`), silent failures obscure AI errors (`AI-006`), and unreviewed AI alerts can be closed as confirmed action (`PRV-006`). | **Observed assurance gap** for high-risk safety/surveillance documentation and oversight (`AI-003`–`006`, `PRV-006`). **Legal uncertainty:** Exact risk-tier classification under Annex III depends on specific customer use case in the EU. |

---

## 4. Responsible AI & Human Oversight Audit [SRC-004, SRC-007]

| Responsible AI Dimension | Observed Behavior in VIMAS | Linked Finding(s) |
|---|---|---|
| **Distinguishing AI Proposals from Human-Confirmed Facts** | F02/F11 models separate `MODEL_PROPOSED` / `UNREVIEWED` from `HUMAN_VERIFIED`, **but** F10 `transition_case` allows resolving an `OPEN` case directly as `CONFIRMED_ACTION_TAKEN` even when every linked F02 event is `UNREVIEWED`, `UNCERTAIN`, or `HUMAN_REJECTED` (`cases/service.py:1043-1049`), and `append_human_review` marks `HUMAN_VERIFIED` on empty `new_state={}`. Live DB shows 108/109 events `proposed` and 210/210 vehicle sightings `UNREVIEWED`. | `VIMAS-AUD-PRV-006`, `VIMAS-AUD-FNC-012`, `VIMAS-AUD-INF-001` |
| **Error Visibility vs Silent Failure** | When Fire/Smoke ONNX fails during live monitoring, camera remains `online` with `last_error=None` (`manager.py:1132-1134`). When F11 stages fail, `vehicle_worker.py` still returns `ok: True` and `pipeline.py` ignores stage error keys (`pipeline.py:130-197`). Operators mistake crashed safety detectors for safe clear scenes. | `VIMAS-AUD-AI-006` |
| **Truthfulness of AI Attributes & Unsupported Claims** | VehicleDINO outputs predictions from arbitrary DETR query slot `0` (`AI-001`). Unlabeled ONNX models silently default to `{0: "fire", 1: "smoke"}` (`AI-007`). Cached fire boxes are re-injected on intermediate live frames where inference did not run (`PRF-003`). F06 & F08 capability notes contradict F11 (`FNC-008`, `FNC-010`). | `VIMAS-AUD-AI-001`, `VIMAS-AUD-AI-007`, `VIMAS-AUD-PRF-003` |
| **Human Correction & Watchlist Consistency** | Correcting or rejecting a false-positive plate sighting in F11 does not re-evaluate or reject the linked watchlist `Event` (`vehicles/service.py:798-840`); empty `verified_plate=""` silently reverts display to uncorrected OCR. | `VIMAS-AUD-AI-008` |
| **Identity Inference Boundaries** | VIMAS does not perform facial recognition or infer protected traits, and `docs/F11_VEHICLE_INTELLIGENCE_AND_ANPR.md` notes plates are not owner identity. However, raw unmasked plates are exposed to `viewer`s and overlapping traffic can attribute one vehicle's plate to an adjacent innocent vehicle (`pipeline.py:98`, `vehicle_worker.py:284`). | `VIMAS-AUD-PRV-001`, `VIMAS-AUD-AI-008` |
