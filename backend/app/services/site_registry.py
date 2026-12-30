"""F01 — Site, installation profile, area, zone and camera-inventory domain definitions.

Enumerations, input schemas (strict, credential-free) and audit helpers shared by the
``/api/sites``, ``/api/site-areas``, ``/api/site-zones`` and ``/api/camera-inventory`` routes.

Scope notes
-----------
* Camera inventory records are *metadata only*. No stream URL, username or password is
  accepted or stored. Unknown input fields are rejected (HTTP 422).
* Installation-profile recommendations are advisory; selecting a site type never enables
  a model, rule, alert or analytics capability.
"""

from __future__ import annotations

from enum import StrEnum
import re
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
)
from sqlalchemy.orm import Session

from app.database.models import AuditLog, User


class SiteType(StrEnum):
    HOME = "HOME"
    OFFICE = "OFFICE"
    WAREHOUSE = "WAREHOUSE"
    STADIUM = "STADIUM"
    HOSPITAL = "HOSPITAL"
    SCHOOL = "SCHOOL"
    TRAFFIC_ROAD = "TRAFFIC_ROAD"
    FACTORY = "FACTORY"
    FARM = "FARM"
    MALL = "MALL"
    PARKING_FACILITY = "PARKING_FACILITY"
    OTHER = "OTHER"


class UseCase(StrEnum):
    GENERAL_MONITORING = "GENERAL_MONITORING"
    FIRE_SMOKE_MONITORING = "FIRE_SMOKE_MONITORING"
    ENTRY_EXIT_MONITORING = "ENTRY_EXIT_MONITORING"
    PEOPLE_COUNTING = "PEOPLE_COUNTING"
    VEHICLE_COUNTING = "VEHICLE_COUNTING"
    TRAFFIC_MONITORING = "TRAFFIC_MONITORING"
    CROWD_MONITORING = "CROWD_MONITORING"
    PARKING_MONITORING = "PARKING_MONITORING"
    RESTRICTED_ZONE_MONITORING = "RESTRICTED_ZONE_MONITORING"


class AreaType(StrEnum):
    BUILDING = "BUILDING"
    FLOOR = "FLOOR"
    PARKING = "PARKING"
    ENTRANCE = "ENTRANCE"
    OUTDOOR_AREA = "OUTDOOR_AREA"
    WAREHOUSE_SECTION = "WAREHOUSE_SECTION"
    PRODUCTION_AREA = "PRODUCTION_AREA"
    CORRIDOR = "CORRIDOR"
    OTHER = "OTHER"


class ZoneType(StrEnum):
    ENTRANCE = "ENTRANCE"
    EXIT = "EXIT"
    RECEPTION = "RECEPTION"
    PARKING = "PARKING"
    WAREHOUSE_FLOOR = "WAREHOUSE_FLOOR"
    RESTRICTED_STORAGE = "RESTRICTED_STORAGE"
    PRODUCTION_LINE = "PRODUCTION_LINE"
    PERIMETER = "PERIMETER"
    PUBLIC_CORRIDOR = "PUBLIC_CORRIDOR"
    OTHER = "OTHER"


class OperatorPriority(StrEnum):
    """Operator-configured label. Never an AI-generated risk score."""

    LOW = "LOW"
    NORMAL = "NORMAL"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class CameraPurpose(StrEnum):
    ENTRANCE = "ENTRANCE"
    EXIT = "EXIT"
    PARKING = "PARKING"
    PERIMETER = "PERIMETER"
    CORRIDOR = "CORRIDOR"
    WAREHOUSE = "WAREHOUSE"
    PRODUCTION_LINE = "PRODUCTION_LINE"
    CROWD = "CROWD"
    TRAFFIC = "TRAFFIC"
    GENERAL = "GENERAL"
    OTHER = "OTHER"


class CameraType(StrEnum):
    FIXED = "FIXED"
    PTZ = "PTZ"
    UNKNOWN = "UNKNOWN"


class CapabilityCertainty(StrEnum):
    UNKNOWN = "UNKNOWN"
    DECLARED_BY_OPERATOR = "DECLARED_BY_OPERATOR"
    # Reserved for later real device-capability workflows; never set by F01.
    DISCOVERED = "DISCOVERED"
    VERIFIED = "VERIFIED"


class ConnectionState(StrEnum):
    NOT_CONFIGURED = "NOT_CONFIGURED"
    UNVERIFIED = "UNVERIFIED"


class RecordStatus(StrEnum):
    ACTIVE = "ACTIVE"
    ARCHIVED = "ARCHIVED"


# Advisory only: shown to the operator as suggestions, never applied automatically.
RECOMMENDED_USE_CASES: dict[str, list[str]] = {
    "HOME": ["GENERAL_MONITORING", "FIRE_SMOKE_MONITORING", "ENTRY_EXIT_MONITORING"],
    "OFFICE": ["GENERAL_MONITORING", "ENTRY_EXIT_MONITORING", "PEOPLE_COUNTING"],
    "WAREHOUSE": ["FIRE_SMOKE_MONITORING", "RESTRICTED_ZONE_MONITORING", "VEHICLE_COUNTING"],
    "STADIUM": ["CROWD_MONITORING", "PEOPLE_COUNTING", "ENTRY_EXIT_MONITORING"],
    "HOSPITAL": ["FIRE_SMOKE_MONITORING", "RESTRICTED_ZONE_MONITORING", "ENTRY_EXIT_MONITORING"],
    "SCHOOL": ["ENTRY_EXIT_MONITORING", "FIRE_SMOKE_MONITORING", "PEOPLE_COUNTING"],
    "TRAFFIC_ROAD": ["TRAFFIC_MONITORING", "VEHICLE_COUNTING"],
    "FACTORY": ["FIRE_SMOKE_MONITORING", "RESTRICTED_ZONE_MONITORING", "GENERAL_MONITORING"],
    "FARM": ["GENERAL_MONITORING", "FIRE_SMOKE_MONITORING"],
    "MALL": ["CROWD_MONITORING", "PEOPLE_COUNTING", "PARKING_MONITORING"],
    "PARKING_FACILITY": ["PARKING_MONITORING", "VEHICLE_COUNTING", "ENTRY_EXIT_MONITORING"],
    "OTHER": ["GENERAL_MONITORING"],
}

ADVISORY_NOTICE = (
    "Recommendations are advisory only. Selecting a site type or use case does not enable "
    "any model, rule, alert, camera control or analytics capability."
)

_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9_.-]{0,39}$")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_CREDENTIAL_URL_RE = re.compile(r"[a-z][a-z0-9+.\-]*://[^/\s?#]*@", re.IGNORECASE)


def validate_timezone(value: str) -> str:
    """Return ``value`` if it is a valid IANA identifier, else raise ``ValueError``."""
    try:
        ZoneInfo(value)
    except Exception as exc:  # ZoneInfoNotFoundError, ValueError, OSError
        raise ValueError(f"'{value}' is not a valid IANA time-zone identifier") from exc
    return value


class StrictInput(BaseModel):
    """Base for all F01 inputs: unknown fields rejected, text sanitised, no secrets."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("*", mode="before")
    @classmethod
    def _sanitise_text(cls, value: Any, info: ValidationInfo) -> Any:
        if not isinstance(value, str):
            return value
        if _CONTROL_RE.search(value):
            raise ValueError("contains unsupported control characters")
        if _CREDENTIAL_URL_RE.search(value):
            raise ValueError(
                "must not contain credential-bearing URLs; device credentials are not "
                "stored in the site/camera registry"
            )
        stripped = value.strip()
        field = cls.model_fields.get(info.field_name or "")
        if stripped == "" and field is not None and not field.is_required():
            return None
        return stripped


Code = Annotated[str, Field(min_length=1, max_length=40)]


def _normalise_code(value: str | None) -> str | None:
    if value is None:
        return None
    code = value.strip().upper()
    if not _CODE_RE.match(code):
        raise ValueError(
            "must start with a letter or digit and contain only letters, digits, "
            "'-', '_' or '.' (max 40 characters)"
        )
    return code


class ProfileInput(StrictInput):
    environment: SiteType | None = None
    description: str | None = Field(default=None, max_length=2000)
    notes: str | None = Field(default=None, max_length=4000)
    use_cases: list[UseCase] = Field(default_factory=list, max_length=len(UseCase))

    @field_validator("use_cases")
    @classmethod
    def _dedupe(cls, value: list[UseCase]) -> list[UseCase]:
        return list(dict.fromkeys(value))


class SiteCreate(StrictInput):
    name: str = Field(min_length=1, max_length=150)
    code: Code
    site_type: SiteType = SiteType.OTHER
    timezone: str = "UTC"
    description: str | None = Field(default=None, max_length=2000)
    address: str | None = Field(default=None, max_length=300)
    profile: ProfileInput | None = None

    @field_validator("code")
    @classmethod
    def check_code(cls, v: str) -> str | None:
        return _normalise_code(v)

    @field_validator("timezone")
    @classmethod
    def check_timezone(cls, v: str) -> str:
        return validate_timezone(v)


class SiteUpdate(StrictInput):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    code: Code | None = None
    site_type: SiteType | None = None
    timezone: str | None = None
    description: str | None = Field(default=None, max_length=2000)
    address: str | None = Field(default=None, max_length=300)

    @field_validator("code")
    @classmethod
    def check_code(cls, v: str | None) -> str | None:
        return _normalise_code(v)

    @field_validator("timezone")
    @classmethod
    def check_timezone(cls, v: str | None) -> str | None:
        return validate_timezone(v) if v is not None else v


class AreaCreate(StrictInput):
    site_id: str = Field(min_length=1, max_length=36)
    parent_area_id: str | None = Field(default=None, max_length=36)
    name: str = Field(min_length=1, max_length=150)
    area_type: AreaType = AreaType.OTHER
    description: str | None = Field(default=None, max_length=2000)


class AreaUpdate(StrictInput):
    parent_area_id: str | None = Field(default=None, max_length=36)
    name: str | None = Field(default=None, min_length=1, max_length=150)
    area_type: AreaType | None = None
    description: str | None = Field(default=None, max_length=2000)


class ZoneCreate(StrictInput):
    site_id: str = Field(min_length=1, max_length=36)
    area_id: str | None = Field(default=None, max_length=36)
    name: str = Field(min_length=1, max_length=150)
    code: Code | None = None
    zone_type: ZoneType = ZoneType.OTHER
    description: str | None = Field(default=None, max_length=2000)
    operator_priority: OperatorPriority = OperatorPriority.NORMAL

    @field_validator("code")
    @classmethod
    def check_code(cls, v: str | None) -> str | None:
        return _normalise_code(v)


class ZoneUpdate(StrictInput):
    area_id: str | None = Field(default=None, max_length=36)
    name: str | None = Field(default=None, min_length=1, max_length=150)
    code: Code | None = None
    zone_type: ZoneType | None = None
    description: str | None = Field(default=None, max_length=2000)
    operator_priority: OperatorPriority | None = None

    @field_validator("code")
    @classmethod
    def check_code(cls, v: str | None) -> str | None:
        return _normalise_code(v)


class CameraCreate(StrictInput):
    site_id: str = Field(min_length=1, max_length=36)
    area_id: str | None = Field(default=None, max_length=36)
    zone_id: str | None = Field(default=None, max_length=36)
    code: Code
    name: str = Field(min_length=1, max_length=150)
    description: str | None = Field(default=None, max_length=2000)
    purpose: CameraPurpose = CameraPurpose.GENERAL
    purpose_custom: str | None = Field(default=None, max_length=120)
    camera_type: CameraType = CameraType.UNKNOWN
    view_direction: str | None = Field(default=None, max_length=200)
    mounting_notes: str | None = Field(default=None, max_length=2000)
    manufacturer: str | None = Field(default=None, max_length=120)
    device_model: str | None = Field(default=None, max_length=120)
    firmware_version: str | None = Field(default=None, max_length=80)
    recorder_channel_ref: str | None = Field(default=None, max_length=120)

    @field_validator("code")
    @classmethod
    def check_code(cls, v: str | None) -> str | None:
        return _normalise_code(v)


class CameraUpdate(StrictInput):
    area_id: str | None = Field(default=None, max_length=36)
    zone_id: str | None = Field(default=None, max_length=36)
    code: Code | None = None
    name: str | None = Field(default=None, min_length=1, max_length=150)
    description: str | None = Field(default=None, max_length=2000)
    purpose: CameraPurpose | None = None
    purpose_custom: str | None = Field(default=None, max_length=120)
    camera_type: CameraType | None = None
    view_direction: str | None = Field(default=None, max_length=200)
    mounting_notes: str | None = Field(default=None, max_length=2000)
    manufacturer: str | None = Field(default=None, max_length=120)
    device_model: str | None = Field(default=None, max_length=120)
    firmware_version: str | None = Field(default=None, max_length=80)
    recorder_channel_ref: str | None = Field(default=None, max_length=120)

    @field_validator("code")
    @classmethod
    def check_code(cls, v: str | None) -> str | None:
        return _normalise_code(v)


def capability_certainty_for(camera_type: str) -> str:
    """An operator label is a *declaration*, never proof of working hardware."""
    if camera_type == CameraType.UNKNOWN:
        return CapabilityCertainty.UNKNOWN.value
    return CapabilityCertainty.DECLARED_BY_OPERATOR.value


def _summarise(value: Any) -> Any:
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, str) and len(value) > 120:
        return value[:117] + "..."
    if isinstance(value, (list, tuple)):
        return list(value)
    return value


def apply_changes(obj: Any, values: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Set changed attributes and return a non-secret ``{field: {from, to}}`` summary."""
    changes: dict[str, dict[str, Any]] = {}
    for key, new in values.items():
        new = new.value if isinstance(new, StrEnum) else new
        old = getattr(obj, key)
        if old != new:
            changes[key] = {"from": _summarise(old), "to": _summarise(new)}
            setattr(obj, key, new)
    return changes


def record_audit(
    db: Session,
    user: User,
    *,
    action: str,
    entity_type: str,
    entity_id: str,
    details: dict[str, Any] | None = None,
) -> None:
    """Add an audit row to the *current* transaction (committed with the change)."""
    db.add(
        AuditLog(
            user_id=user.id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            details=details or {},
        )
    )
