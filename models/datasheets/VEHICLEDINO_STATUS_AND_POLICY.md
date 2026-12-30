# VehicleDINO INT8 ONNX — Technical Status, Postprocessing Specification & Deployment Policy

**Audit Finding Reference:** `VIMAS-AUD-AI-001` (Phase 3 AI/CV) · Cross-references `VIMAS-AUD-DST-003` (CompCars non-commercial lineage), `VIMAS-AUD-AI-005` (Tanzanian vehicle/ANPR validation)  
**Model Artifact:** `models/weights/vehicle_intelligence/vehicledino/vehicledino_dinov2_int8.onnx` (`145,542,519` bytes; verified on-disk SHA-256 `c8ad401d0fe1f319ab59a12ad0033ac932741823dc732ab461c73d614467870c` matching `models/manifest.lock.json` and `models/weights/vehicle_intelligence/manifest.json`)  
**Upstream Repository:** `wms2537/VehicleDINO` (Hugging Face, code/weights marked Apache-2.0; fine-grained make/model head trained on CompCars IDs — non-commercial dataset lineage subject to Phase 9 legal review under `VIMAS-AUD-DST-003`)  
**Default Deployment Status:** **DISABLED BY DEFAULT (`ENABLE_EXPERIMENTAL_VEHICLEDINO=false`)**

---

## 1. Verified ONNX Input/Output Contract

Directly verified against `vehicledino_dinov2_int8.onnx` in `~/.venvs/vimas-vehicle-ai` (`onnxruntime` CPUExecutionProvider):

| Tensor | Direction | Symbolic Shape | Runtime Shape (Single Crop) | Semantics |
|---|---|---|---|---|
| `images` | Input | `['batch_size', 3, 560, 560]` | `(1, 3, 560, 560)` float32 | RGB ImageNet-normalized (`mean=[0.485,0.456,0.406]`, `std=[0.229,0.224,0.225]`) |
| `det_classes` | Output | `['batch_size', 300, 5]` | `(1, 300, 5)` float32 | Raw pre-sigmoid RT-DETR logits over 5 vehicle classes (`car`, `suv`, `truck`, `bus`, `van`) |
| `det_boxes` | Output | `['batch_size', 300, 4]` | `(1, 300, 4)` float32 | Normalized `[cx, cy, w, h]` in `[0, 1]` for all 300 queries |
| `vehicle_types` | Output | `['batch_size', 'Addvehicle_types_dim_1', 8]` | `(1, 1, 8)` float32 | Vehicle type classification logits (`car`, `suv`, `truck`, `bus`, `van`, `pickup`, `mpv`, `other`) |
| `makes` | Output | `['batch_size', 'Addvehicle_types_dim_1', 164]` | `(1, 1, 164)` float32 | Make logits aligned with CompCars numeric IDs (`vehicledino_makes.json`, index `0 = "Unknown"`) |
| `models` | Output | `['batch_size', 'Addmodels_dim_1', 2005]` | `(1, 1, 2005)` float32 | Model logits aligned with CompCars numeric IDs (`vehicledino_models.json`: `1,716` named + **`289` `"Unknown"` slots**) |
| `reid_embeds` | Output | `['batch_size', dim1, dim2]` | `(1, 1, 256)` float32 | L2-normalized vehicle Re-ID embedding (unused by VIMAS) |
| `ocr_logits` | Output | `['batch_size', dim1, dim2, 37]` | `(1, 300, 8, 37)` float32 | Experimental plate OCR logits (never used; VIMAS uses FastALPR + FastPlateOCR) |

---

## 2. Postprocessing Defects Remediated (`VIMAS-AUD-AI-001`)

Implemented in `backend/app/services/ai/vehicledino_postprocess.py`, `backend/app/services/ai/vehicle_worker.py`, and `backend/app/services/ai/vehicle_runtime.py`:

1. **Aspect-Ratio-Preserving Padded Letterbox (`prepare_vehicledino_letterbox`):**
   - Replaces non-uniform `cv2.resize(crop_bgr, (560, 560))` distortion with uniform scaling centered on a neutral-gray (`RGB 114`) `(560, 560)` canvas with `25%` context padding (`DEFAULT_CONTEXT_PAD_RATIO=0.25`).
   - Returns exact normalized `expected_box_xyxy` coordinates of the placed vehicle crop for detection-to-target IoU disambiguation.
2. **RT-DETR Detection Gate & Query Selection (`decode_vehicledino_outputs`):**
   - Applies numerically stable `sigmoid(det_classes[0])` across all 300 queries and requires at least one detection with score `>= 0.35` (`DEFAULT_DET_CONF_THRESHOLD`) and target-crop IoU `>= 0.10` (`DEFAULT_MIN_TARGET_IOU`).
   - On empty/non-vehicle frames (measured max sigmoid on blank frame: `0.1548`), VehicleDINO now cleanly **abstains** (`abstained=True`, `vehicle_make=None`, `vehicle_model=None`) instead of running softmax over background logits (`[-11.8 .. -7.7]`).
   - Ranks passing queries by `det_score * (0.25 + 0.75 * target_iou)` so corner background vehicles do not hijack the centered target crop.
   - Dynamically indexes `arr[0, best_q]` when attribute heads have shape `(1, 300, C)` (aligned multi-query RT-DETR exports) and gates pooled `(1, 1, C)` heads strictly behind confirmed target detection.
3. **`"Unknown"` Placeholder Suppression & Confidence Abstention:**
   - `clean_vehicledino_label()` maps `"Unknown"`, empty strings, `"none"`, `"n/a"`, and `"other"` to `None` — eliminating emission of index `0` (`vehicledino_makes.json`) and the `289` unnamed `"Unknown"` CompCars slots (`vehicledino_models.json`).
   - Predictions with softmax probability `< 0.45` (`DEFAULT_ATTR_CONF_THRESHOLD`) abstain cleanly (`None`) with explicit `abstain_reason`.
4. **Dynamic Stage Loading (`ensure_stage_loaded` IPC):**
   - Added `ensure_stage_loaded` IPC command in `vehicle_worker.py` and `VehicleIntelligenceSession.ensure_stage_loaded()` / `_ensure_stage_loaded_locked()` in `vehicle_runtime.py`, eliminating silent `None` returns when a disabled stage is later enabled at runtime while preserving `ENABLE_EXPERIMENTAL_VEHICLEDINO` policy enforcement and `SEC-005` SHA-256 verification.

---

## 3. Measured CPU Performance & Deployment Policy Decision

Measured on the local development host (Intel Core i5-6300U CPU, `intra_op_num_threads=2`, `CPUExecutionProvider`):
- **Model initialization / INT8 graph load time:** `~30.5 s` (cold load).
- **Single-crop inference latency:** **`7,775.55 ms` – `8,975.3 ms` per crop** (`~7.8–9.0 s/crop`), compared to `4.43 ms` for OpenVINO `vehicle-attributes-recognition-barrier-0039` and `94.65–131.44 ms` for FastALPR + FastPlateOCR.

### Formal Production Policy (Effective Immediately)
`ENABLE_EXPERIMENTAL_VEHICLEDINO` **remains `false` by default** on CPU and commercial VIMAS deployments for three independent reasons:
1. **CPU Throughput Envelope:** `~8–9 seconds per vehicle crop` is unsuitable for real-time multi-camera CPU surveillance and would stall live/batch vehicle enrichment queues if enabled by default.
2. **Dataset Licensing Constraint (`VIMAS-AUD-DST-003`):** VehicleDINO's fine-grained make/model classification space (`164` makes / `2,005` models) is trained on CompCars, whose dataset license restricts commercial use. Commercial deployments MUST NOT enable VehicleDINO unless legal review clears redistribution or the head is replaced with a commercially licensed classifier.
3. **Unbenchmarked Local Accuracy (`VIMAS-AUD-AI-005`):** No labelled Tanzanian / East African vehicle benchmark (`>= 500` images covering local Japanese-import models such as Toyota IST, Passo, Noah, Harrier, Hilux, Land Cruiser Prado, Suzuki Swift, Isuzu/Fuso trucks, bajaji, and motorcycles) has yet been evaluated. Top-1 make/model accuracy in deployment therefore remains **UNVERIFIED**, and outputs remain permanently flagged `experimental: true` with mandatory human review.
