"""Phase 5E Fire & Smoke FP32 ONNX CPU Benchmarking CLI for VIMAS.

Benchmarks the verified static ``1x3x640x640`` FP32 ONNX Fire & Smoke detector on CPU
using ONNX Runtime ``CPUExecutionProvider`` only, clearly separating:

  1. ``raw_ort_graph``: Raw ONNX Runtime ``session.run()`` latency on pre-letterboxed
     ``[1, 3, 640, 640]`` FP32 tensors in RAM (never reported as full VIMAS FPS).
  2. ``end_to_end_cpu_pipeline``: Full square ``640x640`` letterbox preprocessing
     + ``CPUExecutionProvider`` graph execution + confidence/NMS/coordinate postprocessing
     from in-memory BGR frames (with disk JPEG decode timed separately).
  3. ``vimas_interface``: Actual ``app.services.ai.fire_smoke.FireSmokeDetector``
     interface check/benchmark when ``ultralytics`` is installed in an isolated env,
     or explicit architectural compatibility report when absent.

Preserves the ONNX artifact, dataset, and all production VIMAS model directories untouched.
"""

from __future__ import annotations

import argparse
import ast
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import resource
import sys
import time
from typing import Any

import cv2
import numpy as np
import psutil
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

try:
    from .evaluate_fire_smoke import CLASS_NAMES, inspect_split_categories
    from .train_fire_smoke import (
        PROTECTED_WEIGHTS_NAME,
        atomic_write_json,
        atomic_write_text,
        sha256_file,
    )
    from .validate_dataset import CANONICAL_CLASSES
except ImportError:  # pragma: no cover - direct CLI execution
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from evaluate_fire_smoke import CLASS_NAMES, inspect_split_categories
    from train_fire_smoke import (
        PROTECTED_WEIGHTS_NAME,
        atomic_write_json,
        atomic_write_text,
        sha256_file,
    )
    from validate_dataset import CANONICAL_CLASSES

DEFAULT_EXPECTED_ONNX_SHA256 = "b9c6421f5666ce9f1664dc1d304f47d3be859552df87332226b99baa9deeffa9"
DEFAULT_DATASET_DIR = Path(
    os.environ.get("VIMAS_DFIRE_DATASET_DIR", str(Path.home() / "datasets" / "dfire_grouped"))
).expanduser()
DEFAULT_BENCHMARK_ROOT = Path.home() / "vimas-benchmarks" / "phase5e"
DEFAULT_INTRA_THREADS = (1, 2, 4)
EXPECTED_STATIC_INPUT_SHAPE = [1, 3, 640, 640]
EXPECTED_INPUT_TYPE = "tensor(float)"


class BenchmarkPreflightError(RuntimeError):
    """Raised when ONNX artifact, provider, dataset, or output-path preflight checks fail."""


@dataclass
class BenchmarkConfig:
    onnx_model: str
    dataset_dir: str = str(DEFAULT_DATASET_DIR)
    output_dir: str | None = None
    expected_sha256: str | None = DEFAULT_EXPECTED_ONNX_SHA256
    split: str = "val"
    intra_threads: tuple[int, ...] = DEFAULT_INTRA_THREADS
    inter_threads: int = 1
    allow_smt_threads: bool = False
    both_count: int = 32
    smoke_only_count: int = 32
    negative_count: int = 32
    warmup_iterations: int = 10
    repetitions: int = 3
    conf_threshold: float = 0.25
    iou_threshold: float = 0.60
    max_det: int = 300
    benchmark_vimas_interface: bool = True
    require_vimas_interface: bool = False
    render_plots: bool = True
    overwrite: bool = False


VIMAS_INTERFACE_SETUP_INSTRUCTIONS = (
    "Tier 3 (actual VIMAS FireSmokeDetector wrapper) requires full VIMAS backend dependencies "
    "including pydantic, pydantic-settings, sqlalchemy, ultralytics==8.4.225, and torch CPU. "
    "Install them only in a dedicated isolated environment if benchmarking Tier 3 (do not pollute "
    "the lightweight Phase 5E ONNX-only venv or main backend .venv)."
)


def parse_thread_list(raw: str | list[int] | tuple[int, ...]) -> tuple[int, ...]:
    """Parse a comma-separated string or sequence of intra-op thread counts."""
    if isinstance(raw, (list, tuple)):
        items = [int(x) for x in raw]
    elif isinstance(raw, str):
        parts = [p.strip() for p in raw.split(",") if p.strip()]
        if not parts:
            raise ValueError("intra_threads cannot be empty")
        try:
            items = [int(p) for p in parts]
        except ValueError as exc:
            raise ValueError(f"Invalid integer in intra_threads={raw!r}") from exc
    else:
        raise ValueError(f"Unsupported intra_threads specification: {raw!r}")

    if not items:
        raise ValueError("At least one intra-op thread value must be requested")
    return tuple(items)


def validate_and_plan_threads(
    requested_threads: list[int] | tuple[int, ...],
    *,
    physical_cores: int | None,
    logical_cores: int | None,
    allow_smt_threads: bool = False,
) -> dict[str, Any]:
    """Validate requested intra-op thread counts against host physical/logical CPU resources.

    Deduplicates repeated counts, rejects non-positive values, and skips counts that exceed
    physical CPU cores (unless ``allow_smt_threads=True``, which caps at logical cores).
    """
    if not requested_threads:
        raise ValueError("requested_threads cannot be empty")

    eff_logical = int(logical_cores) if logical_cores and logical_cores > 0 else 1
    eff_physical = int(physical_cores) if physical_cores and physical_cores > 0 else None

    seen: set[int] = set()
    active: list[int] = []
    skipped: list[dict[str, Any]] = []

    for raw_t in requested_threads:
        if isinstance(raw_t, bool) or not isinstance(raw_t, int):
            raise ValueError(f"Thread count must be an integer, got {raw_t!r}")
        if raw_t < 1:
            skipped.append(
                {
                    "intra_op_threads": raw_t,
                    "reason": f"Invalid thread count {raw_t} (< 1); intra_op_threads must be >= 1.",
                }
            )
            continue
        if raw_t in seen:
            skipped.append(
                {
                    "intra_op_threads": raw_t,
                    "reason": f"Duplicate intra_op_threads={raw_t} skipped.",
                }
            )
            continue
        seen.add(raw_t)

        if raw_t > eff_logical:
            skipped.append(
                {
                    "intra_op_threads": raw_t,
                    "reason": (
                        f"Requested intra_op_threads={raw_t} exceeds logical CPU cores ({eff_logical})"
                        + (f" and physical CPU cores ({eff_physical})." if eff_physical else ".")
                    ),
                }
            )
            continue

        if not allow_smt_threads and eff_physical is not None and raw_t > eff_physical:
            skipped.append(
                {
                    "intra_op_threads": raw_t,
                    "reason": (
                        f"Requested intra_op_threads={raw_t} exceeds available physical CPU cores "
                        f"({eff_physical} physical cores, {eff_logical} logical SMT threads). "
                        "Skipped to avoid exceeding physical CPU resources and Hyper-Threading contention."
                    ),
                }
            )
            continue

        active.append(raw_t)

    if not active:
        raise ValueError(
            f"No valid intra-op thread configurations remain from {list(requested_threads)} "
            f"(physical_cores={eff_physical}, logical_cores={eff_logical})."
        )

    return {
        "requested": list(requested_threads),
        "selected": active,
        "skipped": skipped,
        "physical_cores": eff_physical,
        "logical_cores": eff_logical,
        "allow_smt_threads": bool(allow_smt_threads),
    }


def _read_optional_cpu_telemetry() -> dict[str, Any]:
    """Read optional unprivileged CPU frequency, governor, and thermal metadata (never uses sudo)."""
    telemetry: dict[str, Any] = {
        "cpu_freq_mhz": None,
        "scaling_governor": None,
        "temperatures_celsius": None,
    }
    try:
        freq = psutil.cpu_freq()
        if freq is not None:
            telemetry["cpu_freq_mhz"] = {
                "current": round(float(freq.current), 2) if freq.current else None,
                "min": round(float(freq.min), 2) if freq.min else None,
                "max": round(float(freq.max), 2) if freq.max else None,
            }
    except Exception:
        pass

    gov_path = Path("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor")
    try:
        if gov_path.is_file():
            telemetry["scaling_governor"] = gov_path.read_text(encoding="utf-8").strip() or None
    except OSError:
        pass

    try:
        if hasattr(psutil, "sensors_temperatures"):
            temps = psutil.sensors_temperatures() or {}
            parsed_temps: dict[str, list[dict[str, Any]]] = {}
            for chip, entries in temps.items():
                chip_list = []
                for entry in entries:
                    cur = getattr(entry, "current", None)
                    if cur is not None:
                        chip_list.append(
                            {
                                "label": getattr(entry, "label", "") or chip,
                                "current_c": round(float(cur), 2),
                            }
                        )
                if chip_list:
                    parsed_temps[str(chip)] = chip_list
            if parsed_temps:
                telemetry["temperatures_celsius"] = parsed_temps
    except Exception:
        pass

    return telemetry


def _detect_processor_name() -> str | None:
    proc_name = platform.processor().strip()
    if proc_name:
        return proc_name
    if platform.system() == "Linux":
        try:
            for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
                if line.lower().startswith(("model name", "hardware")):
                    _, _, val = line.partition(":")
                    if val.strip():
                        return val.strip()
        except OSError:
            pass
    return None


def _detect_host_metadata() -> dict[str, str | None]:
    """Collect OS, kernel, architecture, and CPU name using stdlib only (no app.* imports)."""
    system = platform.system()
    os_name = system
    kernel = platform.release()
    if system == "Linux":
        try:
            rel = platform.freedesktop_os_release()
            os_name = rel.get("PRETTY_NAME") or rel.get("NAME") or system
        except (AttributeError, OSError):
            pass
    elif system == "Windows":
        os_name = f"Windows {platform.release()}"
        kernel = platform.version()
    return {
        "os": os_name,
        "kernel": kernel,
        "architecture": platform.machine() or "Unknown",
        "processor": _detect_processor_name(),
    }


def collect_system_info() -> dict[str, Any]:
    """Collect host CPU, RAM, OS/kernel, Python, and runtime package metadata."""
    host = _detect_host_metadata()
    vm = psutil.virtual_memory()
    physical_cores = psutil.cpu_count(logical=False)
    logical_cores = psutil.cpu_count(logical=True) or os.cpu_count()

    packages: dict[str, str | None] = {
        "numpy": getattr(np, "__version__", None),
        "opencv": getattr(cv2, "__version__", None),
        "psutil": getattr(psutil, "__version__", None),
        "pyyaml": getattr(yaml, "__version__", None),
    }
    ort_providers: list[str] | None = None
    for pkg in ("onnxruntime", "onnx", "ultralytics", "torch"):
        try:
            mod = __import__(pkg)
            packages[pkg] = getattr(mod, "__version__", "installed")
            if pkg == "onnxruntime" and hasattr(mod, "get_available_providers"):
                ort_providers = list(mod.get_available_providers())
        except ImportError:
            packages[pkg] = None

    return {
        "collected_at_utc": datetime.now(timezone.utc).isoformat(),
        "os": host.get("os"),
        "kernel": host.get("kernel"),
        "platform": platform.platform(),
        "architecture": host.get("architecture"),
        "cpu_model": host.get("processor") or platform.processor() or "Unknown",
        "physical_cores": physical_cores,
        "logical_cores": logical_cores,
        "ram": {
            "total_bytes": int(vm.total),
            "total_gb": round(vm.total / (1024 ** 3), 3),
            "available_bytes_at_start": int(vm.available),
            "available_gb_at_start": round(vm.available / (1024 ** 3), 3),
            "percent_used_at_start": float(vm.percent),
        },
        "python": {
            "version": platform.python_version(),
            "implementation": platform.python_implementation(),
            "executable": sys.executable,
        },
        "packages": packages,
        "onnxruntime_available_providers": ort_providers,
        "optional_telemetry": _read_optional_cpu_telemetry(),
    }


def _parse_ort_class_names(raw_names: str | None) -> dict[int, str] | None:
    if not raw_names or not str(raw_names).strip():
        return None
    try:
        parsed = ast.literal_eval(str(raw_names))
    except (SyntaxError, ValueError):
        parsed = yaml.safe_load(str(raw_names))
    if isinstance(parsed, dict):
        return {int(k): str(v).strip().lower() for k, v in parsed.items()}
    if isinstance(parsed, (list, tuple)):
        return {idx: str(v).strip().lower() for idx, v in enumerate(parsed)}
    return None


def verify_onnx_cpu_artifact(
    onnx_path: str | Path,
    *,
    expected_sha256: str | None = DEFAULT_EXPECTED_ONNX_SHA256,
) -> dict[str, Any]:
    """Verify ONNX file existence, SHA-256, CPUExecutionProvider-only session, static FP32 [1,3,640,640], and finite I/O."""
    path = Path(onnx_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(
            f"Verified ONNX model file does not exist: {path}\n"
            "Download fire_smoke_yolo26n_fp32_640.onnx from Google Drive to a benchmark path "
            "(outside models/weights/) and pass --onnx-model <path>."
        )
    if path.name == PROTECTED_WEIGHTS_NAME:
        raise ValueError(f"Refusing to benchmark protected general weights {PROTECTED_WEIGHTS_NAME}")

    models_weights_dir = (REPO_ROOT / "models" / "weights").resolve()
    if models_weights_dir in path.parents:
        raise BenchmarkPreflightError(
            f"Refusing to use ONNX file stored inside production directory {models_weights_dir}: {path}. "
            "Place Phase 5E benchmark artifacts outside models/weights/ (e.g. ~/vimas-benchmarks/phase5e/)."
        )

    if not expected_sha256 or not str(expected_sha256).strip():
        raise ValueError(
            "expected_sha256 is mandatory for Phase 5E ONNX verification and cannot be empty."
        )
    actual_sha = sha256_file(path)
    exp = str(expected_sha256).strip().lower()
    if actual_sha.lower() != exp:
        raise ValueError(
            f"ONNX model SHA-256 mismatch for {path}!\n"
            f"  Expected: {exp}\n"
            f"  Actual:   {actual_sha}"
        )

    try:
        import onnxruntime as ort  # type: ignore[import-not-found]
    except ImportError as exc:
        raise BenchmarkPreflightError(
            "onnxruntime is not installed in this Python environment. "
            "Use an isolated Python 3.12 benchmark virtualenv with scripts/ai/requirements-benchmark-cpu.txt."
        ) from exc

    available_providers = list(ort.get_available_providers())
    if "CPUExecutionProvider" not in available_providers:
        raise BenchmarkPreflightError(
            f"CPUExecutionProvider is missing from onnxruntime providers: {available_providers}"
        )

    so = ort.SessionOptions()
    so.intra_op_num_threads = 1
    so.inter_op_num_threads = 1
    so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

    sess = ort.InferenceSession(str(path), sess_options=so, providers=["CPUExecutionProvider"])
    active_providers = list(sess.get_providers())
    if active_providers != ["CPUExecutionProvider"]:
        raise BenchmarkPreflightError(
            f"Expected strictly ['CPUExecutionProvider'], but session selected {active_providers}"
        )

    inputs = sess.get_inputs()
    outputs = sess.get_outputs()
    if not inputs:
        raise ValueError(f"ONNX model exposes no inputs: {path}")
    if not outputs:
        raise ValueError(f"ONNX model exposes no outputs: {path}")

    inp = inputs[0]
    in_shape = list(inp.shape)
    in_type = str(inp.type)
    if in_type != EXPECTED_INPUT_TYPE:
        raise ValueError(f"Expected FP32 ONNX input {EXPECTED_INPUT_TYPE!r}, got {in_type!r}")
    if (
        len(in_shape) != 4
        or any(isinstance(d, bool) or not isinstance(d, int) for d in in_shape)
        or in_shape != EXPECTED_STATIC_INPUT_SHAPE
    ):
        raise ValueError(
            f"Expected static ONNX input shape {EXPECTED_STATIC_INPUT_SHAPE}, got {in_shape!r}"
        )

    custom_meta: dict[str, str] = {}
    if hasattr(sess, "get_modelmeta"):
        meta_obj = sess.get_modelmeta()
        raw_map = getattr(meta_obj, "custom_metadata_map", None) or {}
        custom_meta = {str(k): str(v) for k, v in raw_map.items()}

    parsed_classes = _parse_ort_class_names(custom_meta.get("names"))
    if parsed_classes is not None and parsed_classes != CANONICAL_CLASSES:
        raise ValueError(
            f"ONNX class metadata {parsed_classes} does not match canonical {CANONICAL_CLASSES}"
        )

    rng = np.random.default_rng(505)
    test_input = rng.random(tuple(EXPECTED_STATIC_INPUT_SHAPE), dtype=np.float32)
    if not bool(np.all(np.isfinite(test_input))):
        raise RuntimeError("Generated synthetic input contained non-finite values")
    test_outputs = sess.run(None, {inp.name: test_input})
    if not test_outputs:
        raise RuntimeError("ONNX Runtime preflight run returned no outputs")

    output_specs: list[dict[str, Any]] = []
    for out_meta, arr in zip(outputs, test_outputs):
        np_arr = np.asarray(arr)
        if not bool(np.all(np.isfinite(np_arr))):
            raise ValueError(f"Non-finite values (NaN/Inf) in ONNX output {out_meta.name!r}")
        output_specs.append(
            {
                "name": str(out_meta.name),
                "declared_shape": list(out_meta.shape),
                "declared_type": str(out_meta.type),
                "runtime_shape": list(np_arr.shape),
                "runtime_dtype": str(np_arr.dtype),
                "all_finite": True,
            }
        )

    size_bytes = path.stat().st_size
    return {
        "onnx_path": str(path),
        "sha256": actual_sha,
        "size_bytes": size_bytes,
        "size_mb": round(size_bytes / (1024 * 1024), 3),
        "onnxruntime_version": getattr(ort, "__version__", "unknown"),
        "available_providers": available_providers,
        "active_providers": active_providers,
        "input_name": str(inp.name),
        "input_shape": in_shape,
        "input_type": in_type,
        "outputs": output_specs,
        "classes": parsed_classes or CANONICAL_CLASSES,
        "custom_metadata": custom_meta,
        "finite_check_passed": True,
    }


def select_benchmark_validation_samples(
    dataset_dir: str | Path,
    *,
    split: str = "val",
    both_count: int = 32,
    smoke_only_count: int = 32,
    negative_count: int = 32,
) -> dict[str, Any]:
    """Validate local grouped dataset ``val`` split and deterministically select representative images."""
    if split.strip().lower() != "val":
        raise ValueError(
            f"Refusing benchmark split={split!r}. Phase 5E CPU benchmarking must use the 'val' split only "
            "(never the held-out 'test' split or 'train' split)."
        )
    if any(c < 0 for c in (both_count, smoke_only_count, negative_count)):
        raise ValueError("Sample category counts must be non-negative")
    if (both_count + smoke_only_count + negative_count) < 1:
        raise ValueError("Total benchmark sample count must be >= 1")

    ds_root = Path(dataset_dir).expanduser().resolve()
    if not ds_root.is_dir():
        raise FileNotFoundError(
            f"Local grouped dataset directory not found: {ds_root}\n"
            "Verify that ~/datasets/dfire_grouped exists locally, set VIMAS_DFIRE_DATASET_DIR, or pass --dataset <dir>. "
            "Do NOT re-download the 2.91 GB archive unnecessarily."
        )

    val_img_dir = ds_root / "images" / "val"
    val_lbl_dir = ds_root / "labels" / "val"
    if not val_img_dir.is_dir() or not val_lbl_dir.is_dir():
        raise FileNotFoundError(
            f"Validation split directories missing under {ds_root} "
            f"(expected {val_img_dir} and {val_lbl_dir})."
        )

    val_inspection = inspect_split_categories(val_img_dir, val_lbl_dir)
    samples_by_cat = val_inspection["samples_by_category"]
    counts = val_inspection["counts"]

    plan = [
        ("both", int(both_count)),
        ("smoke_only", int(smoke_only_count)),
        ("negative", int(negative_count)),
    ]
    selected: list[dict[str, Any]] = []
    aspect_ratios: list[float] = []
    resolutions: dict[str, int] = {}

    for cat, req_n in plan:
        if req_n == 0:
            continue
        pool = list(samples_by_cat.get(cat, []))
        if len(pool) < req_n:
            raise ValueError(
                f"Validation split has only {len(pool)} image(s) in category {cat!r}, "
                f"cannot select {req_n} deterministic benchmark sample(s)."
            )
        indices = [(i * len(pool)) // req_n for i in range(req_n)]
        for idx in indices:
            raw_item = pool[idx]
            img_path = Path(raw_item["image_path"]).resolve()
            if not img_path.is_file():
                raise FileNotFoundError(f"Selected validation image missing: {img_path}")
            bgr = cv2.imread(str(img_path))
            if bgr is None or bgr.ndim < 2 or bgr.shape[0] <= 0 or bgr.shape[1] <= 0:
                raise ValueError(f"Unreadable or invalid validation image dimensions: {img_path}")
            h, w = int(bgr.shape[0]), int(bgr.shape[1])
            ar = round(w / h, 4)
            aspect_ratios.append(ar)
            res_key = f"{w}x{h}"
            resolutions[res_key] = resolutions.get(res_key, 0) + 1
            selected.append(
                {
                    "image_name": raw_item["image_name"],
                    "image_path": str(img_path),
                    "category": cat,
                    "width": w,
                    "height": h,
                    "aspect_ratio": ar,
                }
            )

    limitations: list[str] = []
    if counts.get("fire_only", 0) == 0:
        limitations.append(
            "Grouped validation split contains 0 standalone fire-only images "
            f"(both={counts.get('both', 0)}, smoke_only={counts.get('smoke_only', 0)}, "
            f"negative={counts.get('negative', 0)}); fire detection latency/postprocessing is exercised "
            f"via the {both_count} 'both' (fire + smoke) images."
        )

    return {
        "dataset_root": str(ds_root),
        "split": "val",
        "test_split_untouched": True,
        "val_split_counts": counts,
        "selected_counts": {
            "both": int(both_count),
            "smoke_only": int(smoke_only_count),
            "negative": int(negative_count),
            "fire_only": 0,
            "total": len(selected),
        },
        "aspect_ratio_summary": {
            "min": round(float(min(aspect_ratios)), 4),
            "max": round(float(max(aspect_ratios)), 4),
            "median": round(float(np.median(aspect_ratios)), 4),
            "unique_resolutions": dict(sorted(resolutions.items())),
        },
        "limitations": limitations,
        "selected_samples": selected,
    }


def preprocess_frame_letterbox_640(
    bgr_frame: np.ndarray,
    *,
    imgsz: int = 640,
) -> tuple[np.ndarray, tuple[float, float, float]]:
    """Apply Ultralytics-compatible static square ``640x640`` letterbox preprocessing (``rect=False``).

    Returns ``(tensor_nchw_fp32, (scale_ratio, pad_w, pad_h))``.
    """
    h0, w0 = int(bgr_frame.shape[0]), int(bgr_frame.shape[1])
    r = min(imgsz / h0, imgsz / w0)
    new_unpad_w = int(round(w0 * r))
    new_unpad_h = int(round(h0 * r))
    dw = (imgsz - new_unpad_w) / 2.0
    dh = (imgsz - new_unpad_h) / 2.0

    if (w0, h0) != (new_unpad_w, new_unpad_h):
        resized = cv2.resize(bgr_frame, (new_unpad_w, new_unpad_h), interpolation=cv2.INTER_LINEAR)
    else:
        resized = bgr_frame

    top = int(round(dh - 0.1))
    bottom = int(round(dh + 0.1))
    left = int(round(dw - 0.1))
    right = int(round(dw + 0.1))
    padded = cv2.copyMakeBorder(
        resized, top, bottom, left, right, cv2.BORDER_CONSTANT, value=(114, 114, 114)
    )

    rgb = padded[:, :, ::-1]
    chw = np.ascontiguousarray(rgb.transpose(2, 0, 1), dtype=np.float32)
    chw *= 1.0 / 255.0
    return chw[np.newaxis, ...], (r, float(left), float(top))


def _nms_class_aware(
    boxes_xyxy: np.ndarray,
    scores: np.ndarray,
    class_ids: np.ndarray,
    *,
    iou_threshold: float,
    max_det: int,
) -> np.ndarray:
    """Class-aware greedy NMS for non-end2end ``[1, 4+nc, A]`` heads."""
    if boxes_xyxy.shape[0] == 0:
        return np.empty((0,), dtype=np.int64)
    max_coord = float(np.max(boxes_xyxy)) + 4096.0
    offsets = class_ids.astype(np.float32) * max_coord
    shifted = boxes_xyxy.copy()
    shifted[:, 0] += offsets
    shifted[:, 1] += offsets
    shifted[:, 2] += offsets
    shifted[:, 3] += offsets

    xywh = np.column_stack(
        [
            shifted[:, 0],
            shifted[:, 1],
            np.maximum(0.0, shifted[:, 2] - shifted[:, 0]),
            np.maximum(0.0, shifted[:, 3] - shifted[:, 1]),
        ]
    )
    kept = cv2.dnn.NMSBoxes(
        bboxes=xywh.tolist(),
        scores=scores.tolist(),
        score_threshold=0.0,
        nms_threshold=float(iou_threshold),
    )
    if kept is None or len(kept) == 0:
        return np.empty((0,), dtype=np.int64)
    idx = np.asarray(kept, dtype=np.int64).reshape(-1)
    idx = idx[np.argsort(-scores[idx])]
    return idx[:max_det]


def postprocess_yolo_onnx_output(
    raw_output: np.ndarray,
    *,
    orig_hw: tuple[int, int],
    ratio_pad: tuple[float, float, float],
    conf_threshold: float = 0.25,
    iou_threshold: float = 0.60,
    max_det: int = 300,
) -> list[dict[str, Any]]:
    """Decode YOLO26n end2end ``[1, N, 6]`` or standard ``[1, 4+nc, A]`` output into normalized VIMAS dicts."""
    arr = np.asarray(raw_output)
    if arr.ndim == 3 and arr.shape[0] == 1:
        pred = arr[0]
    elif arr.ndim == 2:
        pred = arr
    else:
        raise ValueError(f"Unsupported ONNX detection output shape: {arr.shape}")

    orig_h, orig_w = int(orig_hw[0]), int(orig_hw[1])
    ratio, pad_x, pad_y = ratio_pad

    # Layout A: End-to-end NMS-free [N, 6] -> [x1, y1, x2, y2, score, class_id]
    if pred.shape[1] == 6 and pred.shape[0] <= 1000:
        scores = pred[:, 4]
        mask = scores >= conf_threshold
        if not np.any(mask):
            return []
        filtered = pred[mask][:max_det]
        boxes = filtered[:, :4].astype(np.float32, copy=True)
        confs = filtered[:, 4].astype(np.float32)
        cls_ids = filtered[:, 5].astype(np.int64)
    else:
        # Layout B: Anchor-free grid [4 + nc, A] (e.g. [6, 8400])
        if pred.shape[0] < pred.shape[1] and pred.shape[0] <= 16:
            pred = pred.T
        if pred.shape[1] < 6:
            raise ValueError(f"Unexpected YOLO output column count: {pred.shape}")
        cls_scores = pred[:, 4:]
        cls_ids = np.argmax(cls_scores, axis=1)
        confs = cls_scores[np.arange(pred.shape[0]), cls_ids]
        mask = confs >= conf_threshold
        if not np.any(mask):
            return []
        sub_xywh = pred[mask, :4]
        confs = confs[mask].astype(np.float32)
        cls_ids = cls_ids[mask].astype(np.int64)
        half_w = sub_xywh[:, 2] * 0.5
        half_h = sub_xywh[:, 3] * 0.5
        boxes = np.column_stack(
            [
                sub_xywh[:, 0] - half_w,
                sub_xywh[:, 1] - half_h,
                sub_xywh[:, 0] + half_w,
                sub_xywh[:, 1] + half_h,
            ]
        ).astype(np.float32)
        keep = _nms_class_aware(boxes, confs, cls_ids, iou_threshold=iou_threshold, max_det=max_det)
        if keep.size == 0:
            return []
        boxes = boxes[keep]
        confs = confs[keep]
        cls_ids = cls_ids[keep]

    # Unpad & rescale from 640x640 letterbox back to original frame dimensions
    boxes[:, [0, 2]] = (boxes[:, [0, 2]] - pad_x) / ratio
    boxes[:, [1, 3]] = (boxes[:, [1, 3]] - pad_y) / ratio
    boxes[:, [0, 2]] = np.clip(boxes[:, [0, 2]], 0.0, float(orig_w))
    boxes[:, [1, 3]] = np.clip(boxes[:, [1, 3]], 0.0, float(orig_h))

    detections: list[dict[str, Any]] = []
    for box, score, cid in zip(boxes, confs, cls_ids):
        cid_int = int(cid)
        cname = CANONICAL_CLASSES.get(cid_int)
        if cname is None:
            continue
        x1 = max(0.0, min(1.0, float(box[0]) / orig_w))
        y1 = max(0.0, min(1.0, float(box[1]) / orig_h))
        x2 = max(x1, min(1.0, float(box[2]) / orig_w))
        y2 = max(y1, min(1.0, float(box[3]) / orig_h))
        detections.append(
            {
                "class_id": cid_int,
                "class_name": cname,
                "confidence": float(score),
                "source_model": "fire_smoke",
                "bbox": {"x1": x1, "y1": y1, "x2": x2, "y2": y2},
            }
        )
    return detections


def compute_latency_statistics(
    latencies_ms: list[float],
    *,
    wall_duration_seconds: float,
) -> dict[str, Any]:
    """Compute exact latency percentiles and steady-state throughput from per-image durations."""
    if not latencies_ms:
        raise ValueError("latencies_ms must contain at least one measurement")
    if wall_duration_seconds <= 0.0:
        raise ValueError(f"wall_duration_seconds must be positive, got {wall_duration_seconds}")

    arr = np.asarray(latencies_ms, dtype=np.float64)
    if np.any(arr < 0.0) or not bool(np.all(np.isfinite(arr))):
        raise ValueError("latencies_ms must contain finite non-negative numbers")

    throughput = len(latencies_ms) / wall_duration_seconds
    return {
        "images_measured": len(latencies_ms),
        "wall_duration_seconds": round(float(wall_duration_seconds), 6),
        "mean_ms": round(float(np.mean(arr)), 4),
        "std_ms": round(float(np.std(arr, ddof=0)), 4),
        "median_ms": round(float(np.percentile(arr, 50)), 4),
        "p90_ms": round(float(np.percentile(arr, 90)), 4),
        "p95_ms": round(float(np.percentile(arr, 95)), 4),
        "p99_ms": round(float(np.percentile(arr, 99)), 4),
        "min_ms": round(float(np.min(arr)), 4),
        "max_ms": round(float(np.max(arr)), 4),
        "throughput_images_per_sec": round(float(throughput), 4),
    }


def summarize_repetitions(repetitions: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate per-repetition steady-state runs and compute repetition dispersion metrics."""
    if not repetitions:
        raise ValueError("repetitions cannot be empty")

    combined_latencies: list[float] = []
    total_wall_s = 0.0
    rep_means: list[float] = []
    rep_p95s: list[float] = []
    rep_throughputs: list[float] = []
    cpu_proc_vals: list[float] = []
    cpu_sys_vals: list[float] = []
    peak_rss_vals: list[float] = []

    for rep in repetitions:
        combined_latencies.extend(rep["per_image_latencies_ms"])
        total_wall_s += float(rep["stats"]["wall_duration_seconds"])
        rep_means.append(float(rep["stats"]["mean_ms"]))
        rep_p95s.append(float(rep["stats"]["p95_ms"]))
        rep_throughputs.append(float(rep["stats"]["throughput_images_per_sec"]))
        cpu_proc_vals.append(float(rep["process_cpu_percent"]))
        cpu_sys_vals.append(float(rep["system_cpu_percent"]))
        peak_rss_vals.append(float(rep["peak_rss_mb"]))

    pooled = compute_latency_statistics(combined_latencies, wall_duration_seconds=total_wall_s)
    mean_of_rep_means = float(np.mean(rep_means))
    std_of_rep_means = float(np.std(rep_means, ddof=0))
    cv_pct = (std_of_rep_means / mean_of_rep_means * 100.0) if mean_of_rep_means > 0.0 else 0.0

    return {
        "repetitions_count": len(repetitions),
        "pooled_stats": pooled,
        "dispersion": {
            "rep_mean_ms_values": [round(v, 4) for v in rep_means],
            "rep_mean_min_ms": round(float(min(rep_means)), 4),
            "rep_mean_max_ms": round(float(max(rep_means)), 4),
            "rep_mean_range_ms": round(float(max(rep_means) - min(rep_means)), 4),
            "rep_mean_std_ms": round(std_of_rep_means, 4),
            "rep_mean_cv_percent": round(cv_pct, 4),
            "rep_p95_std_ms": round(float(np.std(rep_p95s, ddof=0)), 4),
            "rep_throughput_std_ips": round(float(np.std(rep_throughputs, ddof=0)), 4),
        },
        "avg_process_cpu_percent": round(float(np.mean(cpu_proc_vals)), 2),
        "avg_system_cpu_percent": round(float(np.mean(cpu_sys_vals)), 2),
        "peak_process_rss_mb": round(float(max(peak_rss_vals)), 3),
    }


def get_process_rss_mb(proc: psutil.Process | None = None) -> float:
    """Return current process RSS in MiB."""
    p = proc or psutil.Process(os.getpid())
    return float(p.memory_info().rss) / (1024.0 * 1024.0)


def get_process_peak_rss_mb(proc: psutil.Process | None = None, sampled_max_mb: float = 0.0) -> float:
    """Return peak process RSS in MiB combining OS ru_maxrss (KiB on Linux) and sampled RSS."""
    cur_mb = get_process_rss_mb(proc)
    ru_max_kb = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    # On Linux ru_maxrss is in KiB; on macOS/BSD it is in bytes
    if sys.platform.startswith("darwin"):
        ru_mb = ru_max_kb / (1024.0 * 1024.0)
    else:
        ru_mb = ru_max_kb / 1024.0
    return max(cur_mb, float(sampled_max_mb), ru_mb)


def _benchmark_thread_setting(
    onnx_path: Path,
    *,
    input_name: str,
    intra_threads: int,
    inter_threads: int,
    bgr_frames: list[np.ndarray],
    pre_tensors: list[np.ndarray],
    warmup_iterations: int,
    repetitions: int,
    conf_threshold: float,
    iou_threshold: float,
    max_det: int,
) -> dict[str, Any]:
    """Benchmark both Tier 1 (raw ORT graph) and Tier 2 (full CPU pipeline) for one thread config."""
    import onnxruntime as ort  # type: ignore[import-not-found]

    proc = psutil.Process(os.getpid())
    rss_before_mb = get_process_rss_mb(proc)

    so = ort.SessionOptions()
    so.intra_op_num_threads = int(intra_threads)
    so.inter_op_num_threads = int(inter_threads)
    so.execution_mode = (
        ort.ExecutionMode.ORT_SEQUENTIAL
        if int(inter_threads) == 1
        else ort.ExecutionMode.ORT_PARALLEL
    )
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

    t_load0 = time.perf_counter_ns()
    sess = ort.InferenceSession(str(onnx_path), sess_options=so, providers=["CPUExecutionProvider"])
    session_load_ms = (time.perf_counter_ns() - t_load0) / 1_000_000.0
    if list(sess.get_providers()) != ["CPUExecutionProvider"]:
        raise BenchmarkPreflightError(f"Unexpected session providers: {sess.get_providers()}")

    rss_after_mb = get_process_rss_mb(proc)

    # Cold first inference (before warm-up)
    t_cold0 = time.perf_counter_ns()
    cold_out = sess.run(None, {input_name: pre_tensors[0]})
    cold_first_ms = (time.perf_counter_ns() - t_cold0) / 1_000_000.0
    if not bool(np.all(np.isfinite(np.asarray(cold_out[0])))):
        raise ValueError("Non-finite output encountered during cold-start inference")

    # Warm-up iterations
    warmup_lats: list[float] = []
    for w_idx in range(warmup_iterations):
        tensor = pre_tensors[w_idx % len(pre_tensors)]
        t_w0 = time.perf_counter_ns()
        _ = sess.run(None, {input_name: tensor})
        warmup_lats.append((time.perf_counter_ns() - t_w0) / 1_000_000.0)

    # --- Tier 1: Raw ONNX Runtime graph execution (pre-letterboxed tensors in RAM) ---
    raw_reps: list[dict[str, Any]] = []
    for rep_idx in range(repetitions):
        proc.cpu_percent(interval=None)
        psutil.cpu_percent(interval=None)
        sampled_rss_max = get_process_rss_mb(proc)
        lats: list[float] = []

        t_rep0 = time.perf_counter_ns()
        for step, tensor in enumerate(pre_tensors):
            t0 = time.perf_counter_ns()
            outs = sess.run(None, {input_name: tensor})
            lats.append((time.perf_counter_ns() - t0) / 1_000_000.0)
            if step == 0 and not bool(np.all(np.isfinite(np.asarray(outs[0])))):
                raise ValueError("Non-finite ONNX output detected during steady-state raw run")
            if step % 16 == 0:
                sampled_rss_max = max(sampled_rss_max, get_process_rss_mb(proc))
        wall_s = max((time.perf_counter_ns() - t_rep0) / 1_000_000_000.0, 1e-9)

        proc_cpu = float(proc.cpu_percent(interval=None))
        sys_cpu = float(psutil.cpu_percent(interval=None))
        peak_mb = get_process_peak_rss_mb(proc, sampled_rss_max)
        raw_reps.append(
            {
                "repetition": rep_idx + 1,
                "stats": compute_latency_statistics(lats, wall_duration_seconds=wall_s),
                "process_cpu_percent": round(proc_cpu, 2),
                "system_cpu_percent": round(sys_cpu, 2),
                "peak_rss_mb": round(peak_mb, 3),
                "per_image_latencies_ms": [round(x, 4) for x in lats],
            }
        )

    # --- Tier 2: Full CPU pipeline (letterbox 640x640 + ORT run + postprocess/unscale) ---
    e2e_reps: list[dict[str, Any]] = []
    total_detections_last_rep = 0
    images_with_dets_last_rep = 0
    for rep_idx in range(repetitions):
        proc.cpu_percent(interval=None)
        psutil.cpu_percent(interval=None)
        sampled_rss_max = get_process_rss_mb(proc)
        lats = []
        det_total = 0
        img_with_det = 0

        t_rep0 = time.perf_counter_ns()
        for step, frame in enumerate(bgr_frames):
            t0 = time.perf_counter_ns()
            inp_tensor, ratio_pad = preprocess_frame_letterbox_640(frame, imgsz=640)
            outs = sess.run(None, {input_name: inp_tensor})
            dets = postprocess_yolo_onnx_output(
                outs[0],
                orig_hw=(int(frame.shape[0]), int(frame.shape[1])),
                ratio_pad=ratio_pad,
                conf_threshold=conf_threshold,
                iou_threshold=iou_threshold,
                max_det=max_det,
            )
            lats.append((time.perf_counter_ns() - t0) / 1_000_000.0)
            det_total += len(dets)
            if dets:
                img_with_det += 1
            if step % 16 == 0:
                sampled_rss_max = max(sampled_rss_max, get_process_rss_mb(proc))
        wall_s = max((time.perf_counter_ns() - t_rep0) / 1_000_000_000.0, 1e-9)

        proc_cpu = float(proc.cpu_percent(interval=None))
        sys_cpu = float(psutil.cpu_percent(interval=None))
        peak_mb = get_process_peak_rss_mb(proc, sampled_rss_max)
        total_detections_last_rep = det_total
        images_with_dets_last_rep = img_with_det
        e2e_reps.append(
            {
                "repetition": rep_idx + 1,
                "stats": compute_latency_statistics(lats, wall_duration_seconds=wall_s),
                "process_cpu_percent": round(proc_cpu, 2),
                "system_cpu_percent": round(sys_cpu, 2),
                "peak_rss_mb": round(peak_mb, 3),
                "total_detections": det_total,
                "images_with_detections": img_with_det,
                "per_image_latencies_ms": [round(x, 4) for x in lats],
            }
        )

    del sess
    return {
        "intra_op_threads": int(intra_threads),
        "inter_op_threads": int(inter_threads),
        "execution_mode": "ORT_SEQUENTIAL" if int(inter_threads) == 1 else "ORT_PARALLEL",
        "graph_optimization": "ORT_ENABLE_ALL",
        "cold_start": {
            "rss_before_session_mb": round(rss_before_mb, 3),
            "rss_after_session_mb": round(rss_after_mb, 3),
            "session_rss_delta_mb": round(rss_after_mb - rss_before_mb, 3),
            "session_load_time_ms": round(session_load_ms, 4),
            "cold_first_inference_ms": round(cold_first_ms, 4),
            "warmup_iterations": int(warmup_iterations),
            "warmup_total_ms": round(float(sum(warmup_lats)), 4),
            "warmup_mean_ms": round(float(np.mean(warmup_lats)), 4) if warmup_lats else 0.0,
        },
        "raw_ort_graph": {
            "description": "Raw ONNX Runtime session.run() only on pre-letterboxed [1,3,640,640] FP32 tensors (excludes resize/letterbox and postprocessing; NOT full VIMAS FPS).",
            "summary": summarize_repetitions(raw_reps),
            "repetitions": raw_reps,
        },
        "end_to_end_cpu_pipeline": {
            "description": "Full CPU detection pipeline per BGR frame: square 640x640 letterbox + tensor conversion + ONNX Runtime CPUExecutionProvider + box decoding/rescaling.",
            "total_detections_per_pass": total_detections_last_rep,
            "images_with_detections_per_pass": images_with_dets_last_rep,
            "summary": summarize_repetitions(e2e_reps),
            "repetitions": e2e_reps,
        },
    }


def _extract_missing_module_name(message: str) -> str | None:
    """Extract missing module name from an ImportError/ModuleNotFoundError message."""
    marker = "No module named "
    if marker in message:
        tail = message.split(marker, 1)[1].strip()
        if tail:
            return tail.split()[0].strip("'\"")
    lowered = message.lower()
    for candidate in ("pydantic_settings", "pydantic", "sqlalchemy", "ultralytics", "onnxruntime", "torch"):
        if candidate in lowered:
            return candidate
    return None


def evaluate_vimas_onnx_interface(
    onnx_path: Path,
    bgr_frames: list[np.ndarray],
    *,
    warmup_iterations: int = 5,
    repetitions: int = 2,
    conf_threshold: float = 0.25,
    iou_threshold: float = 0.60,
    run_benchmark_if_available: bool = True,
    require_vimas_interface: bool = False,
) -> dict[str, Any]:
    """Assess and optionally benchmark VIMAS ``FireSmokeDetector`` compatibility with the ONNX model."""
    arch_findings = [
        "YOLODetectionModel.load() inspects static [1, 3, 640, 640] ONNX dimensions via onnxruntime (CPUExecutionProvider) and sets static_image_size=640, which FireSmokeDetector propagates to self.image_size.",
        "However, YOLODetectionModel.load() unconditionally imports 'ultralytics.YOLO' (and transitive PyTorch CPU dependencies) even when loading .onnx weights; it cannot execute pure onnxruntime-only inference without ultralytics installed.",
        "YOLODetectionModel delegates inference to ultralytics AutoBackend, which creates its own internal InferenceSession without exposing intra_op_num_threads / inter_op_num_threads controls to MonitoringService.",
        "backend/pyproject.toml optional 'vision' extra lists ultralytics + numpy without onnxruntime, and backend/app/api/routes/models.py validate_weights() calls YOLO(str(path)) without task='detect' or explicit ONNX runtime/class checks.",
    ]
    phase5g_requirements = [
        "Add a lightweight native ONNX Runtime backend path (or direct ORT session inside YOLODetectionModel/FireSmokeDetector) with explicit CPUExecutionProvider and bounded intra_op_num_threads/inter_op_num_threads.",
        "Declare onnxruntime>=1.19,<2 in the appropriate deployment dependency group on supported Python versions.",
        "Update /api/models registration validation to pass task='detect' (or validate ONNX metadata/session directly) and enforce canonical {0: 'fire', 1: 'smoke'} classes for role='fire_smoke'.",
        "Keep dual-model scheduling (general frame_interval + fire_smoke_interval) budgeted against total camera capture, rule evaluation, and MJPEG encoding CPU cost.",
    ]

    if require_vimas_interface and not run_benchmark_if_available:
        raise ValueError("Cannot enable both skip_vimas_interface and require_vimas_interface.")

    if not run_benchmark_if_available:
        return {
            "code_supports_onnx_via_ultralytics": True,
            "benchmark_executed": False,
            "status": "skipped",
            "reason": "Explicitly skipped via --skip-vimas-interface.",
            "missing_module": None,
            "required_environment": VIMAS_INTERFACE_SETUP_INSTRUCTIONS,
            "architectural_findings": arch_findings,
            "phase5g_integration_requirements": phase5g_requirements,
        }

    try:
        from app.services.ai.base import ModelDependencyError
        from app.services.ai.fire_smoke import FireSmokeDetector
    except ImportError as exc:
        missing_mod = getattr(exc, "name", None) or _extract_missing_module_name(str(exc))
        if require_vimas_interface:
            raise BenchmarkPreflightError(
                f"Required VIMAS interface tier (--require-vimas-interface) unavailable: "
                f"missing optional backend dependency {missing_mod or 'unknown'} ({exc}). "
                f"{VIMAS_INTERFACE_SETUP_INSTRUCTIONS}"
            ) from exc
        return {
            "code_supports_onnx_via_ultralytics": True,
            "benchmark_executed": False,
            "status": "skipped",
            "reason": f"Missing optional backend dependency: {exc}",
            "missing_module": missing_mod,
            "required_environment": VIMAS_INTERFACE_SETUP_INSTRUCTIONS,
            "architectural_findings": arch_findings,
            "phase5g_integration_requirements": phase5g_requirements,
        }

    proc = psutil.Process(os.getpid())
    rss_before = get_process_rss_mb(proc)
    detector = FireSmokeDetector(
        onnx_path,
        device="cpu",
        confidence_threshold=conf_threshold,
        iou_threshold=iou_threshold,
        image_size=640,
    )

    try:
        t0 = time.perf_counter_ns()
        detector.load()
        load_ms = (time.perf_counter_ns() - t0) / 1_000_000.0
    except ModelDependencyError as exc:
        cause_name = getattr(getattr(exc, "__cause__", None), "name", None)
        missing_mod = cause_name or _extract_missing_module_name(str(exc))
        if require_vimas_interface:
            raise BenchmarkPreflightError(
                f"Required VIMAS interface tier (--require-vimas-interface) unavailable: "
                f"missing optional runtime dependency {missing_mod or 'unknown'} ({exc}). "
                f"{VIMAS_INTERFACE_SETUP_INSTRUCTIONS}"
            ) from exc
        return {
            "code_supports_onnx_via_ultralytics": True,
            "benchmark_executed": False,
            "status": "skipped",
            "reason": f"Missing optional backend dependency: {exc}",
            "missing_module": missing_mod,
            "required_environment": VIMAS_INTERFACE_SETUP_INSTRUCTIONS,
            "architectural_findings": arch_findings,
            "phase5g_integration_requirements": phase5g_requirements,
        }
    except ImportError as exc:
        missing_mod = getattr(exc, "name", None) or _extract_missing_module_name(str(exc))
        if require_vimas_interface:
            raise BenchmarkPreflightError(
                f"Required VIMAS interface tier (--require-vimas-interface) unavailable: "
                f"missing optional backend dependency {missing_mod or 'unknown'} ({exc}). "
                f"{VIMAS_INTERFACE_SETUP_INSTRUCTIONS}"
            ) from exc
        return {
            "code_supports_onnx_via_ultralytics": True,
            "benchmark_executed": False,
            "status": "skipped",
            "reason": f"Missing optional backend dependency: {exc}",
            "missing_module": missing_mod,
            "required_environment": VIMAS_INTERFACE_SETUP_INSTRUCTIONS,
            "architectural_findings": arch_findings,
            "phase5g_integration_requirements": phase5g_requirements,
        }

    # Any actual non-dependency load/inference error (ModelLoadError, InferenceError, RuntimeError, etc.)
    # must propagate loudly and never be hidden as an optional dependency skip.
    try:
        rss_after = get_process_rss_mb(proc)
        loaded_classes = dict(detector.classes)
        static_sz = detector.static_image_size

        t_c0 = time.perf_counter_ns()
        _ = detector.predict_frame(bgr_frames[0])
        cold_ms = (time.perf_counter_ns() - t_c0) / 1_000_000.0

        for w_idx in range(warmup_iterations):
            _ = detector.predict_frame(bgr_frames[w_idx % len(bgr_frames)])

        reps: list[dict[str, Any]] = []
        last_det_total = 0
        for rep_idx in range(repetitions):
            proc.cpu_percent(interval=None)
            psutil.cpu_percent(interval=None)
            sampled_rss = get_process_rss_mb(proc)
            lats: list[float] = []
            det_count = 0
            t_r0 = time.perf_counter_ns()
            for step, frame in enumerate(bgr_frames):
                t_i0 = time.perf_counter_ns()
                dets = detector.predict_frame(frame)
                lats.append((time.perf_counter_ns() - t_i0) / 1_000_000.0)
                det_count += len(dets)
                if step % 16 == 0:
                    sampled_rss = max(sampled_rss, get_process_rss_mb(proc))
            wall_s = max((time.perf_counter_ns() - t_r0) / 1_000_000_000.0, 1e-9)
            last_det_total = det_count
            reps.append(
                {
                    "repetition": rep_idx + 1,
                    "stats": compute_latency_statistics(lats, wall_duration_seconds=wall_s),
                    "process_cpu_percent": round(float(proc.cpu_percent(interval=None)), 2),
                    "system_cpu_percent": round(float(psutil.cpu_percent(interval=None)), 2),
                    "peak_rss_mb": round(get_process_peak_rss_mb(proc, sampled_rss), 3),
                    "total_detections": det_count,
                    "per_image_latencies_ms": [round(x, 4) for x in lats],
                }
            )

        return {
            "code_supports_onnx_via_ultralytics": True,
            "benchmark_executed": True,
            "status": "benchmarked_via_ultralytics_autobackend",
            "note": "Runs with Ultralytics default internal ORT session threading (thread count is not configurable through YOLODetectionModel).",
            "static_image_size": static_sz,
            "classes": loaded_classes,
            "rss_before_load_mb": round(rss_before, 3),
            "rss_after_load_mb": round(rss_after, 3),
            "load_time_ms": round(load_ms, 4),
            "cold_first_inference_ms": round(cold_ms, 4),
            "total_detections_per_pass": last_det_total,
            "summary": summarize_repetitions(reps),
            "repetitions": reps,
            "architectural_findings": arch_findings,
            "phase5g_integration_requirements": phase5g_requirements,
        }
    finally:
        detector.unload()


def _render_latency_chart_png(thread_results: list[dict[str, Any]], out_png: Path) -> bool:
    """Render an optional summary comparison chart using OpenCV (no matplotlib required)."""
    if not thread_results:
        return False
    row_h = 86
    header_h = 68
    footer_h = 34
    width = 920
    height = header_h + len(thread_results) * row_h + footer_h
    canvas = np.full((height, width, 3), 248, dtype=np.uint8)

    max_ms = max(
        max(
            float(tr["end_to_end_cpu_pipeline"]["summary"]["pooled_stats"]["p95_ms"]),
            float(tr["raw_ort_graph"]["summary"]["pooled_stats"]["p95_ms"]),
            1.0,
        )
        for tr in thread_results
    )
    bar_x0 = 240
    bar_max_w = 500

    cv2.putText(
        canvas,
        "VIMAS Phase 5E - Fire & Smoke FP32 ONNX CPU Latency (Lower is Faster)",
        (20, 32),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.62,
        (25, 25, 30),
        2,
    )
    cv2.putText(
        canvas,
        "Blue: Raw ORT Graph Mean (ms) | Orange: Full Pre+ORT+Post Mean (ms) | Red tick: Full Pipeline P95",
        (20, 55),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.44,
        (70, 70, 80),
        1,
    )

    for idx, tr in enumerate(thread_results):
        y_top = header_h + idx * row_h
        t_num = tr["intra_op_threads"]
        raw_st = tr["raw_ort_graph"]["summary"]["pooled_stats"]
        e2e_st = tr["end_to_end_cpu_pipeline"]["summary"]["pooled_stats"]

        cv2.putText(
            canvas,
            f"intra_threads={t_num} (inter=1)",
            (20, y_top + 30),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.52,
            (20, 20, 25),
            1,
        )
        cv2.putText(
            canvas,
            f"Full: {e2e_st['throughput_images_per_sec']:.2f} img/s",
            (20, y_top + 54),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            (80, 80, 90),
            1,
        )

        raw_w = max(2, int(round((float(raw_st["mean_ms"]) / max_ms) * bar_max_w)))
        e2e_w = max(2, int(round((float(e2e_st["mean_ms"]) / max_ms) * bar_max_w)))
        p95_x = bar_x0 + max(2, int(round((float(e2e_st["p95_ms"]) / max_ms) * bar_max_w)))

        cv2.rectangle(canvas, (bar_x0, y_top + 12), (bar_x0 + raw_w, y_top + 32), (205, 115, 45), -1)
        cv2.putText(
            canvas,
            f"{raw_st['mean_ms']:.2f} ms (raw)",
            (bar_x0 + raw_w + 10, y_top + 27),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.44,
            (40, 40, 45),
            1,
        )

        cv2.rectangle(canvas, (bar_x0, y_top + 40), (bar_x0 + e2e_w, y_top + 60), (45, 125, 230), -1)
        cv2.line(canvas, (p95_x, y_top + 36), (p95_x, y_top + 64), (35, 35, 210), 2)
        cv2.putText(
            canvas,
            f"{e2e_st['mean_ms']:.2f} ms mean | P95 {e2e_st['p95_ms']:.2f} ms",
            (max(bar_x0 + e2e_w, p95_x) + 10, y_top + 55),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.44,
            (40, 40, 45),
            1,
        )

    out_png.parent.mkdir(parents=True, exist_ok=True)
    return bool(cv2.imwrite(str(out_png), canvas))


def write_benchmark_csv(summary: dict[str, Any], csv_path: Path) -> None:
    """Write per-repetition and pooled benchmark rows to ``benchmark_results.csv``."""
    fieldnames = [
        "tier",
        "status",
        "intra_op_threads",
        "inter_op_threads",
        "repetition",
        "images_measured",
        "mean_ms",
        "std_ms",
        "median_ms",
        "p90_ms",
        "p95_ms",
        "p99_ms",
        "min_ms",
        "max_ms",
        "throughput_images_per_sec",
        "wall_duration_seconds",
        "process_cpu_percent",
        "system_cpu_percent",
        "peak_rss_mb",
        "session_load_time_ms",
        "cold_first_inference_ms",
        "notes",
    ]
    tmp_path = csv_path.parent / f".{csv_path.name}.tmp.{os.getpid()}"
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tmp_path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            for tr in summary["thread_benchmarks"]:
                cs = tr["cold_start"]
                for tier_key in ("raw_ort_graph", "end_to_end_cpu_pipeline"):
                    tier = tr[tier_key]
                    for rep in tier["repetitions"]:
                        st = rep["stats"]
                        writer.writerow(
                            {
                                "tier": tier_key,
                                "status": "completed",
                                "intra_op_threads": tr["intra_op_threads"],
                                "inter_op_threads": tr["inter_op_threads"],
                                "repetition": rep["repetition"],
                                "images_measured": st["images_measured"],
                                "mean_ms": st["mean_ms"],
                                "std_ms": st["std_ms"],
                                "median_ms": st["median_ms"],
                                "p90_ms": st["p90_ms"],
                                "p95_ms": st["p95_ms"],
                                "p99_ms": st["p99_ms"],
                                "min_ms": st["min_ms"],
                                "max_ms": st["max_ms"],
                                "throughput_images_per_sec": st["throughput_images_per_sec"],
                                "wall_duration_seconds": st["wall_duration_seconds"],
                                "process_cpu_percent": rep["process_cpu_percent"],
                                "system_cpu_percent": rep["system_cpu_percent"],
                                "peak_rss_mb": rep["peak_rss_mb"],
                                "session_load_time_ms": cs["session_load_time_ms"],
                                "cold_first_inference_ms": cs["cold_first_inference_ms"],
                                "notes": "",
                            }
                        )
                    pooled = tier["summary"]["pooled_stats"]
                    writer.writerow(
                        {
                            "tier": tier_key,
                            "status": "completed",
                            "intra_op_threads": tr["intra_op_threads"],
                            "inter_op_threads": tr["inter_op_threads"],
                            "repetition": "pooled",
                            "images_measured": pooled["images_measured"],
                            "mean_ms": pooled["mean_ms"],
                            "std_ms": pooled["std_ms"],
                            "median_ms": pooled["median_ms"],
                            "p90_ms": pooled["p90_ms"],
                            "p95_ms": pooled["p95_ms"],
                            "p99_ms": pooled["p99_ms"],
                            "min_ms": pooled["min_ms"],
                            "max_ms": pooled["max_ms"],
                            "throughput_images_per_sec": pooled["throughput_images_per_sec"],
                            "wall_duration_seconds": pooled["wall_duration_seconds"],
                            "process_cpu_percent": tier["summary"]["avg_process_cpu_percent"],
                            "system_cpu_percent": tier["summary"]["avg_system_cpu_percent"],
                            "peak_rss_mb": tier["summary"]["peak_process_rss_mb"],
                            "session_load_time_ms": cs["session_load_time_ms"],
                            "cold_first_inference_ms": cs["cold_first_inference_ms"],
                            "notes": "",
                        }
                    )

            vimas_if = summary.get("vimas_interface", {})
            if vimas_if.get("benchmark_executed"):
                pooled_v = vimas_if["summary"]["pooled_stats"]
                writer.writerow(
                    {
                        "tier": "vimas_fire_smoke_detector",
                        "status": vimas_if.get("status", "completed"),
                        "intra_op_threads": "ultralytics_default",
                        "inter_op_threads": "ultralytics_default",
                        "repetition": "pooled",
                        "images_measured": pooled_v["images_measured"],
                        "mean_ms": pooled_v["mean_ms"],
                        "std_ms": pooled_v["std_ms"],
                        "median_ms": pooled_v["median_ms"],
                        "p90_ms": pooled_v["p90_ms"],
                        "p95_ms": pooled_v["p95_ms"],
                        "p99_ms": pooled_v["p99_ms"],
                        "min_ms": pooled_v["min_ms"],
                        "max_ms": pooled_v["max_ms"],
                        "throughput_images_per_sec": pooled_v["throughput_images_per_sec"],
                        "wall_duration_seconds": pooled_v["wall_duration_seconds"],
                        "process_cpu_percent": vimas_if["summary"]["avg_process_cpu_percent"],
                        "system_cpu_percent": vimas_if["summary"]["avg_system_cpu_percent"],
                        "peak_rss_mb": vimas_if["summary"]["peak_process_rss_mb"],
                        "session_load_time_ms": vimas_if["load_time_ms"],
                        "cold_first_inference_ms": vimas_if["cold_first_inference_ms"],
                        "notes": vimas_if.get("note", ""),
                    }
                )
            elif vimas_if:
                writer.writerow(
                    {
                        "tier": "vimas_fire_smoke_detector",
                        "status": vimas_if.get("status", "skipped"),
                        "intra_op_threads": "",
                        "inter_op_threads": "",
                        "repetition": "",
                        "images_measured": 0,
                        "mean_ms": "",
                        "std_ms": "",
                        "median_ms": "",
                        "p90_ms": "",
                        "p95_ms": "",
                        "p99_ms": "",
                        "min_ms": "",
                        "max_ms": "",
                        "throughput_images_per_sec": "",
                        "wall_duration_seconds": "",
                        "process_cpu_percent": "",
                        "system_cpu_percent": "",
                        "peak_rss_mb": "",
                        "session_load_time_ms": "",
                        "cold_first_inference_ms": "",
                        "notes": vimas_if.get("reason", ""),
                    }
                )
        os.replace(tmp_path, csv_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()


def format_benchmark_markdown(summary: dict[str, Any]) -> str:
    """Format ``benchmark_summary.json`` into an honest engineering Markdown report."""
    sys_info = summary["system_info"]
    art = summary["onnx_artifact"]
    sample = summary["sample_info"]
    t_plan = summary["thread_plan"]
    vimas_if = summary["vimas_interface"]

    lines = [
        "# VIMAS Phase 5E — Fire & Smoke FP32 ONNX CPU Benchmark Report",
        "",
        "> **Important Reporting Boundary:** Raw ONNX Runtime graph throughput (`raw_ort_graph`) measures only `session.run()` on pre-letterboxed `[1, 3, 640, 640]` tensors in RAM and **must never be interpreted as full VIMAS camera monitoring FPS**. Full VIMAS live monitoring additionally runs video decode, general YOLO (`yolo26n.pt`) inference, rule/zone polygon evaluation, centroid tracking, and MJPEG stream encoding.",
        "",
        "## 1. Model & Host Environment",
        "",
        f"- **ONNX Artifact:** `{art['onnx_path']}`",
        f"- **SHA-256 (Verified Pre & Post Run):** `{art['sha256']}` (`{art['size_mb']} MiB`, unmodified: `{summary['onnx_unmodified_post_run']}`)",
        f"- **Input Tensor:** `{art['input_name']}` `{art['input_shape']}` `{art['input_type']}` (static FP32, no quantization)",
        f"- **ONNX Runtime:** `{art['onnxruntime_version']}` | Active Provider: `{art['active_providers']}`",
        f"- **Host CPU:** `{sys_info['cpu_model']}` (`{sys_info['physical_cores']}` physical cores, `{sys_info['logical_cores']}` logical threads)",
        f"- **System RAM:** `{sys_info['ram']['total_gb']} GiB` total (`{sys_info['ram']['available_gb_at_start']} GiB` available at start)",
        f"- **OS / Kernel / Python:** `{sys_info['os']}` (`{sys_info['kernel']}`) | Python `{sys_info['python']['version']}`",
        f"- **Total Benchmark Wall Duration:** `{summary['total_benchmark_duration_seconds']:.3f} s`",
        "",
        "## 2. Deterministic Validation Sample (`val` Split Only)",
        "",
        f"- **Dataset Root:** `{sample['dataset_root']}` (`test` split untouched: `{sample['test_split_untouched']}`)",
        f"- **Selected Images (`{sample['selected_counts']['total']}`):** `both={sample['selected_counts']['both']}`, `smoke_only={sample['selected_counts']['smoke_only']}`, `negative={sample['selected_counts']['negative']}`, `fire_only={sample['selected_counts']['fire_only']}`",
        f"- **Aspect Ratios:** min `{sample['aspect_ratio_summary']['min']}`, median `{sample['aspect_ratio_summary']['median']}`, max `{sample['aspect_ratio_summary']['max']}` | Resolutions: `{sample['aspect_ratio_summary']['unique_resolutions']}`",
        f"- **One-Time Disk JPEG Decode I/O (Measured Separately):** mean `{summary['disk_image_decode_io']['mean_ms']:.3f} ms/img` (`{summary['disk_image_decode_io']['total_ms']:.2f} ms` across `{sample['selected_counts']['total']}` files)",
        "",
    ]
    for lim in sample.get("limitations", []):
        lines.append(f"> **Dataset Note:** {lim}")
    if sample.get("limitations"):
        lines.append("")

    lines.extend(
        [
            "## 3. CPU Thread Configuration Plan",
            "",
            f"- **Requested Intra-Op Threads:** `{t_plan['requested']}` (`inter_op_threads={summary['inter_op_threads']}`)",
            f"- **Executed Intra-Op Threads:** `{t_plan['selected']}`",
        ]
    )
    if t_plan["skipped"]:
        lines.append("- **Skipped Thread Configurations:**")
        for sk in t_plan["skipped"]:
            lines.append(f"  - `intra_op_threads={sk['intra_op_threads']}`: {sk['reason']}")
    lines.append("")

    lines.extend(
        [
            "## 4. Cold-Start & Memory Footprint",
            "",
            "| Intra Threads | Session Load (ms) | Cold 1st Inference (ms) | Warm-up Iters | Warm-up Mean (ms) | RSS Before (MiB) | RSS After (MiB) | Peak RSS (MiB) |",
            "|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for tr in summary["thread_benchmarks"]:
        cs = tr["cold_start"]
        peak_rss = max(
            tr["raw_ort_graph"]["summary"]["peak_process_rss_mb"],
            tr["end_to_end_cpu_pipeline"]["summary"]["peak_process_rss_mb"],
        )
        lines.append(
            f"| {tr['intra_op_threads']} | {cs['session_load_time_ms']:.2f} | {cs['cold_first_inference_ms']:.2f} | "
            f"{cs['warmup_iterations']} | {cs['warmup_mean_ms']:.2f} | {cs['rss_before_session_mb']:.2f} | "
            f"{cs['rss_after_session_mb']:.2f} | {peak_rss:.2f} |"
        )
    lines.append("")

    lines.extend(
        [
            "## 5. Steady-State Latency & Throughput",
            "",
            "### 5A. Full CPU Pipeline (`Preprocess Letterbox 640x640 + ORT CPU + Postprocess`) — Primary Metric",
            "",
            "| Intra Threads | Reps | Mean (ms) | Median (ms) | P90 (ms) | P95 (ms) | P99 (ms) | Min / Max (ms) | Throughput (img/s) | Rep Mean Std / CV | Avg Sys CPU % |",
            "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for tr in summary["thread_benchmarks"]:
        sm = tr["end_to_end_cpu_pipeline"]["summary"]
        st = sm["pooled_stats"]
        dp = sm["dispersion"]
        lines.append(
            f"| {tr['intra_op_threads']} | {sm['repetitions_count']} | **{st['mean_ms']:.2f}** | {st['median_ms']:.2f} | "
            f"{st['p90_ms']:.2f} | **{st['p95_ms']:.2f}** | {st['p99_ms']:.2f} | {st['min_ms']:.2f} / {st['max_ms']:.2f} | "
            f"**{st['throughput_images_per_sec']:.2f}** | ±{dp['rep_mean_std_ms']:.3f} ms ({dp['rep_mean_cv_percent']:.2f}%) | "
            f"{sm['avg_system_cpu_percent']:.1f}% |"
        )
    lines.append("")

    lines.extend(
        [
            "### 5B. Raw ONNX Runtime Graph Only (`session.run()` on Pre-Letterboxed Tensor — Excludes Pre/Post)",
            "",
            "| Intra Threads | Reps | Mean (ms) | Median (ms) | P90 (ms) | P95 (ms) | P99 (ms) | Min / Max (ms) | Raw Graph img/s | Rep Mean Std / CV | Avg Sys CPU % |",
            "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for tr in summary["thread_benchmarks"]:
        sm = tr["raw_ort_graph"]["summary"]
        st = sm["pooled_stats"]
        dp = sm["dispersion"]
        lines.append(
            f"| {tr['intra_op_threads']} | {sm['repetitions_count']} | {st['mean_ms']:.2f} | {st['median_ms']:.2f} | "
            f"{st['p90_ms']:.2f} | {st['p95_ms']:.2f} | {st['p99_ms']:.2f} | {st['min_ms']:.2f} / {st['max_ms']:.2f} | "
            f"{st['throughput_images_per_sec']:.2f} | ±{dp['rep_mean_std_ms']:.3f} ms ({dp['rep_mean_cv_percent']:.2f}%) | "
            f"{sm['avg_system_cpu_percent']:.1f}% |"
        )
    lines.append("")

    lines.extend(
        [
            "## 6. VIMAS `FireSmokeDetector` Interface Compatibility (Optional Tier 3)",
            "",
            f"- **Execution Status:** `{vimas_if['status']}` (`benchmark_executed={vimas_if['benchmark_executed']}`)",
        ]
    )
    if vimas_if.get("reason"):
        lines.append(f"- **Reason:** `{vimas_if['reason']}`")
    if vimas_if.get("missing_module"):
        lines.append(f"- **Missing Optional Module:** `{vimas_if['missing_module']}`")
    if vimas_if.get("required_environment") and not vimas_if.get("benchmark_executed"):
        lines.append(f"- **Required Environment / Setup:** {vimas_if['required_environment']}")
    if vimas_if.get("benchmark_executed"):
        vst = vimas_if["summary"]["pooled_stats"]
        lines.append(
            f"- **Measured `FireSmokeDetector.predict_frame()` (Ultralytics AutoBackend CPU):** "
            f"load `{vimas_if['load_time_ms']:.2f} ms`, mean `{vst['mean_ms']:.2f} ms`, "
            f"median `{vst['median_ms']:.2f} ms`, P95 `{vst['p95_ms']:.2f} ms`, "
            f"throughput `{vst['throughput_images_per_sec']:.2f} img/s`, peak RSS `{vimas_if['summary']['peak_process_rss_mb']:.2f} MiB`"
        )
    lines.append("")
    lines.append("### Architectural Findings")
    for item in vimas_if.get("architectural_findings", []):
        lines.append(f"- {item}")
    lines.append("")
    lines.append("### Phase 5G Safe Integration Requirements")
    for item in vimas_if.get("phase5g_integration_requirements", []):
        lines.append(f"- {item}")
    lines.append("")
    return "\n".join(lines)


def write_sha256_manifest(directory: Path) -> dict[str, Any]:
    """Write ``SHA256SUMS.txt`` covering all output files in ``directory``."""
    root = directory.expanduser().resolve()
    entries: list[dict[str, Any]] = []
    lines: list[str] = []
    for file_path in sorted(root.rglob("*")):
        if not file_path.is_file() or file_path.name.startswith(".") or file_path.name == "SHA256SUMS.txt":
            continue
        rel = file_path.relative_to(root).as_posix()
        digest = sha256_file(file_path)
        size = file_path.stat().st_size
        entries.append({"relative_path": rel, "size_bytes": size, "sha256": digest})
        lines.append(f"{digest}  {rel}")
    atomic_write_text(root / "SHA256SUMS.txt", ("\n".join(lines) + ("\n" if lines else "")))
    return {"root": str(root), "file_count": len(entries), "files": entries}


def _resolve_output_dir(raw_output_dir: str | None, *, overwrite: bool) -> Path:
    if raw_output_dir:
        out_dir = Path(raw_output_dir).expanduser().resolve()
    else:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        out_dir = (DEFAULT_BENCHMARK_ROOT / f"run_{stamp}").resolve()

    models_dir = (REPO_ROOT / "models").resolve()
    if out_dir == models_dir or models_dir in out_dir.parents:
        raise BenchmarkPreflightError(
            f"Refusing to write benchmark outputs inside repository models directory {models_dir}: {out_dir}"
        )
    if out_dir.exists() and any(out_dir.iterdir()) and not overwrite:
        raise FileExistsError(
            f"Benchmark output directory already exists and is non-empty: {out_dir}. "
            "Specify a fresh --output-dir or pass --overwrite."
        )
    return out_dir


def validate_benchmark_config(config: BenchmarkConfig) -> dict[str, Any]:
    """Validate CLI/benchmark configuration parameters before running."""
    if config.split.strip().lower() != "val":
        raise ValueError(f"Benchmark split must be 'val', got {config.split!r}")
    if isinstance(config.inter_threads, bool) or config.inter_threads < 1:
        raise ValueError(f"inter_threads must be >= 1, got {config.inter_threads!r}")
    if isinstance(config.warmup_iterations, bool) or config.warmup_iterations < 1:
        raise ValueError(f"warmup_iterations must be >= 1, got {config.warmup_iterations!r}")
    if isinstance(config.repetitions, bool) or config.repetitions < 2:
        raise ValueError(
            f"repetitions must be >= 2 to measure dispersion across runs, got {config.repetitions!r}"
        )
    if not (0.0 < float(config.conf_threshold) <= 1.0):
        raise ValueError("conf_threshold must be in (0, 1]")
    if not (0.0 < float(config.iou_threshold) <= 1.0):
        raise ValueError("iou_threshold must be in (0, 1]")
    if config.max_det < 1:
        raise ValueError("max_det must be >= 1")
    if not config.expected_sha256 or not str(config.expected_sha256).strip():
        raise ValueError("expected_sha256 is mandatory for Phase 5E ONNX verification and cannot be empty")
    if config.require_vimas_interface and not config.benchmark_vimas_interface:
        raise ValueError("Cannot set both skip_vimas_interface (benchmark_vimas_interface=False) and require_vimas_interface=True")
    parsed_threads = parse_thread_list(config.intra_threads)
    return {
        "onnx_model": str(Path(config.onnx_model).expanduser().resolve()),
        "dataset_dir": str(Path(config.dataset_dir).expanduser().resolve()),
        "expected_sha256": str(config.expected_sha256).strip().lower(),
        "split": "val",
        "intra_threads_requested": list(parsed_threads),
        "inter_threads": int(config.inter_threads),
        "allow_smt_threads": bool(config.allow_smt_threads),
        "sample_plan": {
            "both": int(config.both_count),
            "smoke_only": int(config.smoke_only_count),
            "negative": int(config.negative_count),
            "fire_only": 0,
            "total": int(config.both_count + config.smoke_only_count + config.negative_count),
        },
        "warmup_iterations": int(config.warmup_iterations),
        "repetitions": int(config.repetitions),
        "conf_threshold": float(config.conf_threshold),
        "iou_threshold": float(config.iou_threshold),
        "max_det": int(config.max_det),
        "benchmark_vimas_interface": bool(config.benchmark_vimas_interface),
        "require_vimas_interface": bool(config.require_vimas_interface),
        "render_plots": bool(config.render_plots),
    }


def run_cpu_benchmark(config: BenchmarkConfig, *, dry_run: bool = False) -> dict[str, Any]:
    """Execute full Phase 5E preflight validation, CPU multi-thread benchmarking, and artifact generation."""
    t_bench_start = time.perf_counter_ns()
    validated_cfg = validate_benchmark_config(config)
    out_dir = _resolve_output_dir(config.output_dir, overwrite=config.overwrite)
    validated_cfg["output_dir"] = str(out_dir)

    sys_info = collect_system_info()
    thread_plan = validate_and_plan_threads(
        validated_cfg["intra_threads_requested"],
        physical_cores=sys_info["physical_cores"],
        logical_cores=sys_info["logical_cores"],
        allow_smt_threads=config.allow_smt_threads,
    )
    onnx_info = verify_onnx_cpu_artifact(
        validated_cfg["onnx_model"],
        expected_sha256=validated_cfg["expected_sha256"],
    )
    sample_info = select_benchmark_validation_samples(
        validated_cfg["dataset_dir"],
        split="val",
        both_count=config.both_count,
        smoke_only_count=config.smoke_only_count,
        negative_count=config.negative_count,
    )

    if dry_run:
        return {
            "status": "dry_run_ok",
            "output_dir": str(out_dir),
            "onnx_artifact": onnx_info,
            "thread_plan": thread_plan,
            "sample_summary": {
                "dataset_root": sample_info["dataset_root"],
                "selected_counts": sample_info["selected_counts"],
                "aspect_ratio_summary": sample_info["aspect_ratio_summary"],
                "limitations": sample_info["limitations"],
            },
            "system_info": sys_info,
        }

    # Pre-decode sample JPEGs once into RAM (measuring file I/O separately from inference)
    bgr_frames: list[np.ndarray] = []
    pre_tensors: list[np.ndarray] = []
    decode_lats_ms: list[float] = []
    for item in sample_info["selected_samples"]:
        t_io0 = time.perf_counter_ns()
        bgr = cv2.imread(item["image_path"])
        decode_lats_ms.append((time.perf_counter_ns() - t_io0) / 1_000_000.0)
        if bgr is None:
            raise ValueError(f"Failed to decode sample image: {item['image_path']}")
        bgr_frames.append(bgr)
        tensor, _ = preprocess_frame_letterbox_640(bgr, imgsz=640)
        pre_tensors.append(tensor)

    onnx_path = Path(onnx_info["onnx_path"])
    thread_benchmarks: list[dict[str, Any]] = []
    for intra_t in thread_plan["selected"]:
        res = _benchmark_thread_setting(
            onnx_path,
            input_name=onnx_info["input_name"],
            intra_threads=intra_t,
            inter_threads=config.inter_threads,
            bgr_frames=bgr_frames,
            pre_tensors=pre_tensors,
            warmup_iterations=config.warmup_iterations,
            repetitions=config.repetitions,
            conf_threshold=config.conf_threshold,
            iou_threshold=config.iou_threshold,
            max_det=config.max_det,
        )
        thread_benchmarks.append(res)

    vimas_if = evaluate_vimas_onnx_interface(
        onnx_path,
        bgr_frames,
        warmup_iterations=min(5, config.warmup_iterations),
        repetitions=max(2, min(config.repetitions, 2)),
        conf_threshold=config.conf_threshold,
        iou_threshold=config.iou_threshold,
        run_benchmark_if_available=config.benchmark_vimas_interface,
        require_vimas_interface=config.require_vimas_interface,
    )

    # Verify ONNX artifact SHA-256 was not modified during benchmarking
    post_sha = sha256_file(onnx_path)
    if post_sha != onnx_info["sha256"]:
        raise RuntimeError(
            f"ONNX file SHA-256 changed during benchmark! pre={onnx_info['sha256']}, post={post_sha}"
        )

    total_duration_s = (time.perf_counter_ns() - t_bench_start) / 1_000_000_000.0
    out_dir.mkdir(parents=True, exist_ok=True)

    plot_relpath: str | None = None
    if config.render_plots:
        chart_path = out_dir / "latency_throughput_chart.png"
        if _render_latency_chart_png(thread_benchmarks, chart_path):
            plot_relpath = chart_path.name

    summary: dict[str, Any] = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "phase": "5E",
        "status": "completed",
        "output_dir": str(out_dir),
        "total_benchmark_duration_seconds": round(total_duration_s, 4),
        "onnx_artifact": onnx_info,
        "onnx_unmodified_post_run": True,
        "inter_op_threads": int(config.inter_threads),
        "thread_plan": thread_plan,
        "disk_image_decode_io": {
            "images_decoded": len(decode_lats_ms),
            "total_ms": round(float(sum(decode_lats_ms)), 4),
            "mean_ms": round(float(np.mean(decode_lats_ms)), 4),
            "p95_ms": round(float(np.percentile(decode_lats_ms, 95)), 4),
        },
        "sample_info": sample_info,
        "thread_benchmarks": thread_benchmarks,
        "vimas_interface": vimas_if,
        "system_info": sys_info,
        "optional_plot": plot_relpath,
    }

    atomic_write_json(out_dir / "system_info.json", sys_info)
    atomic_write_json(out_dir / "benchmark_config.json", validated_cfg)
    atomic_write_json(out_dir / "benchmark_summary.json", summary)
    write_benchmark_csv(summary, out_dir / "benchmark_results.csv")
    atomic_write_text(out_dir / "benchmark_report.md", format_benchmark_markdown(summary))
    manifest = write_sha256_manifest(out_dir)
    summary["sha256_manifest_files"] = manifest["file_count"]
    return summary


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="VIMAS Phase 5E — Benchmark verified Fire & Smoke FP32 ONNX model on CPU."
    )
    parser.add_argument(
        "--onnx-model",
        required=True,
        help="Explicit path to verified fire_smoke_yolo26n_fp32_640.onnx (outside models/weights/)",
    )
    parser.add_argument(
        "--dataset",
        default=str(DEFAULT_DATASET_DIR),
        help=f"Local grouped dataset directory (default: {DEFAULT_DATASET_DIR})",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help=f"Output run directory (default: {DEFAULT_BENCHMARK_ROOT}/run_<UTC_TIMESTAMP>)",
    )
    parser.add_argument(
        "--expected-sha256",
        default=DEFAULT_EXPECTED_ONNX_SHA256,
        help="Mandatory expected SHA-256 digest of the ONNX artifact",
    )
    parser.add_argument("--intra-threads", default="1,2,4", help="Comma-separated ORT intra-op thread counts")
    parser.add_argument("--inter-threads", type=int, default=1, help="ORT inter-op thread count (default: 1)")
    parser.add_argument(
        "--allow-smt-threads",
        action="store_true",
        help="Allow intra-op thread counts above physical cores up to logical SMT thread count",
    )
    parser.add_argument("--both-count", type=int, default=32)
    parser.add_argument("--smoke-only-count", type=int, default=32)
    parser.add_argument("--negative-count", type=int, default=32)
    parser.add_argument("--warmup", type=int, default=10, help="Warm-up iterations per thread config")
    parser.add_argument("--repetitions", type=int, default=3, help="Steady-state repetitions per thread config (>=2)")
    parser.add_argument("--conf", type=float, default=0.25)
    parser.add_argument("--iou", type=float, default=0.60)
    parser.add_argument("--max-det", type=int, default=300)
    vimas_grp = parser.add_mutually_exclusive_group()
    vimas_grp.add_argument(
        "--skip-vimas-interface",
        action="store_true",
        help="Explicitly skip optional Tier 3 FireSmokeDetector benchmark without attempting backend imports",
    )
    vimas_grp.add_argument(
        "--require-vimas-interface",
        action="store_true",
        help="Fail instead of skipping if optional VIMAS backend dependencies for Tier 3 are unavailable",
    )
    parser.add_argument("--no-plots", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="Run preflight checks only without executing inference loops")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    cfg = BenchmarkConfig(
        onnx_model=args.onnx_model,
        dataset_dir=args.dataset,
        output_dir=args.output_dir,
        expected_sha256=args.expected_sha256,
        intra_threads=parse_thread_list(args.intra_threads),
        inter_threads=args.inter_threads,
        allow_smt_threads=args.allow_smt_threads,
        both_count=args.both_count,
        smoke_only_count=args.smoke_only_count,
        negative_count=args.negative_count,
        warmup_iterations=args.warmup,
        repetitions=args.repetitions,
        conf_threshold=args.conf,
        iou_threshold=args.iou,
        max_det=args.max_det,
        benchmark_vimas_interface=not args.skip_vimas_interface,
        require_vimas_interface=args.require_vimas_interface,
        render_plots=not args.no_plots,
        overwrite=args.overwrite,
    )
    result = run_cpu_benchmark(cfg, dry_run=args.dry_run)
    if args.dry_run:
        print(json.dumps(result, indent=2))
    else:
        print(
            json.dumps(
                {
                    "status": result["status"],
                    "output_dir": result["output_dir"],
                    "total_benchmark_duration_seconds": result["total_benchmark_duration_seconds"],
                    "executed_intra_threads": result["thread_plan"]["selected"],
                    "skipped_intra_threads": result["thread_plan"]["skipped"],
                    "vimas_interface_status": result["vimas_interface"]["status"],
                    "sha256_manifest_files": result["sha256_manifest_files"],
                },
                indent=2,
            )
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
