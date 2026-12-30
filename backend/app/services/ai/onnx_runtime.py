"""VIMAS ONNX Runtime model inspection and persistent inference session adapter.

Automatically uses in-process ``onnxruntime`` when available in ``sys.executable``
and seamlessly falls back to a persistent isolated worker process under
``settings.onnx_python_executable`` (e.g. Python 3.12 ``vimas-phase5e-bench``)
when the FastAPI backend runs on a newer Python version without prebuilt ORT wheels.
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
import time
from typing import Any

import numpy as np

from app.core.config import settings

from .base import (
    BoundingBox,
    Detection,
    InferenceError,
    ModelDependencyError,
    ModelLoadError,
    ModelNotLoadedError,
)
from .guard import guard_model_file
from .offline_env import build_offline_worker_env
from .onnx_worker import (
    create_ort_cpu_session,
    inspect_onnx_artifact,
    postprocess_yolo_onnx_output,
    preprocess_frame_letterbox_640,
    sha256_file,
)

WORKER_SCRIPT = Path(__file__).resolve().parent / "onnx_worker.py"


def has_inprocess_onnxruntime() -> bool:
    """Return True if ``onnxruntime`` can be imported in the active interpreter."""
    if "onnxruntime" in sys.modules:
        return sys.modules["onnxruntime"] is not None
    try:
        return importlib.util.find_spec("onnxruntime") is not None
    except ValueError:
        return False


def resolve_onnx_worker_python() -> Path | None:
    """Return configured external Python binary with ``onnxruntime`` if present."""
    configured = (settings.onnx_python_executable or "").strip()
    if not configured:
        return None
    candidate = Path(configured).expanduser()
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return candidate
    return None


def inspect_onnx_weights(
    model_path: str | Path,
    *,
    expected_sha256: str | None = None,
    intra_op_threads: int | None = None,
    inter_op_threads: int | None = None,
) -> dict[str, Any]:
    """Validate an ONNX model file and return normalized registry metadata."""
    path = Path(model_path).expanduser().resolve()
    if not path.is_file():
        raise ModelLoadError(f"ONNX weights file does not exist: {path}")

    intra = settings.onnx_intra_op_threads if intra_op_threads is None else int(intra_op_threads)
    inter = settings.onnx_inter_op_threads if inter_op_threads is None else int(inter_op_threads)

    if has_inprocess_onnxruntime():
        try:
            meta = inspect_onnx_artifact(
                path,
                expected_sha256=expected_sha256,
                intra_op_threads=intra,
                inter_op_threads=inter,
            )
            meta["execution_mode"] = "inprocess"
            meta["classes"] = {int(k): str(v) for k, v in meta["classes"].items()}
            return meta
        except Exception as exc:
            raise ModelLoadError(f"Could not validate ONNX model {path}: {exc}") from exc

    worker_py = resolve_onnx_worker_python()
    if worker_py is None:
        raise ModelDependencyError(
            "ONNX Runtime is not installed in the active Python environment and "
            f"ONNX_PYTHON_EXECUTABLE ({settings.onnx_python_executable!r}) was not found."
        )

    cmd = [
        str(worker_py),
        str(WORKER_SCRIPT),
        "--inspect",
        "--model",
        str(path),
        "--intra-threads",
        str(max(1, intra)),
        "--inter-threads",
        str(max(1, inter)),
    ]
    if expected_sha256:
        cmd.extend(["--expected-sha256", expected_sha256])

    try:
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            env=build_offline_worker_env(allow_downloads=settings.allow_runtime_model_downloads),
        )
    except Exception as exc:
        raise ModelLoadError(f"Failed launching ONNX inspection worker: {exc}") from exc

    stdout_line = (completed.stdout or "").strip().splitlines()
    payload: dict[str, Any] | None = None
    if stdout_line:
        try:
            payload = json.loads(stdout_line[-1])
        except json.JSONDecodeError:
            payload = None

    if completed.returncode != 0 or not payload or not payload.get("ok"):
        err_msg = (
            (payload or {}).get("error")
            or (completed.stderr or "").strip()
            or f"Worker exited with code {completed.returncode}"
        )
        if "No module named 'onnxruntime'" in err_msg:
            raise ModelDependencyError(
                f"Configured ONNX worker {worker_py} does not have 'onnxruntime' installed."
            )
        raise ModelLoadError(f"Could not validate ONNX model {path}: {err_msg}")

    meta = dict(payload["metadata"])
    meta["classes"] = {int(k): str(v) for k, v in meta["classes"].items()}
    meta["execution_mode"] = "isolated_worker"
    meta["worker_python"] = str(worker_py)
    return meta


class ONNXDetectionSession:
    """Persistent CPU ONNX Runtime session (in-process or isolated subprocess pipe).

    Loads the ONNX model ONCE per session and processes arbitrary numbers of BGR
    frames sequentially with thread-safe locking and deterministic cleanup.
    """

    def __init__(
        self,
        model_path: str | Path | None = None,
        *,
        role: str = "fire_smoke",
        confidence_threshold: float = 0.25,
        iou_threshold: float = 0.60,
        intra_op_threads: int | None = None,
        inter_op_threads: int | None = None,
        expected_sha256: str | None = None,
    ) -> None:
        self.model_path = str(model_path) if model_path is not None else None
        self.expected_sha256 = expected_sha256
        self.role = role
        self.confidence_threshold = float(confidence_threshold)
        self.iou_threshold = float(iou_threshold)
        self.intra_op_threads = (
            settings.onnx_intra_op_threads if intra_op_threads is None else max(1, int(intra_op_threads))
        )
        self.inter_op_threads = (
            settings.onnx_inter_op_threads if inter_op_threads is None else max(1, int(inter_op_threads))
        )

        self._lock = threading.RLock()
        self._ort_session: Any | None = None
        self._proc: subprocess.Popen[bytes] | None = None
        self._metadata: dict[str, Any] = {}
        self._classes: dict[int, str] = {}

    @property
    def is_loaded(self) -> bool:
        with self._lock:
            if self._ort_session is not None:
                return True
            if self._proc is not None and self._proc.poll() is None:
                return True
            return False

    @property
    def classes(self) -> Mapping[int, str]:
        with self._lock:
            if not self.is_loaded:
                raise ModelNotLoadedError("ONNX model session is not loaded; call load() first")
            return dict(self._classes)

    @property
    def metadata(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._metadata)

    @property
    def static_image_size(self) -> int | None:
        with self._lock:
            val = self._metadata.get("image_size")
            return int(val) if isinstance(val, int) else None

    def load(self, model_path: str | Path | None = None) -> dict[str, Any]:
        selected = str(model_path).strip() if model_path is not None else (self.model_path or "").strip()
        if not selected:
            raise ModelLoadError("A non-empty ONNX model_path is required")
        path = Path(selected).expanduser().resolve()
        if not path.is_file():
            raise ModelLoadError(f"ONNX weights file does not exist: {path}")

        # SEC-005: verify pinned SHA-256 BEFORE ONNX Runtime parses the model or spawns a worker.
        guard_model_file(path, self.expected_sha256)

        with self._lock:
            self.unload()

            if has_inprocess_onnxruntime():
                try:
                    sess, meta = create_ort_cpu_session(
                        path,
                        intra_op_threads=self.intra_op_threads,
                        inter_op_threads=self.inter_op_threads,
                    )
                    meta["sha256"] = sha256_file(path)
                    meta["execution_mode"] = "inprocess"
                except Exception as exc:
                    raise ModelLoadError(f"Could not load ONNX model {path}: {exc}") from exc

                self._ort_session = sess
                self._classes = {int(k): str(v) for k, v in meta["classes"].items()}
                self._metadata = meta
                self.model_path = str(path)
                return dict(meta)

            worker_py = resolve_onnx_worker_python()
            if worker_py is None:
                raise ModelDependencyError(
                    "ONNX Runtime is required to load .onnx models, and neither in-process 'onnxruntime' "
                    f"nor ONNX_PYTHON_EXECUTABLE ({settings.onnx_python_executable!r}) is available."
                )

            cmd = [
                str(worker_py),
                str(WORKER_SCRIPT),
                "--serve",
                "--model",
                str(path),
                "--intra-threads",
                str(self.intra_op_threads),
                "--inter-threads",
                str(self.inter_op_threads),
                "--role",
                self.role,
            ]
            if self.expected_sha256:
                cmd.extend(["--expected-sha256", str(self.expected_sha256)])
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
                raise ModelLoadError(f"Failed starting ONNX worker process: {exc}") from exc

            try:
                assert proc.stdout is not None
                handshake_raw = proc.stdout.readline()
                if not handshake_raw:
                    stderr_out = (proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else "").strip()
                    raise ModelLoadError(f"ONNX worker exited before handshake: {stderr_out}")
                handshake = json.loads(handshake_raw.decode("utf-8", errors="replace"))
                if handshake.get("status") != "ready":
                    err_msg = handshake.get("error") or "Unknown ONNX worker startup failure"
                    if "No module named 'onnxruntime'" in str(err_msg):
                        raise ModelDependencyError(str(err_msg))
                    raise ModelLoadError(f"Could not load ONNX model {path}: {err_msg}")
            except Exception:
                self._terminate_proc(proc)
                raise

            meta = dict(handshake["metadata"])
            meta["classes"] = {int(k): str(v) for k, v in meta["classes"].items()}
            meta["execution_mode"] = "isolated_worker"
            meta["worker_python"] = str(worker_py)
            meta["worker_pid"] = handshake.get("pid")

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
        max_det: int = 300,
        classes: list[int] | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, float]]:
        """Run inference on one BGR numpy array and return ``(detections_dicts, timing_ms)``."""
        if bgr_frame is None:
            raise ValueError("image cannot be None")
        shape = getattr(bgr_frame, "shape", None)
        if shape is None or len(shape) < 2:
            raise InferenceError("Invalid input frame: expected numpy image array with shape (H, W, ...)")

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

        with self._lock:
            if not self.is_loaded:
                raise ModelNotLoadedError("ONNX model session is not loaded; call load() before predict()")

            if classes is not None:
                unknown = sorted(set(classes) - set(self._classes.keys()))
                if unknown:
                    raise ValueError(f"Unknown class ID(s) for this model: {unknown}")

            if self._ort_session is not None:
                try:
                    imgsz = int(self._metadata.get("image_size", 640))
                    input_name = str(self._metadata["input_name"])
                    is_fp16 = self._metadata.get("precision") == "FP16"
                    t0 = time.perf_counter_ns()
                    tensor, ratio_pad = preprocess_frame_letterbox_640(arr, imgsz=imgsz)
                    if is_fp16:
                        tensor = tensor.astype(np.float16)
                    t1 = time.perf_counter_ns()
                    outputs = self._ort_session.run(None, {input_name: tensor})
                    t2 = time.perf_counter_ns()
                    dets = postprocess_yolo_onnx_output(
                        outputs[0],
                        orig_hw=(int(arr.shape[0]), int(arr.shape[1])),
                        ratio_pad=ratio_pad,
                        class_map=self._classes,
                        conf_threshold=conf,
                        iou_threshold=iou,
                        max_det=max_det,
                        allowed_classes=set(classes) if classes is not None else None,
                        source_model=self.role,
                    )
                    t3 = time.perf_counter_ns()
                    timing = {
                        "preprocess_ms": round((t1 - t0) / 1_000_000.0, 4),
                        "inference_ms": round((t2 - t1) / 1_000_000.0, 4),
                        "postprocess_ms": round((t3 - t2) / 1_000_000.0, 4),
                        "total_ms": round((t3 - t0) / 1_000_000.0, 4),
                    }
                    return dets, timing
                except Exception as exc:
                    raise InferenceError(f"ONNX inference failed: {exc}") from exc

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
                        "max_det": int(max_det),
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
                    raise InferenceError(f"ONNX worker terminated unexpectedly: {stderr_out}")
                resp = json.loads(resp_line.decode("utf-8", errors="replace"))
            except InferenceError:
                raise
            except Exception as exc:
                raise InferenceError(f"ONNX worker communication failed: {exc}") from exc

            if not resp.get("ok"):
                raise InferenceError(f"ONNX inference failed: {resp.get('error', 'unknown worker error')}")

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
        classes: list[int] | None = None,
    ) -> list[Detection]:
        """Run inference and return ``Detection`` objects with pixel-space ``BoundingBox``."""
        dets, _ = self.predict_frame_dicts(
            image,
            confidence_threshold=confidence_threshold,
            iou_threshold=iou_threshold,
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
        """Release ONNX Runtime session or shut down persistent worker cleanly."""
        with self._lock:
            self._ort_session = None
            if self._proc is not None:
                proc = self._proc
                self._proc = None
                self._terminate_proc(proc)
            self._classes.clear()
            self._metadata.clear()

    def __enter__(self) -> "ONNXDetectionSession":
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.unload()
