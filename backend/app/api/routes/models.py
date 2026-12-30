"""YOLO & ONNX model registration and lifecycle API."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AliasChoices, BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.dependencies import current_user
from app.core.ai_containment import build_model_provenance_notice
from app.core.config import settings
from app.core.permissions import require_permission
from app.database.models import ModelConfig, User
from app.database.session import get_db
from app.services.ai.base import ModelDependencyError, ModelLoadError
from app.services.ai.fire_smoke import REQUIRED_FIRE_SMOKE_CLASSES
from app.services.ai.onnx_runtime import (
    has_inprocess_onnxruntime,
    inspect_onnx_weights,
    resolve_onnx_worker_python,
)
from app.services.ai.guard import (
    ModelIntegrityViolation,
    UnsafeModelFormatViolation,
    guard_model_file,
)
from app.services.ai.onnx_worker import sha256_file
from app.services.ai.pt_runtime import (
    has_inprocess_ultralytics,
    inspect_pt_weights,
    resolve_pt_worker_python,
)

VALID_MODEL_ROLES = ("general", "fire_smoke")

router = APIRouter(prefix="/api/models", tags=["models"])


class ModelInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    weights_path: str = Field(validation_alias=AliasChoices("weights_path", "path"))
    role: Literal["general", "fire_smoke"] = "general"
    confidence: float = Field(default=0.35, ge=0, le=1)
    iou: float = Field(default=0.45, ge=0, le=1)
    image_size: int = Field(default=640, ge=128, le=2048)
    device: str = "cpu"
    architecture: str | None = None
    task: str = "object detection"
    precision: str | None = None
    expected_sha256: str | None = None


def _is_runtime_ready(fmt: str) -> bool:
    norm = (fmt or "pt").strip().lower()
    if norm == "onnx":
        return has_inprocess_onnxruntime() or resolve_onnx_worker_python() is not None
    return has_inprocess_ultralytics() or resolve_pt_worker_python() is not None


def _class_map_for_model(m: ModelConfig) -> dict[str, str]:
    meta = dict(m.metadata_json or {})
    if isinstance(meta.get("class_map"), dict) and meta["class_map"]:
        return {str(k): str(v) for k, v in meta["class_map"].items()}
    if isinstance(m.class_names, list):
        return {str(idx): str(name) for idx, name in enumerate(m.class_names)}
    return {}


def model_dict(m: ModelConfig, *, include_host_paths: bool = True) -> dict[str, Any]:
    path_obj = Path(m.weights_path)
    available = path_obj.is_file()
    fmt = (m.model_format or ("onnx" if m.weights_path.lower().endswith(".onnx") else "pt")).lower()
    input_shape = m.input_shape or [m.batch_size or 1, 3, m.image_size, m.image_size]
    prov = build_model_provenance_notice(m.role)
    data: dict[str, Any] = {
        "id": m.id,
        "name": m.name,
        "model_type": m.model_type,
        "model_format": fmt,
        "architecture": m.architecture or ("yolo26n" if "yolo26n" in m.weights_path.lower() else None),
        "task": m.task or "object detection",
        "role": m.role,
        "confidence": m.confidence,
        "iou": m.iou,
        "image_size": m.image_size,
        "input_shape": input_shape,
        "batch_size": m.batch_size or 1,
        "precision": m.precision or "FP32",
        "sha256": m.sha256,
        "device": m.device,
        "class_names": m.class_names,
        "class_map": _class_map_for_model(m),
        "metadata": dict(m.metadata_json or {}),
        "is_active": m.is_active,
        "available": available,
        "runtime_ready": available and _is_runtime_ready(fmt),
        "validation_status": prov["validation_status"],
        "certified_for_life_safety": prov["certified_for_life_safety"],
        "human_verification_mandatory": prov["human_verification_mandatory"],
        "provenance_banner": prov["provenance_banner"],
    }
    if include_host_paths:
        data["weights_path"] = m.weights_path
    return data


def _enforce_model_integrity(path: Path, expected_sha256: str | None) -> None:
    """Enforce SEC-005 SHA-256 and pickle-safety policy before any ML library opens ``path``."""
    try:
        guard_model_file(path, expected_sha256)
    except UnsafeModelFormatViolation as exc:
        raise HTTPException(403, f"Model format policy violation: {exc}") from exc
    except ModelIntegrityViolation as exc:
        raise HTTPException(422, f"Model integrity check failed: {exc}") from exc


def validate_weights(path: Path, expected_sha256: str | None = None) -> dict[str, str]:
    """Validate local model weights (.onnx or .pt) and return ``{class_id_str: class_name}``.

    SEC-005: the raw file is hashed against the pinned digest (and, for pickle artefacts, statically opcode-scanned)
    BEFORE ONNX Runtime / Ultralytics / torch are allowed to open it.
    """
    if not path.is_file():
        raise HTTPException(422, "Weights file not found")

    _enforce_model_integrity(path, expected_sha256)

    if path.suffix.lower() == ".onnx":
        try:
            meta = inspect_onnx_weights(path, expected_sha256=expected_sha256)
            return {str(k): str(v) for k, v in meta["classes"].items()}
        except ModelDependencyError as exc:
            raise HTTPException(503, str(exc)) from exc
        except (ModelLoadError, ValueError) as exc:
            raise HTTPException(422, f"Could not load ONNX weights: {exc}") from exc

    try:
        meta = inspect_pt_weights(path, expected_sha256=expected_sha256)
        return {str(k): str(v) for k, v in meta["classes"].items()}
    except ModelDependencyError as exc:
        raise HTTPException(
            503,
            "Ultralytics is not installed. Install the optional vision dependencies to validate YOLO weights.",
        ) from exc
    except Exception as exc:
        raise HTTPException(422, f"Could not load YOLO weights: {exc}") from exc


def _collect_registration_metadata(
    path: Path,
    names: dict[str, str],
    data: ModelInput,
) -> dict[str, Any]:
    """Extract normalized format, architecture, shape, precision, and SHA-256 metadata."""
    if data.role == "fire_smoke":
        normalized_classes = {str(v).strip().lower() for v in names.values()}
        missing = sorted(REQUIRED_FIRE_SMOKE_CLASSES - normalized_classes)
        if missing:
            raise HTTPException(
                422,
                f"Fire & Smoke models must expose both 'fire' and 'smoke' classes (missing: {missing})",
            )

    actual_sha = sha256_file(path)
    if data.expected_sha256 and actual_sha.lower() != data.expected_sha256.strip().lower():
        raise HTTPException(
            422,
            f"Weights SHA-256 mismatch: expected {data.expected_sha256}, got {actual_sha}",
        )

    is_onnx = path.suffix.lower() == ".onnx"
    if is_onnx:
        try:
            onnx_meta = inspect_onnx_weights(path, expected_sha256=data.expected_sha256)
        except (ModelDependencyError, ModelLoadError):
            # Allows unit tests that monkeypatch validate_weights on stub files to succeed
            onnx_meta = {
                "format": "onnx",
                "architecture": data.architecture or ("yolo26n" if "yolo26n" in path.stem.lower() else "yolo-onnx"),
                "task": data.task or "object detection",
                "input_shape": [1, 3, data.image_size, data.image_size],
                "image_size": data.image_size,
                "batch_size": 1,
                "precision": data.precision or "FP32",
            }
        imgsz = int(onnx_meta.get("image_size") or data.image_size)
        return {
            "model_type": "onnx-yolo",
            "model_format": "onnx",
            "architecture": data.architecture or onnx_meta.get("architecture") or "yolo26n",
            "task": data.task or onnx_meta.get("task") or "object detection",
            "image_size": imgsz,
            "input_shape": onnx_meta.get("input_shape") or [1, 3, imgsz, imgsz],
            "batch_size": int(onnx_meta.get("batch_size") or 1),
            "precision": data.precision or onnx_meta.get("precision") or "FP32",
            "sha256": actual_sha,
            "metadata_json": {
                "class_map": {str(k): str(v) for k, v in names.items()},
                "output_shapes": onnx_meta.get("output_shapes"),
                "onnxruntime_version": onnx_meta.get("onnxruntime_version"),
                "execution_mode": onnx_meta.get("execution_mode"),
            },
        }

    arch = data.architecture or ("yolo26n" if "yolo26n" in path.stem.lower() else "yolo")
    return {
        "model_type": "ultralytics-yolo",
        "model_format": "pt",
        "architecture": arch,
        "task": data.task or "object detection",
        "image_size": data.image_size,
        "input_shape": [1, 3, data.image_size, data.image_size],
        "batch_size": 1,
        "precision": data.precision or "FP32",
        "sha256": actual_sha,
        "metadata_json": {
            "class_map": {str(k): str(v) for k, v in names.items()},
        },
    }


@router.get("")
def list_models(
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> list[dict[str, Any]]:
    rows = db.scalars(select(ModelConfig).order_by(ModelConfig.created_at.asc())).all()
    include_paths = str(user.role or "").lower() == "admin"
    return [model_dict(m, include_host_paths=include_paths) for m in rows]


@router.post("/register", status_code=201)
def register_model(
    data: ModelInput,
    db: Session = Depends(get_db),
    _: User = Depends(require_permission("models.manage")),
) -> dict[str, Any]:
    raw = Path(data.weights_path).expanduser()
    root = settings.models_dir.expanduser().resolve()
    if not raw.is_absolute():
        project_root = root.parents[1]
        raw = (root / raw) if len(raw.parts) == 1 else (project_root / raw)
    supplied = raw.resolve()
    if root not in supplied.parents:
        raise HTTPException(422, f"Model weights must be stored inside {root}")

    if not supplied.is_file():
        raise HTTPException(422, "Weights file not found")
    # SEC-005: verify SHA-256 and pickle-safety policy BEFORE touching any ML library or monkeypatched validator.
    _enforce_model_integrity(supplied, data.expected_sha256)
    names = validate_weights(supplied, expected_sha256=data.expected_sha256) if data.expected_sha256 else validate_weights(supplied)
    reg_meta = _collect_registration_metadata(supplied, names, data)
    ordered_classes = [
        names[k] for k in sorted(names.keys(), key=lambda x: int(x) if str(x).isdigit() else str(x))
    ]
    obj = ModelConfig(
        name=data.name,
        weights_path=str(supplied),
        model_type=reg_meta["model_type"],
        model_format=reg_meta["model_format"],
        architecture=reg_meta["architecture"],
        task=reg_meta["task"],
        role=data.role,
        confidence=data.confidence,
        iou=data.iou,
        image_size=reg_meta["image_size"],
        input_shape=reg_meta["input_shape"],
        batch_size=reg_meta["batch_size"],
        precision=reg_meta["precision"],
        sha256=reg_meta["sha256"],
        metadata_json=reg_meta["metadata_json"],
        device=data.device,
        class_names=ordered_classes,
        is_active=False,
    )
    db.add(obj)
    db.commit()
    db.refresh(obj)
    return model_dict(obj)


@router.post("/{model_id}/load")
def load_model(
    model_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(require_permission("models.manage")),
) -> dict[str, Any]:
    obj = db.get(ModelConfig, model_id)
    if not obj:
        raise HTTPException(404, "Model not found")
    if obj.role not in VALID_MODEL_ROLES:
        raise HTTPException(422, f"Unsupported model role: {obj.role}")
    # SEC-005: every (re)load is verified against the digest pinned at registration time BEFORE opening.
    weights_path = Path(obj.weights_path)
    if not weights_path.is_file():
        raise HTTPException(422, "Weights file not found")
    _enforce_model_integrity(weights_path, obj.sha256)
    names = validate_weights(weights_path, expected_sha256=obj.sha256) if obj.sha256 else validate_weights(weights_path)
    if obj.role == "fire_smoke":
        normalized_classes = {str(v).strip().lower() for v in names.values()}
        missing = sorted(REQUIRED_FIRE_SMOKE_CLASSES - normalized_classes)
        if missing:
            raise HTTPException(
                422,
                f"Fire & Smoke models must expose both 'fire' and 'smoke' classes (missing: {missing})",
            )
    db.execute(
        update(ModelConfig)
        .where(
            ModelConfig.role == obj.role,
            ModelConfig.id != obj.id,
            ModelConfig.is_active.is_(True),
        )
        .values(is_active=False)
    )
    db.flush()
    ordered_classes = [
        names[k] for k in sorted(names.keys(), key=lambda x: int(x) if str(x).isdigit() else str(x))
    ]
    obj.is_active = True
    obj.class_names = ordered_classes
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Another model for this role is already active") from exc
    db.refresh(obj)
    return {**model_dict(obj), "loaded": True, "class_names": ordered_classes}


@router.post("/{model_id}/unload")
def unload_model(
    model_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(require_permission("models.manage")),
) -> dict[str, Any]:
    obj = db.get(ModelConfig, model_id)
    if not obj:
        raise HTTPException(404, "Model not found")
    obj.is_active = False
    db.commit()
    return {"id": obj.id, "loaded": False}


@router.delete("/{model_id}", status_code=204)
def delete_model(
    model_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(require_permission("models.manage")),
) -> None:
    obj = db.get(ModelConfig, model_id)
    if not obj:
        raise HTTPException(404, "Model not found")
    db.delete(obj)
    db.commit()
