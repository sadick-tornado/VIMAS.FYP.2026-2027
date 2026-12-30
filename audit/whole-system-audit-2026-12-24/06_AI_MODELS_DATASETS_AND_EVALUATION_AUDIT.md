# VIMAS AI Models, Datasets & Evaluation Validity Audit

> **Scope Note:** Every AI model, runtime worker, dataset artefact, training/evaluation script, and Colab notebook present in the repository and host filesystem was inspected directly. Loading a model is not treated as proof of accurate output. No remediation advice is included.

---

## 1. Complete Actual Model Inventory

| Model & Role | On-Disk Path & Verified SHA-256 | Format, Size & Signatures | Runtime & Venv | License & Upstream Provenance | Runtime Download & Telemetry |
|---|---|---|---|---|---|
| **YOLO26 nano** (`general` — 80 COCO classes; upstream vehicle detector for F11) | `models/weights/yolo26n.pt` (`5.3 MiB`)<br>`9b09cc8bf347f0fc8a5f7657480587f25db09b34bf33b0652110fb03a8ad4fef` | PyTorch `.pt` (pickle), dynamic `imgsz=640`, FP32 | `pt_worker.py` via `/home/sadickgalole/.venvs/vimas-yolo-cpu/bin/python` (`3.12.16`, `torch 2.7.1+cpu`, `ultralytics 8.4.225`) | **AGPL-3.0** (Ultralytics) [SRC-020]; COCO dataset terms | Unqualified names bypass local-file check (`yolo.py:118-120`); host `~/.config/Ultralytics/settings.json` has `"sync": true` (`PRV-004`) |
| **Fire/Smoke YOLO26n ONNX** (`fire_smoke` — `{0: "fire", 1: "smoke"}`) | `models/weights/fire_smoke_yolo26n_fp32_640.onnx` (`9.4 MiB`)<br>`b9c6421f5666ce9f1664dc1d304f47d3be859552df87332226b99baa9deeffa9` | Static FP32 ONNX; input `[1,3,640,640]` RGB; output `output0 [1,6,8400]` (`end2end=False`) | `onnx_worker.py` via `/home/sadickgalole/.venvs/vimas-phase5e-bench/bin/python` (`3.12.16`, `onnxruntime 1.32.0`, CPU) | Embedded ONNX metadata declares **`AGPL-3.0 License`** [SRC-020]; trained on D-Fire (includes non-CC0 `PublicDataset*` HPWREN/FIgLib/FESB/FireNet subsets) | Local file only in `onnx_worker.py` |
| **FastALPR Plate Detector** (`yolo-v9-t-384-license-plate-end2end`) | `~/.cache/open-image-models/yolo-v9-t-384-license-plate-end2end/yolo-v9-t-384-license-plates-end2end.onnx` (`7.4 MiB`, **outside** `models/weights/`) | ONNX end-to-end (`384` input) | `vehicle_worker.py` via `/home/sadickgalole/.venvs/vimas-vehicle-ai/bin/python` (`3.12.16`, `fast-alpr 0.4.0`, `open-image-models 0.6.0`, `onnxruntime 1.32.0`) | Package MIT [SRC-027]; weights fetched from GitHub releases without expected SHA-256 verification; upstream YOLOv9 (GPL-3.0) & training dataset licenses unaudited | **Downloads at runtime** via `urllib.request` if `~/.cache/open-image-models` absent (`vehicle_worker.py:124-131`) |
| **FastPlateOCR Default** (`cct-s-v2-global-model`) & **Fast CPU** (`cct-xs-v2-global-model`) | `~/.cache/fast-plate-ocr/<model>/*.onnx` (`5.0 MiB` / `3.2 MiB`, **outside** `models/weights/`) | ONNX; `64×128` RGB (`keep_aspect_ratio=false`), `max_plate_slots=10`, 37-char Latin/digit alphabet | Same `vehicle_worker.py` (`fast-plate-ocr 1.1.0`, `onnxruntime 1.32.0`) | Package MIT [SRC-027]; trained on **65 non-African `plate_regions` (0 African countries)** | **Downloads at runtime** if cache missing or unvalidated `vehicle_ocr_model` supplied (`analysis.py:740,900`) |
| **OpenVINO Vehicle Attributes** (`vehicle-attributes-recognition-barrier-0039`) | `models/weights/vehicle_intelligence/openvino_vehicle_attributes/*.{xml,bin}` (`34 KiB` + `2.4 MiB`)<br>XML: `235ecf95...4de2853b`<br>BIN: `25059253...f74896da` | OpenVINO IR FP32; input `[1,3,72,72]` BGR `0..255`; outputs `type [1,4,1,1]` (`car,bus,truck,van`), `color [1,7,1,1]` (`white,gray,yellow,red,green,blue,black`) | Same `vehicle_worker.py` (`openvino 2026.5.1`, CPU plugin) | Apache-2.0 (Intel Open Model Zoo) [SRC-026]; downloaded in `setup_vehicle_intelligence.py` without pinned SHA-256 check | Local IR files at runtime; **`openvino-telemetry 2026.5.1` installed and not disabled** (`PRV-004`) |
| **VehicleDINO INT8 ONNX** (`vehicledino_dinov2_int8.onnx`) | `models/weights/vehicle_intelligence/vehicledino/vehicledino_dinov2_int8.onnx` (`139 MiB`)<br>`c8ad401d...614467870c` | INT8 ONNX DINOv2+RT-DETR (`[B,3,560,560]` RGB); 300 queries (`det_classes`, `det_boxes`, `vehicle_types[8]`, `makes[164]`, `models[2005]`, `reid_embeds`, `ocr_logits`) | Same `vehicle_worker.py` (`onnxruntime 1.32.0`, CPU); off by default (`vehicle_make_model_enabled=False`) | Repo `wms2537/VehicleDINO` Apache-2.0 [SRC-028]; trained on **CompCars** (academic/non-commercial lineage); fetched without commit `revision` pin or expected SHA-256 | Local ONNX once fetched; `.cache/huggingface/` lock/metadata files left inside `models/weights/` |

---

## 2. Inference Correctness & Model Engineering Defects

### 2.1 VehicleDINO Reads Arbitrary DETR Query Slot `0` (`VIMAS-AUD-AI-001`)
`vehicledino_dinov2_int8.onnx` is a full-scene RT-DETR detector emitting 300 object queries (`det_classes [B,300,5]`, `det_boxes [B,300,4]`, `makes [B,300,164]`, `models [B,300,2005]`) [SRC-028]. In `backend/app/services/ai/vehicle_worker.py:356-415`:
- `det_classes` and `det_boxes` are **completely ignored**.
- `makes`, `models`, and `vehicle_types` unconditionally index `arr[0, 0]` (arbitrary DETR query slot 0) rather than selecting the highest-confidence detected vehicle query.
- `cv2.resize(crop_bgr, (560, 560))` non-uniformly stretches tight vehicle crops into a full-scene detector, and literal `"Unknown"` label entries in `vehicledino_makes.json` / `vehicledino_models.json` are not filtered to `None`.
- On this CPU (`manifest.json:150`), each invocation consumes **7,775.55 ms** (~7.8 seconds) to return arbitrary query-0 predictions.

### 2.2 Silent Failure Masquerading as "No Detection" (`VIMAS-AUD-AI-006`)
- In live monitoring (`monitoring/manager.py:445-456`), `FireSmokeDetector.load()` exceptions are swallowed when a general model exists, silently starting monitoring without hazard detection.
- During frame inference (`manager.py:998-1020,1132-1134`), if `fire_detector.predict_frame()` raises an exception, `fire_tracked` stays `[]` while `any_ok = general_ok or fire_ok` evaluates `True`, keeping `pipeline.status = "online"` and `pipeline.last_error = None` while reporting zero fire/smoke detections.
- In `VehiclePipelineRuntime` (`vehicle_worker.py:90-105,298,344,415,488`), stage load/inference failures return `ok: True` with `plate_error`/`attributes_error`/`make_model_error` fields that `vehicles/pipeline.py:130-197` never checks, and `enrich_frame_vehicles()` returns `{"vehicles_processed": 0, "plates_read": 0}` on worker failure (`pipeline.py:121-124`).

### 2.3 Preprocessing, Postprocessing & Runtime Wiring Flaws (`VIMAS-AUD-AI-007`, `VIMAS-AUD-AI-008`, `VIMAS-AUD-SEC-005`)
- **Silent Fire/Smoke Class Fallback (`onnx_worker.py:345-357`):** ONNX models lacking `custom_metadata_map['names']` with shape `[1,6,A]` OR any shape outside `[1,5..256,A]` (including arbitrary multi-class end-to-end `[1,300,6]` models) silently default to `{0: "fire", 1: "smoke"}`.
- **ONNX Postprocessing Edge Cases (`onnx_worker.py:216-235`):** Layout A truncates `[:max_det]` before confidence sorting and before `allowed_classes` filtering; Layout B uses single-label `argmax`.
- **Hardcoded CPU in `pt_worker.py:194`:** Ignores `device` configured in `YOLODetectionModel.load()`.
- **Lossy JPEG Recompression (`vehicle_runtime.py:283-294`):** Vehicle crops are compressed as JPEG (quality 92) and base64-encoded before plate detection and `64×128` OCR, degrading small-plate legibility.
- **Inert `make_model_enabled` Runtime Wiring (`vehicle_runtime.py:272-279`, `manager.py:173-195`):** Enabling make/model per-job or in live monitoring never restarts `vehicle_intelligence_session` to load `dino_sess`; changing `vehicle_ocr_model` in one offline job resets the shared global worker used by live monitoring.
- **Unsafe Pickle Deserialization (`SEC-005`):** `.pt` weights deserialize via `torch.load(..., weights_only=False)` *before* `expected_sha256` verification.
- **Overlapping-Traffic Misassociation & Plate Validation (`AI-008`):** Tight zero-margin vehicle cropping (`pipeline.py:98`) without cross-vehicle deduplication assigns one plate to adjacent overlapping vehicles; missing `track_id` creates per-frame duplicate sightings; Tanzanian plate regex (`plates.py:21-40,109-231`) contains dead buggy regex `_TZ_ORDINARY_STRICT_RE` and omits Zanzibar `SMZ`/forces, In-Transit `IT`, non-`T` diplomatic (`CD`/`UN`/`CMD`), `EAC`, dealer, and neighboring EAC country plates (Kenya/Uganda/Rwanda/Zambia/Malawi/DRC).

---

## 3. Dataset & Evaluation Validity Audit [SRC-004, SRC-007]

### 3.1 D-Fire Dataset Split Collapse & Incomplete Leakage Control (`VIMAS-AUD-AI-002`)
Direct inspection of `/home/sadickgalole/datasets/dfire_grouped/leakage_remediation_report.json`, `/home/sadickgalole/datasets/dfire_prepared/preparation_metadata.json`, and `scripts/ai/remediate_dfire_leakage.py` confirms:

| Split | `fire_only` Images | Negative Images / Total | Negative Share | Assurance Consequence |
|---|---:|---:|---:|---|
| **`train`** | **1,158** (99.5%) | 4,716 / 13,227 | 35.7% | Largest chained component (`1,119` images) assigned greedily to `train` (`line 221`) |
| **`val`** | **0** (0.0%) | 2,389 / 3,589 | **66.6%** | **Early stopping (epoch 82) & 32-image parity check NEVER evaluated standalone fire without smoke** |
| **`test`** | **6** (0.5%) | 2,733 / 4,711 | **58.0%** | **Statistically incapable of measuring standalone `fire_only` recall/precision (`n = 6`)** |

Additional dataset weaknesses:
- `hard_negatives_added: 0` in `preparation_metadata.json` (zero added steam, fog, dust, headlight glare, or welding confounders).
- `remediate_dfire_leakage.py:176` groups only **exact** 64-bit dHash matches (Hamming distance `0`, missing near-duplicates at distance 1–8), and `parse_prefix_and_index` (`line 72`) matches only `^([A-Za-z]+)(\d+)$` with gap `<= 2`, leaving non-contiguous or underscore-delimited frames from the same camera ungrouped across splits.

### 3.2 Zero Reproducible Training, Evaluation, Parity, Temporal or ANPR Accuracy Evidence (`VIMAS-AUD-AI-003`, `AI-004`, `AI-005`)
1. **Colab Notebooks & Phase 5B/5C/5D (`AI-003`):** All 3 notebooks (`colab_fire_smoke_training.ipynb`, `colab_fire_smoke_evaluation.ipynb`, `colab_fire_smoke_export.ipynb`) have **0 executed cells and 0 saved outputs**. Zero `results.csv`, zero `evaluation_summary.json` (no mAP50, mAP50-95, Precision, Recall, F1, or confusion matrix), and zero `prediction_parity.json` (`60/60`) exist on disk or in Git. Documentation directly contradicts itself (`FIRE_SMOKE_EVALUATION.md:97` and `FIRE_SMOKE_EXPORT.md:116` still say Colab execution is pending while `07-yolo-model-management.md:14-15` claims epoch 82 and `60/60` parity).
2. **Phase 5F Temporal Video Validation (`AI-004`):** `/home/sadickgalole/datasets/vimas_fire_smoke_videos/manifests/` is **empty (0 files)**, `test/` is **empty (0 videos)**, `calibration/{negative,hard_negative,smoke}/` are **empty**, and `/home/sadickgalole/vimas-benchmarks/phase5f/` **does not exist**. The 4 files in `calibration/fire/` are non-surveillance YouTube aesthetic fireplace/particle stock clips. The claimed `87/87` validation is strictly FFprobe/OpenCV decode compatibility — zero `FA/hr` or temporal detection latency metrics exist.
3. **F11 Vehicle / ANPR Evaluation (`AI-005`):** Zero labelled evaluation datasets or accuracy metrics (CER, WER, exact plate accuracy, colour/type/make/model confusion matrices) exist for Tanzanian vehicles. `setup_vehicle_intelligence.py:194-224` benchmarks timing on a single synthetic OpenCV rectangle (`"T 123 ABC"`) without asserting OCR correctness. FastPlateOCR's `cct_s_v2_global_plate_config.yaml` lists 65 `plate_regions` with **0 African countries** and stretches crops to single-line `64×128` (`keep_aspect_ratio: false`), structurally mismatched to Tanzanian two-line rear/commercial/motorcycle plates. Live PostgreSQL contains 210 `vehicle_sightings`: 190 yielded no plate, 20 yielded a plate (14 format-valid, 6 format-invalid), and **0 have been human-reviewed**.

---

## 4. Measured vs Unmeasured AI Resource Footprint (`VIMAS-AUD-PRF-001`, `PRF-006`)

| Component | Measured Single-Model Timing (i5-6300U CPU) | Source | Contention & Unmeasured Gaps |
|---|---|---|---|
| `fire_smoke_yolo26n_fp32_640.onnx` (standalone ORT, 2 threads) | `92.82 ms` mean, `125.95 ms` P95 (`10.77 img/s`), `~855 MiB` RSS, `58.9%` CPU | External `/home/sadickgalole/vimas-benchmarks/phase5e/run_20261206_041414/benchmark_report.md` | Standalone Tier 1/2 only (skipped Tier 3 `FireSmokeDetector`); duplicated across live & analysis workers (`~1.7 GiB` RSS) |
| `fast_alpr` (`cct-s-v2-global-model` / `cct-xs`) | `131.44 ms` / `94.65 ms` per vehicle crop | `models/weights/vehicle_intelligence/manifest.json:146-147` | Executed synchronously inside camera loop under 1 global `RLock` (`~657 ms` for 5 vehicles) |
| OpenVINO `barrier-0039` attributes | `4.43 ms` per crop | `manifest.json:148` | Ignores `--intra-threads` (`vehicle_worker.py:165-167`), spawning threads across all 4 logical cores |
| `vehicledino_dinov2_int8.onnx` | **`7,775.55 ms`** per crop | `manifest.json:149` | 5 vehicles block live loop & global lock for **~38.9 seconds** |
| Combined multi-model (`yolo26n.pt` + `fire_smoke` + `F11`) & multi-camera | **Not measured** | `scripts/ai/benchmark_detection.py:137-138` also omits child worker CPU/RSS | Complete absence of realistic concurrent workload or thermal soak telemetry (`PRF-006`) |
