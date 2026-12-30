"""Persistent isolated Python 3.12 worker client for VIMAS Vehicle Intelligence & ANPR.

Follows the same resilient subprocess IPC pattern as ``onnx_runtime.py`` and
``pt_runtime.py`` so FastALPR + FastPlateOCR, OpenVINO vehicle attributes, and
experimental VehicleDINO INT8 ONNX execute cleanly inside ``~/.venvs/vimas-vehicle-ai``
without affecting the Python 3.15 main backend environment or existing YOLO models.
"""

from __future__ import annotations

import base64
import json
import logging
import os
from pathlib import Path
import subprocess
import threading
import time
from typing import Any

import cv2
import numpy as np

from app.core.ai_containment import (
    VEHICLEDINO_DISABLED_NOTICE,
    is_vehicledino_allowed,
    resolve_effective_make_model_enabled,
)
from app.core.config import settings
from app.services.ai.offline_env import (
    build_offline_worker_env,
    validate_vehicle_ocr_model,
)

logger = logging.getLogger(__name__)

WORKER_SCRIPT = Path(__file__).resolve().parent / "vehicle_worker.py"
VEHICLE_CLASSES = frozenset({"car", "truck", "bus", "motorcycle", "motorbike", "van", "suv", "vehicle"})


def is_vehicle_class(class_name: str | None) -> bool:
    return bool(class_name and str(class_name).strip().lower() in VEHICLE_CLASSES)


def resolve_vehicle_worker_python() -> Path | None:
    configured = (settings.vehicle_ai_python_executable or "").strip()
    if not configured:
        return None
    candidate = Path(configured).expanduser()
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return candidate
    return None


class VehicleIntelligenceSession:
    """Thread-safe persistent client managing the isolated Vehicle AI worker process."""

    def __init__(
        self,
        *,
        python_executable: str | Path | None = None,
        weights_dir: str | Path | None = None,
        ocr_model: str | None = None,
        anpr_enabled: bool | None = None,
        attributes_enabled: bool | None = None,
        make_model_enabled: bool | None = None,
        execution_provider: str | None = None,
        min_crop_width: int | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._python_override = Path(python_executable).expanduser() if python_executable else None
        self._weights_dir = Path(weights_dir or settings.vehicle_weights_dir).expanduser().resolve()
        self._ocr_model = validate_vehicle_ocr_model(ocr_model) or settings.vehicle_ocr_model
        self._anpr_enabled = settings.vehicle_anpr_enabled if anpr_enabled is None else bool(anpr_enabled)
        self._attributes_enabled = (
            settings.vehicle_attributes_enabled if attributes_enabled is None else bool(attributes_enabled)
        )
        self._make_model_enabled = resolve_effective_make_model_enabled(make_model_enabled)
        self._execution_provider = execution_provider or settings.vehicle_execution_provider
        self._min_crop_width = int(min_crop_width or settings.vehicle_min_crop_width)

        self._proc: subprocess.Popen[str] | None = None
        self._worker_meta: dict[str, Any] = {}
        self._last_error: str | None = None
        self._last_latency_ms: dict[str, float] = {}
        self._total_crops_processed: int = 0
        self._started_at: float | None = None

    def _resolve_python(self) -> Path | None:
        if self._python_override is not None:
            return self._python_override if self._python_override.is_file() else None
        return resolve_vehicle_worker_python()

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def configure(
        self,
        *,
        ocr_model: str | None = None,
        anpr_enabled: bool | None = None,
        attributes_enabled: bool | None = None,
        make_model_enabled: bool | None = None,
        execution_provider: str | None = None,
        min_crop_width: int | None = None,
    ) -> dict[str, Any]:
        """Update stage configuration and restart the worker if model config changed."""
        with self._lock:
            restart_needed = False
            if ocr_model is not None:
                validated_ocr = validate_vehicle_ocr_model(ocr_model)
                if validated_ocr and validated_ocr != self._ocr_model:
                    self._ocr_model = validated_ocr
                    restart_needed = True
            if anpr_enabled is not None and bool(anpr_enabled) != self._anpr_enabled:
                self._anpr_enabled = bool(anpr_enabled)
                restart_needed = True
            if attributes_enabled is not None and bool(attributes_enabled) != self._attributes_enabled:
                self._attributes_enabled = bool(attributes_enabled)
                restart_needed = True
            if make_model_enabled is not None:
                eff_mm = resolve_effective_make_model_enabled(make_model_enabled)
                if eff_mm != self._make_model_enabled:
                    self._make_model_enabled = eff_mm
                    restart_needed = True
            elif not is_vehicledino_allowed() and self._make_model_enabled:
                self._make_model_enabled = False
                restart_needed = True
            if execution_provider and execution_provider != self._execution_provider:
                self._execution_provider = execution_provider
                restart_needed = True
            if min_crop_width is not None:
                self._min_crop_width = max(32, min(400, int(min_crop_width)))

            if restart_needed and self._proc is not None:
                self.unload()
            return self.status()

    def _start_worker_locked(self) -> bool:
        if self._proc is not None and self._proc.poll() is None:
            return True

        worker_py = self._resolve_python()
        if worker_py is None:
            self._last_error = (
                f"Vehicle AI Python 3.12 worker not found at '{settings.vehicle_ai_python_executable}'. "
                "Run scripts/ai/setup_vehicle_intelligence.py to provision the worker environment."
            )
            return False

        if not WORKER_SCRIPT.is_file():
            self._last_error = f"Vehicle AI worker script missing: {WORKER_SCRIPT}"
            return False

        cmd = [
            str(worker_py),
            str(WORKER_SCRIPT),
            "--serve",
            "--weights-dir",
            str(self._weights_dir),
            "--ocr-model",
            str(self._ocr_model),
            "--provider",
            str(self._execution_provider),
            "--min-crop-width",
            str(self._min_crop_width),
            "--intra-threads",
            str(max(1, int(settings.onnx_intra_op_threads))),
        ]
        if self._anpr_enabled:
            cmd.append("--enable-anpr")
        if self._attributes_enabled:
            cmd.append("--enable-attributes")
        if self._make_model_enabled and is_vehicledino_allowed():
            cmd.append("--enable-make-model")
        lock_file = settings.models_dir.parent / "manifest.lock.json"
        if lock_file.is_file():
            cmd.extend(["--manifest-lock", str(lock_file)])
        if settings.allow_runtime_model_downloads:
            cmd.append("--allow-downloads")

        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                env=build_offline_worker_env(
                    allow_downloads=settings.allow_runtime_model_downloads
                ),
            )
        except Exception as exc:
            self._last_error = f"Could not start Vehicle AI worker: {exc}"
            return False

        # Read startup handshake JSON line
        ready_line = ""
        if proc.stdout is not None:
            ready_line = proc.stdout.readline()
        if not ready_line:
            stderr_text = proc.stderr.read() if proc.stderr else ""
            proc.terminate()
            self._last_error = f"Vehicle AI worker exited during startup: {stderr_text.strip()[:400]}"
            return False

        try:
            handshake = json.loads(ready_line)
        except json.JSONDecodeError as exc:
            proc.terminate()
            self._last_error = f"Invalid Vehicle AI worker handshake: {exc}"
            return False

        if not handshake.get("ok"):
            proc.terminate()
            self._last_error = str(handshake.get("error") or "Vehicle AI worker failed initialization.")
            return False

        self._proc = proc
        self._worker_meta = handshake
        self._last_error = None
        self._started_at = time.time()
        logger.info(
            "Vehicle Intelligence worker ready (provider=%s, ocr=%s, stages=%s)",
            handshake.get("active_provider"),
            self._ocr_model,
            handshake.get("stages"),
        )
        return True

    def ensure_loaded(self) -> bool:
        with self._lock:
            return self._start_worker_locked()

    def _ensure_stage_loaded_locked(self, stage: str) -> bool:
        """Dynamically load a disabled stage inside an already-running worker (AI-001)."""
        key = str(stage or "").strip().lower()
        if key == "vehicle_make_model" and not is_vehicledino_allowed():
            return False
        if self._proc is None or self._proc.poll() is not None:
            return False
        if self._proc.stdin is None or self._proc.stdout is None:
            return False

        stages_map = self._worker_meta.get("stages")
        if not isinstance(stages_map, dict):
            return False
        stage_info = stages_map.get(key)
        if isinstance(stage_info, dict) and stage_info.get("ready"):
            return True

        try:
            self._proc.stdin.write(json.dumps({"cmd": "ensure_stage_loaded", "stage": key}) + "\n")
            self._proc.stdin.flush()
            line = self._proc.stdout.readline()
            if not line:
                return False
            resp = json.loads(line)
            if isinstance(resp.get("stages"), dict):
                self._worker_meta["stages"] = resp["stages"]
            elif isinstance(resp.get("stage_info"), dict):
                stages_map[key] = resp["stage_info"]
            if not resp.get("ok") and resp.get("error"):
                self._last_error = str(resp["error"])
            return bool(resp.get("ok"))
        except Exception as exc:
            self._last_error = f"Vehicle AI worker ensure_stage_loaded error ({key}): {exc}"
            logger.warning("Vehicle AI ensure_stage_loaded(%s) failed: %s", key, exc)
            return False

    def ensure_stage_loaded(self, stage: str) -> dict[str, Any]:
        """Ensure the named vehicle worker stage is loaded, respecting AI containment policy."""
        key = str(stage or "").strip().lower()
        if key == "vehicle_make_model" and not is_vehicledino_allowed():
            return {
                "ok": False,
                "stage": key,
                "error": VEHICLEDINO_DISABLED_NOTICE,
            }
        with self._lock:
            if not self._start_worker_locked():
                return {"ok": False, "stage": key, "error": self._last_error}
            ok = self._ensure_stage_loaded_locked(key)
            stages = self._worker_meta.get("stages") or {}
            return {
                "ok": ok,
                "stage": key,
                "stage_info": stages.get(key) if isinstance(stages, dict) else None,
                "error": None if ok else self._last_error,
            }

    def unload(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
            if proc is None:
                return
            try:
                if proc.stdin and proc.poll() is None:
                    proc.stdin.write(json.dumps({"cmd": "shutdown"}) + "\n")
                    proc.stdin.flush()
            except Exception:
                pass
            try:
                proc.wait(timeout=3.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def inspect(self) -> dict[str, Any]:
        """Inspect worker availability and model manifest without requiring an active session."""
        worker_py = self._resolve_python()
        manifest_path = self._weights_dir / "manifest.json"
        manifest: dict[str, Any] = {}
        if manifest_path.is_file():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception:
                manifest = {}

        if worker_py is None or not WORKER_SCRIPT.is_file():
            return {
                "worker_available": False,
                "python_executable": str(worker_py) if worker_py else settings.vehicle_ai_python_executable,
                "weights_dir": str(self._weights_dir),
                "manifest": manifest,
                "error": self._last_error or "Vehicle AI Python 3.12 worker environment not provisioned.",
            }

        try:
            completed = subprocess.run(
                [
                    str(worker_py),
                    str(WORKER_SCRIPT),
                    "--inspect",
                    "--weights-dir",
                    str(self._weights_dir),
                    "--ocr-model",
                    str(self._ocr_model),
                    "--provider",
                    str(self._execution_provider),
                ],
                capture_output=True,
                text=True,
                timeout=45,
                check=False,
                env=build_offline_worker_env(
                    allow_downloads=settings.allow_runtime_model_downloads
                ),
            )
            if completed.returncode == 0 and completed.stdout.strip():
                data = json.loads(completed.stdout.strip().splitlines()[-1])
                data["manifest"] = manifest
                return data
            return {
                "worker_available": False,
                "python_executable": str(worker_py),
                "weights_dir": str(self._weights_dir),
                "manifest": manifest,
                "error": (completed.stderr or completed.stdout or "Worker inspect failed")[:400],
            }
        except Exception as exc:
            return {
                "worker_available": False,
                "python_executable": str(worker_py),
                "weights_dir": str(self._weights_dir),
                "manifest": manifest,
                "error": str(exc),
            }

    def infer_vehicle_crops(
        self,
        crops_bgr: list[np.ndarray],
        *,
        run_anpr: bool | None = None,
        run_attributes: bool | None = None,
        run_make_model: bool | None = None,
        ocr_model: str | None = None,
    ) -> list[dict[str, Any]]:
        """Run enabled Vehicle Intelligence stages on a batch of BGR vehicle crops."""
        if not crops_bgr:
            return []

        with self._lock:
            if ocr_model and ocr_model != self._ocr_model:
                self._ocr_model = ocr_model
                if self._proc is not None:
                    self.unload()

            if not self._start_worker_locked():
                return [{"ok": False, "error": self._last_error} for _ in crops_bgr]

            assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None

            encoded_crops: list[dict[str, Any]] = []
            for idx, crop in enumerate(crops_bgr):
                if crop is None or crop.size == 0:
                    encoded_crops.append({"index": idx, "empty": True})
                    continue
                ok, buf = cv2.imencode(".jpg", crop, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
                if not ok:
                    encoded_crops.append({"index": idx, "empty": True})
                    continue
                h, w = crop.shape[:2]
                encoded_crops.append(
                    {
                        "index": idx,
                        "width": int(w),
                        "height": int(h),
                        "jpeg_b64": base64.b64encode(buf.tobytes()).decode("ascii"),
                    }
                )

            eff_run_anpr = self._anpr_enabled if run_anpr is None else bool(run_anpr)
            eff_run_attrs = self._attributes_enabled if run_attributes is None else bool(run_attributes)
            eff_run_mm = (
                is_vehicledino_allowed()
                and (self._make_model_enabled if run_make_model is None else bool(run_make_model))
            )

            # AI-001: lazily load any requested stage that was explicitly disabled at worker startup.
            stages_map = self._worker_meta.get("stages") if isinstance(self._worker_meta, dict) else None
            if isinstance(stages_map, dict):
                for stage_name, requested in (
                    ("anpr", eff_run_anpr),
                    ("vehicle_attributes", eff_run_attrs),
                    ("vehicle_make_model", eff_run_mm),
                ):
                    if not requested:
                        continue
                    s_info = stages_map.get(stage_name)
                    if isinstance(s_info, dict) and s_info.get("enabled") is False and not s_info.get("ready"):
                        self._ensure_stage_loaded_locked(stage_name)

            request_payload = {
                "cmd": "infer_crops",
                "run_anpr": eff_run_anpr,
                "run_attributes": eff_run_attrs,
                "run_make_model": eff_run_mm,
                "min_crop_width": self._min_crop_width,
                "crops": encoded_crops,
            }

            try:
                self._proc.stdin.write(json.dumps(request_payload) + "\n")
                self._proc.stdin.flush()
                line = self._proc.stdout.readline()
                if not line:
                    raise RuntimeError("Vehicle AI worker closed stdout unexpectedly.")
                resp = json.loads(line)
                if not resp.get("ok"):
                    self._last_error = str(resp.get("error") or "Inference failed")
                    return [{"ok": False, "error": self._last_error} for _ in crops_bgr]
                results = resp.get("results") or []
                self._total_crops_processed += len(crops_bgr)
                if isinstance(resp.get("batch_latency_ms"), dict):
                    self._last_latency_ms = {
                        k: float(v) for k, v in resp["batch_latency_ms"].items() if isinstance(v, (int, float))
                    }
                self._last_error = None
                return results
            except Exception as exc:
                self._last_error = f"Vehicle AI worker IPC error: {exc}"
                logger.warning("Vehicle AI worker IPC failed; resetting worker: %s", exc)
                self.unload()
                return [{"ok": False, "error": self._last_error} for _ in crops_bgr]

    def status(self) -> dict[str, Any]:
        with self._lock:
            worker_py = self._resolve_python()
            policy_allowed = is_vehicledino_allowed()
            return {
                "worker_running": self._proc is not None and self._proc.poll() is None,
                "worker_python_found": worker_py is not None,
                "python_executable": str(worker_py) if worker_py else settings.vehicle_ai_python_executable,
                "weights_dir": str(self._weights_dir),
                "config": {
                    "ocr_model": self._ocr_model,
                    "anpr_enabled": self._anpr_enabled,
                    "attributes_enabled": self._attributes_enabled,
                    "make_model_enabled": bool(self._make_model_enabled and policy_allowed),
                    "vehicledino_policy_enabled": policy_allowed,
                    "vehicledino_disabled_reason": None if policy_allowed else VEHICLEDINO_DISABLED_NOTICE,
                    "execution_provider": self._execution_provider,
                    "min_crop_width": self._min_crop_width,
                },
                "active_provider": self._worker_meta.get("active_provider"),
                "stages": self._worker_meta.get("stages") or {},
                "last_latency_ms": dict(self._last_latency_ms),
                "total_crops_processed": self._total_crops_processed,
                "last_error": self._last_error,
            }


# Shared backend singleton (lazily starts Python 3.12 worker on first vehicle frame or reload)
vehicle_intelligence_session = VehicleIntelligenceSession()
