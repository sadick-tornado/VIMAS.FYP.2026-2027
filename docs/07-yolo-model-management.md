# YOLO model management

VIMAS does not ship weights. Put a compatible local checkpoint (commonly `.pt`) in `models/weights/`; paths must resolve inside that directory. Install Ultralytics and its compatible PyTorch runtime in the project Python environment. CPU is the default and requires no NVIDIA GPU.

In Rules & Zones, register JSON such as:

```json
{"name":"Facility detector","weights_path":"models/weights/best.pt","confidence":0.35,"iou":0.45,"image_size":640,"device":"cpu"}
```

The backend checks that the file exists and attempts to instantiate the actual Ultralytics model; registration stores class names read from its model metadata. Use Load to activate it. Monitoring/video analysis fail visibly if weights or Ultralytics are missing. The API docs also expose `/api/models` operations.

The registered classes are not a guarantee of accuracy or safety suitability. General pretrained COCO models do not automatically recognize fire, snakes, PPE, or other specialist hazards. Verify dataset/training provenance and test representative footage. VIMAS does not infer a person's age. Lower confidence thresholds increase false positives; adjust on local data.

For CPU tuning, reduce inference frequency, input size, camera count, and model size. Optional GPU use depends on a compatible PyTorch/CUDA stack; this project does not guarantee accelerator availability or benchmarked frame rates.
