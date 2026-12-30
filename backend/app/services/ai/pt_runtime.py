"""Persistent isolated Ultralytics YOLO (.pt) session bridge for VIMAS.

Allows the Python 3.15 FastAPI backend to validate, activate, and run CPU inference
on ``.pt`` checkpoints (such as ``models/weights/yolo26n.pt``) via the isolated
Python 3.12 CPU runtime (``settings.yolo_python_executable``), while running
in-process automatically whenever ``ultralytics`` is directly installed or mocked.
"""

from __future__ import annotations

from collections.abc import Mapping
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from typing import Any

import numpy as np

from app.core.config import settings

from .guard import guard_model_file
from .offline_env import apply_offline_telemetry_env, build_offline_worker_env
from .base import (
    BoundingBox,
    Detection,
    InferenceError,
    ModelDependencyError,
    ModelLoadError,
    ModelNotLoadedError,
)

PT_WORKER_SCRIPT = Path(__file__).resolve().parent / "pt_worker.py"


def has_inprocess_ultralytics() -> bool:
    """Return True if ``ultralytics`` can be imported in the active interpreter."""
    if "ultralytics" in sys.modules:
        return sys.modules["ultralytics"] is not None
    try:
        return importlib.util.find_spec("ultralytics") is not None
    except ValueError:
        return False


def resolve_pt_worker_python() -> Path | None:
    """Return configured external Python binary with ``ultralytics`` if present."""
    configured = (settings.yolo_python_executable or "").strip()
    if not configured:
        return None
    candidate = Path(configured).expanduser()
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return candidate
    return None


def inspect_pt_weights(
    model_path: str | Path,
    *,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    """Validate a ``.pt`` YOLO checkpoint via in-process ``ultralytics`` or isolated worker."""
    path = Path(model_path).expanduser().resolve()
    if not path.is_file():
        raise ModelLoadError(f"YOLO weights file does not exist: {path}")

    if "ultralytics" in sys.modules and sys.modules["ultralytics"] is None:
        raise ModelDependencyError(
            "Ultralytics is required to load YOLO models; install the 'ultralytics' package"
        )

    # SEC-005: hash + opcode-scan the raw file BEFORE ultralytics/torch can unpickle it.
    guard_model_file(path, expected_sha256)

    if has_inprocess_ultralytics():
        try:
            apply_offline_telemetry_env(allow_downloads=settings.allow_runtime_model_downloads)
            from ultralytics import YOLO  # type: ignore[import-not-found]

            model = YOLO(str(path))
            names = getattr(model, "names", None)
            if isinstance(names, (list, tuple)):
                classes = {i: str(n).strip() for i, n in enumerate(names)}
            elif isinstance(names, Mapping):
                classes = {int(k): str(v).strip() for k, v in names.items()}
            else:
                raise ModelLoadError("Loaded model did not expose class names")
            return {
                "weights_path": str(path),
                "format": "pt",
                "classes": classes,
                "execution_mode": "inprocess",
            }
        except (ModelDependencyError, ModelLoadError):
            raise
        except Exception as exc:
            raise ModelLoadError(f"Could not load YOLO weights {path}: {exc}") from exc

    worker_py = resolve_pt_worker_python()
    if worker_py is None:
        raise ModelDependencyError(
            "Ultralytics is not installed in the active Python environment and "
            f"YOLO_PYTHON_EXECUTABLE ({settings.yolo_python_executable!r}) was not found."
        )

    cmd = [
        str(worker_py),
        str(PT_WORKER_SCRIPT),
        "--inspect",
        "--model",
        str(path),
        "--intra-threads",
        str(max(1, int(settings.onnx_intra_op_threads))),
    ]
    if expected_sha256:
        cmd.extend(["--expected-sha256", expected_sha256])
    if settings.allow_unsafe_pytorch_pickle:
        cmd.append("--allow-unsafe-pickle")

    try:
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
            env=build_offline_worker_env(allow_downloads=settings.allow_runtime_model_downloads),
        )
    except Exception as exc:
        raise ModelLoadError(f"Failed launching YOLO inspection worker: {exc}") from exc

    lines = (completed.stdout or "").strip().splitlines()
    payload: dict[str, Any] | None = None
    if lines:
        try:
            payload = json.loads(lines[-1])
        except json.JSONDecodeError:
            payload = None

    if completed.returncode != 0 or not payload or not payload.get("ok"):
        err_msg = (
            (payload or {}).get("error")
            or (completed.stderr or "").strip()
            or f"Worker exited with code {completed.returncode}"
        )
        if "No module named 'ultralytics'" in err_msg:
            raise ModelDependencyError(
                f"Configured YOLO worker {worker_py} does not have 'ultralytics' installed yet."
            )
        raise ModelLoadError(f"Could not validate YOLO weights {path}: {err_msg}")

    meta = dict(payload["metadata"])
    meta["classes"] = {int(k): str(v) for k, v in meta["classes"].items()}
    meta["execution_mode"] = "isolated_worker"
    meta["worker_python"] = str(worker_py)
    return meta


class PTDetectionSession:
    """Persistent isolated subprocess session for ``.pt`` Ultralytics YOLO inference."""

    def __init__(
        self,
        model_path: str | Path | None = None,
        *,
        role: str = "general",
        confidence_threshold: float = 0.35,
        iou_threshold: float = 0.45,
        image_size: int = 640,
        intra_threads: int | None = None,
        expected_sha256: str | None = None,
    ) -> None:
        self.expected_sha256 = expected_sha256
        self.model_path = str(model_path) if model_path is not None else None
        self.role = role
        self.confidence_threshold = float(confidence_threshold)
        self.iou_threshold = float(iou_threshold)
        self.image_size = int(image_size or 640)
        self.intra_threads = (
            settings.onnx_intra_op_threads if intra_threads is None else max(1, int(intra_threads))
        )

        self._lock = threading.RLock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._classes: dict[int, str] = {}
        self._metadata: dict[str, Any] = {}

    @property
    def is_loaded(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    @property
    def classes(self) -> Mapping[int, str]:
        with self._lock:
            if not self.is_loaded:
                raise ModelNotLoadedError("YOLO .pt worker session is not loaded; call load() first")
            return dict(self._classes)

    def load(self, model_path: str | Path | None = None) -> dict[str, Any]:
        selected = str(model_path).strip() if model_path is not None else (self.model_path or "").strip()
        if not selected:
            raise ModelLoadError("A non-empty YOLO model_path is required")
        path = Path(selected).expanduser().resolve()
        if not path.is_file():
            raise ModelLoadError(f"YOLO weights file does not exist: {path}")

        # SEC-005: verify in the parent before spawning (the worker re-verifies independently).
        guard_model_file(path, self.expected_sha256)

        worker_py = resolve_pt_worker_python()
        if worker_py is None:
            raise ModelDependencyError(
                "Ultralytics is required to load YOLO models; install the 'ultralytics' package"
            )

        with self._lock:
            self.unload()
            cmd = [
                str(worker_py),
                str(PT_WORKER_SCRIPT),
                "--serve",
                "--model",
                str(path),
                "--intra-threads",
                str(self.intra_threads),
                "--role",
                self.role,
            ]
            if self.expected_sha256:
                cmd.extend(["--expected-sha256", str(self.expected_sha256)])
            if settings.allow_unsafe_pytorch_pickle:
                cmd.append("--allow-unsafe-pickle")
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    bufsize=0,
                    env=build_offline_worker_env(
                        allow_downloads=settings.allow_runtime_model_downloads
                    ),
                )
            except Exception as exc:
                raise ModelLoadError(f"Failed starting YOLO .pt worker: {exc}") from exc

            try:
                assert proc.stdout is not None
                handshake_raw = proc.stdout.readline()
                if not handshake_raw:
                    stderr_out = (proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else "").strip()
                    raise ModelLoadError(f"YOLO worker exited before handshake: {stderr_out}")
                handshake = json.loads(handshake_raw.decode("utf-8", errors="replace"))
                if handshake.get("status") != "ready":
                    err_msg = str(handshake.get("error") or "Unknown YOLO worker startup failure")
                    if "No module named 'ultralytics'" in err_msg:
                        raise ModelDependencyError(err_msg)
                    raise ModelLoadError(f"Could not load YOLO weights {path}: {err_msg}")
            except Exception:
                self._terminate_proc(proc)
                raise

            meta = dict(handshake["metadata"])
            meta["classes"] = {int(k): str(v) for k, v in meta["classes"].items()}
            self._proc = proc
            self._classes = dict(meta["classes"])
            self._metadata = meta
            self.model_path = str(path)
            return dict(meta)

    def predict_frame_dicts(
        self,
        bgr_frame: np.ndarray,
        *,
        confidence_threshold: float | None = None,
        iou_threshold: float | None = None,
        image_size: int | None = None,
        classes: list[int] | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, float]]:
        if bgr_frame is None:
            raise ValueError("image cannot be None")
        shape = getattr(bgr_frame, "shape", None)
        if shape is None or len(shape) < 2:
            raise InferenceError("Invalid input frame: expected numpy array with shape (H, W, ...)")
        arr = np.asarray(bgr_frame)
        if arr.ndim == 2:
            arr = np.repeat(arr[:, :, np.newaxis], 3, axis=2)
        if arr.ndim != 3 or arr.shape[0] <= 0 or arr.shape[1] <= 0 or arr.shape[2] not in (1, 3, 4):
            raise InferenceError(f"Invalid input frame dimensions: {arr.shape}")
        if arr.dtype != np.uint8:
            arr = np.clip(arr, 0, 255).astype(np.uint8)
        arr = np.ascontiguousarray(arr)

        conf = self.confidence_threshold if confidence_threshold is None else float(confidence_threshold)
        iou = self.iou_threshold if iou_threshold is None else float(iou_threshold)
        imgsz = self.image_size if image_size is None else int(image_size)

        with self._lock:
            if not self.is_loaded:
                raise ModelNotLoadedError("YOLO model is not loaded; call load() before predict()")
            if classes is not None:
                unknown = sorted(set(classes) - set(self._classes.keys()))
                if unknown:
                    raise ValueError(f"Unknown class ID(s) for this model: {unknown}")

            proc = self._proc
            assert proc is not None and proc.stdin is not None and proc.stdout is not None
            raw_bytes = arr.tobytes()
            header = (
                json.dumps(
                    {
                        "cmd": "predict",
                        "height": int(arr.shape[0]),
                        "width": int(arr.shape[1]),
                        "channels": int(arr.shape[2]),
                        "nbytes": len(raw_bytes),
                        "conf": conf,
                        "iou": iou,
                        "imgsz": imgsz,
                        "classes": classes,
                        "source_model": self.role,
                    }
                ).encode("utf-8")
                + b"\n"
            )
            try:
                proc.stdin.write(header)
                proc.stdin.write(raw_bytes)
                proc.stdin.flush()
                resp_line = proc.stdout.readline()
                if not resp_line:
                    stderr_out = (proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else "").strip()
                    raise InferenceError(f"YOLO worker terminated unexpectedly: {stderr_out}")
                resp = json.loads(resp_line.decode("utf-8", errors="replace"))
            except InferenceError:
                raise
            except Exception as exc:
                raise InferenceError(f"YOLO worker communication failed: {exc}") from exc

            if not resp.get("ok"):
                raise InferenceError(f"YOLO inference failed: {resp.get('error', 'unknown error')}")

            timing = dict(resp.get("timing_ms") or {})
            if resp.get("rss_mb") is not None:
                timing["worker_rss_mb"] = float(resp["rss_mb"])
            return list(resp.get("detections") or []), timing

    def predict(
        self,
        image: Any,
        *,
        confidence_threshold: float | None = None,
        iou_threshold: float | None = None,
        image_size: int | None = None,
        classes: list[int] | None = None,
    ) -> list[Detection]:
        dets, _ = self.predict_frame_dicts(
            image,
            confidence_threshold=confidence_threshold,
            iou_threshold=iou_threshold,
            image_size=image_size,
            classes=classes,
        )
        out: list[Detection] = []
        for item in dets:
            px = item["bbox_xyxy"]
            out.append(
                Detection(
                    class_id=int(item["class_id"]),
                    class_name=str(item["class_name"]),
                    confidence=float(item["confidence"]),
                    bbox=BoundingBox(float(px[0]), float(px[1]), float(px[2]), float(px[3])),
                )
            )
        return out

    @staticmethod
    def _terminate_proc(proc: subprocess.Popen[bytes]) -> None:
        try:
            if proc.stdin and not proc.stdin.closed:
                try:
                    proc.stdin.write(b'{"cmd":"shutdown"}\n')
                    proc.stdin.flush()
                except Exception:
                    pass
                try:
                    proc.stdin.close()
                except Exception:
                    pass
            if proc.poll() is None:
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    try:
                        proc.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=1.0)
        finally:
            for stream in (proc.stdout, proc.stderr):
                if stream and not stream.closed:
                    try:
                        stream.close()
                    except Exception:
                        pass

    def unload(self) -> None:
        with self._lock:
            if self._proc is not None:
                proc = self._proc
                self._proc = None
                self._terminate_proc(proc)
            self._classes.clear()
            self._metadata.clear()
