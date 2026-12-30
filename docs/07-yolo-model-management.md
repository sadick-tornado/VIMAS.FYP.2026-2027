# AI Model Management (General YOLO + Fire/Smoke ONNX)

VIMAS supports **simultaneous multi-role AI detection** on CPU-only hardware by maintaining separate active model roles (`general` and `fire_smoke`) with isolated persistent CPU inference workers.

---

## 1. Supported Model Roles & Verified Local Artifacts

| Role | Registry Name | Format | Local Weights Path | Verified SHA-256 | Classes |
|---|---|---|---|---|---|
| `general` | `YOLO26 nano` | `pt` (`ultralytics-yolo`) | `models/weights/yolo26n.pt` | `9b09cc8bf347f0fc8a5f7657480587f25db09b34bf33b0652110fb03a8ad4fef` | 80 COCO classes (`person`, `car`, `truck`, `bicycle`, etc.) |
| `fire_smoke` | `Fire/Smoke YOLO26n ONNX` | `onnx` (`onnx-yolo`) | `models/weights/fire_smoke_yolo26n_fp32_640.onnx` | `b9c6421f5666ce9f1664dc1d304f47d3be859552df87332226b99baa9deeffa9` | `{0: "fire", 1: "smoke"}` |

- **Model Isolation Rule:** `models/weights/yolo26n.pt` is preserved untouched for general object detection. Fire and smoke detection runs through the dedicated FP32 static `[1, 3, 640, 640]` ONNX model exported from 100-epoch Colab training on the leakage-free grouped D-Fire dataset (`dfire_grouped`, best epoch 82, 60/60 PyTorch-vs-ONNX CPU parity at `IoU >= 0.95` with `rect=False`).
- **Path Safety:** All registered weight paths must resolve inside `models/weights/`. Model files are verified on disk and inspected for real class metadata rather than trusting user-supplied labels.

---

## 2. Isolated CPU Inference Workers (Python 3.15 + Python 3.12 Bridge)

To keep the main FastAPI `.venv` (Python 3.15.2 on Fedora 45) clean while running production CPU inference runtimes:

- **PyTorch / Ultralytics Worker (`app/services/ai/pt_runtime.py` + `pt_worker.py`):** Runs in-process when `ultralytics` is installed in the active Python environment, or automatically spawns a persistent worker via `YOLO_PYTHON_EXECUTABLE` (Python 3.12.16, `torch` CPU + `ultralytics==8.4.225`).
- **ONNX Runtime Worker (`app/services/ai/onnx_runtime.py` + `onnx_worker.py`):** Runs in-process when `onnxruntime` is available, or spawns a persistent worker via `ONNX_PYTHON_EXECUTABLE` (Python 3.12.16, `onnxruntime 1.32.0`, `CPUExecutionProvider`, `ORT_ENABLE_ALL`, `2` intra-op / `1` inter-op threads).
- **Exact Preprocessing Parity:** Both workers apply deterministic `640×640` letterboxing (`rect=False`) and restore bounding boxes cleanly to native source frame dimensions.

---

## 3. Registering, Loading & Running Models Together

Manage models through **Settings / AI Models** (`Resources.tsx` / `Settings.tsx`) or the `/api/models` endpoints (`GET /api/models`, `POST /api/models/register`, `POST /api/models/{id}/load`, `POST /api/models/{id}/unload`, `DELETE /api/models/{id}`).

Example registration payload:

```json
{
  "name": "Fire/Smoke YOLO26n ONNX",
  "role": "fire_smoke",
  "model_format": "onnx",
  "weights_path": "models/weights/fire_smoke_yolo26n_fp32_640.onnx",
  "confidence": 0.25,
  "iou": 0.45,
  "image_size": 640,
  "device": "cpu"
}
```

### Simultaneous Multi-Model Execution
- **Live Monitoring (`/api/monitoring/start` and live hot-swap `/api/monitoring/models`):** Operators can run **Select All Models** (General YOLO + Fire/Smoke ONNX together), **General Only**, or **Fire & Smoke Only** and switch selections live without stopping camera streams.
- **Offline Video Analysis (`/api/analysis/batch`, `/api/analysis`, `/api/analysis/dataset/import`):** Defaults to **Select All Models**, recording an immutable `ModelSnapshot` (F02) per run so every detection and event stays traceable to its exact weights, format, thresholds, and class map.

---

## 4. Measured CPU Performance & Operational Guidance

Benchmarked on the target **Intel Core i5-6300U** (2 physical cores / 4 logical threads, 15.3 GiB RAM, Fedora Linux, CPU-only) across 96 deterministic validation images (`3×` steady-state runs):

| ONNX Configuration | Full CPU Pipeline Mean | Full CPU Pipeline P95 | Full Pipeline Throughput | Peak RSS |
|---|---:|---:|---:|---:|
| 1 intra-op thread, 1 inter-op | `139.82 ms` | `165.50 ms` | `7.15 images/s` | `853.13 MiB` |
| **2 intra-op threads, 1 inter-op** *(Default)* | **`92.82 ms`** | **`125.95 ms`** | **`10.77 images/s`** | **`854.57 MiB`** |

- **Capability Honesty:** Models detect only the classes in their inspected metadata. VIMAS does not infer age, gender, intent, clothing color, weapon subtypes outside model classes, or identity.
- **Related Lifecycle Documentation:**
  - [Phase 5B Training](FIRE_SMOKE_TRAINING.md) · [Phase 5C Held-Out Evaluation](FIRE_SMOKE_EVALUATION.md) · [Phase 5D ONNX Export & Parity](FIRE_SMOKE_EXPORT.md) · [Phase 5E CPU Benchmark](FIRE_SMOKE_BENCHMARK.md) · [Phase 5F Temporal Video Validation](FIRE_SMOKE_TEMPORAL_VALIDATION.md) · [Video Analysis Platform](VIDEO_ANALYSIS_PLATFORM.md)
