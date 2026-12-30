# Model Weights

Place local, verified AI model weight files in `models/weights/`. VIMAS enforces that all registered weight paths resolve safely inside this directory and inspects actual class metadata directly from each model file.

## Verified Local Model Roles

| Role | Filename | Format | Verified SHA-256 | Classes |
|---|---|---|---|---|
| `general` | `yolo26n.pt` | PyTorch / Ultralytics `.pt` | `9b09cc8bf347f0fc8a5f7657480587f25db09b34bf33b0652110fb03a8ad4fef` | 80 COCO classes (`person`, `car`, `truck`, etc.) |
| `fire_smoke` | `fire_smoke_yolo26n_fp32_640.onnx` | Static FP32 ONNX `[1,3,640,640]` | `b9c6421f5666ce9f1664dc1d304f47d3be859552df87332226b99baa9deeffa9` | `{0: "fire", 1: "smoke"}` |

## Guidelines

- Do **not** modify or replace `yolo26n.pt`; General Object Detection and Fire/Smoke Detection are separate roles that can run independently or simultaneously (**Select All Models**).
- Only rely on classes explicitly verified in a model's metadata and validation reports; general COCO models do not detect fire, smoke, PPE, or other specialized hazards.
- Keep large or proprietary weight binaries out of Git version control.
- For full registration, isolated Python 3.12 CPU worker configuration, and CPU benchmarks, see [`docs/07-yolo-model-management.md`](../docs/07-yolo-model-management.md) and [`docs/VIDEO_ANALYSIS_PLATFORM.md`](../docs/VIDEO_ANALYSIS_PLATFORM.md).
