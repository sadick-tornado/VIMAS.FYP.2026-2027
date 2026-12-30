"""Phase 0 Immediate AI Containment & Provenance Policy (VIMAS-AUD-AI-001 through AI-005).

Enforces two mandatory safety controls until full Phase 3 dataset curation, model retraining,
ONNX parity, Phase 5F CCTV temporal evaluation, and labelled Tanzanian ANPR validation gates pass:
1. Hard-gates VehicleDINO make/model estimation OFF by default behind
   ``ENABLE_EXPERIMENTAL_VEHICLEDINO=false`` due to confirmed DETR INT8 query postprocessing
   defects (VIMAS-AUD-AI-001).
2. Attaches explicit non-dismissible ``UNVALIDATED_PROTOTYPE`` provenance metadata across
   Fire/Smoke, Tanzanian ANPR, and general model APIs so operators never mistake unvalidated
   prototype models for certified life-safety alerting or proof of vehicle ownership.
"""

from __future__ import annotations

from typing import Any

from app.core.config import settings

UNVALIDATED_PROTOTYPE_STATUS = "UNVALIDATED_PROTOTYPE"

FIRE_SMOKE_PROVENANCE_NOTICE = (
    "UNVALIDATED_PROTOTYPE — Human verification mandatory; not certified for life-safety alerting. "
    "Fire and smoke models have not yet passed leakage-free held-out, ONNX parity, or CCTV temporal "
    "validation gates."
)

ANPR_PROVENANCE_NOTICE = (
    "UNVALIDATED_PROTOTYPE — Human verification mandatory; not certified for automated enforcement "
    "and not yet benchmarked on labelled Tanzanian/East African plate imagery. Plate reads are "
    "model-proposed visual observations, never proof of vehicle ownership or driver identity."
)

GENERAL_MODEL_PROVENANCE_NOTICE = (
    "UNVALIDATED_PROTOTYPE — Human verification mandatory; not certified for life-safety alerting. "
    "Model predictions are assistive observations only."
)

VEHICLEDINO_DISABLED_NOTICE = (
    "VehicleDINO make/model estimation is disabled by Phase 0 safety containment "
    "(ENABLE_EXPERIMENTAL_VEHICLEDINO=false) until DETR INT8 query postprocessing defects "
    "(VIMAS-AUD-AI-001) are resolved and validated."
)


def is_vehicledino_allowed() -> bool:
    """Return True ONLY when ENABLE_EXPERIMENTAL_VEHICLEDINO is explicitly enabled."""
    return bool(getattr(settings, "enable_experimental_vehicledino", False))


def resolve_effective_make_model_enabled(requested: bool | None = None) -> bool:
    """Fail-closed gate ensuring VehicleDINO never executes while containment flag is False."""
    if not is_vehicledino_allowed():
        return False
    if requested is None:
        return bool(getattr(settings, "vehicle_make_model_enabled", False))
    return bool(requested)


def assert_vehicledino_allowed_if_requested(requested: bool | None) -> None:
    """Reject explicit API requests to enable VehicleDINO when containment flag is False."""
    if requested is True and not is_vehicledino_allowed():
        raise PermissionError(VEHICLEDINO_DISABLED_NOTICE)


def build_model_provenance_notice(role: str | None) -> dict[str, Any]:
    """Build explicit API provenance fields for a model role (fire_smoke, anpr, general)."""
    norm = (role or "general").strip().lower()
    if norm == "fire_smoke":
        banner = FIRE_SMOKE_PROVENANCE_NOTICE
    elif norm in ("anpr", "vehicle_intelligence", "vehicles"):
        banner = ANPR_PROVENANCE_NOTICE
    else:
        banner = GENERAL_MODEL_PROVENANCE_NOTICE
    return {
        "validation_status": UNVALIDATED_PROTOTYPE_STATUS,
        "certified_for_life_safety": False,
        "human_verification_mandatory": True,
        "provenance_banner": banner,
    }


def build_ai_containment_summary() -> dict[str, Any]:
    """Return unified Phase 0 AI containment & provenance summary for UI/API surfaces."""
    allowed = is_vehicledino_allowed()
    return {
        "validation_status": UNVALIDATED_PROTOTYPE_STATUS,
        "certified_for_life_safety": False,
        "human_verification_mandatory": True,
        "fire_smoke_notice": FIRE_SMOKE_PROVENANCE_NOTICE,
        "anpr_notice": ANPR_PROVENANCE_NOTICE,
        "vehicledino_enabled_by_policy": allowed,
        "vehicledino_disabled_notice": None if allowed else VEHICLEDINO_DISABLED_NOTICE,
    }
