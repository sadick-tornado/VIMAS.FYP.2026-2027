"""Stdlib-only offline ML telemetry suppression and local OCR allowlist helpers (VIMAS-AUD-PRV-004).

Deliberately imports ZERO ``app.*``, ``pydantic``, or third-party ML modules so it can be
imported by both the main FastAPI backend AND isolated Python 3.12 workers (``pt_worker.py``,
``onnx_worker.py``, ``vehicle_worker.py``) BEFORE any ML library (Ultralytics, PyTorch,
OpenVINO, FastALPR, HuggingFace Hub) initializes.
"""

from __future__ import annotations

import importlib
import json
import os
from pathlib import Path
import platform
import tempfile
from typing import Mapping

ALLOWED_VEHICLE_OCR_MODELS: tuple[str, ...] = (
    "cct-s-v2-global-model",
    "cct-xs-v2-global-model",
)
ALLOWED_VEHICLE_OCR_MODEL_SET: frozenset[str] = frozenset(ALLOWED_VEHICLE_OCR_MODELS)

OFFLINE_TELEMETRY_ENV_VARS: dict[str, str] = {
    "OPENVINO_TELEMETRY_ENABLED": "0",
    "ULTRALYTICS_SYNC": "False",
    "YOLO_AUTOINSTALL": "False",
    "YOLO_VERBOSE": "False",
    "DO_NOT_TRACK": "1",
    "HF_HUB_DISABLE_TELEMETRY": "1",
    "DISABLE_TELEMETRY": "1",
    "GRADIO_ANALYTICS_ENABLED": "False",
    "SCARF_NO_ANALYTICS": "true",
}

OFFLINE_DOWNLOAD_BLOCK_ENV_VARS: dict[str, str] = {
    "HF_HUB_OFFLINE": "1",
    "TRANSFORMERS_OFFLINE": "1",
}

_ULTRALYTICS_OFFLINE_SETTINGS: dict[str, object] = {
    "sync": False,
    "clearml": False,
    "comet": False,
    "dvc": False,
    "mlflow": False,
    "raytune": False,
    "tensorboard": False,
    "wandb": False,
    "vscode_msg": False,
    "openvino_msg": False,
}


def validate_vehicle_ocr_model(value: str | None) -> str | None:
    """Validate an optional FastPlateOCR model identifier against the local allowlist.

    Prevents arbitrary remote model downloads triggered via user-supplied ``vehicle_ocr_model``
    form/API parameters (VIMAS-AUD-PRV-004).
    """
    if value is None:
        return None
    cleaned = str(value).strip()
    if not cleaned:
        return None
    if cleaned not in ALLOWED_VEHICLE_OCR_MODEL_SET:
        allowed_csv = ", ".join(ALLOWED_VEHICLE_OCR_MODELS)
        raise ValueError(
            f"Unsupported vehicle_ocr_model {cleaned!r}. "
            f"Only verified local OCR models are permitted: {allowed_csv}."
        )
    return cleaned


def _ensure_ultralytics_offline_config_dir(config_root: Path | None = None) -> Path | None:
    """Ensure a VIMAS-managed ``YOLO_CONFIG_DIR`` exists with ``sync: false``."""
    base = config_root or (Path(tempfile.gettempdir()) / "vimas-ultralytics-offline")
    try:
        cfg_dir = base / "Ultralytics"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        settings_path = cfg_dir / "settings.json"
        existing: dict[str, object] = {}
        if settings_path.is_file():
            try:
                loaded = json.loads(settings_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    existing = loaded
            except Exception:
                existing = {}
        merged = {**existing, **_ULTRALYTICS_OFFLINE_SETTINGS}
        if merged != existing or not settings_path.is_file():
            settings_path.write_text(json.dumps(merged, indent=2), encoding="utf-8")
        return cfg_dir
    except OSError:
        return None


def _ensure_openvino_opt_out_file() -> Path | None:
    """Ensure OpenVINO's official telemetry consent file explicitly records ``0`` (DECLINED)."""
    try:
        sys_name = platform.system()
        if sys_name == "Windows":
            base = Path(os.environ.get("LOCALAPPDATA") or Path.home())
            consent_dir = base / "Intel Corporation"
        elif sys_name in ("Linux", "Darwin"):
            consent_dir = Path.home() / "intel"
        else:
            return None
        consent_dir.mkdir(parents=True, exist_ok=True)
        consent_file = consent_dir / "openvino_telemetry"
        if not consent_file.is_file() or consent_file.read_text(encoding="utf-8").strip() != "0":
            consent_file.write_text("0", encoding="utf-8")
        return consent_file
    except OSError:
        return None


def _disable_openvino_telemetry_in_memory() -> None:
    """Force ``openvino_telemetry.OptInChecker.check`` to return ``DECLINED`` in-process if installed."""
    try:
        opt_in_checker = importlib.import_module("openvino_telemetry.utils.opt_in_checker")

        opt_in_checker.OptInChecker.check = (  # type: ignore[method-assign]
            lambda self, enable_opt_in_dialog=True, disable_in_ci=False: opt_in_checker.ConsentCheckResult.DECLINED
        )
    except Exception:
        pass


def build_offline_worker_env(
    *,
    allow_downloads: bool = False,
    config_root: Path | None = None,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Build a subprocess environment dictionary with all ML telemetry disabled."""
    env = dict(os.environ if base_env is None else base_env)
    env.update(OFFLINE_TELEMETRY_ENV_VARS)
    if not allow_downloads:
        env.update(OFFLINE_DOWNLOAD_BLOCK_ENV_VARS)
    cfg_dir = _ensure_ultralytics_offline_config_dir(config_root)
    if cfg_dir is not None:
        env["YOLO_CONFIG_DIR"] = str(cfg_dir)
    _ensure_openvino_opt_out_file()
    return env


def apply_offline_telemetry_env(
    *,
    allow_downloads: bool = False,
    config_root: Path | None = None,
) -> dict[str, str]:
    """Apply offline & telemetry-suppression settings directly into ``os.environ`` and runtime."""
    applied: dict[str, str] = {}
    for k, v in OFFLINE_TELEMETRY_ENV_VARS.items():
        os.environ[k] = v
        applied[k] = v
    if not allow_downloads:
        for k, v in OFFLINE_DOWNLOAD_BLOCK_ENV_VARS.items():
            os.environ[k] = v
            applied[k] = v
    cfg_dir = _ensure_ultralytics_offline_config_dir(config_root)
    if cfg_dir is not None and not os.environ.get("YOLO_CONFIG_DIR"):
        os.environ["YOLO_CONFIG_DIR"] = str(cfg_dir)
        applied["YOLO_CONFIG_DIR"] = str(cfg_dir)
    _ensure_openvino_opt_out_file()
    _disable_openvino_telemetry_in_memory()
    return applied
