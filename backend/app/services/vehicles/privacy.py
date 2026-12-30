"""Centralized server-side license-plate PII redaction for VIMAS-AUD-PRV-001.

Enforces ``vehicles.read_full`` uniformly across:
  1. Evidence assets (`contains_plate_pii` gating on list & content download)
  2. Live WebSocket broadcasts (`detection.update`, `vehicle.watchlist_match`, `event.created`)
  3. Live MJPEG video overlays (pixel blur + masked label)
  4. F02 / F04 / F06 / F08 / F10 / Contextual Feed / CSV event & summary outputs
"""

from __future__ import annotations

import re
from typing import Any

from app.core.permissions import has_permission
from app.database.models import EvidenceAsset, User
from app.services.vehicles.plates import mask_plate_for_viewer

# Matches common Tanzania & regional plate patterns (spaced or compact) inside prose/titles
_EMBEDDED_PLATE_RE = re.compile(
    r"\b(?:"
    r"T\s*\d{3}\s*[A-Z]{3}"
    r"|MC\s*\d{3}\s*[A-Z]{3}"
    r"|SM\s*\d{3,4}(?:\s*[A-Z]{1,2})?"
    r"|STK\s*\d{3,4}"
    r"|SU\s*\d{3,4}"
    r"|STJ\s*\d{3,4}"
    r"|DFPA\s*\d{3,4}"
    r"|DFP\s*\d{3,4}"
    r"|CD\s*\d{2,4}\s*[A-Z]{1,3}"
    r"|PT\s*\d{3,4}"
    r"|Z\s*\d{3}\s*[A-Z]{2,3}"
    r")\b",
    re.IGNORECASE,
)

_PLATE_DICT_KEYS = frozenset(
    {
        "plate_text",
        "plate_compact",
        "plate_display",
        "normalized_plate",
        "raw_ocr_text",
        "matched_plate",
        "verified_plate",
        "effective_plate",
    }
)


def can_read_full_plate(user: User | None) -> bool:
    """Return True only when ``user`` holds ``vehicles.read_full`` permission."""
    if user is None:
        return False
    return has_permission(user, "vehicles.read_full")


def asset_contains_plate_pii(asset: EvidenceAsset) -> bool:
    """Return True if an EvidenceAsset carries plate/vehicle crop PII."""
    if bool(getattr(asset, "contains_plate_pii", False)):
        return True
    if str(getattr(asset, "provenance", "") or "").lower() == "vehicle_intelligence":
        return True
    key = str(getattr(asset, "storage_key", "") or "").replace("\\", "/").lstrip("/")
    if key.startswith("evidence/vehicles/"):
        return True
    return False


def redact_plate_text_for_viewer(text: str | None) -> str | None:
    """Mask any unmasked plate patterns embedded inside titles/explanations."""
    if not text:
        return text

    def _repl(match: re.Match[str]) -> str:
        raw = match.group(0)
        return mask_plate_for_viewer(raw) or "***"

    return _EMBEDDED_PLATE_RE.sub(_repl, text)


def _redact_mapping_plates(obj: Any) -> Any:
    """Recursively copy and mask plate-bearing keys and embedded plate strings."""
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            if k in _PLATE_DICT_KEYS and isinstance(v, str) and v.strip():
                out[k] = mask_plate_for_viewer(v)
            elif k in ("title", "explanation", "description") and isinstance(v, str):
                out[k] = redact_plate_text_for_viewer(v)
            else:
                out[k] = _redact_mapping_plates(v)
        return out
    if isinstance(obj, list):
        return [_redact_mapping_plates(item) for item in obj]
    return obj


def redact_event_dict_for_user(
    event_dict: dict[str, Any],
    user: User | None,
) -> dict[str, Any]:
    """Redact license-plate PII from serialized F02/F06/F08/F10 event dicts for non-``vehicles.read_full`` users."""
    if user is None or can_read_full_plate(user):
        return event_dict
    redacted = dict(event_dict)
    for field in ("title", "explanation", "description"):
        if isinstance(redacted.get(field), str):
            redacted[field] = redact_plate_text_for_viewer(redacted[field])
    if isinstance(redacted.get("metadata"), dict):
        redacted["metadata"] = _redact_mapping_plates(redacted["metadata"])
    if isinstance(redacted.get("original_proposal"), dict):
        redacted["original_proposal"] = _redact_mapping_plates(redacted["original_proposal"])
    if isinstance(redacted.get("evidence_assets"), list):
        filtered_assets = []
        for asset in redacted["evidence_assets"]:
            if not isinstance(asset, dict):
                continue
            is_plate_asset = bool(asset.get("contains_plate_pii")) or str(
                asset.get("provenance") or ""
            ).lower() == "vehicle_intelligence" or "evidence/vehicles/" in str(
                asset.get("logical_uri") or ""
            )
            if is_plate_asset:
                continue
            filtered_assets.append(asset)
        redacted["evidence_assets"] = filtered_assets
    if redacted.get("event_type") == "vehicle_watchlist_match":
        redacted["snapshot_path"] = None
        redacted["has_snapshot"] = False
    return redacted


def redact_ws_payload_for_user(
    payload: dict[str, Any],
    *,
    can_full_plate: bool,
    viewer_user_id: str | None = None,
    is_admin: bool = False,
) -> dict[str, Any] | None:
    """Filter private-job ownership and redact unmasked plates before sending a WebSocket message."""
    owner_uid = payload.get("owner_user_id")
    if owner_uid and not is_admin and str(owner_uid) != str(viewer_user_id or ""):
        return None
    if can_full_plate:
        return payload
    return _redact_mapping_plates(payload)
