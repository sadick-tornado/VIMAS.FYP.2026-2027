"""Export and validate Fire & Smoke FP32 ONNX models for VIMAS CPU inference (Phase 5D).

Provides:
- Isolated, read-only checkpoint staging so source ``best.pt`` is never modified
- FP32 static ``1x3x640x640`` ONNX export (no INT8 quantization or TensorRT in Phase 5D)
- Structural ONNX graph validation (``onnx.checker.check_model``, metadata, opset,
  CPU ``onnxruntime`` session, static FP32 input check, finite-output verification)
- Deterministic 32-image ``val`` split CPU prediction parity check (PyTorch vs ONNX)
  with class-aware IoU matching and side-by-side preview rendering
- ``SHA256SUMS.txt`` generation and atomically verified Google Drive artifact export
"""

from __future__ import annotations

import argparse
import ast
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import shutil
import sys
import time
from typing import Any

import numpy as np
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

try:
    from .evaluate_fire_smoke import (
        CLASS_NAMES,
        _labels_dir_for_split_images,
        _save_bgr_image,
        compute_iou_xyxy,
        inspect_split_categories,
    )
    from .train_fire_smoke import (
        PROTECTED_WEIGHTS_NAME,
        _validate_resolved_splits_exist,
        atomic_copy_file,
        atomic_write_json,
        atomic_write_text,
        file_digest_info,
        prepare_effective_data_yaml,
        resolve_data_yaml_splits,
        sha256_file,
    )
    from .validate_dataset import CANONICAL_CLASSES, load_class_mapping_from_yaml
except ImportError:  # pragma: no cover - direct script execution
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from evaluate_fire_smoke import (
        CLASS_NAMES,
        _labels_dir_for_split_images,
        _save_bgr_image,
        compute_iou_xyxy,
        inspect_split_categories,
    )
    from train_fire_smoke import (
        PROTECTED_WEIGHTS_NAME,
        _validate_resolved_splits_exist,
        atomic_copy_file,
        atomic_write_json,
        atomic_write_text,
        file_digest_info,
        prepare_effective_data_yaml,
        resolve_data_yaml_splits,
        sha256_file,
    )
    from validate_dataset import CANONICAL_CLASSES, load_class_mapping_from_yaml

DEFAULT_ONNX_FILENAME = "fire_smoke_yolo26n_fp32_640.onnx"


class ParityCheckError(RuntimeError):
    """Raised when PyTorch vs. ONNX prediction equivalence falls outside tolerances."""


@dataclass
class ExportConfig:
    weights: str
    data: str
    output_dir: str
    onnx_filename: str = DEFAULT_ONNX_FILENAME
    format: str = "onnx"
    imgsz: int = 640
    batch: int = 1
    dynamic: bool = False
    simplify: bool = True
    half: bool = False
    int8: bool = False
    opset: int | None = None
    export_device: str = "0"
    parity_split: str = "val"
    parity_device: str = "cpu"
    parity_rect: bool = False
    parity_conf: float = 0.25
    parity_iou: float = 0.60
    parity_max_det: int = 300
    parity_both_count: int = 12
    parity_smoke_only_count: int = 12
    parity_negative_count: int = 8
    parity_preview_count: int = 8
    match_iou_threshold: float = 0.95
    min_matched_rate: float = 0.98
    max_mean_conf_diff: float = 0.02
    expected_weights_sha256: str | None = None
    expected_val_counts: dict[str, int] | None = None
    runtime_data_yaml: str | None = None
    drive_export_dir: str | None = None
    summary_out: str | None = None
    allow_cpu_export: bool = False
    allow_parity_failure: bool = False
    overwrite: bool = False


def inspect_onnx_input_shape(onnx_path: str | Path) -> dict[str, Any]:
    """Inspect ONNX input tensor dimensions using onnxruntime when available."""
    path = Path(onnx_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"ONNX file does not exist: {path}")
    try:
        import onnxruntime as ort  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError("onnxruntime is required to inspect ONNX models") from exc

    sess = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    inputs = sess.get_inputs()
    shape = list(inputs[0].shape) if inputs else []
    is_static = len(shape) == 4 and isinstance(shape[2], int) and isinstance(shape[3], int)
    return {
        "path": str(path),
        "input_name": inputs[0].name if inputs else None,
        "input_shape": shape,
        "is_static_spatial": is_static,
        "static_height": shape[2] if is_static else None,
        "static_width": shape[3] if is_static else None,
    }


def export_to_onnx(
    weights_path: str | Path,
    *,
    imgsz: int = 640,
    dynamic: bool = False,
    simplify: bool = False,
    opset: int | None = None,
) -> Path:
    """Export a trained Fire & Smoke .pt checkpoint to ONNX format."""
    pt_path = Path(weights_path).expanduser().resolve()
    if not pt_path.is_file():
        raise FileNotFoundError(f"Checkpoint does not exist: {pt_path}")
    if pt_path.name == PROTECTED_WEIGHTS_NAME:
        raise ValueError("Refusing to export or modify yolo26n.pt in place; specify a fire_smoke checkpoint")

    try:
        from ultralytics import YOLO  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError("ultralytics is required for ONNX export") from exc

    model = YOLO(str(pt_path))
    export_kwargs: dict[str, Any] = {
        "format": "onnx",
        "imgsz": int(imgsz),
        "dynamic": bool(dynamic),
        "simplify": bool(simplify),
    }
    if opset is not None:
        export_kwargs["opset"] = int(opset)

    exported = Path(model.export(**export_kwargs)).resolve()
    return exported


def compare_formats(
    model_paths: list[str | Path],
    frames: list[np.ndarray],
    *,
    image_size: int = 640,
    confidence_threshold: float = 0.25,
) -> list[dict[str, Any]]:
    """Compare load time, mean latency, and detection counts across model formats."""
    from app.services.ai.fire_smoke import FireSmokeDetector

    if not frames:
        raise ValueError("At least one frame is required for format comparison")

    results: list[dict[str, Any]] = []
    for raw_path in model_paths:
        path = Path(raw_path).expanduser().resolve()
        t0 = time.perf_counter()
        detector = FireSmokeDetector(
            path,
            device="cpu",
            confidence_threshold=confidence_threshold,
            image_size=image_size,
        )
        detector.load()
        load_ms = (time.perf_counter() - t0) * 1000.0

        try:
            detector.predict_frame(frames[0])
            latencies_ms: list[float] = []
            total_dets = 0
            for frame in frames:
                start = time.perf_counter()
                dets = detector.predict_frame(frame)
                latencies_ms.append((time.perf_counter() - start) * 1000.0)
                total_dets += len(dets)

            results.append(
                {
                    "model_path": str(path),
                    "format": path.suffix.lstrip("."),
                    "static_image_size": detector.static_image_size,
                    "effective_image_size": detector.image_size,
                    "load_time_ms": round(load_ms, 2),
                    "avg_latency_ms": round(float(np.mean(latencies_ms)), 2),
                    "p95_latency_ms": round(float(np.percentile(latencies_ms, 95)), 2),
                    "total_detections": total_dets,
                    "frames_tested": len(frames),
                }
            )
        finally:
            detector.unload()
    return results


def parse_onnx_metadata_classes(raw_names: str | None) -> dict[int, str]:
    """Parse and validate canonical ``{0: 'fire', 1: 'smoke'}`` from ONNX metadata."""
    if raw_names is None or not str(raw_names).strip():
        raise ValueError("ONNX model metadata does not contain a 'names' class mapping")

    parsed: Any
    try:
        parsed = ast.literal_eval(str(raw_names))
    except (SyntaxError, ValueError):
        parsed = yaml.safe_load(str(raw_names))

    classes: dict[int, str] = {}
    if isinstance(parsed, dict):
        for k, v in parsed.items():
            classes[int(k)] = str(v).strip().lower()
    elif isinstance(parsed, (list, tuple)):
        for idx, v in enumerate(parsed):
            classes[int(idx)] = str(v).strip().lower()
    else:
        raise ValueError(f"Unsupported ONNX 'names' metadata format: {raw_names!r}")

    if classes != CANONICAL_CLASSES:
        raise ValueError(
            f"ONNX class metadata {classes} does not match canonical VIMAS classes {CANONICAL_CLASSES}"
        )
    return classes


def validate_export_config(config: ExportConfig) -> dict[str, Any]:
    """Validate Phase 5D export configuration, split isolation, and checkpoint SHA-256."""
    fmt = config.format.strip().lower()
    if fmt != "onnx":
        raise ValueError(
            f"Unsupported export format {config.format!r} for Phase 5D. Only 'onnx' is permitted (no TensorRT/INT8)."
        )
    if config.half:
        raise ValueError("FP16 (half=True) is disabled in Phase 5D; FP32 precision is required.")
    if config.int8:
        raise ValueError("INT8 quantization is disabled in Phase 5D; FP32 precision is required.")
    if config.dynamic:
        raise ValueError("Dynamic shapes (dynamic=True) are disabled in Phase 5D; static 640x640 ONNX is required.")
    if isinstance(config.batch, bool) or config.batch != 1:
        raise ValueError(f"Phase 5D ONNX export requires batch=1, got {config.batch!r}")
    if isinstance(config.imgsz, bool) or not 128 <= config.imgsz <= 2048:
        raise ValueError("imgsz must be an integer between 128 and 2048")
    if config.opset is not None and (isinstance(config.opset, bool) or config.opset < 11):
        raise ValueError("opset must be None (Ultralytics default) or an integer >= 11")

    onnx_name = config.onnx_filename.strip()
    if not onnx_name or "/" in onnx_name or "\\" in onnx_name or not onnx_name.lower().endswith(".onnx"):
        raise ValueError(f"onnx_filename must be a plain .onnx filename, got {config.onnx_filename!r}")

    parity_split = config.parity_split.strip().lower()
    if parity_split != "val":
        raise ValueError(
            f"Refusing parity_split={config.parity_split!r}. Prediction parity must use the 'val' split "
            "(never the held-out 'test' split or 'train' split)."
        )
    if config.parity_device.strip().lower() != "cpu":
        raise ValueError(
            f"Parity comparison requires CPU execution (parity_device='cpu'), got {config.parity_device!r}"
        )
    if not config.dynamic and bool(config.parity_rect):
        raise ValueError(
            "Static 640x640 ONNX parity requires parity_rect=False so PyTorch uses identical full square "
            "letterbox padding instead of minimum-rectangle (rect=True) preprocessing."
        )

    if not (0.0 < float(config.parity_conf) <= 1.0):
        raise ValueError("parity_conf must be in (0, 1]")
    if not (0.0 < float(config.parity_iou) <= 1.0):
        raise ValueError("parity_iou must be in (0, 1]")
    if config.parity_max_det < 1:
        raise ValueError("parity_max_det must be >= 1")
    if not (0.5 <= float(config.match_iou_threshold) <= 1.0):
        raise ValueError("match_iou_threshold must be in [0.5, 1.0]")
    if not (0.0 <= float(config.min_matched_rate) <= 1.0):
        raise ValueError("min_matched_rate must be in [0.0, 1.0]")
    if not (0.0 <= float(config.max_mean_conf_diff) <= 1.0):
        raise ValueError("max_mean_conf_diff must be in [0.0, 1.0]")
    if any(c < 0 for c in (config.parity_both_count, config.parity_smoke_only_count, config.parity_negative_count)):
        raise ValueError("Parity sample counts must be >= 0")

    weights_path = Path(config.weights).expanduser().resolve()
    if not weights_path.is_file():
        raise FileNotFoundError(f"Source checkpoint does not exist: {weights_path}")
    if weights_path.name == PROTECTED_WEIGHTS_NAME:
        raise ValueError(f"Refusing to export protected general model {PROTECTED_WEIGHTS_NAME}")

    weights_sha = sha256_file(weights_path)
    if config.expected_weights_sha256:
        expected_sha = config.expected_weights_sha256.strip().lower()
        if weights_sha.lower() != expected_sha:
            raise ValueError(
                f"Source checkpoint SHA-256 mismatch for {weights_path}!\n"
                f"  Expected: {expected_sha}\n"
                f"  Actual:   {weights_sha}"
            )

    data_path = Path(config.data).expanduser().resolve()
    if not data_path.is_file():
        raise FileNotFoundError(f"Dataset YAML does not exist: {data_path}")
    class_mapping = load_class_mapping_from_yaml(data_path)
    if class_mapping != CANONICAL_CLASSES:
        raise ValueError(f"Dataset YAML {data_path} classes {class_mapping} != {CANONICAL_CLASSES}")

    resolved_splits = resolve_data_yaml_splits(data_path)
    _validate_resolved_splits_exist(resolved_splits, require_all_splits=True)
    val_img_dir = Path(str(resolved_splits["val"])).resolve()
    val_lbl_dir = _labels_dir_for_split_images(resolved_splits, "val")
    if not val_lbl_dir.is_dir():
        raise FileNotFoundError(f"Validation labels directory does not exist: {val_lbl_dir}")

    if config.export_device.strip().lower() == "cpu" and not config.allow_cpu_export:
        raise RuntimeError(
            "Requested CPU export without allow_cpu_export=True. Refusing silent CPU fallback."
        )

    output_dir = Path(config.output_dir).expanduser().resolve()
    if (output_dir / onnx_name).resolve() == weights_path:
        raise ValueError("ONNX output path must never collide with source weights path")
    if output_dir.exists() and any(output_dir.iterdir()) and not config.overwrite:
        raise FileExistsError(
            f"Export output directory already exists and is non-empty: {output_dir}. "
            "Use a fresh directory or pass --overwrite."
        )

    drive_dir_resolved: Path | None = None
    if config.drive_export_dir:
        drive_dir_resolved = Path(config.drive_export_dir).expanduser().resolve()
        if drive_dir_resolved.exists() and any(drive_dir_resolved.iterdir()) and not config.overwrite:
            raise FileExistsError(
                f"Drive export directory already exists and is non-empty: {drive_dir_resolved}. "
                "Preserve existing artifacts or pass --overwrite."
            )

    return {
        "weights": str(weights_path),
        "weights_sha256_pre": weights_sha,
        "weights_size_bytes": weights_path.stat().st_size,
        "data": str(data_path),
        "source_data_yaml": str(data_path),
        "resolved_splits": resolved_splits,
        "val_images_dir": str(val_img_dir),
        "val_labels_dir": str(val_lbl_dir),
        "output_dir": str(output_dir),
        "onnx_filename": onnx_name,
        "onnx_output_path": str(output_dir / onnx_name),
        "format": "onnx",
        "precision": "fp32",
        "quantization": "disabled",
        "imgsz": int(config.imgsz),
        "batch": int(config.batch),
        "dynamic": False,
        "simplify": bool(config.simplify),
        "opset_requested": config.opset,
        "export_device": config.export_device.strip(),
        "parity_split": "val",
        "parity_device": "cpu",
        "parity_rect": bool(config.parity_rect),
        "parity_conf": float(config.parity_conf),
        "parity_iou": float(config.parity_iou),
        "parity_max_det": int(config.parity_max_det),
        "parity_sample_plan": {
            "both": int(config.parity_both_count),
            "smoke_only": int(config.parity_smoke_only_count),
            "negative": int(config.parity_negative_count),
            "fire_only": 0,
            "total": int(config.parity_both_count + config.parity_smoke_only_count + config.parity_negative_count),
        },
        "parity_tolerances": {
            "match_iou_threshold": float(config.match_iou_threshold),
            "min_matched_rate": float(config.min_matched_rate),
            "max_mean_conf_diff": float(config.max_mean_conf_diff),
        },
        "drive_export_dir": str(drive_dir_resolved) if drive_dir_resolved else None,
        "runtime_data_yaml": (
            str(Path(config.runtime_data_yaml).expanduser().resolve())
            if config.runtime_data_yaml
            else None
        ),
        "summary_out": (
            str(Path(config.summary_out).expanduser().resolve())
            if config.summary_out
            else None
        ),
        "class_names": CANONICAL_CLASSES,
    }


def export_checkpoint_to_onnx(
    weights_path: Path,
    output_onnx_path: Path,
    *,
    imgsz: int = 640,
    batch: int = 1,
    dynamic: bool = False,
    simplify: bool = True,
    opset: int | None = None,
    device: str = "0",
    allow_cpu_export: bool = False,
) -> dict[str, Any]:
    """Export ``weights_path`` in an isolated staging directory without touching the source file."""
    src_pt = weights_path.expanduser().resolve()
    dst_onnx = output_onnx_path.expanduser().resolve()
    if not src_pt.is_file():
        raise FileNotFoundError(f"Source checkpoint does not exist: {src_pt}")
    if src_pt.name == PROTECTED_WEIGHTS_NAME:
        raise ValueError(f"Refusing to export protected general model {PROTECTED_WEIGHTS_NAME}")

    try:
        import torch  # type: ignore[import-not-found]
        from ultralytics import YOLO  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError("Ultralytics and PyTorch are required for ONNX export") from exc

    if device.strip().lower() != "cpu" and not bool(torch.cuda.is_available()):
        if not allow_cpu_export:
            raise RuntimeError(
                f"Requested GPU export device={device!r}, but CUDA is unavailable. "
                "Refusing silent CPU fallback."
            )

    pre_sha = sha256_file(src_pt)
    staging_dir = dst_onnx.parent / f"._onnx_staging_{int(time.time_ns())}"
    staging_dir.mkdir(parents=True, exist_ok=True)
    staged_pt = staging_dir / src_pt.name

    try:
        atomic_copy_file(src_pt, staged_pt, verify_sha256=True)
        model = YOLO(str(staged_pt))
        task_name = getattr(model, "task", "detect")
        if task_name != "detect":
            raise ValueError(f"Expected detection checkpoint, got task={task_name!r}")

        raw_names = getattr(model, "names", None)
        if isinstance(raw_names, dict):
            loaded_classes = {int(k): str(v).strip().lower() for k, v in raw_names.items()}
        elif isinstance(raw_names, (list, tuple)):
            loaded_classes = {idx: str(v).strip().lower() for idx, v in enumerate(raw_names)}
        else:
            raise ValueError(f"Checkpoint did not expose class names: {raw_names!r}")
        if loaded_classes != CANONICAL_CLASSES:
            raise ValueError(f"Checkpoint classes {loaded_classes} != canonical {CANONICAL_CLASSES}")

        export_kwargs: dict[str, Any] = {
            "format": "onnx",
            "imgsz": int(imgsz),
            "batch": int(batch),
            "dynamic": bool(dynamic),
            "simplify": bool(simplify),
            "half": False,
            "int8": False,
            "device": device,
        }
        if opset is not None:
            export_kwargs["opset"] = int(opset)

        t0 = time.perf_counter()
        exported_raw = model.export(**export_kwargs)
        export_duration_s = round(time.perf_counter() - t0, 3)

        exported_path = Path(str(exported_raw)).expanduser().resolve()
        if not exported_path.is_file():
            raise FileNotFoundError(f"Ultralytics export did not produce expected file: {exported_path}")

        onnx_info = atomic_copy_file(exported_path, dst_onnx, verify_sha256=True)
    finally:
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)

    post_sha = sha256_file(src_pt)
    if post_sha != pre_sha:
        raise RuntimeError(f"Source checkpoint SHA-256 changed during export! pre={pre_sha}, post={post_sha}")

    pt_size = src_pt.stat().st_size
    onnx_size = onnx_info["size_bytes"]
    return {
        "source_weights_path": str(src_pt),
        "source_weights_sha256": post_sha,
        "source_weights_size_bytes": pt_size,
        "source_weights_size_mb": round(pt_size / (1024 * 1024), 3),
        "onnx_path": str(dst_onnx),
        "onnx_sha256": onnx_info["sha256"],
        "onnx_size_bytes": onnx_size,
        "onnx_size_mb": round(onnx_size / (1024 * 1024), 3),
        "onnx_to_pt_size_ratio": round(onnx_size / pt_size, 4) if pt_size > 0 else None,
        "export_duration_seconds": export_duration_s,
        "checkpoint_unmodified": True,
        "classes": CANONICAL_CLASSES,
    }


def validate_onnx_artifact(
    onnx_path: str | Path,
    *,
    expected_imgsz: int = 640,
    expected_batch: int = 1,
) -> dict[str, Any]:
    """Perform structural ONNX check, metadata/opset inspection, and CPU ORT validation."""
    path = Path(onnx_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"ONNX file does not exist: {path}")

    try:
        import onnx  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError("The 'onnx' package is required for structural ONNX validation") from exc

    try:
        import onnxruntime as ort  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError("The 'onnxruntime' package is required for CPU ONNX Runtime validation") from exc

    try:
        onnx_model = onnx.load(str(path))
        onnx.checker.check_model(onnx_model)
    except Exception as exc:
        raise RuntimeError(f"ONNX structural check_model failed for {path}: {exc}") from exc

    opset_imports = [
        {"domain": str(op.domain or "ai.onnx"), "version": int(op.version)}
        for op in getattr(onnx_model, "opset_import", [])
    ]
    primary_opset = next(
        (item["version"] for item in opset_imports if item["domain"] in {"", "ai.onnx"}),
        opset_imports[0]["version"] if opset_imports else None,
    )

    metadata_props = {
        str(prop.key): str(prop.value)
        for prop in getattr(onnx_model, "metadata_props", [])
    }
    verified_classes = parse_onnx_metadata_classes(metadata_props.get("names"))

    sess = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    active_providers = list(sess.get_providers())
    if "CPUExecutionProvider" not in active_providers:
        raise RuntimeError(f"CPUExecutionProvider is not active in ONNX Runtime session: {active_providers}")

    inputs = sess.get_inputs()
    outputs = sess.get_outputs()
    if not inputs:
        raise ValueError(f"ONNX model {path} exposes no input tensors")
    if not outputs:
        raise ValueError(f"ONNX model {path} exposes no output tensors")

    primary_in = inputs[0]
    in_shape = list(primary_in.shape)
    in_type = str(primary_in.type)
    expected_shape = [int(expected_batch), 3, int(expected_imgsz), int(expected_imgsz)]

    if in_type != "tensor(float)":
        raise ValueError(
            f"Expected FP32 ONNX input type 'tensor(float)', got {in_type!r} (quantized or FP16 models are rejected)"
        )
    if len(in_shape) != 4 or any(isinstance(dim, bool) or not isinstance(dim, int) for dim in in_shape):
        raise ValueError(
            f"Expected static 4D integer ONNX input shape {expected_shape}, got dynamic/non-4D shape {in_shape!r}"
        )
    if in_shape != expected_shape:
        raise ValueError(
            f"ONNX input shape mismatch: expected {expected_shape}, got {in_shape}"
        )

    rng = np.random.default_rng(42)
    dummy_input = rng.random(tuple(expected_shape), dtype=np.float32)
    ort_outputs = sess.run(None, {primary_in.name: dummy_input})
    if not ort_outputs:
        raise RuntimeError("ONNX Runtime test inference returned no output arrays")

    output_specs: list[dict[str, Any]] = []
    for meta_out, arr in zip(outputs, ort_outputs):
        np_arr = np.asarray(arr)
        if not bool(np.all(np.isfinite(np_arr))):
            raise RuntimeError(f"Non-finite (NaN/Inf) values detected in ONNX output tensor {meta_out.name!r}")
        output_specs.append(
            {
                "name": str(meta_out.name),
                "declared_shape": list(meta_out.shape),
                "declared_type": str(meta_out.type),
                "runtime_shape": list(np_arr.shape),
                "runtime_dtype": str(np_arr.dtype),
                "all_finite": True,
            }
        )

    return {
        "valid": True,
        "onnx_path": str(path),
        "onnx_checker_passed": True,
        "ir_version": int(getattr(onnx_model, "ir_version", 0) or 0),
        "producer_name": str(getattr(onnx_model, "producer_name", "")),
        "producer_version": str(getattr(onnx_model, "producer_version", "")),
        "opset_version": primary_opset,
        "opset_imports": opset_imports,
        "providers": active_providers,
        "input": {
            "name": str(primary_in.name),
            "shape": in_shape,
            "type": in_type,
            "precision": "fp32",
            "is_static": True,
        },
        "outputs": output_specs,
        "classes": verified_classes,
        "metadata_props": metadata_props,
        "finite_test_inference_passed": True,
    }


def select_parity_validation_samples(
    val_inspection: dict[str, Any],
    *,
    both_count: int = 12,
    smoke_only_count: int = 12,
    negative_count: int = 8,
) -> dict[str, Any]:
    """Deterministically select validation samples across ``both``, ``smoke_only``, and ``negative``."""
    samples_by_cat = val_inspection["samples_by_category"]
    counts = val_inspection["counts"]

    plan = [
        ("both", int(both_count)),
        ("smoke_only", int(smoke_only_count)),
        ("negative", int(negative_count)),
    ]
    selected: list[dict[str, Any]] = []
    for cat, req_n in plan:
        if req_n == 0:
            continue
        pool = list(samples_by_cat.get(cat, []))
        if len(pool) < req_n:
            raise ValueError(
                f"Validation split has only {len(pool)} image(s) in category {cat!r}, "
                f"cannot select {req_n} deterministic parity sample(s)."
            )
        # Deterministic evenly-spaced selection across sorted stems
        indices = [(i * len(pool)) // req_n for i in range(req_n)]
        for idx in indices:
            item = dict(pool[idx])
            item["category"] = cat
            selected.append(item)

    limitations: list[str] = []
    if counts.get("fire_only", 0) == 0:
        limitations.append(
            "Grouped validation split contains 0 standalone fire-only images "
            f"(both={counts.get('both', 0)}, smoke_only={counts.get('smoke_only', 0)}, "
            f"negative={counts.get('negative', 0)}); fire class parity is evaluated via "
            f"the {both_count} 'both' (fire + smoke) scenes."
        )

    return {
        "selected_samples": selected,
        "selected_counts": {
            "both": int(both_count),
            "smoke_only": int(smoke_only_count),
            "negative": int(negative_count),
            "fire_only": 0,
            "total": len(selected),
        },
        "val_split_counts": counts,
        "limitations": limitations,
    }


def _solve_max_weight_bipartite(weights: np.ndarray) -> list[tuple[int, int]]:
    """Solve exact 1-to-1 maximum-weight bipartite assignment via Kuhn-Munkres (Hungarian).

    Only edges with strictly positive weight (``weights[r, c] > 0``) are returned.
    """
    if weights.size == 0:
        return []
    n_rows, n_cols = weights.shape
    if n_rows == 0 or n_cols == 0:
        return []

    max_w = float(np.max(weights))
    if max_w <= 0.0:
        return []

    k = max(n_rows, n_cols)
    cost = np.full((k, k), max_w, dtype=np.float64)
    cost[:n_rows, :n_cols] = max_w - weights.astype(np.float64)

    u = [0.0] * (k + 1)
    v = [0.0] * (k + 1)
    p = [0] * (k + 1)
    way = [0] * (k + 1)

    for i in range(1, k + 1):
        p[0] = i
        j0 = 0
        minv = [float("inf")] * (k + 1)
        used = [False] * (k + 1)
        while True:
            used[j0] = True
            i0 = p[j0]
            delta = float("inf")
            j1 = 0
            row = cost[i0 - 1]
            for j in range(1, k + 1):
                if not used[j]:
                    cur = float(row[j - 1]) - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j] = cur
                        way[j] = j0
                    if minv[j] < delta:
                        delta = minv[j]
                        j1 = j
            for j in range(k + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break

    pairs: list[tuple[int, int]] = []
    for j in range(1, n_cols + 1):
        r = p[j] - 1
        c = j - 1
        if 0 <= r < n_rows and float(weights[r, c]) > 0.0:
            pairs.append((r, c))
    pairs.sort(key=lambda item: (item[0], item[1]))
    return pairs


def match_image_detections(
    pt_dets: list[dict[str, Any]],
    onnx_dets: list[dict[str, Any]],
    *,
    iou_threshold: float = 0.95,
) -> dict[str, Any]:
    """Perform class-aware optimal 1-to-1 maximum-IoU bipartite matching between PyTorch and ONNX detections."""
    pt_by_cls: dict[int, list[int]] = {}
    onnx_by_cls: dict[int, list[int]] = {}
    for p_idx, p_det in enumerate(pt_dets):
        pt_by_cls.setdefault(int(p_det["class_id"]), []).append(p_idx)
    for o_idx, o_det in enumerate(onnx_dets):
        onnx_by_cls.setdefault(int(o_det["class_id"]), []).append(o_idx)

    # Precompute same-class pairwise IoU for matching and near-miss diagnostics
    same_cls_iou: dict[tuple[int, int], float] = {}
    matched_pt: set[int] = set()
    matched_onnx: set[int] = set()
    assigned_pairs: list[tuple[int, int, float]] = []

    all_classes = sorted(set(pt_by_cls.keys()) | set(onnx_by_cls.keys()))
    for cls_id in all_classes:
        p_indices = pt_by_cls.get(cls_id, [])
        o_indices = onnx_by_cls.get(cls_id, [])
        if not p_indices or not o_indices:
            continue

        weights = np.zeros((len(p_indices), len(o_indices)), dtype=np.float64)
        for r, p_idx in enumerate(p_indices):
            p_box = tuple(float(x) for x in pt_dets[p_idx]["bbox"])
            p_conf = float(pt_dets[p_idx]["confidence"])
            for c, o_idx in enumerate(o_indices):
                o_box = tuple(float(x) for x in onnx_dets[o_idx]["bbox"])
                o_conf = float(onnx_dets[o_idx]["confidence"])
                iou = compute_iou_xyxy(p_box, o_box)
                same_cls_iou[(p_idx, o_idx)] = iou
                if iou >= iou_threshold:
                    conf_diff = abs(p_conf - o_conf)
                    # Maximize valid match cardinality first, then total IoU, breaking exact ties by min conf diff
                    weights[r, c] = 1000.0 + float(iou) - (1e-6 * conf_diff)

        for r, c in _solve_max_weight_bipartite(weights):
            p_idx = p_indices[r]
            o_idx = o_indices[c]
            iou = same_cls_iou[(p_idx, o_idx)]
            if iou >= iou_threshold:
                matched_pt.add(p_idx)
                matched_onnx.add(o_idx)
                assigned_pairs.append((p_idx, o_idx, iou))

    assigned_pairs.sort(key=lambda item: (item[0], item[1]))
    matches: list[dict[str, Any]] = []
    for p_idx, o_idx, iou in assigned_pairs:
        p_det = pt_dets[p_idx]
        o_det = onnx_dets[o_idx]
        conf_diff = abs(float(p_det["confidence"]) - float(o_det["confidence"]))
        coord_diffs = [abs(float(a) - float(b)) for a, b in zip(p_det["bbox"], o_det["bbox"])]
        matches.append(
            {
                "pt_index": p_idx,
                "onnx_index": o_idx,
                "class_id": int(p_det["class_id"]),
                "class_name": str(p_det["class_name"]),
                "iou": round(float(iou), 6),
                "pt_confidence": round(float(p_det["confidence"]), 6),
                "onnx_confidence": round(float(o_det["confidence"]), 6),
                "abs_conf_diff": round(float(conf_diff), 6),
                "max_coord_diff_px": round(float(max(coord_diffs)), 4),
                "mean_coord_diff_px": round(float(np.mean(coord_diffs)), 4),
                "pt_bbox": [round(float(x), 3) for x in p_det["bbox"]],
                "onnx_bbox": [round(float(x), 3) for x in o_det["bbox"]],
            }
        )

    missing: list[dict[str, Any]] = []
    for p_idx in range(len(pt_dets)):
        if p_idx in matched_pt:
            continue
        p_cls = int(pt_dets[p_idx]["class_id"])
        cand_ious = [same_cls_iou[(p_idx, o_idx)] for o_idx in onnx_by_cls.get(p_cls, []) if (p_idx, o_idx) in same_cls_iou]
        best_iou = round(float(max(cand_ious)), 6) if cand_ious else None
        item = dict(pt_dets[p_idx])
        item["pt_index"] = p_idx
        item["best_candidate_iou"] = best_iou
        missing.append(item)

    additional: list[dict[str, Any]] = []
    for o_idx in range(len(onnx_dets)):
        if o_idx in matched_onnx:
            continue
        o_cls = int(onnx_dets[o_idx]["class_id"])
        cand_ious = [same_cls_iou[(p_idx, o_idx)] for p_idx in pt_by_cls.get(o_cls, []) if (p_idx, o_idx) in same_cls_iou]
        best_iou = round(float(max(cand_ious)), 6) if cand_ious else None
        item = dict(onnx_dets[o_idx])
        item["onnx_index"] = o_idx
        item["best_candidate_iou"] = best_iou
        additional.append(item)

    return {
        "matching_algorithm": "hungarian_max_iou",
        "matches": matches,
        "missing_in_onnx": missing,
        "additional_in_onnx": additional,
        "unmatched_pt": missing,
        "unmatched_onnx": additional,
    }


def evaluate_prediction_parity(
    image_records: list[dict[str, Any]],
    *,
    match_iou_threshold: float = 0.95,
    min_matched_rate: float = 0.98,
    max_mean_conf_diff: float = 0.02,
    limitations: list[str] | None = None,
) -> dict[str, Any]:
    """Compute aggregate & per-class PyTorch-vs-ONNX parity metrics and check tolerances."""
    all_matches: list[dict[str, Any]] = []
    all_missing: list[dict[str, Any]] = []
    all_additional: list[dict[str, Any]] = []
    per_image_summary: list[dict[str, Any]] = []

    class_stats: dict[str, dict[str, Any]] = {
        cname: {"pt_count": 0, "onnx_count": 0, "matched": [], "missing": 0, "additional": 0}
        for cname in CLASS_NAMES
    }

    total_pt = 0
    total_onnx = 0

    for rec in image_records:
        pt_dets = list(rec["pt_detections"])
        onnx_dets = list(rec["onnx_detections"])
        total_pt += len(pt_dets)
        total_onnx += len(onnx_dets)

        for d in pt_dets:
            cname = CANONICAL_CLASSES.get(int(d["class_id"]), str(d["class_name"]))
            if cname in class_stats:
                class_stats[cname]["pt_count"] += 1
        for d in onnx_dets:
            cname = CANONICAL_CLASSES.get(int(d["class_id"]), str(d["class_name"]))
            if cname in class_stats:
                class_stats[cname]["onnx_count"] += 1

        m_res = match_image_detections(pt_dets, onnx_dets, iou_threshold=match_iou_threshold)
        all_matches.extend(m_res["matches"])
        for miss in m_res["missing_in_onnx"]:
            all_missing.append({"image": rec["image_name"], **miss})
            cname = CANONICAL_CLASSES.get(int(miss["class_id"]), str(miss["class_name"]))
            if cname in class_stats:
                class_stats[cname]["missing"] += 1
        for extra in m_res["additional_in_onnx"]:
            all_additional.append({"image": rec["image_name"], **extra})
            cname = CANONICAL_CLASSES.get(int(extra["class_id"]), str(extra["class_name"]))
            if cname in class_stats:
                class_stats[cname]["additional"] += 1
        for mt in m_res["matches"]:
            cname = mt["class_name"]
            if cname in class_stats:
                class_stats[cname]["matched"].append(mt)

        img_matches = m_res["matches"]
        img_ious = [float(m["iou"]) for m in img_matches]
        img_confs = [float(m["abs_conf_diff"]) for m in img_matches]
        raw_dims = rec.get("orig_shape")
        dims_dict = (
            {"height": int(raw_dims[0]), "width": int(raw_dims[1])}
            if isinstance(raw_dims, (list, tuple)) and len(raw_dims) >= 2
            else None
        )
        unmatched_pt_list = list(m_res["missing_in_onnx"])
        unmatched_onnx_list = list(m_res["additional_in_onnx"])

        per_image_summary.append(
            {
                "image_name": rec["image_name"],
                "category": rec.get("category", "unknown"),
                "image_dimensions": dims_dict,
                "pt_count": len(pt_dets),
                "onnx_count": len(onnx_dets),
                "matched_count": len(img_matches),
                "missing_in_onnx": len(unmatched_pt_list),
                "additional_in_onnx": len(unmatched_onnx_list),
                "unmatched_pt_count": len(unmatched_pt_list),
                "unmatched_onnx_count": len(unmatched_onnx_list),
                "unmatched_pt_detections": unmatched_pt_list,
                "unmatched_onnx_detections": unmatched_onnx_list,
                "matches": img_matches,
                "matched_ious": [round(v, 6) for v in img_ious],
                "mean_matched_iou": round(float(np.mean(img_ious)), 6) if img_ious else None,
                "min_matched_iou": round(float(np.min(img_ious)), 6) if img_ious else None,
                "abs_conf_diffs": [round(v, 6) for v in img_confs],
                "mean_abs_conf_diff": round(float(np.mean(img_confs)), 6) if img_confs else 0.0,
                "max_abs_conf_diff": round(float(np.max(img_confs)), 6) if img_confs else 0.0,
                "exact_count_match": len(pt_dets) == len(onnx_dets),
                "has_mismatch": bool(unmatched_pt_list or unmatched_onnx_list),
            }
        )

    matched_count = len(all_matches)
    denom = max(total_pt, total_onnx)
    matched_rate = (matched_count / denom) if denom > 0 else 1.0
    pt_recall_rate = (matched_count / total_pt) if total_pt > 0 else (1.0 if total_onnx == 0 else 0.0)

    ious = [m["iou"] for m in all_matches]
    conf_diffs = [m["abs_conf_diff"] for m in all_matches]
    max_coord_diffs = [m["max_coord_diff_px"] for m in all_matches]
    mean_coord_diffs = [m["mean_coord_diff_px"] for m in all_matches]

    mean_iou = float(np.mean(ious)) if ious else None
    min_iou = float(np.min(ious)) if ious else None
    mean_conf_diff = float(np.mean(conf_diffs)) if conf_diffs else 0.0
    max_conf_diff = float(np.max(conf_diffs)) if conf_diffs else 0.0
    max_bbox_px_diff = float(np.max(max_coord_diffs)) if max_coord_diffs else 0.0
    mean_bbox_px_diff = float(np.mean(mean_coord_diffs)) if mean_coord_diffs else 0.0

    per_class_out: dict[str, Any] = {}
    for cname, st in class_stats.items():
        c_matches = st["matched"]
        c_denom = max(st["pt_count"], st["onnx_count"])
        c_ious = [m["iou"] for m in c_matches]
        c_confs = [m["abs_conf_diff"] for m in c_matches]
        per_class_out[cname] = {
            "pt_detections": st["pt_count"],
            "onnx_detections": st["onnx_count"],
            "matched_detections": len(c_matches),
            "missing_in_onnx": st["missing"],
            "additional_in_onnx": st["additional"],
            "matched_rate": round((len(c_matches) / c_denom) if c_denom > 0 else 1.0, 6),
            "mean_iou": round(float(np.mean(c_ious)), 6) if c_ious else None,
            "min_iou": round(float(np.min(c_ious)), 6) if c_ious else None,
            "mean_abs_conf_diff": round(float(np.mean(c_confs)), 6) if c_confs else 0.0,
            "max_abs_conf_diff": round(float(np.max(c_confs)), 6) if c_confs else 0.0,
        }

    failures: list[str] = []
    if matched_rate < min_matched_rate:
        failures.append(
            f"matched_detection_rate {matched_rate:.4f} < required min_matched_rate {min_matched_rate:.4f} "
            f"(matched={matched_count}, pt={total_pt}, onnx={total_onnx})"
        )
    if mean_conf_diff > max_mean_conf_diff:
        failures.append(
            f"mean_abs_conf_diff {mean_conf_diff:.6f} > allowed max_mean_conf_diff {max_mean_conf_diff:.6f}"
        )
    if min_iou is not None and min_iou < match_iou_threshold:
        failures.append(
            f"min_matched_iou {min_iou:.6f} < required match_iou_threshold {match_iou_threshold:.6f}"
        )

    return {
        "passed": len(failures) == 0,
        "failures": failures,
        "matching_algorithm": "hungarian_max_iou",
        "images_evaluated": len(image_records),
        "exact_count_match_images": sum(1 for r in per_image_summary if r["exact_count_match"]),
        "mismatched_images_count": sum(1 for r in per_image_summary if r["has_mismatch"]),
        "tolerances": {
            "match_iou_threshold": float(match_iou_threshold),
            "min_matched_rate": float(min_matched_rate),
            "max_mean_conf_diff": float(max_mean_conf_diff),
        },
        "overall": {
            "total_pt_detections": total_pt,
            "total_onnx_detections": total_onnx,
            "matched_detections": matched_count,
            "missing_in_onnx_count": len(all_missing),
            "additional_in_onnx_count": len(all_additional),
            "matched_detection_rate": round(matched_rate, 6),
            "pt_recall_match_rate": round(pt_recall_rate, 6),
            "mean_matched_iou": round(mean_iou, 6) if mean_iou is not None else None,
            "min_matched_iou": round(min_iou, 6) if min_iou is not None else None,
            "mean_abs_conf_diff": round(mean_conf_diff, 6),
            "max_abs_conf_diff": round(max_conf_diff, 6),
            "mean_bbox_coord_diff_px": round(mean_bbox_px_diff, 4),
            "max_bbox_coord_diff_px": round(max_bbox_px_diff, 4),
        },
        "per_class": per_class_out,
        "missing_in_onnx": all_missing,
        "additional_in_onnx": all_additional,
        "per_image": per_image_summary,
        "limitations": list(limitations or []),
    }


def format_parity_markdown(parity: dict[str, Any]) -> str:
    """Format ``prediction_parity.json`` into a readable Markdown report."""
    ov = parity["overall"]
    tol = parity["tolerances"]
    inf = parity.get("inference_settings", {})
    rect_val = inf.get("rect", False)
    status_str = "PASSED" if parity["passed"] else "FAILED"
    lines = [
        "# VIMAS Phase 5D — PyTorch vs. ONNX Prediction Parity Report",
        "",
        f"- **Parity Status:** **{status_str}**",
        f"- **Split Used:** `val` (`{parity['images_evaluated']}` deterministic validation images; held-out `test` split untouched)",
        f"- **Execution Device & Preprocessing:** `cpu`, `imgsz={inf.get('imgsz', 640)}`, `rect={rect_val}` (identical full-square `640x640` letterbox padding), `conf={inf.get('conf', 0.25)}`, `iou={inf.get('iou', 0.60)}`, `max_det={inf.get('max_det', 300)}`",
        f"- **Matching Algorithm:** `{parity.get('matching_algorithm', 'hungarian_max_iou')}` (class-aware 1-to-1 optimal maximum-IoU bipartite assignment)",
        f"- **Equivalence Tolerances:** `match_iou >= {tol['match_iou_threshold']}`, `matched_rate >= {tol['min_matched_rate']:.2%}`, `mean_abs_conf_diff <= {tol['max_mean_conf_diff']}`",
        "",
    ]
    if parity.get("failures"):
        lines.append("## Parity Failures")
        lines.append("")
        for f in parity["failures"]:
            lines.append(f"- **FAILURE:** {f}")
        lines.append("")

    if parity.get("limitations"):
        lines.append("## Validation Split Notes")
        lines.append("")
        for lim in parity["limitations"]:
            lines.append(f"> **Note:** {lim}")
        lines.append("")

    lines.extend(
        [
            "## Overall Parity Summary",
            "",
            "| Metric | Value |",
            "|---|---:|",
            f"| PyTorch Detections | {ov['total_pt_detections']} |",
            f"| ONNX Detections | {ov['total_onnx_detections']} |",
            f"| Matched Detections | {ov['matched_detections']} |",
            f"| Missing in ONNX | {ov['missing_in_onnx_count']} |",
            f"| Additional in ONNX | {ov['additional_in_onnx_count']} |",
            f"| Matched Detection Rate | {ov['matched_detection_rate']:.4%} |",
            f"| Mean Matched IoU | {ov['mean_matched_iou'] if ov['mean_matched_iou'] is not None else 'N/A'} |",
            f"| Min Matched IoU | {ov['min_matched_iou'] if ov['min_matched_iou'] is not None else 'N/A'} |",
            f"| Mean Abs Confidence Diff | {ov['mean_abs_conf_diff']:.6f} |",
            f"| Max Abs Confidence Diff | {ov['max_abs_conf_diff']:.6f} |",
            f"| Max BBox Coord Diff (px) | {ov['max_bbox_coord_diff_px']:.4f} |",
            "",
            "## Per-Class Parity Breakdown",
            "",
            "| Class | PT Boxes | ONNX Boxes | Matched | Missing | Additional | Match Rate | Mean IoU | Mean Conf Diff |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for cname in CLASS_NAMES:
        c = parity["per_class"].get(cname, {})
        lines.append(
            f"| `{cname}` | {c.get('pt_detections', 0)} | {c.get('onnx_detections', 0)} | "
            f"{c.get('matched_detections', 0)} | {c.get('missing_in_onnx', 0)} | {c.get('additional_in_onnx', 0)} | "
            f"{c.get('matched_rate', 0):.4%} | {c.get('mean_iou') if c.get('mean_iou') is not None else 'N/A'} | "
            f"{c.get('mean_abs_conf_diff', 0):.6f} |"
        )
    lines.append("")

    per_img = parity.get("per_image", [])
    if per_img:
        lines.extend(
            [
                "## Per-Image Parity Diagnostics",
                "",
                "| Image | Category | Dims (HxW) | PT | ONNX | Matched | Unmatched PT | Unmatched ONNX | Min IoU | Max Conf Diff |",
                "|---|---|---|---:|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for row in per_img:
            dims = row.get("image_dimensions")
            dims_str = f"{dims['height']}x{dims['width']}" if isinstance(dims, dict) else "N/A"
            min_i = row.get("min_matched_iou")
            min_i_str = f"{min_i:.4f}" if min_i is not None else "N/A"
            lines.append(
                f"| `{row['image_name']}` | `{row.get('category', 'val')}` | {dims_str} | "
                f"{row['pt_count']} | {row['onnx_count']} | {row['matched_count']} | "
                f"{row.get('unmatched_pt_count', row.get('missing_in_onnx', 0))} | "
                f"{row.get('unmatched_onnx_count', row.get('additional_in_onnx', 0))} | "
                f"{min_i_str} | {row.get('max_abs_conf_diff', 0.0):.6f} |"
            )
        lines.append("")

        mismatched = [r for r in per_img if r.get("has_mismatch")]
        if mismatched:
            lines.append("## Per-Image Mismatch Details")
            lines.append("")
            for row in mismatched:
                lines.append(
                    f"### `{row['image_name']}` (`{row.get('category', 'val')}`): "
                    f"PT={row['pt_count']}, ONNX={row['onnx_count']}, Matched={row['matched_count']}"
                )
                for u_pt in row.get("unmatched_pt_detections", []):
                    lines.append(
                        f"- **Unmatched PyTorch:** class=`{u_pt.get('class_name')}`, "
                        f"conf=`{u_pt.get('confidence'):.4f}`, bbox=`{u_pt.get('bbox')}`, "
                        f"best_same_class_iou=`{u_pt.get('best_candidate_iou')}`"
                    )
                for u_ox in row.get("unmatched_onnx_detections", []):
                    lines.append(
                        f"- **Unmatched ONNX:** class=`{u_ox.get('class_name')}`, "
                        f"conf=`{u_ox.get('confidence'):.4f}`, bbox=`{u_ox.get('bbox')}`, "
                        f"best_same_class_iou=`{u_ox.get('best_candidate_iou')}`"
                    )
                lines.append("")

    return "\n".join(lines)


def _extract_result_detections(result: Any) -> list[dict[str, Any]]:
    dets: list[dict[str, Any]] = []
    boxes = getattr(result, "boxes", None)
    if boxes is None:
        return dets
    for box in boxes:
        cls_raw = getattr(box.cls[0], "item", lambda: box.cls[0])() if hasattr(box.cls, "__getitem__") else box.cls
        conf_raw = getattr(box.conf[0], "item", lambda: box.conf[0])() if hasattr(box.conf, "__getitem__") else box.conf
        xyxy_raw = box.xyxy[0] if hasattr(box.xyxy, "__getitem__") and np.ndim(box.xyxy) > 1 else box.xyxy
        coords = xyxy_raw.tolist() if hasattr(xyxy_raw, "tolist") else [float(x) for x in xyxy_raw]
        cid = int(cls_raw)
        dets.append(
            {
                "class_id": cid,
                "class_name": CANONICAL_CLASSES.get(cid, str(cid)),
                "confidence": float(conf_raw),
                "bbox": [float(c) for c in coords[:4]],
            }
        )
    return dets


def _render_side_by_side(pt_bgr: np.ndarray, onnx_bgr: np.ndarray, label_left: str, label_right: str) -> np.ndarray:
    h = max(pt_bgr.shape[0], onnx_bgr.shape[0])
    if pt_bgr.shape[0] != h or onnx_bgr.shape[0] != h:
        try:
            import cv2

            pt_bgr = cv2.resize(pt_bgr, (int(pt_bgr.shape[1] * h / pt_bgr.shape[0]), h))
            onnx_bgr = cv2.resize(onnx_bgr, (int(onnx_bgr.shape[1] * h / onnx_bgr.shape[0]), h))
        except ImportError:
            pass

    header_h = 34
    sep_w = 6
    canvas = np.full((h + header_h, pt_bgr.shape[1] + sep_w + onnx_bgr.shape[1], 3), 28, dtype=np.uint8)
    canvas[header_h : header_h + pt_bgr.shape[0], : pt_bgr.shape[1]] = pt_bgr
    canvas[header_h : header_h + onnx_bgr.shape[0], pt_bgr.shape[1] + sep_w :] = onnx_bgr
    canvas[:, pt_bgr.shape[1] : pt_bgr.shape[1] + sep_w] = 220

    try:
        import cv2

        cv2.putText(canvas, label_left, (10, 23), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
        cv2.putText(canvas, label_right, (pt_bgr.shape[1] + sep_w + 10, 23), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (100, 255, 180), 2)
    except ImportError:
        pass
    return canvas


def _read_image_hw(image_path: Path) -> tuple[int, int] | None:
    """Read ``(height, width)`` of an image on disk when OpenCV is available."""
    try:
        import cv2

        arr = cv2.imread(str(image_path))
        if arr is not None and arr.ndim >= 2:
            return int(arr.shape[0]), int(arr.shape[1])
    except ImportError:
        pass
    return None


def _summarize_parity_mismatches(parity: dict[str, Any], *, max_items: int = 12) -> str:
    """Build a concise per-image mismatch summary for exception diagnostics."""
    mismatched = [r for r in parity.get("per_image", []) if r.get("has_mismatch")]
    if not mismatched:
        high_conf = [
            r
            for r in parity.get("per_image", [])
            if float(r.get("max_abs_conf_diff", 0.0)) > float(parity["tolerances"]["max_mean_conf_diff"])
        ]
        if not high_conf:
            return "no unmatched boxes (check confidence drift)"
        parts = [
            f"{r['image_name']} ({r.get('category', 'val')}): matched={r['matched_count']}, max_conf_diff={r['max_abs_conf_diff']:.4f}"
            for r in high_conf[:max_items]
        ]
        return f"confidence-drift images ({len(high_conf)}): " + "; ".join(parts)

    parts = []
    for r in mismatched[:max_items]:
        u_pt = r.get("unmatched_pt_count", r.get("missing_in_onnx", 0))
        u_ox = r.get("unmatched_onnx_count", r.get("additional_in_onnx", 0))
        parts.append(
            f"{r['image_name']} ({r.get('category', 'val')}): "
            f"pt={r['pt_count']}, onnx={r['onnx_count']}, matched={r['matched_count']}, "
            f"unmatched_pt={u_pt}, unmatched_onnx={u_ox}"
        )
    suffix = f" ... (+{len(mismatched) - max_items} more)" if len(mismatched) > max_items else ""
    return f"mismatched_images={len(mismatched)}/{parity.get('images_evaluated', 0)} [{'; '.join(parts)}{suffix}]"


def run_pytorch_onnx_parity(
    weights_path: Path,
    onnx_path: Path,
    selected_samples: list[dict[str, Any]],
    output_dir: Path,
    *,
    imgsz: int = 640,
    rect: bool = False,
    conf: float = 0.25,
    iou: float = 0.60,
    max_det: int = 300,
    match_iou_threshold: float = 0.95,
    min_matched_rate: float = 0.98,
    max_mean_conf_diff: float = 0.02,
    preview_count: int = 8,
    limitations: list[str] | None = None,
    allow_parity_failure: bool = False,
) -> dict[str, Any]:
    """Run PyTorch and ONNX models on CPU over identical ``val`` samples with ``rect=False`` and verify parity."""
    if bool(rect):
        raise ValueError(
            "Static 640x640 ONNX parity requires rect=False so native PyTorch uses the same full square "
            "640x640 letterbox padding as static ONNX instead of minimum-rectangle (rect=True) padding."
        )

    resolved_weights = Path(weights_path).expanduser().resolve()
    resolved_onnx = Path(onnx_path).expanduser().resolve()
    resolved_out = Path(output_dir).expanduser().resolve()
    if not resolved_weights.is_file():
        raise FileNotFoundError(f"PyTorch checkpoint does not exist for parity check: {resolved_weights}")
    if not resolved_onnx.is_file():
        raise FileNotFoundError(f"Exported ONNX file does not exist for parity check: {resolved_onnx}")

    from ultralytics import YOLO  # type: ignore[import-not-found]

    pt_model = YOLO(str(resolved_weights))
    onnx_model = YOLO(str(resolved_onnx), task="detect")

    resolved_out.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []
    previews_dir = resolved_out / "parity_previews"
    if previews_dir.exists():
        shutil.rmtree(previews_dir)
    previews_dir.mkdir(parents=True, exist_ok=True)
    saved_previews: list[dict[str, Any]] = []

    # Choose evenly spaced preview indices across the selected samples
    preview_indices: set[int] = set()
    if preview_count > 0 and selected_samples:
        k = min(preview_count, len(selected_samples))
        preview_indices = {(i * len(selected_samples)) // k for i in range(k)}

    for idx, sample in enumerate(selected_samples):
        img_file = Path(sample["image_path"]).expanduser().resolve()
        if not img_file.is_file():
            raise FileNotFoundError(f"Parity validation sample image does not exist: {img_file}")

        disk_hw = _read_image_hw(img_file)
        pred_kwargs: dict[str, Any] = {
            "source": str(img_file),
            "imgsz": int(imgsz),
            "rect": False,
            "conf": float(conf),
            "iou": float(iou),
            "max_det": int(max_det),
            "device": "cpu",
            "verbose": False,
        }
        pt_res = pt_model.predict(**dict(pred_kwargs))[0]
        onnx_res = onnx_model.predict(**dict(pred_kwargs))[0]

        pt_orig = getattr(pt_res, "orig_shape", None)
        onnx_orig = getattr(onnx_res, "orig_shape", None)
        if pt_orig is not None and onnx_orig is not None:
            if tuple(int(x) for x in pt_orig[:2]) != tuple(int(x) for x in onnx_orig[:2]):
                raise RuntimeError(
                    f"Original image shape mismatch between PyTorch ({pt_orig}) and ONNX ({onnx_orig}) "
                    f"for {img_file}"
                )
        effective_hw: tuple[int, int] | None = None
        if pt_orig is not None and len(pt_orig) >= 2:
            effective_hw = (int(pt_orig[0]), int(pt_orig[1]))
            if disk_hw is not None and effective_hw != disk_hw:
                raise RuntimeError(
                    f"Loaded image shape {effective_hw} does not match disk image dimensions {disk_hw} for {img_file}"
                )
        elif disk_hw is not None:
            effective_hw = disk_hw

        pt_dets = _extract_result_detections(pt_res)
        onnx_dets = _extract_result_detections(onnx_res)
        records.append(
            {
                "image_name": sample["image_name"],
                "image_path": str(img_file),
                "orig_shape": list(effective_hw) if effective_hw is not None else None,
                "category": sample.get("category", "val"),
                "pt_detections": pt_dets,
                "onnx_detections": onnx_dets,
            }
        )

        if idx in preview_indices:
            pt_plot = pt_res.plot()
            onnx_plot = onnx_res.plot()
            sbs = _render_side_by_side(
                pt_plot,
                onnx_plot,
                f"PyTorch FP32 ({len(pt_dets)} det) - {sample['image_name']}",
                f"ONNX FP32 ({len(onnx_dets)} det) - {sample.get('category', 'val')}",
            )
            out_file = previews_dir / f"parity_{sample.get('category', 'val')}__{Path(sample['image_name']).stem}.jpg"
            _save_bgr_image(sbs, out_file)
            saved_previews.append(
                {
                    "image_name": sample["image_name"],
                    "category": sample.get("category", "val"),
                    "pt_count": len(pt_dets),
                    "onnx_count": len(onnx_dets),
                    "preview_relpath": out_file.relative_to(resolved_out).as_posix(),
                }
            )

    report = evaluate_prediction_parity(
        records,
        match_iou_threshold=match_iou_threshold,
        min_matched_rate=min_matched_rate,
        max_mean_conf_diff=max_mean_conf_diff,
        limitations=limitations,
    )
    parity_json_path = resolved_out / "prediction_parity.json"
    parity_md_path = resolved_out / "prediction_parity_report.md"
    report["inference_settings"] = {
        "split": "val",
        "device": "cpu",
        "imgsz": int(imgsz),
        "rect": False,
        "letterbox_mode": "square_full_padding_640x640",
        "conf": float(conf),
        "iou": float(iou),
        "max_det": int(max_det),
        "matching_algorithm": "hungarian_max_iou",
    }
    report["report_paths"] = {
        "prediction_parity_json": str(parity_json_path),
        "prediction_parity_report_md": str(parity_md_path),
    }
    report["parity_previews"] = saved_previews

    atomic_write_json(parity_json_path, report)
    atomic_write_text(parity_md_path, format_parity_markdown(report))

    if not report["passed"] and not allow_parity_failure:
        mismatch_summary = _summarize_parity_mismatches(report)
        raise ParityCheckError(
            "PyTorch vs. ONNX prediction equivalence FAILED: "
            + "; ".join(report["failures"])
            + f" | Per-image diagnostics: {mismatch_summary}"
            + f" | Reports saved to: json={parity_json_path}, markdown={parity_md_path}"
        )
    return report


def write_export_sha256_manifest(directory: Path) -> dict[str, Any]:
    """Write ``SHA256SUMS.txt`` covering all files in ``directory`` (excluding receipts)."""
    root = directory.expanduser().resolve()
    excluded = {"SHA256SUMS.txt", "export_verification.json"}
    entries: list[dict[str, Any]] = []
    lines: list[str] = []

    for file_path in sorted(root.rglob("*")):
        if not file_path.is_file() or file_path.name.startswith("."):
            continue
        rel = file_path.relative_to(root).as_posix()
        if rel in excluded:
            continue
        digest = sha256_file(file_path)
        size = file_path.stat().st_size
        entries.append({"relative_path": rel, "size_bytes": size, "sha256": digest})
        lines.append(f"{digest}  {rel}")

    atomic_write_text(root / "SHA256SUMS.txt", ("\n".join(lines) + ("\n" if lines else "")))
    return {"root": str(root), "file_count": len(entries), "files": entries}


def export_verified_onnx_artifacts(
    src_dir: Path,
    dst_dir: Path,
    *,
    allow_failed_parity: bool = False,
) -> dict[str, Any]:
    """Atomically copy all export artifacts to ``dst_dir`` and verify destination SHA-256."""
    src_root = src_dir.expanduser().resolve()
    dst_root = dst_dir.expanduser().resolve()

    parity_json = src_root / "prediction_parity.json"
    if not parity_json.is_file():
        raise FileNotFoundError(
            f"Refusing to write export_verification.json: missing {parity_json}. Run prediction parity first."
        )
    parity_payload = json.loads(parity_json.read_text(encoding="utf-8"))
    if parity_payload.get("passed") is not True and not allow_failed_parity:
        raise ParityCheckError(
            f"Refusing to export verification receipt: {parity_json} records passed={parity_payload.get('passed')!r}."
        )

    dst_root.mkdir(parents=True, exist_ok=True)

    verified_files: list[dict[str, Any]] = []
    for src_file in sorted(src_root.rglob("*")):
        if not src_file.is_file() or src_file.name.startswith("."):
            continue
        rel = src_file.relative_to(src_root)
        if rel.as_posix() == "export_verification.json":
            continue
        dst_file = dst_root / rel
        if src_root == dst_root:
            info = file_digest_info(dst_file)
            assert info is not None
            verified_files.append(
                {
                    "relative_path": rel.as_posix(),
                    "size_bytes": info["size_bytes"],
                    "sha256": info["sha256"],
                }
            )
            continue

        copy_info = atomic_copy_file(src_file, dst_file, verify_sha256=True)
        dest_sha = sha256_file(dst_file)
        dest_size = dst_file.stat().st_size
        if dest_sha != copy_info["sha256"] or dest_size != copy_info["size_bytes"]:
            raise IOError(
                f"Destination SHA-256 verification failed for {dst_file}: "
                f"expected={copy_info['sha256']}, actual={dest_sha}"
            )
        verified_files.append(
            {
                "relative_path": rel.as_posix(),
                "size_bytes": dest_size,
                "sha256": dest_sha,
            }
        )

    receipt = {
        "verified_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_dir": str(src_root),
        "drive_export_dir": str(dst_root),
        "files_verified": len(verified_files),
        "files": verified_files,
    }
    atomic_write_json(dst_root / "export_verification.json", receipt)
    if src_root != dst_root:
        atomic_write_json(src_root / "export_verification.json", receipt)
    return receipt


def _collect_environment_versions(device: str) -> dict[str, Any]:
    env: dict[str, Any] = {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "export_device": device,
    }
    for mod_name in ("torch", "ultralytics", "onnx", "onnxruntime", "onnxslim"):
        try:
            mod = __import__(mod_name)
            env[mod_name] = getattr(mod, "__version__", "installed")
            if mod_name == "torch":
                env["cuda"] = getattr(getattr(mod, "version", None), "cuda", None)
                if hasattr(mod, "cuda") and mod.cuda.is_available():
                    env["gpu_model"] = mod.cuda.get_device_name(0)
        except ImportError:
            env[mod_name] = None
    return env


def run_export_and_validation(config: ExportConfig, *, dry_run: bool = False) -> dict[str, Any]:
    """Run full Phase 5D export, structural ONNX validation, CPU parity, and verified export."""
    validated = validate_export_config(config)
    weights_path = Path(validated["weights"])
    source_data_yaml = Path(validated["source_data_yaml"])
    val_img_dir = Path(validated["val_images_dir"])
    val_lbl_dir = Path(validated["val_labels_dir"])
    output_dir = Path(validated["output_dir"])
    onnx_output_path = Path(validated["onnx_output_path"])
    runtime_yaml_opt = Path(validated["runtime_data_yaml"]) if validated["runtime_data_yaml"] else None
    drive_export_dir = Path(validated["drive_export_dir"]) if validated["drive_export_dir"] else None
    summary_out = Path(validated["summary_out"]) if validated["summary_out"] else None

    val_inspection = inspect_split_categories(val_img_dir, val_lbl_dir)
    val_counts = val_inspection["counts"]
    if config.expected_val_counts:
        mismatches = {
            k: {"expected": int(v), "actual": val_counts.get(k)}
            for k, v in config.expected_val_counts.items()
            if val_counts.get(k) != int(v)
        }
        if mismatches:
            raise ValueError(f"Validation split category counts mismatch: {mismatches}")

    parity_selection = select_parity_validation_samples(
        val_inspection,
        both_count=config.parity_both_count,
        smoke_only_count=config.parity_smoke_only_count,
        negative_count=config.parity_negative_count,
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    effective_data_yaml, effective_splits = prepare_effective_data_yaml(
        source_data_yaml,
        fallback_dir=output_dir,
        runtime_data_yaml=runtime_yaml_opt,
        require_all_splits=True,
    )
    validated["data"] = str(effective_data_yaml)
    validated["effective_data_yaml"] = str(effective_data_yaml)
    validated["resolved_splits"] = effective_splits
    validated["environment"] = _collect_environment_versions(validated["export_device"])
    atomic_write_json(output_dir / "export_config.json", validated)

    if dry_run:
        dry_summary = {
            "status": "dry_run_ok",
            "parity_split": "val",
            "test_split_untouched": True,
            "weights_path": str(weights_path),
            "weights_sha256_pre": validated["weights_sha256_pre"],
            "onnx_output_path": str(onnx_output_path),
            "effective_data_yaml": str(effective_data_yaml),
            "val_split_counts": val_counts,
            "parity_selected_counts": parity_selection["selected_counts"],
            "limitations": parity_selection["limitations"],
            "config": validated,
        }
        if summary_out is not None:
            atomic_write_json(summary_out, dry_summary)
        return dry_summary

    # 1. Export best.pt -> fire_smoke_yolo26n_fp32_640.onnx
    export_result = export_checkpoint_to_onnx(
        weights_path,
        onnx_output_path,
        imgsz=config.imgsz,
        batch=config.batch,
        dynamic=config.dynamic,
        simplify=config.simplify,
        opset=config.opset,
        device=config.export_device,
        allow_cpu_export=config.allow_cpu_export,
    )

    # 2. Structural ONNX & CPU ORT validation
    onnx_validation = validate_onnx_artifact(
        onnx_output_path,
        expected_imgsz=config.imgsz,
        expected_batch=config.batch,
    )
    atomic_write_json(output_dir / "onnx_validation.json", onnx_validation)

    # 3. PyTorch vs ONNX CPU prediction parity on deterministic val samples
    parity_report = run_pytorch_onnx_parity(
        weights_path,
        onnx_output_path,
        parity_selection["selected_samples"],
        output_dir,
        imgsz=config.imgsz,
        rect=config.parity_rect,
        conf=config.parity_conf,
        iou=config.parity_iou,
        max_det=config.parity_max_det,
        match_iou_threshold=config.match_iou_threshold,
        min_matched_rate=config.min_matched_rate,
        max_mean_conf_diff=config.max_mean_conf_diff,
        preview_count=config.parity_preview_count,
        limitations=parity_selection["limitations"],
        allow_parity_failure=config.allow_parity_failure,
    )

    # 4. Verify source checkpoint SHA-256 again after export + parity inference
    final_weights_sha = sha256_file(weights_path)
    if final_weights_sha != validated["weights_sha256_pre"]:
        raise RuntimeError(
            f"Source checkpoint SHA-256 changed! pre={validated['weights_sha256_pre']}, post={final_weights_sha}"
        )

    env_versions = _collect_environment_versions(validated["export_device"])
    validated["environment"] = env_versions
    validated["export_duration_seconds"] = export_result["export_duration_seconds"]
    validated["opset_actual"] = onnx_validation["opset_version"]
    atomic_write_json(output_dir / "export_config.json", validated)

    model_metadata = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_checkpoint": {
            "path": str(weights_path),
            "sha256_pre": validated["weights_sha256_pre"],
            "sha256_post": final_weights_sha,
            "unmodified": True,
            "size_bytes": export_result["source_weights_size_bytes"],
            "size_mb": export_result["source_weights_size_mb"],
        },
        "exported_onnx": {
            "filename": validated["onnx_filename"],
            "path": str(onnx_output_path),
            "sha256": export_result["onnx_sha256"],
            "size_bytes": export_result["onnx_size_bytes"],
            "size_mb": export_result["onnx_size_mb"],
            "onnx_to_pt_size_ratio": export_result["onnx_to_pt_size_ratio"],
            "export_duration_seconds": export_result["export_duration_seconds"],
            "precision": "fp32",
            "quantization": "disabled",
            "opset_version": onnx_validation["opset_version"],
            "input": onnx_validation["input"],
            "outputs": onnx_validation["outputs"],
            "classes": onnx_validation["classes"],
            "metadata_props": onnx_validation["metadata_props"],
        },
        "parity_passed": parity_report["passed"],
        "parity_matched_rate": parity_report["overall"]["matched_detection_rate"],
        "parity_mean_abs_conf_diff": parity_report["overall"]["mean_abs_conf_diff"],
        "deployed_to_production": False,
        "environment": env_versions,
    }
    atomic_write_json(output_dir / "model_metadata.json", model_metadata)

    # 5. Write SHA256SUMS.txt and verify/export to Drive if configured
    sha_manifest = write_export_sha256_manifest(output_dir)
    target_verify_dir = drive_export_dir if drive_export_dir is not None else output_dir
    verification_receipt = export_verified_onnx_artifacts(
        output_dir,
        target_verify_dir,
        allow_failed_parity=config.allow_parity_failure,
    )

    summary = {
        "status": "completed",
        "model_metadata": model_metadata,
        "onnx_validation": onnx_validation,
        "prediction_parity_overall": parity_report["overall"],
        "parity_passed": parity_report["passed"],
        "sha256_manifest_files": sha_manifest["file_count"],
        "export_verification": {
            "drive_export_dir": verification_receipt["drive_export_dir"],
            "files_verified": verification_receipt["files_verified"],
            "verified_at_utc": verification_receipt["verified_at_utc"],
        },
    }
    if summary_out is not None:
        atomic_write_json(summary_out, summary)
    return summary


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Export and validate Fire & Smoke FP32 ONNX model (Phase 5D).")
    parser.add_argument("--weights", required=True, help="Path to trained best.pt")
    parser.add_argument("--data", default=None, help="Path to data.yaml or runtime YAML (required for full parity pipeline)")
    parser.add_argument("--output-dir", default=None, help="Output directory for ONNX + validation/parity reports")
    parser.add_argument("--drive-export-dir", default=None, help="Optional Google Drive destination for verified export")
    parser.add_argument("--onnx-filename", default=DEFAULT_ONNX_FILENAME)
    parser.add_argument("--runtime-data-yaml", default=None)
    parser.add_argument("--expected-weights-sha256", default=None)
    parser.add_argument("--expected-val-counts-json", default=None)
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--batch", type=int, default=1)
    parser.add_argument("--dynamic", action="store_true", help="Disallowed in Phase 5D (static 640x640 required)")
    parser.add_argument("--no-simplify", action="store_true", help="Disable ONNX graph simplification")
    parser.add_argument("--opset", type=int, default=None, help="Optional opset override (default: Ultralytics auto)")
    parser.add_argument("--export-device", default="0")
    parser.add_argument("--parity-conf", type=float, default=0.25)
    parser.add_argument("--parity-iou", type=float, default=0.60)
    parser.add_argument("--parity-max-det", type=int, default=300)
    parser.add_argument("--parity-both-count", type=int, default=12)
    parser.add_argument("--parity-smoke-only-count", type=int, default=12)
    parser.add_argument("--parity-negative-count", type=int, default=8)
    parser.add_argument("--parity-preview-count", type=int, default=8)
    parser.add_argument("--match-iou-threshold", type=float, default=0.95)
    parser.add_argument("--min-matched-rate", type=float, default=0.98)
    parser.add_argument("--max-mean-conf-diff", type=float, default=0.02)
    parser.add_argument("--summary-out", default=None)
    parser.add_argument("--json-out", default=None)
    parser.add_argument("--allow-cpu-export", action="store_true")
    parser.add_argument("--allow-parity-failure", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.data is not None or args.output_dir is not None or args.dry_run:
        if not args.data or not args.output_dir:
            parser.error("--data and --output-dir are required for the Phase 5D export & parity workflow")
        expected_val = json.loads(args.expected_val_counts_json) if args.expected_val_counts_json else None
        cfg = ExportConfig(
            weights=args.weights,
            data=args.data,
            output_dir=args.output_dir,
            onnx_filename=args.onnx_filename,
            imgsz=args.imgsz,
            batch=args.batch,
            dynamic=args.dynamic,
            simplify=not args.no_simplify,
            opset=args.opset,
            export_device=args.export_device,
            parity_conf=args.parity_conf,
            parity_iou=args.parity_iou,
            parity_max_det=args.parity_max_det,
            parity_both_count=args.parity_both_count,
            parity_smoke_only_count=args.parity_smoke_only_count,
            parity_negative_count=args.parity_negative_count,
            parity_preview_count=args.parity_preview_count,
            match_iou_threshold=args.match_iou_threshold,
            min_matched_rate=args.min_matched_rate,
            max_mean_conf_diff=args.max_mean_conf_diff,
            expected_weights_sha256=args.expected_weights_sha256,
            expected_val_counts=expected_val,
            runtime_data_yaml=args.runtime_data_yaml,
            drive_export_dir=args.drive_export_dir,
            summary_out=args.summary_out or args.json_out,
            allow_cpu_export=args.allow_cpu_export,
            allow_parity_failure=args.allow_parity_failure,
            overwrite=args.overwrite,
        )
        summary = run_export_and_validation(cfg, dry_run=args.dry_run)
        print(json.dumps(summary, indent=2))
        return 0

    onnx_path = export_to_onnx(
        args.weights,
        imgsz=args.imgsz,
        dynamic=args.dynamic,
        simplify=not args.no_simplify,
        opset=args.opset,
    )
    output: dict[str, Any] = {
        "pt_weights": str(Path(args.weights).expanduser().resolve()),
        "onnx_fp32": str(onnx_path),
    }
    try:
        output["onnx_info"] = inspect_onnx_input_shape(onnx_path)
    except RuntimeError as exc:
        output["onnx_info_error"] = str(exc)

    print(json.dumps(output, indent=2))
    out_json = args.json_out or args.summary_out
    if out_json:
        atomic_write_json(Path(out_json), output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
