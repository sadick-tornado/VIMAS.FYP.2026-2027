# VIMAS Fire & Smoke Model Export & ONNX Validation Guide (Phase 5D)

This document specifies the reproducible Phase 5D workflow for exporting the trained VIMAS Fire & Smoke PyTorch checkpoint (`best.pt`) to FP32 ONNX for CPU inference, structurally validating the exported graph, and verifying CPU prediction equivalence against PyTorch on the validation split.

---

## 1. Source Model & Experiment Provenance

- **Experiment ID:** `vimas_fire_smoke_yolo26n_grouped_20261203_030150`
- **Google Drive Experiment Directory:** `MyDrive/VIMAS/runs/fire_smoke/vimas_fire_smoke_yolo26n_grouped_20261203_030150/`
- **Source Checkpoint:** `weights/best.pt`
- **Expected Source SHA-256:** `945fe8e652056d092746557827eb97f12abde45dc38465bc075d996c00556e06`
- **Training Summary:** `100` epochs completed; best validation epoch `82`
- **Canonical Classes:** `0: fire`, `1: smoke`
- **Grouped Dataset Bundle:** `MyDrive/VIMAS/datasets/dfire_grouped_colab.zip` (SHA-256: `b8b8b76a0605f43782d959c31dbfc692f9a9936a675c9a204f913c75fd1c5fcc`)

> **Immutability Rule:** `weights/best.pt`, `weights/last.pt`, Phase 5B training outputs, and Phase 5C evaluation outputs (`evaluation/`) are strictly read-only and never modified during export.

---

## 2. Export Configuration

- **Ultralytics Pin:** `ultralytics==8.4.225`
- **Target Format:** ONNX (`format="onnx"`)
- **Output Filename:** `fire_smoke_yolo26n_fp32_640.onnx`
- **Input Dimensions:** Static `[1, 3, 640, 640]` (`imgsz=640`, `batch=1`, `dynamic=False`)
- **Graph Simplification:** `simplify=True` (`onnxslim`)
- **Precision & Quantization:** FP32 (`half=False`, `int8=False` — INT8 quantization and TensorRT are intentionally excluded in Phase 5D)
- **Opset & NMS:** Left at Ultralytics `8.4.225` compatible defaults (`opset=None` during invocation; actual exported `ai.onnx` opset version is inspected and recorded in `onnx_validation.json` and `model_metadata.json`)
- **Export Device:** CUDA GPU (`device="0"`) during graph export; CPU (`CPUExecutionProvider`) during runtime compatibility and prediction parity checks

---

## 3. Validation & Prediction Parity Protocol

### 3.1 ONNX Structural & CPU Runtime Checks (`validate_onnx_artifact`)
1. `onnx.load()` + `onnx.checker.check_model()` structural verification.
2. Opset, IR version, producer version, and custom `metadata_props` inspection.
3. Canonical class mapping check (`{0: "fire", 1: "smoke"}`) from ONNX metadata.
4. CPU `onnxruntime.InferenceSession(..., providers=["CPUExecutionProvider"])` initialization.
5. Static `tensor(float)` (FP32) `[1, 3, 640, 640]` input verification (rejects FP16/INT8, wrong spatial sizes, or dynamic axes).
6. Deterministic synthetic FP32 test inference checking concrete output shapes and confirming all output values are finite (`NaN`/`Inf` free).

### 3.2 PyTorch vs. ONNX CPU Prediction Parity (`run_pytorch_onnx_parity`)
- **Split Used:** Validation split (`val`) **ONLY** — the held-out `test` split is never touched.
- **Grouped `val` Composition (`3,589` images):** `both: 423`, `smoke_only: 777`, `negative: 2,389`, `fire_only: 0`.
- **Deterministic 32-Image Sample:**
  - `12` evenly spaced images containing `both` fire and smoke
  - `12` evenly spaced `smoke_only` images
  - `8` evenly spaced `negative` images
  - *(Known limitation: grouped `val` contains `0` standalone `fire_only` images, so `fire` parity is evaluated across the 12 `both` scenes.)*
- **Identical CPU Inference & Square Letterbox Preprocessing (`rect=False`):**
  - Both `YOLO(best.pt)` and `YOLO(fire_smoke_yolo26n_fp32_640.onnx, task="detect")` run on `device="cpu"` over the exact same resolved validation image files and dimensions with `imgsz=640`, **`rect=False`**, `conf=0.25`, `iou=0.60`, and `max_det=300`.
  - Why `rect=False` is mandatory: Ultralytics `8.4.225` defaults native PyTorch `.pt` inference to minimum-rectangle (`rect=True` / `auto=True`) stride-32 padding (e.g., resizing `1280x720` 16:9 surveillance frames to `384x640`), whereas static `[1, 3, 640, 640]` ONNX inference always uses full square `640x640` letterbox padding. Explicitly passing `rect=False` enforces identical `640x640` padding across both paths.
- **Class-Aware Optimal Assignment & Unchanged Equivalence Tolerances:**
  - Exact 1-to-1 **Kuhn-Munkres (Hungarian) maximum-IoU bipartite assignment** within identical `class_id` (`match_iou_threshold = 0.95`), avoiding suboptimal greedy pairings and recording near-miss `best_candidate_iou` for any unmatched detections.
  - Symmetric matched detection rate `matched / max(pt_total, onnx_total) >= 0.98` (`98%`).
  - Mean absolute confidence difference across matched pairs `<= 0.02`.
  - `prediction_parity.json` and `prediction_parity_report.md` (with full per-image diagnostics) are always persisted before raising `ParityCheckError`, and Cell 9 / `export_verified_onnx_artifacts()` refuse to emit `export_verification.json` unless `passed == True`.

---

## 4. Running Phase 5D in Google Colab

Notebook: [`notebooks/colab_fire_smoke_export.ipynb`](../notebooks/colab_fire_smoke_export.ipynb)  
CLI module: [`scripts/ai/export_fire_smoke.py`](../scripts/ai/export_fire_smoke.py)

### Step 1: Upload Scripts to Google Drive (`MyDrive/VIMAS/scripts/ai/`)
Upload from local `~/VIMAS/scripts/ai/`:
- `export_fire_smoke.py`
- `evaluate_fire_smoke.py`
- `train_fire_smoke.py`
- `validate_dataset.py`
- `__init__.py`

### Step 2: Execute Notebook Cells 1–9 on a Colab CUDA GPU Runtime
Open `notebooks/colab_fire_smoke_export.ipynb` in Google Colab, attach a **T4 / L4 / A100 GPU**, and run Cells **1 through 9** sequentially.

> **Rerunning Cell 8 Without Re-Exporting ONNX:** Cell 8 automatically re-stages the latest `export_fire_smoke.py` from `MyDrive/VIMAS/scripts/ai/` into `/content/vimas_scripts/ai/`, reloads the module via `importlib.reload()`, and reuses `/content/runs/fire_smoke_export/vimas_fire_smoke_yolo26n_grouped_20261203_030150/onnx/fire_smoke_yolo26n_fp32_640.onnx` directly when Cells 1–7 have already completed in the active Colab runtime.

### Step 3: Verify Exported Google Drive Artifacts
Artifacts are written to a dedicated directory separate from Phase 5C `evaluation/`:

`MyDrive/VIMAS/runs/fire_smoke/vimas_fire_smoke_yolo26n_grouped_20261203_030150/export/onnx/`

Expected contents:
- `fire_smoke_yolo26n_fp32_640.onnx`
- `export_config.json`
- `model_metadata.json`
- `onnx_validation.json`
- `prediction_parity.json`
- `prediction_parity_report.md`
- `parity_previews/` *(side-by-side `[PyTorch FP32 | ONNX FP32]` annotated JPEG comparisons)*
- `SHA256SUMS.txt`
- `export_verification.json`

### Equivalent Standalone CLI Invocation

```bash
python scripts/ai/export_fire_smoke.py \
  --weights /content/export_weights/best.pt \
  --data /content/vimas_fire_smoke_export_runtime.yaml \
  --output-dir /content/runs/fire_smoke_export/vimas_fire_smoke_yolo26n_grouped_20261203_030150/onnx \
  --drive-export-dir /content/drive/MyDrive/VIMAS/runs/fire_smoke/vimas_fire_smoke_yolo26n_grouped_20261203_030150/export/onnx \
  --expected-weights-sha256 945fe8e652056d092746557827eb97f12abde45dc38465bc075d996c00556e06
```

---

## 5. Known Limitations & Current Verification Status

- **Validation Split Fire-Only Coverage:** The leakage-remediated `val` split has `0` standalone `fire_only` images (`fire` parity is measured across `both` fire+smoke scenes).
- **Static Input Shape:** `fire_smoke_yolo26n_fp32_640.onnx` uses a static `[1, 3, 640, 640]` input tensor; changing `imgsz` at inference time requires exporting a separate static ONNX file (enforced by VIMAS `YOLODetectionModel` / `FireSmokeDetector`).
- **No Quantization in Phase 5D:** Only FP32 ONNX is produced here; INT8 quantization and TensorRT are out of scope for Phase 5D.
- **Verification Separation:**
  - **Locally verified (Fedora):** `scripts/ai/export_fire_smoke.py`, `notebooks/colab_fire_smoke_export.ipynb`, structural checks, class-aware parity matching, tolerance gates, checkpoint immutability, and Drive SHA-256 verification are covered by automated pytest tests (`backend/tests/test_colab_export_notebook.py`).
  - **Pending Colab GPU execution:** Actual `fire_smoke_yolo26n_fp32_640.onnx` export, resulting opset/file size, and real 32-image numerical parity measurements occur when `notebooks/colab_fire_smoke_export.ipynb` is executed in Google Colab against Drive. Neither `fire_smoke.pt` nor `.onnx` has been deployed into `models/weights/`.
