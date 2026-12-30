"""Standalone ONNX Runtime CPU worker & Phase 5D/5E verified preprocessing/NMS pipeline.

Designed to execute either in-process (when ``onnxruntime`` is installed in the current
interpreter) or as a persistent isolated subprocess under the compatible Python 3.12
ONNX Runtime environment configured via ``ONNX_PYTHON_EXECUTABLE`` (default ``~/.venvs/vimas-phase5e-bench/bin/python``).

Deliberately imports ZERO ``app.*``, ``pydantic``, or ``sqlalchemy`` modules so it can run
inside lightweight isolated inference virtual environments without backend ORM dependencies.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from typing import Any

import cv2
import numpy as np


def _bootstrap_offline_env() -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "vimas_offline_env", Path(__file__).resolve().parent / "offline_env.py"
    )
    if spec is None or spec.loader is None:
        return
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    module.apply_offline_telemetry_env(allow_downloads=False)


_bootstrap_offline_env()

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None  # type: ignore[assignment]


DEFAULT_FIRE_SMOKE_CLASSES: dict[int, str] = {0: "fire", 1: "smoke"}


def sha256_file(path: str | Path) -> str:
    """Compute streaming SHA-256 hex digest of a file."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_ort_class_names(raw_names: str | None) -> dict[int, str] | None:
    """Parse Ultralytics custom_metadata_map['names'] safely."""
    if not raw_names or not str(raw_names).strip():
        return None
    try:
        parsed = ast.literal_eval(str(raw_names))
    except (SyntaxError, ValueError):
        return None
    if isinstance(parsed, dict):
        out: dict[int, str] = {}
        for k, v in parsed.items():
            cid = int(k)
            name = str(v).strip()
            if cid >= 0 and name:
                out[cid] = name
        return out or None
    if isinstance(parsed, (list, tuple)):
        out = {idx: str(v).strip() for idx, v in enumerate(parsed) if str(v).strip()}
        return out or None
    return None


def infer_architecture_from_metadata(path: Path, custom_meta: dict[str, str]) -> str:
    """Infer human-readable YOLO architecture string from ONNX metadata or filename."""
    desc = custom_meta.get("description", "")
    lowered = f"{desc} {path.stem}".lower()
    for candidate in ("yolo26n", "yolo26s", "yolo26m", "yolo26l", "yolo26x", "yolo11n", "yolov8n"):
        if candidate in lowered:
            return candidate
    return "yolo-onnx"


def preprocess_frame_letterbox_640(
    bgr_frame: np.ndarray,
    *,
    imgsz: int = 640,
) -> tuple[np.ndarray, tuple[float, float, float]]:
    """Apply Phase 5D/5E verified static square ``imgsz x imgsz`` letterbox preprocessing (``rect=False``).

    Returns ``(tensor_nchw_fp32, (scale_ratio, pad_left, pad_top))``.
    """
    if bgr_frame is None or bgr_frame.ndim < 2:
        raise ValueError("Expected BGR image array with shape (H, W, 3)")
    if bgr_frame.ndim == 2:
        bgr_frame = cv2.cvtColor(bgr_frame, cv2.COLOR_GRAY2BGR)
    elif bgr_frame.shape[2] == 4:
        bgr_frame = cv2.cvtColor(bgr_frame, cv2.COLOR_BGRA2BGR)

    h0, w0 = int(bgr_frame.shape[0]), int(bgr_frame.shape[1])
    if h0 <= 0 or w0 <= 0:
        raise ValueError(f"Invalid frame dimensions: {w0}x{h0}")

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
        resized,
        top,
        bottom,
        left,
        right,
        cv2.BORDER_CONSTANT,
        value=(114, 114, 114),
    )

    rgb = padded[:, :, ::-1]
    chw = np.ascontiguousarray(rgb.transpose(2, 0, 1), dtype=np.float32)
    chw *= 1.0 / 255.0
    return chw[np.newaxis, ...], (r, float(left), float(top))


def nms_class_aware(
    boxes_xyxy: np.ndarray,
    scores: np.ndarray,
    class_ids: np.ndarray,
    *,
    iou_threshold: float,
    max_det: int,
) -> np.ndarray:
    """Class-aware greedy NMS matching Phase 5D/5E verified postprocessing."""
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
    class_map: dict[int, str],
    conf_threshold: float = 0.25,
    iou_threshold: float = 0.60,
    max_det: int = 300,
    allowed_classes: set[int] | None = None,
    source_model: str = "fire_smoke",
) -> list[dict[str, Any]]:
    """Decode YOLO26n ``[1, 4+nc, A]`` (e.g. ``[1, 6, 8400]``) or end2end ``[1, N, 6]`` outputs."""
    arr = np.asarray(raw_output)
    if arr.ndim == 3 and arr.shape[0] == 1:
        pred = arr[0]
    elif arr.ndim == 2:
        pred = arr
    else:
        raise ValueError(f"Unsupported ONNX detection output shape: {arr.shape}")

    orig_h, orig_w = int(orig_hw[0]), int(orig_hw[1])
    ratio, pad_x, pad_y = ratio_pad

    num_classes = max(len(class_map), 1)
    expected_cols = 4 + num_classes

    # Layout A: End-to-end NMS-free [N, 6] -> [x1, y1, x2, y2, score, class_id]
    # Note: distinguish [6, 8400] (anchor-free 2-class transposed) from [300, 6] (end2end).
    if pred.shape[1] == 6 and pred.shape[0] <= 1000 and pred.shape[0] != expected_cols:
        scores = pred[:, 4]
        mask = scores >= conf_threshold
        if not np.any(mask):
            return []
        filtered = pred[mask][:max_det]
        boxes = filtered[:, :4].astype(np.float32, copy=True)
        confs = filtered[:, 4].astype(np.float32)
        cls_ids = filtered[:, 5].astype(np.int64)
    else:
        # Layout B: Anchor-free grid [4 + nc, A] (e.g. [6, 8400] or [84, 8400])
        if pred.shape[0] < pred.shape[1] and pred.shape[0] <= max(expected_cols, 128):
            pred = pred.T
        if pred.shape[1] < 5:
            raise ValueError(f"Unexpected YOLO output column count: {pred.shape}")
        cls_scores = pred[:, 4:]
        cls_ids = np.argmax(cls_scores, axis=1)
        confs = cls_scores[np.arange(pred.shape[0]), cls_ids]
        mask = confs >= conf_threshold
        if allowed_classes is not None:
            cls_mask = np.isin(cls_ids, list(allowed_classes))
            mask = mask & cls_mask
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
        keep = nms_class_aware(boxes, confs, cls_ids, iou_threshold=iou_threshold, max_det=max_det)
        if keep.size == 0:
            return []
        boxes = boxes[keep]
        confs = confs[keep]
        cls_ids = cls_ids[keep]

    # Restore coordinates from letterboxed 640x640 canvas to original frame pixel dimensions
    boxes[:, [0, 2]] = (boxes[:, [0, 2]] - pad_x) / ratio
    boxes[:, [1, 3]] = (boxes[:, [1, 3]] - pad_y) / ratio
    boxes[:, [0, 2]] = np.clip(boxes[:, [0, 2]], 0.0, float(orig_w))
    boxes[:, [1, 3]] = np.clip(boxes[:, [1, 3]], 0.0, float(orig_h))

    detections: list[dict[str, Any]] = []
    for box, score, cid in zip(boxes, confs, cls_ids):
        cid_int = int(cid)
        if allowed_classes is not None and cid_int not in allowed_classes:
            continue
        cname = class_map.get(cid_int, f"class_{cid_int}")
        px1 = float(box[0])
        py1 = float(box[1])
        px2 = max(px1, float(box[2]))
        py2 = max(py1, float(box[3]))
        nx1 = max(0.0, min(1.0, px1 / orig_w))
        ny1 = max(0.0, min(1.0, py1 / orig_h))
        nx2 = max(nx1, min(1.0, px2 / orig_w))
        ny2 = max(ny1, min(1.0, py2 / orig_h))
        detections.append(
            {
                "class_id": cid_int,
                "class_name": cname,
                "confidence": round(float(score), 6),
                "source_model": source_model,
                "bbox": {
                    "x1": round(nx1, 6),
                    "y1": round(ny1, 6),
                    "x2": round(nx2, 6),
                    "y2": round(ny2, 6),
                },
                "bbox_xyxy": [
                    round(px1, 2),
                    round(py1, 2),
                    round(px2, 2),
                    round(py2, 2),
                ],
            }
        )
    return detections


def create_ort_cpu_session(
    model_path: str | Path,
    *,
    intra_op_threads: int = 2,
    inter_op_threads: int = 1,
) -> tuple[Any, dict[str, Any]]:
    """Create a validated CPUExecutionProvider ONNX Runtime session and extract metadata."""
    import onnxruntime as ort  # type: ignore[import-not-found]

    path = Path(model_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"ONNX model file does not exist: {path}")

    available = list(ort.get_available_providers())
    if "CPUExecutionProvider" not in available:
        raise RuntimeError(f"CPUExecutionProvider unavailable in ONNX Runtime (providers={available})")

    so = ort.SessionOptions()
    so.intra_op_num_threads = max(1, int(intra_op_threads))
    so.inter_op_num_threads = max(1, int(inter_op_threads))
    so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

    sess = ort.InferenceSession(str(path), sess_options=so, providers=["CPUExecutionProvider"])
    inputs = sess.get_inputs()
    outputs = sess.get_outputs()
    if not inputs or not outputs:
        raise ValueError(f"ONNX model must expose at least one input and one output: {path}")

    inp = inputs[0]
    in_shape = list(inp.shape)
    in_type = str(inp.type)
    if len(in_shape) != 4:
        raise ValueError(f"Expected 4D NCHW ONNX input, got shape {in_shape!r}")

    batch_dim = int(in_shape[0]) if isinstance(in_shape[0], int) else 1
    imgsz = int(in_shape[2]) if isinstance(in_shape[2], int) and in_shape[2] > 0 else 640
    precision = "FP16" if "float16" in in_type.lower() else "FP32"

    custom_meta: dict[str, str] = {}
    if hasattr(sess, "get_modelmeta"):
        meta_obj = sess.get_modelmeta()
        raw_map = getattr(meta_obj, "custom_metadata_map", None) or {}
        custom_meta = {str(k): str(v) for k, v in raw_map.items()}

    parsed_classes = parse_ort_class_names(custom_meta.get("names"))
    if parsed_classes is None:
        # Infer class count from output shape [1, 4+nc, A] if available
        out0_shape = list(outputs[0].shape)
        if len(out0_shape) == 3 and isinstance(out0_shape[1], int) and out0_shape[1] > 4 and out0_shape[1] <= 256:
            nc = out0_shape[1] - 4
            if nc == 2:
                parsed_classes = dict(DEFAULT_FIRE_SMOKE_CLASSES)
            else:
                parsed_classes = {i: f"class_{i}" for i in range(nc)}
        else:
            parsed_classes = dict(DEFAULT_FIRE_SMOKE_CLASSES)

    architecture = infer_architecture_from_metadata(path, custom_meta)
    raw_task = custom_meta.get("task", "detect").strip().lower()
    task = "object detection" if raw_task in {"detect", "detection", "object detection", ""} else raw_task

    meta = {
        "onnx_path": str(path),
        "size_bytes": path.stat().st_size,
        "format": "onnx",
        "architecture": architecture,
        "task": task,
        "input_name": str(inp.name),
        "input_shape": [batch_dim, 3, imgsz, imgsz],
        "declared_input_shape": in_shape,
        "input_type": in_type,
        "image_size": imgsz,
        "batch_size": batch_dim,
        "precision": precision,
        "output_shapes": [list(o.shape) for o in outputs],
        "classes": {int(k): str(v) for k, v in parsed_classes.items()},
        "onnxruntime_version": getattr(ort, "__version__", "unknown"),
        "active_providers": list(sess.get_providers()),
        "intra_op_threads": max(1, int(intra_op_threads)),
        "inter_op_threads": max(1, int(inter_op_threads)),
        "custom_metadata": custom_meta,
    }
    return sess, meta


def inspect_onnx_artifact(
    model_path: str | Path,
    *,
    expected_sha256: str | None = None,
    intra_op_threads: int = 2,
    inter_op_threads: int = 1,
) -> dict[str, Any]:
    """Validate ONNX file, SHA-256, session creation, metadata, and finite forward execution."""
    path = Path(model_path).expanduser().resolve()
    actual_sha = sha256_file(path)
    if expected_sha256 and actual_sha.lower() != expected_sha256.strip().lower():
        raise ValueError(
            f"ONNX SHA-256 mismatch for {path}: expected {expected_sha256}, got {actual_sha}"
        )

    sess, meta = create_ort_cpu_session(
        path,
        intra_op_threads=intra_op_threads,
        inter_op_threads=inter_op_threads,
    )
    imgsz = int(meta["image_size"])
    rng = np.random.default_rng(505)
    dtype = np.float16 if meta["precision"] == "FP16" else np.float32
    dummy = rng.random((1, 3, imgsz, imgsz), dtype=np.float32).astype(dtype)
    outs = sess.run(None, {meta["input_name"]: dummy})
    if not outs:
        raise RuntimeError("ONNX Runtime validation forward pass returned no outputs")
    for idx, arr in enumerate(outs):
        if not bool(np.all(np.isfinite(np.asarray(arr)))):
            raise ValueError(f"Non-finite values detected in ONNX output[{idx}]")

    meta["sha256"] = actual_sha
    meta["finite_check_passed"] = True
    return meta


def _current_rss_mb() -> float | None:
    if psutil is None:
        return None
    try:
        return round(float(psutil.Process(os.getpid()).memory_info().rss) / (1024 * 1024), 3)
    except Exception:
        return None


def _read_exact(stream: Any, nbytes: int) -> bytes:
    chunks = bytearray()
    remaining = nbytes
    while remaining > 0:
        piece = stream.read(remaining)
        if not piece:
            raise EOFError(f"Unexpected EOF while reading {nbytes} frame bytes ({remaining} remaining)")
        chunks.extend(piece)
        remaining -= len(piece)
    return bytes(chunks)


def run_worker_server(
    model_path: str,
    *,
    expected_sha256: str | None = None,
    intra_op_threads: int = 2,
    inter_op_threads: int = 1,
    role: str = "fire_smoke",
) -> int:
    """Run persistent single-model ONNX inference server over stdin/stdout pipes."""
    stdout_text = sys.stdout
    stdin_buf = sys.stdin.buffer

    try:
        # SEC-005: verify pinned SHA-256 BEFORE ONNX Runtime parses the model file.
        actual_sha = sha256_file(model_path)
        if expected_sha256 and actual_sha.lower() != expected_sha256.strip().lower():
            raise ValueError(
                f"ONNX SHA-256 mismatch for {model_path}: expected {expected_sha256}, got {actual_sha}"
            )
        sess, meta = create_ort_cpu_session(
            model_path,
            intra_op_threads=intra_op_threads,
            inter_op_threads=inter_op_threads,
        )
        meta["sha256"] = actual_sha
    except Exception as exc:
        stdout_text.write(json.dumps({"status": "error", "error": str(exc)}) + "\n")
        stdout_text.flush()
        return 1

    input_name = str(meta["input_name"])
    imgsz = int(meta["image_size"])
    class_map = {int(k): str(v) for k, v in meta["classes"].items()}
    is_fp16 = meta["precision"] == "FP16"

    stdout_text.write(
        json.dumps(
            {
                "status": "ready",
                "pid": os.getpid(),
                "metadata": {
                    **meta,
                    "classes": {str(k): v for k, v in class_map.items()},
                },
            }
        )
        + "\n"
    )
    stdout_text.flush()

    while True:
        raw_line = stdin_buf.readline()
        if not raw_line:
            break
        line_str = raw_line.decode("utf-8", errors="replace").strip()
        if not line_str:
            continue
        try:
            req = json.loads(line_str)
        except json.JSONDecodeError as exc:
            stdout_text.write(json.dumps({"ok": False, "error": f"Invalid JSON header: {exc}"}) + "\n")
            stdout_text.flush()
            continue

        cmd = req.get("cmd")
        if cmd == "shutdown":
            stdout_text.write(json.dumps({"ok": True, "shutdown": True}) + "\n")
            stdout_text.flush()
            break
        if cmd == "ping":
            stdout_text.write(json.dumps({"ok": True, "pid": os.getpid(), "rss_mb": _current_rss_mb()}) + "\n")
            stdout_text.flush()
            continue
        if cmd != "predict":
            stdout_text.write(json.dumps({"ok": False, "error": f"Unknown command: {cmd!r}"}) + "\n")
            stdout_text.flush()
            continue

        try:
            height = int(req["height"])
            width = int(req["width"])
            channels = int(req.get("channels", 3))
            nbytes = int(req["nbytes"])
            expected_bytes = height * width * channels
            if nbytes != expected_bytes or height <= 0 or width <= 0 or channels not in (1, 3, 4):
                raise ValueError(
                    f"Invalid frame byte specification: {width}x{height}x{channels} != {nbytes}"
                )
            raw_frame = _read_exact(stdin_buf, nbytes)
            conf = float(req.get("conf", 0.25))
            iou = float(req.get("iou", 0.60))
            max_det = int(req.get("max_det", 300))
            req_classes = req.get("classes")
            allowed = {int(c) for c in req_classes} if req_classes is not None else None
            src_role = str(req.get("source_model") or role)

            frame = np.frombuffer(raw_frame, dtype=np.uint8).reshape((height, width, channels))

            t0 = time.perf_counter_ns()
            tensor, ratio_pad = preprocess_frame_letterbox_640(frame, imgsz=imgsz)
            if is_fp16:
                tensor = tensor.astype(np.float16)
            t1 = time.perf_counter_ns()
            outputs = sess.run(None, {input_name: tensor})
            t2 = time.perf_counter_ns()
            detections = postprocess_yolo_onnx_output(
                outputs[0],
                orig_hw=(height, width),
                ratio_pad=ratio_pad,
                class_map=class_map,
                conf_threshold=conf,
                iou_threshold=iou,
                max_det=max_det,
                allowed_classes=allowed,
                source_model=src_role,
            )
            t3 = time.perf_counter_ns()

            resp = {
                "ok": True,
                "detections": detections,
                "timing_ms": {
                    "preprocess_ms": round((t1 - t0) / 1_000_000.0, 4),
                    "inference_ms": round((t2 - t1) / 1_000_000.0, 4),
                    "postprocess_ms": round((t3 - t2) / 1_000_000.0, 4),
                    "total_ms": round((t3 - t0) / 1_000_000.0, 4),
                },
                "rss_mb": _current_rss_mb(),
            }
        except EOFError:
            break
        except Exception as exc:
            resp = {"ok": False, "error": str(exc)}

        stdout_text.write(json.dumps(resp) + "\n")
        stdout_text.flush()

    del sess
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="VIMAS isolated ONNX Runtime CPU worker")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--inspect", action="store_true", help="Validate ONNX artifact and print JSON metadata")
    mode.add_argument("--serve", action="store_true", help="Start persistent stdin/stdout frame inference worker")
    parser.add_argument("--model", required=True, help="Path to .onnx weights file")
    parser.add_argument("--expected-sha256", default=None, help="Optional expected SHA-256 hex digest")
    parser.add_argument("--intra-threads", type=int, default=2, help="ORT intra_op_num_threads")
    parser.add_argument("--inter-threads", type=int, default=1, help="ORT inter_op_num_threads")
    parser.add_argument("--role", default="fire_smoke", help="Model role tag for detection records")
    args = parser.parse_args(argv)

    if args.inspect:
        try:
            meta = inspect_onnx_artifact(
                args.model,
                expected_sha256=args.expected_sha256,
                intra_op_threads=args.intra_threads,
                inter_op_threads=args.inter_threads,
            )
            meta["classes"] = {str(k): v for k, v in meta["classes"].items()}
            sys.stdout.write(json.dumps({"ok": True, "metadata": meta}) + "\n")
            sys.stdout.flush()
            return 0
        except Exception as exc:
            sys.stdout.write(json.dumps({"ok": False, "error": str(exc)}) + "\n")
            sys.stdout.flush()
            return 1

    return run_worker_server(
        args.model,
        expected_sha256=args.expected_sha256,
        intra_op_threads=args.intra_threads,
        inter_op_threads=args.inter_threads,
        role=args.role,
    )


if __name__ == "__main__":
    raise SystemExit(main())
