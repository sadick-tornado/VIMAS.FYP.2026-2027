# VIMAS Fire & Smoke Training Guide (Phase 5A–5B)

This document covers dataset preparation, validation, licensing/attribution, and reproducible transfer-learning training for the VIMAS `fire_smoke` model.

> **Important Hardware Note:** Do **not** run full dataset training on the CPU-only Fedora target machine. Use a GPU host (local GPU workstation, Google Colab, or Kaggle) for training, and use the local Fedora machine for dataset validation, model loading, evaluation, and CPU inference benchmarking.

---

## 1. Canonical VIMAS Class Mapping

VIMAS requires every `fire_smoke` model to use the canonical class mapping:

| Class ID | Class Name |
|---|---|
| `0` | `fire` |
| `1` | `smoke` |

`scripts/ai/prepare_dfire.py` **never assumes** that a downloaded dataset uses `0: fire, 1: smoke`. It reads the source dataset's `data.yaml` (or `classes.txt`) and explicitly remaps source class IDs to canonical IDs.

---

## 2. Candidate Dataset: D-Fire

- **Repository:** `https://github.com/gaia-solutions-on-demand/DFireDataset`
- **Reported Composition (official README):** 21,527 images total:
  - Fire only: 1,164 images
  - Smoke only: 5,867 images
  - Fire and smoke: 4,658 images
  - Negative (`None`): 9,838 images
  - Bounding boxes: 14,692 `fire`, 11,865 `smoke`
- **Official Download Links (from D-Fire README):**
  - Full dataset (images & labels): OneDrive (`https://1drv.ms/u/c/c0bd25b6b048b01d/EbLgD7bES4FDvUN37Grxn8QBF5gIBBc7YV2qklF08GCiBw`)
  - Pre-split training, validation, and test sets: OneDrive (`https://1drv.ms/f/c/c0bd25b6b048b01d/Ema8FFze8mFIlM1Hn81BUUgBE3vnnmK4SQxybS-nHRt2pA?e=6rk0aN`)
  - Kaggle ready-to-use version: `https://www.kaggle.com/datasets/sayedgamal99/smoke-fire-detection-yolo`
- **Storage location:** Keep downloaded raw and prepared datasets **outside** `backend/` and `frontend/` (target paths: `/home/sadickgalole/datasets/dfire_raw/` and `/home/sadickgalole/datasets/dfire_prepared/`).

### Licensing & Third-Party Attribution

- While the D-Fire repository includes a **CC0-1.0** license file, images prefixed with `PublicDataset` were compiled from third-party public sources that remain subject to their original providers' terms:
  - **HPWREN / FIgLib** (UC San Diego) — wildfire camera time-lapse frames
  - **Wildfire Observers and Smoke Recognition** (Center for Wildfire Research, FESB, University of Split, Croatia) — asks users to credit the Center for Wildfire Research
  - **FireNet** (Jadon et al., 2019) — fire and non-fire images
- **Do not assume all source images are unrestricted** solely because of the repository-level CC0 file. Before commercial or external redistribution, verify the original licensing and attribution terms of each upstream source.
- **Citations requested by D-Fire authors:**
  - Image dataset: Venâncio, P. V. A. B., Lisboa, A. C., Barbosa, A. V. (2022), *An automatic fire detection system based on deep convolutional neural networks for low-power, resource-constrained devices*, Neural Computing and Applications.
  - Surveillance videos: Venâncio, P. V. A. B., Campos, R. J., Rezende, T. M., Lisboa, A. C., Barbosa, A. V. (2023), *A hybrid method for fire detection based on spatial and temporal patterns*, Neural Computing and Applications.

---

## 3. Dataset Preparation & Validation (Phase 5A — Completed 2026-12-01)

### Prepared Dataset Provenance & Storage
- **Source archive used:** `/home/sadickgalole/datasets/dfire_raw/smoke_fire_detection.zip` (2.9 GB, Kaggle D-Fire YOLO distribution, downloaded 2026-12-01), cross-checked against official split lists in `/home/sadickgalole/datasets/dfire_raw/OneDrive_2026-12-01.zip` (`dfire_test.txt` matched all 4,306 test images).
- **Note on `D-Fire.zip`:** The 483 MB `D-Fire.zip` in `dfire_raw/` failed zip central-directory validation (`BadZipFile`) and was not used. `license_plate_dataset.zip` (148 MB) is a separate dataset and was left untouched.
- **Source class mapping discovered in `data.yaml`:** `0: smoke`, `1: fire` -> remapped to VIMAS canonical `0: fire`, `1: smoke`.
- **Prepared dataset path:** `/home/sadickgalole/datasets/dfire_prepared` (`3.0 GB` on disk; raw archives `3.5 GB`, extracted `3.0 GB`).

### Reproducible Preparation & Validation Commands

```bash
.venv/bin/python scripts/ai/prepare_dfire.py \
  --source /home/sadickgalole/datasets/dfire_extracted \
  --output /home/sadickgalole/datasets/dfire_prepared \
  --preserve-splits \
  --sanitize-bboxes \
  --overwrite

.venv/bin/python scripts/ai/validate_dataset.py \
  --dataset /home/sadickgalole/datasets/dfire_prepared \
  --json-out /home/sadickgalole/datasets/dfire_prepared/validation_report.json \
  --strict
```

### Measured Validation Results (`/home/sadickgalole/datasets/dfire_prepared`)
- **Total images / labels:** `21,527` / `21,527`
- **Official splits preserved:** `train`: `14,122`, `val`: `3,099`, `test`: `4,306`
- **Image breakdown:** `fire_only`: `1,164`, `smoke_only`: `5,867`, `both`: `4,658`, `negative` (empty `.txt`): `9,838`
- **Bounding-box sanitization:** `379` slight edge-overflowing boxes clamped to `[0, 1]`; `18` degenerate zero-area boxes (`w=0` or `h=0`) dropped
- **Final canonical box counts:** `fire` (`0`): `14,685`, `smoke` (`1`): `11,854`
- **Integrity checks:** `0` missing images, `0` missing labels, `0` malformed labels, `0` invalid annotations, `0` invalid bounding boxes, `0` unknown class IDs, `0` duplicate image hashes (including `0` cross-split duplicates)
- **Perceptual Near-Duplicate Audit (64-bit dHash, Phase 5B.1):** `1,421` exact dHash collision groups across `21,527` images, including `964` cross-split groups (`948` same-prefix, `16` mixed-prefix). Visual contact-sheet and RGB MAE checks confirmed that these are real consecutive surveillance frames from the same fixed cameras (e.g., `train/AoF00046.jpg` vs `test/AoF06732.jpg`, `MAE=6.05`) and re-saved copies (`train/AoF00003.jpg` vs `train/WEB06517.jpg`, `MAE=0.34`).
- **Leakage Remediation (`/home/sadickgalole/datasets/dfire_grouped`):** Built via `scripts/ai/remediate_dfire_leakage.py` using Union-Find over:
  - Verified dHash matches (`same aspect ratio` + `64x36 RGB MAE <= 18.0`: `3,910` edges)
  - Verified consecutive sequence frames (`adjacent numeric IDs` + `identical dimensions` + `RGB MAE <= 22.0`: `6,596` edges)
  - Resulted in **`11,021`** verified source/duplicate groups (`1,733` multi-image groups, largest group `1,119` images) with **`0` cross-split verified groups**.
  - **Grouped splits:** `train`: `13,227` (`fire_boxes: 11,558`, `smoke_boxes: 8,219`; `fire_only: 1,158`, `smoke_only: 3,803`, `both: 3,550`, `negative: 4,716`), `val`: `3,589` (`fire_boxes: 1,182`, `smoke_boxes: 1,388`; `fire_only: 0`, `smoke_only: 777`, `both: 423`, `negative: 2,389`), `test`: `4,711` (`fire_boxes: 1,945`, `smoke_boxes: 2,247`; `fire_only: 6`, `smoke_only: 1,287`, `both: 685`, `negative: 2,733`).
  - **Remaining audit findings:** `18` unresolved dHash collision pairs had `MAE > 18.0` (e.g., `0xf0f0f0f0f0f0f0f0` / `0x0` simple gradient collisions with `MAE` 18.73–114.06) and were intentionally kept unmerged.
- **Visual verification:** Representative `train` samples (`AoF00001.jpg` fire-only, `AoF00002.jpg` smoke-only, `AoF04010.jpg` fire+smoke, `AoF00000.jpg` negative) inspected with rendered bounding boxes.

---

## 4. Training Pipeline & Portable Colab Bundle (Phase 5B)

### Portable Cloud Bundles (Phase 5B.2 & Leakage-Remediated)
Created via `scripts/ai/package_training_bundle.py` with portable `path: .` inside `data.yaml`:
- **Primary (Leakage-Remediated) Archive:** `/home/sadickgalole/datasets/dfire_grouped_colab.zip` (`3,124,072,150` bytes / ~2.91 GiB, `43,055` archived entries)
  - **SHA-256 (`dfire_grouped_colab.zip.sha256`):** `b8b8b76a0605f43782d959c31dbfc692f9a9936a675c9a204f913c75fd1c5fcc`
- **Previous Official-Split Archive (retained for comparison):** `/home/sadickgalole/datasets/dfire_prepared_colab.zip` (`3,124,759,064` bytes)
  - **SHA-256 (`dfire_prepared_colab.zip.sha256`):** `54928ab890f83f4560172e341bb61500660e5e62a32b5fd67f3f54571152a636`

### Local Dry-Run Configuration Check (CPU-Safe)

```bash
.venv/bin/python scripts/ai/train_fire_smoke.py \
  --data /home/sadickgalole/datasets/dfire_prepared/data.yaml \
  --weights models/weights/yolo26n.pt \
  --epochs 100 \
  --imgsz 640 \
  --batch -1 \
  --patience 25 \
  --seed 42 \
  --device 0 \
  --project /tmp/vimas_phase5b_dryrun \
  --name baseline_dryrun \
  --dry-run
```

Safety guards enforced by `train_fire_smoke.py`:
- Verifies `data.yaml` uses canonical `{0: "fire", 1: "smoke"}` and ensures `val` never points to `test`.
- Supports `--batch -1` for Ultralytics GPU auto-batching.
- Refuses to silently fall back to CPU when a GPU `--device` is requested and CUDA is unavailable.
- Refuses to overwrite existing non-empty experiment directories on new runs (`exist_ok=False`) and supports explicit resumability via `--resume-from <path/to/last.pt>`.
- Supports atomic periodic checkpoint synchronization (`--backup-dir`, `--backup-every`) via Ultralytics `on_model_save` callbacks using temp-file + `os.replace`.
- Refuses to overwrite `models/weights/yolo26n.pt`.
- Refuses large (`> 5` epochs) CPU training unless `--allow-cpu-training` is explicitly passed.
- Generates a runtime YAML with an absolute dataset root via `write_runtime_data_yaml()` and checks path resolution via `verify_ultralytics_dataset()` (`check_det_dataset(..., autodownload=False)`) so relative `path: .` in portable bundles never resolves against Colab's `/content` working directory.
- Records start/end UTC timestamps, duration, `best_epoch`/`final_epoch`, GPU model/VRAM, Python/PyTorch/CUDA/Ultralytics versions, resolved `save_dir`, and streaming SHA-256 hashes of `best.pt` and `last.pt`.

### Completed Phase 5B Checkpoint (Google Drive)
- **Experiment directory:** `MyDrive/VIMAS/runs/fire_smoke/vimas_fire_smoke_yolo26n_grouped_20261203_030150/`
- **Trained checkpoint:** `weights/best.pt` (`100` epochs completed on Colab GPU; best validation epoch: `82`)
- **Expected SHA-256:** `945fe8e652056d092746557827eb97f12abde45dc38465bc075d996c00556e06`
- **Deployment status:** Held on Google Drive for Phase 5C evaluation and Phase 5D ONNX export; **not** yet copied to `models/weights/fire_smoke.pt`.

### Google Colab GPU Training Workflow (Phase 5B.3 — Upgraded & Audited)

Notebook: `notebooks/colab_fire_smoke_training.ipynb`

1. **Upload to Google Drive (`MyDrive/VIMAS/`):**
   - `MyDrive/VIMAS/datasets/dfire_grouped_colab.zip`
   - `MyDrive/VIMAS/datasets/dfire_grouped_colab.zip.sha256`
   - `MyDrive/VIMAS/scripts/ai/train_fire_smoke.py`, `scripts/ai/validate_dataset.py`, and `scripts/ai/__init__.py`
2. **Open `notebooks/colab_fire_smoke_training.ipynb`** in Google Colab and set **Runtime -> Hardware accelerator: GPU (T4/L4/A100)**.
3. **Run Cells 1–9 sequentially:**
   - **Cell 3 (Phase A):** Fails fast if CUDA is unavailable, installs pinned `ultralytics==8.4.225` while preserving Colab's preinstalled CUDA PyTorch, and stages/verifies `scripts/ai/` locally.
   - **Cell 4 (Phase B):** Enforces pinned SHA-256 (`b8b8b76a0605f43782d959c31dbfc692f9a9936a675c9a204f913c75fd1c5fcc`), verifies `.sha256` file and archive bytes, checks free disk space, copies locally when space allows, runs `testzip()` + Zip Slip checks, extracts atomically via a temporary directory, and writes a SHA-256 completion marker.
   - **Cell 5 (Phase C):** Runs `validate_dataset.py --strict`, verifies canonical classes, exact split counts (`train: 13,227`, `val: 3,589`, `test: 4,711`), stem-by-stem alignment (including negative empty `.txt` files), and resolved `data.yaml` paths.
   - **Cell 6 (Phase D):** Runs `train_fire_smoke.py --help` and `--dry-run`, verifies `val != test`, verifies `yolo26n.pt` (or Drive `last.pt` in `resume` mode).
   - **Cell 7 (Phases E & F):** Runs GPU training with a unique timestamped run ID (`exist_ok=False`), atomic periodic Drive backups (`--backup-dir`, `--backup-every 5`), and clean `--resume-from` support if Colab disconnects.
   - **Cell 8 (Phase G):** Validates `best.pt` on real `val` samples (fire+smoke, smoke-only, negative — explicitly noting `0` fire-only images in grouped `val`), saves annotated previews, and computes streaming SHA-256 digests.
   - **Cell 9 (Phase H):** Atomically exports all artifacts to a unique Google Drive experiment folder and verifies destination `best.pt`/`last.pt` SHA-256, `results.csv`, `args.yaml`, and `training_summary.json` before reporting success.
4. **Checkpoint Validation & Next Step (Phase 5C):**
   - Do **not** copy `best.pt` directly to `models/weights/fire_smoke.pt` until held-out `test` evaluation passes in Phase 5C.

*(Alternative Kaggle workflow: upload `dfire_grouped_colab.zip` as a private Kaggle Dataset, attach a GPU T4x2 accelerator, and run the same `train_fire_smoke.py` command pointing `--data` to `/kaggle/input/.../data.yaml`.)*

---

## 5. Held-Out Test Evaluation (Phase 5C — Google Colab GPU Workflow)

Notebook: `notebooks/colab_fire_smoke_evaluation.ipynb`  
Evaluator script: `scripts/ai/evaluate_fire_smoke.py` (`--engine ultralytics`)

1. **Upload updated scripts to Google Drive (`MyDrive/VIMAS/scripts/ai/`):**
   - `evaluate_fire_smoke.py`
   - `train_fire_smoke.py`
   - `validate_dataset.py`
   - `__init__.py`
2. **Verify pinned artifacts already on Google Drive:**
   - Checkpoint: `MyDrive/VIMAS/runs/fire_smoke/vimas_fire_smoke_yolo26n_grouped_20261203_030150/weights/best.pt` (expected SHA-256: `945fe8e652056d092746557827eb97f12abde45dc38465bc075d996c00556e06`)
   - Dataset bundle: `MyDrive/VIMAS/datasets/dfire_grouped_colab.zip` (expected SHA-256: `b8b8b76a0605f43782d959c31dbfc692f9a9936a675c9a204f913c75fd1c5fcc`)
3. **Open `notebooks/colab_fire_smoke_evaluation.ipynb`** in Google Colab, attach a CUDA **GPU runtime**, and run **Cells 1–8** sequentially:
   - **Cells 1–3:** Mounts Drive, verifies CUDA GPU availability (no silent CPU fallback), installs pinned `ultralytics==8.4.225`, and stages `scripts/ai/`.
   - **Cell 4:** Verifies `best.pt` SHA-256 and stages a read-only local copy; verifies and extracts `dfire_grouped_colab.zip` atomically to `/content/dfire_grouped`.
   - **Cell 5:** Runs `validate_dataset.py --strict`, confirms exact held-out `test` split counts (`fire_only: 6`, `smoke_only: 1,287`, `both: 685`, `negative: 2,733`, `total: 4,711`), and generates `/content/vimas_fire_smoke_eval_runtime.yaml` with `path: /content/dfire_grouped` while leaving `/content/dfire_grouped/data.yaml` unchanged.
   - **Cell 6:** Verifies `check_det_dataset(..., autodownload=False)` resolves `test` to `/content/dfire_grouped/images/test`, checks `{0: "fire", 1: "smoke"}`, and passes `evaluate_fire_smoke.py --engine ultralytics --dry-run`.
   - **Cell 7:** Evaluates **ONLY** `split="test"` on CUDA GPU (`imgsz=640`, `batch=16`, `conf=0.001`, `iou=0.60`), generates confusion matrix, PR/F1 curves, speed metrics, and representative `test_sample_previews/`, re-verifies `best.pt` SHA-256 is unmodified, and exports artifacts atomically to Drive.
   - **Cell 8:** Renders curves/confusion matrix/sample previews inline and confirms `export_verification.json` + `SHA256SUMS.txt` on Drive.

### Exported Evaluation Artifacts & Statistical Limitation
- **Drive destination:** `MyDrive/VIMAS/runs/fire_smoke/vimas_fire_smoke_yolo26n_grouped_20261203_030150/evaluation/`
- **Checksums:** Verified via `SHA256SUMS.txt`, `evaluation_artifacts_sha256.json`, and `export_verification.json`.
- **Known `test` Split Limitation:** Because consecutive `AoF*` fire-only frames clustered during leakage remediation, the held-out `test` split contains only **6 standalone `fire_only` images** (alongside `685` `both` images and `1,945` total `fire` ground-truth boxes). Standalone fire-only reliability must therefore be further tested on unseen fire-only recorded videos in Phase 5F.

---

## 6. Model Export & ONNX Parity Validation (Phase 5D — Google Colab Workflow)

Full documentation: [`docs/FIRE_SMOKE_EXPORT.md`](./FIRE_SMOKE_EXPORT.md)  
Notebook: `notebooks/colab_fire_smoke_export.ipynb`  
Export & parity tool: `scripts/ai/export_fire_smoke.py`

- Exports `weights/best.pt` (`945fe8e652056d092746557827eb97f12abde45dc38465bc075d996c00556e06`) to static `1x3x640x640` FP32 ONNX (`fire_smoke_yolo26n_fp32_640.onnx`) using `ultralytics==8.4.225` (`batch=1`, `dynamic=False`, `simplify=True`, default opset & NMS; no INT8 or TensorRT).
- Validates the ONNX graph with `onnx.checker.check_model()`, CPU `onnxruntime`, class metadata `{0: "fire", 1: "smoke"}`, static FP32 `[1, 3, 640, 640]` input checks, and finite synthetic inference.
- Verifies CPU prediction parity between PyTorch and ONNX on `32` deterministic `val` split images (`12` both, `12` smoke-only, `8` negative; documenting `0` standalone fire-only `val` images; held-out `test` split untouched) and exports SHA-256-verified artifacts to `MyDrive/VIMAS/runs/fire_smoke/vimas_fire_smoke_yolo26n_grouped_20261203_030150/export/onnx/`.

---

## 7. Current Status

- **Phase 5A (Dataset Preparation, Leakage Remediation & Validation):** Complete. `/home/sadickgalole/datasets/dfire_grouped` (`21,527` images: `13,227` train / `3,589` val / `4,711` test) is validated with `0` errors and `0` cross-split verified groups.
- **Phase 5B (Colab GPU Training):** Complete (`100` epochs completed, best validation epoch `82`; `vimas_fire_smoke_yolo26n_grouped_20261203_030150/weights/best.pt`, SHA-256 `945fe8e652056d092746557827eb97f12abde45dc38465bc075d996c00556e06`).
- **Phase 5C (Held-Out Test Evaluation):** Complete (`scripts/ai/evaluate_fire_smoke.py` + `notebooks/colab_fire_smoke_evaluation.ipynb`, Drive outputs under `.../evaluation/`).
- **Phase 5D (FP32 ONNX Export & Parity Validation Tooling):** Implemented and unit-tested locally (`scripts/ai/export_fire_smoke.py` + `notebooks/colab_fire_smoke_export.ipynb` + `docs/FIRE_SMOKE_EXPORT.md`). Actual Colab GPU export and 32-image parity measurements await running `notebooks/colab_fire_smoke_export.ipynb` in Google Colab. Neither `fire_smoke.pt` nor `.onnx` has been deployed into `models/weights/`.
- **Phase 5E+ (Local CPU Benchmarking & Temporal Video Validation):** Pending Phase 5D Colab export artifacts.

