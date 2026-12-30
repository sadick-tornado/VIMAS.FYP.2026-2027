"""Standalone Ultralytics YOLO (.pt) CPU worker for isolated Python 3.12 execution.

Deliberately imports ZERO ``app.*``, ``pydantic``, or ``sqlalchemy`` modules so it runs
inside a lightweight CPU-only ``ultralytics`` + ``torch`` Python 3.12 virtual environment
without modifying the main VIMAS ``.venv``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from typing import Any

import numpy as np

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None  # type: ignore[assignment]


def _load_offline_env_module():
    """PRV-004: load stdlib-only offline/telemetry opt-out helper before importing torch/ultralytics."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "vimas_offline_env", Path(__file__).resolve().parent / "offline_env.py"
    )
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    sys.modules[spec.name] = module  # type: ignore[union-attr]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


_load_offline_env_module().apply_offline_telemetry_env(allow_downloads=False)


def _load_integrity_module():
    """SEC-005: load the stdlib-only integrity gate by file path (this worker imports no ``app.*`` package)."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "vimas_model_integrity", Path(__file__).resolve().parent / "model_integrity.py"
    )
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    sys.modules[spec.name] = module  # type: ignore[union-attr]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def _guard(path: Path, expected_sha256: str | None, allow_unsafe: bool) -> str:
    """Hash + static opcode scan BEFORE torch/ultralytics can unpickle anything (defence in depth vs the parent)."""
    integrity = _load_integrity_module()
    return integrity.verify_before_load(path, expected_sha256, allow_unsafe=allow_unsafe)


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalize_names(raw_names: Any) -> dict[int, str]:
    if isinstance(raw_names, dict):
        return {int(k): str(v).strip() for k, v in raw_names.items() if str(v).strip()}
    if isinstance(raw_names, (list, tuple)):
        return {idx: str(v).strip() for idx, v in enumerate(raw_names) if str(v).strip()}
    raise ValueError("Loaded YOLO checkpoint did not expose valid class names")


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
            raise EOFError(f"Unexpected EOF reading {nbytes} frame bytes ({remaining} left)")
        chunks.extend(piece)
        remaining -= len(piece)
    return bytes(chunks)


def inspect_pt_artifact(
    model_path: str | Path,
    *,
    expected_sha256: str | None = None,
    intra_threads: int = 2,
    allow_unsafe: bool = False,
) -> dict[str, Any]:
    path = Path(model_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"YOLO .pt weights file does not exist: {path}")

    # SEC-005: verify BEFORE importing torch/ultralytics or touching the pickle.
    actual_sha = _guard(path, expected_sha256, allow_unsafe)

    import torch  # type: ignore[import-not-found]
    from ultralytics import YOLO  # type: ignore[import-not-found]
    import ultralytics  # type: ignore[import-not-found]

    torch.set_num_threads(max(1, int(intra_threads)))
    model = YOLO(str(path))
    classes = _normalize_names(getattr(model, "names", None))
    task_raw = str(getattr(model, "task", "detect") or "detect").lower()
    task = "object detection" if task_raw in {"detect", "detection"} else task_raw

    return {
        "weights_path": str(path),
        "size_bytes": path.stat().st_size,
        "sha256": actual_sha,
        "format": "pt",
        "architecture": "yolo26n" if "yolo26n" in path.stem.lower() else "yolo",
        "task": task,
        "classes": classes,
        "ultralytics_version": getattr(ultralytics, "__version__", "unknown"),
        "torch_version": getattr(torch, "__version__", "unknown"),
    }


def run_worker_server(
    model_path: str,
    *,
    intra_threads: int = 2,
    role: str = "general",
    expected_sha256: str | None = None,
    allow_unsafe: bool = False,
) -> int:
    stdout_text = sys.stdout
    stdin_buf = sys.stdin.buffer

    try:
        path = Path(model_path).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"YOLO .pt weights file does not exist: {path}")
        # SEC-005: verify BEFORE importing torch/ultralytics or touching the pickle.
        sha = _guard(path, expected_sha256, allow_unsafe)

        import torch  # type: ignore[import-not-found]
        from ultralytics import YOLO  # type: ignore[import-not-found]

        torch.set_num_threads(max(1, int(intra_threads)))
        model = YOLO(str(path))
        class_map = _normalize_names(getattr(model, "names", None))
    except Exception as exc:
        stdout_text.write(json.dumps({"status": "error", "error": str(exc)}) + "\n")
        stdout_text.flush()
        return 1

    stdout_text.write(
        json.dumps(
            {
                "status": "ready",
                "pid": os.getpid(),
                "metadata": {
                    "weights_path": str(path),
                    "sha256": sha,
                    "format": "pt",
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
            if nbytes != height * width * channels or height <= 0 or width <= 0:
                raise ValueError(f"Invalid frame byte dimensions: {width}x{height}x{channels} != {nbytes}")
            raw_frame = _read_exact(stdin_buf, nbytes)
            conf = float(req.get("conf", 0.35))
            iou = float(req.get("iou", 0.45))
            imgsz = int(req.get("imgsz", 640))
            req_classes = req.get("classes")
            cls_list = [int(c) for c in req_classes] if req_classes is not None else None
            src_role = str(req.get("source_model") or role)

            frame = np.frombuffer(raw_frame, dtype=np.uint8).reshape((height, width, channels)).copy()

            t0 = time.perf_counter_ns()
            results = model.predict(
                source=frame,
                conf=conf,
                iou=iou,
                imgsz=imgsz,
                device="cpu",
                classes=cls_list,
                verbose=False,
            )
            t1 = time.perf_counter_ns()

            detections: list[dict[str, Any]] = []
            for res in results or []:
                boxes = getattr(res, "boxes", None)
                if boxes is None:
                    continue
                for box in boxes:
                    cid = int(box.cls[0].item() if hasattr(box.cls[0], "item") else box.cls[0])
                    score = float(box.conf[0].item() if hasattr(box.conf[0], "item") else box.conf[0])
                    coords = box.xyxy[0].tolist()
                    px1 = max(0.0, min(float(width), float(coords[0])))
                    py1 = max(0.0, min(float(height), float(coords[1])))
                    px2 = max(px1, min(float(width), float(coords[2])))
                    py2 = max(py1, min(float(height), float(coords[3])))
                    detections.append(
                        {
                            "class_id": cid,
                            "class_name": class_map.get(cid, f"class_{cid}"),
                            "confidence": round(score, 6),
                            "source_model": src_role,
                            "bbox": {
                                "x1": round(px1 / width, 6),
                                "y1": round(py1 / height, 6),
                                "x2": round(px2 / width, 6),
                                "y2": round(py2 / height, 6),
                            },
                            "bbox_xyxy": [
                                round(px1, 2),
                                round(py1, 2),
                                round(px2, 2),
                                round(py2, 2),
                            ],
                        }
                    )

            total_ms = round((t1 - t0) / 1_000_000.0, 4)
            resp = {
                "ok": True,
                "detections": detections,
                "timing_ms": {"inference_ms": total_ms, "total_ms": total_ms},
                "rss_mb": _current_rss_mb(),
            }
        except EOFError:
            break
        except Exception as exc:
            resp = {"ok": False, "error": str(exc)}

        stdout_text.write(json.dumps(resp) + "\n")
        stdout_text.flush()

    del model
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="VIMAS isolated Ultralytics .pt CPU worker")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--inspect", action="store_true")
    mode.add_argument("--serve", action="store_true")
    parser.add_argument("--model", required=True)
    parser.add_argument("--expected-sha256", default=None)
    parser.add_argument("--intra-threads", type=int, default=2)
    parser.add_argument("--role", default="general")
    parser.add_argument("--allow-unsafe-pickle", action="store_true")
    args = parser.parse_args(argv)

    if args.inspect:
        try:
            meta = inspect_pt_artifact(
                args.model,
                expected_sha256=args.expected_sha256,
                intra_threads=args.intra_threads,
                allow_unsafe=args.allow_unsafe_pickle,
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
        intra_threads=args.intra_threads,
        role=args.role,
        expected_sha256=args.expected_sha256,
        allow_unsafe=args.allow_unsafe_pickle,
    )


if __name__ == "__main__":
    raise SystemExit(main())
