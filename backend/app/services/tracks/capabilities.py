"""F08 — Strict Model & Attribute Capability Gate.

Inspects actual persisted ``ModelConfig`` and ``ModelSnapshot`` records (including
``ModelConfig.metadata_json["class_map"]``) AND live F11 Vehicle Intelligence runtime
availability/containment status to report exact supported classes, installed providers,
validation status badges, and unsupported appearance/biometric attributes.
Never fabricates or contradicts installed capabilities.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.ai_containment import (
    ANPR_PROVENANCE_NOTICE,
    UNVALIDATED_PROTOTYPE_STATUS,
    VEHICLEDINO_DISABLED_NOTICE,
    build_model_provenance_notice,
    is_vehicledino_allowed,
    resolve_effective_make_model_enabled,
)
from app.core.config import settings
from app.database.models import AppSetting, ModelConfig, ModelSnapshot
from app.services.ai.vehicle_runtime import resolve_vehicle_worker_python
from app.services.tracks.schemas import F08_ALGORITHM_VERSION


@runtime_checkable
class AttributeProvider(Protocol):
    """Typed extension contract for an opt-in attribute model provider."""

    provider_id: str
    model_name: str
    model_version: str
    supported_attributes: tuple[str, ...]

    def describe(self) -> dict[str, Any]: ...


# Always-unsupported attributes (no installed person-attribute, biometric, or camera-calibration model)
ALWAYS_UNSUPPORTED_ATTRIBUTES: list[dict[str, Any]] = [
    {
        "attribute": "clothing_color",
        "label": "Clothing Colour / Upper-Lower Garment Attributes",
        "supported": False,
        "status": "unsupported_by_installed_models",
        "reason": "Installed YOLO26n general/fire_smoke detectors output object class boxes only; no person-attribute classifier is installed.",
    },
    {
        "attribute": "bag_color",
        "label": "Bag / Backpack / Luggage Colour",
        "supported": False,
        "status": "unsupported_by_installed_models",
        "reason": "Generic COCO classes (e.g. backpack, handbag, suitcase) do not include colour or material attributes.",
    },
    {
        "attribute": "age_gender_demographics",
        "label": "Age / Gender / Demographic Attributes",
        "supported": False,
        "status": "out_of_scope_and_unsupported",
        "reason": "No demographic inference model is installed and demographic inference is excluded by VIMAS privacy policy.",
    },
    {
        "attribute": "facial_recognition_biometrics",
        "label": "Facial Recognition / Biometric Embeddings / Cross-Camera Identity",
        "supported": False,
        "status": "explicitly_prohibited",
        "reason": "Facial recognition, biometric embeddings, and cross-camera identity matching are explicitly out of scope for VIMAS.",
    },
    {
        "attribute": "physical_distance_speed",
        "label": "Physical Distance (metres), Real-World Speed (km/h), Contact / Collision",
        "supported": False,
        "status": "requires_camera_calibration",
        "reason": "No camera intrinsic/extrinsic calibration or ground-plane homography is stored; movement and proximity are strictly aspect-corrected image-space measurements.",
    },
]

# Retained alias for callers importing UNSUPPORTED_ATTRIBUTES directly
UNSUPPORTED_ATTRIBUTES: list[dict[str, Any]] = ALWAYS_UNSUPPORTED_ATTRIBUTES


def _extract_classes_from_config(raw: Any) -> list[str]:
    if isinstance(raw, dict):
        try:
            ordered = sorted(raw.items(), key=lambda kv: int(kv[0]))
        except (TypeError, ValueError):
            ordered = sorted(raw.items(), key=lambda kv: str(kv[0]))
        return [str(v) for _, v in ordered]
    if isinstance(raw, list):
        return [str(x) for x in raw]
    return []


def _resolve_f11_vehicle_capability_state(db: Session) -> dict[str, Any]:
    """Read live F11 Vehicle Intelligence configuration, worker availability, and containment gates."""
    worker_py = resolve_vehicle_worker_python()
    worker_provisioned = worker_py is not None

    anpr_enabled = bool(settings.vehicle_anpr_enabled)
    attributes_enabled = bool(settings.vehicle_attributes_enabled)
    make_model_requested = bool(settings.vehicle_make_model_enabled)
    ocr_model = str(settings.vehicle_ocr_model)

    row = db.get(AppSetting, "vehicle_intelligence")
    if row is not None and isinstance(row.value, dict):
        val = row.value
        if "anpr_enabled" in val:
            anpr_enabled = bool(val["anpr_enabled"])
        if "attributes_enabled" in val:
            attributes_enabled = bool(val["attributes_enabled"])
        if "make_model_enabled" in val:
            make_model_requested = bool(val["make_model_enabled"])
        if val.get("ocr_model"):
            ocr_model = str(val["ocr_model"])

    make_model_allowed = is_vehicledino_allowed()
    make_model_effective = resolve_effective_make_model_enabled(make_model_requested)

    return {
        "worker_provisioned": worker_provisioned,
        "anpr_enabled": anpr_enabled,
        "attributes_enabled": attributes_enabled,
        "make_model_allowed": make_model_allowed,
        "make_model_effective": make_model_effective,
        "ocr_model": ocr_model,
    }


def build_model_capability_matrix(db: Session) -> dict[str, Any]:
    """Build live capability matrix from registered ``ModelConfig``, ``ModelSnapshot``, and F11 state."""
    configs = list(
        db.scalars(
            select(ModelConfig).order_by(ModelConfig.role.asc(), ModelConfig.is_active.desc(), ModelConfig.name.asc())
        ).all()
    )
    snapshots = list(
        db.scalars(select(ModelSnapshot).order_by(ModelSnapshot.created_at.desc()).limit(50)).all()
    )

    installed_models: list[dict[str, Any]] = []
    for cfg in configs:
        meta_json = cfg.metadata_json if isinstance(cfg.metadata_json, dict) else {}
        classes = _extract_classes_from_config(cfg.class_names)
        if not classes:
            classes = _extract_classes_from_config(
                meta_json.get("class_map") or meta_json.get("class_names")
            )
        prov = build_model_provenance_notice(cfg.role)
        installed_models.append(
            {
                "model_id": cfg.id,
                "name": cfg.name,
                "role": cfg.role,
                "task": cfg.task,
                "model_format": cfg.model_format,
                "architecture": cfg.architecture,
                "precision": cfg.precision,
                "image_size": cfg.image_size,
                "confidence_threshold": cfg.confidence,
                "iou_threshold": cfg.iou,
                "is_active": bool(cfg.is_active),
                "sha256": cfg.sha256,
                "class_count": len(classes),
                "classes": classes,
                "output_fields": [
                    "class_id",
                    "class_name",
                    "confidence (0..1)",
                    "bbox_normalized_xyxy",
                    "bbox_pixel_xyxy",
                ],
                "supports_appearance_attributes": False,
                "supports_biometric_identity": False,
                "validation_status": prov["validation_status"],
                "certified_for_life_safety": prov["certified_for_life_safety"],
                "human_verification_mandatory": prov["human_verification_mandatory"],
            }
        )

    snapshot_summaries: list[dict[str, Any]] = []
    incomplete_snapshots = 0
    for snap in snapshots:
        cmap = snap.class_map if isinstance(snap.class_map, dict) else {}
        taxonomy_complete = len(cmap) > 0
        if not taxonomy_complete:
            incomplete_snapshots += 1
        snapshot_summaries.append(
            {
                "snapshot_id": snap.id,
                "model_id": snap.model_id,
                "model_name": snap.model_name,
                "model_role": snap.model_role,
                "task": snap.task,
                "model_format": snap.model_format,
                "architecture": snap.architecture,
                "precision": snap.precision,
                "model_sha256": snap.model_sha256,
                "input_size": snap.input_size,
                "confidence_threshold": snap.confidence_threshold,
                "iou_threshold": snap.iou_threshold,
                "preprocessing_version": snap.preprocessing_version,
                "postprocessing_version": snap.postprocessing_version,
                "class_count": len(cmap),
                "snapshot_taxonomy_complete": taxonomy_complete,
                "created_at": snap.created_at.isoformat() if snap.created_at else None,
            }
        )

    # Synchronize live F11 Vehicle Intelligence providers & unsupported attribute gate
    f11 = _resolve_f11_vehicle_capability_state(db)
    installed_attribute_providers: list[dict[str, Any]] = []
    unsupported_attributes: list[dict[str, Any]] = list(ALWAYS_UNSUPPORTED_ATTRIBUTES)

    if f11["worker_provisioned"] and f11["anpr_enabled"]:
        installed_attribute_providers.append(
            {
                "provider_id": "f11_anpr_fastalpr",
                "pipeline": "F11 Vehicle Intelligence",
                "model_name": f"FastALPR + FastPlateOCR ({f11['ocr_model']})",
                "supported_attributes": ["license_plate_anpr"],
                "scope": "vehicle tracks only (car, truck, bus, motorcycle)",
                "validation_status": UNVALIDATED_PROTOTYPE_STATUS,
                "certified_for_enforcement": False,
                "human_verification_mandatory": True,
                "notice": ANPR_PROVENANCE_NOTICE,
            }
        )
    else:
        unsupported_attributes.append(
            {
                "attribute": "license_plate_anpr",
                "label": "License Plate / ANPR / LPR Reading",
                "supported": False,
                "status": "disabled_or_worker_not_provisioned",
                "reason": (
                    "F11 ANPR is disabled in Vehicle Intelligence settings."
                    if f11["worker_provisioned"]
                    else "F11 isolated Vehicle AI Python worker is not provisioned on this host."
                ),
            }
        )

    if f11["worker_provisioned"] and f11["attributes_enabled"]:
        installed_attribute_providers.append(
            {
                "provider_id": "f11_openvino_vehicle_attributes",
                "pipeline": "F11 Vehicle Intelligence",
                "model_name": "OpenVINO vehicle-attributes-recognition-barrier-0039",
                "supported_attributes": ["vehicle_color", "vehicle_type"],
                "scope": "vehicle tracks only (coarse colour & body type)",
                "validation_status": UNVALIDATED_PROTOTYPE_STATUS,
                "certified_for_life_safety": False,
                "human_verification_mandatory": True,
                "notice": "Model-proposed coarse vehicle colour/body-type observations only; requires human review.",
            }
        )
    else:
        unsupported_attributes.append(
            {
                "attribute": "vehicle_color",
                "label": "Vehicle Colour & Body Type",
                "supported": False,
                "status": "disabled_or_worker_not_provisioned",
                "reason": (
                    "F11 OpenVINO vehicle attributes are disabled in Vehicle Intelligence settings."
                    if f11["worker_provisioned"]
                    else "F11 isolated Vehicle AI Python worker is not provisioned on this host."
                ),
            }
        )

    if f11["worker_provisioned"] and f11["make_model_effective"]:
        installed_attribute_providers.append(
            {
                "provider_id": "f11_vehicledino_make_model",
                "pipeline": "F11 Vehicle Intelligence (Experimental)",
                "model_name": "VehicleDINO INT8 ONNX",
                "supported_attributes": ["vehicle_make_model"],
                "scope": "experimental vehicle make/model proposals only",
                "experimental": True,
                "validation_status": UNVALIDATED_PROTOTYPE_STATUS,
                "human_verification_mandatory": True,
                "notice": "Experimental VehicleDINO output; must be treated as unverified prototype data.",
            }
        )
    else:
        unsupported_attributes.append(
            {
                "attribute": "vehicle_make_model",
                "label": "Vehicle Make / Model / Year",
                "supported": False,
                "status": (
                    "disabled_by_safety_containment"
                    if not f11["make_model_allowed"]
                    else "disabled_or_worker_not_provisioned"
                ),
                "reason": (
                    VEHICLEDINO_DISABLED_NOTICE
                    if not f11["make_model_allowed"]
                    else "F11 VehicleDINO make/model estimation is disabled or worker is not provisioned."
                ),
            }
        )

    provider_status = (
        "f11_vehicle_intelligence_active" if installed_attribute_providers else "none_installed"
    )
    disclosures = [
        "Detection != track != real-world identity. Track IDs are strictly scoped to one source/job/session.",
        (
            "F11 Vehicle Intelligence providers (ANPR and/or coarse vehicle colour/type) are active as "
            "UNVALIDATED_PROTOTYPE assistive models requiring mandatory human verification; "
            "person appearance, demographics, and biometric identification remain strictly unsupported."
            if installed_attribute_providers
            else "No active appearance-attribute, ANPR, or biometric provider is currently enabled; unsupported attributes are never fabricated."
        ),
        "No camera calibration/homography is configured; movement and proximity are strictly aspect-corrected image-space measurements.",
        "Trackers do not record why a track ended; last observed timestamp is never reported as a confirmed exit.",
    ]

    return {
        "algorithm_version": F08_ALGORITHM_VERSION,
        "installed_models": installed_models,
        "model_snapshots": snapshot_summaries,
        "incomplete_snapshot_count": incomplete_snapshots,
        "installed_attribute_providers": installed_attribute_providers,
        "attribute_provider_status": provider_status,
        "f11_vehicle_intelligence_status": f11,
        "unsupported_attributes": unsupported_attributes,
        "camera_calibration_available": False,
        "coordinate_space": "normalized_image_xy",
        "distance_metric_space": "aspect_corrected_image_xy",
        "trackers_in_use": [
            {
                "tracker_type": "multi_object_video_tracker",
                "scope": "single video analysis job (track_scope = job:<id>)",
                "matching": "class-aware IoU + containment + normalized center distance + area ratio",
                "records_termination_reason": False,
                "cross_camera_identity": False,
            },
            {
                "tracker_type": "centroid_tracker",
                "scope": "single live camera monitoring session",
                "matching": "class-aware normalized centroid distance",
                "records_termination_reason": False,
                "cross_camera_identity": False,
            },
        ],
        "disclosures": disclosures,
    }
