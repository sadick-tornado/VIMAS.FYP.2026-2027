"""F10 — Strict Pydantic schemas and enums for Incident & Case Management."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

F10_SCHEMA_VERSION = "vimas.f10.case_management.v1"

DEFAULT_CASE_PAGE_SIZE = 25
MAX_CASE_PAGE_SIZE = 100
MAX_ACTIVITY_PAGE_SIZE = 100
MAX_NOTE_LENGTH = 4000
MAX_CASE_SOURCES_ON_CREATE = 20


class CaseStatus(StrEnum):
    OPEN = "OPEN"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    IN_PROGRESS = "IN_PROGRESS"
    ESCALATED = "ESCALATED"
    RESOLVED = "RESOLVED"


class CasePriority(StrEnum):
    """Operator-selected work priority. Never inferred from model confidence."""

    LOW = "LOW"
    NORMAL = "NORMAL"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class CaseCategory(StrEnum):
    SECURITY_REVIEW = "SECURITY_REVIEW"
    SAFETY_HAZARD = "SAFETY_HAZARD"
    OPERATIONAL_HEALTH = "OPERATIONAL_HEALTH"
    OTHER = "OTHER"


class CaseSourceType(StrEnum):
    F02_EVENT = "F02_EVENT"
    F09_HEALTH_INCIDENT = "F09_HEALTH_INCIDENT"
    F11_VEHICLE_SIGHTING = "F11_VEHICLE_SIGHTING"


class CaseResolutionCategory(StrEnum):
    CONFIRMED_ACTION_TAKEN = "CONFIRMED_ACTION_TAKEN"
    FALSE_ALARM_OR_BENIGN = "FALSE_ALARM_OR_BENIGN"
    DEVICE_MAINTENANCE_COMPLETE = "DEVICE_MAINTENANCE_COMPLETE"
    DUPLICATE_OR_MERGED = "DUPLICATE_OR_MERGED"
    NO_ACTION_REQUIRED = "NO_ACTION_REQUIRED"
    OTHER = "OTHER"


class CaseSortOrder(StrEnum):
    UPDATED_DESC = "updated_at_desc"
    CREATED_DESC = "created_at_desc"
    CREATED_ASC = "created_at_asc"
    PRIORITY_DESC = "priority_desc"


class CaseSourceRefInput(BaseModel):
    """Strictly typed source association reference (no arbitrary URLs or free-form strings)."""

    model_config = ConfigDict(extra="forbid")

    source_type: CaseSourceType
    source_id: str = Field(min_length=1, max_length=36)

    @field_validator("source_id")
    @classmethod
    def _strip_id(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("source_id must not be empty.")
        return cleaned


class CaseCreateRequest(BaseModel):
    """Strict case creation request (no mass assignment of status/actor/resolution/audit fields)."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    category: CaseCategory = CaseCategory.SECURITY_REVIEW
    priority: CasePriority = CasePriority.NORMAL
    site_id: str | None = Field(default=None, max_length=36)
    area_id: str | None = Field(default=None, max_length=36)
    camera_inventory_id: str | None = Field(default=None, max_length=36)
    assignee_id: str | None = Field(default=None, max_length=36)
    sources: list[CaseSourceRefInput] = Field(default_factory=list, max_length=MAX_CASE_SOURCES_ON_CREATE)

    @field_validator("title")
    @classmethod
    def _clean_title(cls, v: str) -> str:
        cleaned = " ".join(v.split())
        if len(cleaned) < 3:
            raise ValueError("Case title must be at least 3 non-whitespace characters.")
        return cleaned

    @field_validator("description")
    @classmethod
    def _clean_desc(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        return cleaned or None


class CaseUpdateRequest(BaseModel):
    """Safe metadata update (requires optimistic concurrency expected_version)."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    title: str | None = Field(default=None, min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    category: CaseCategory | None = None
    priority: CasePriority | None = None
    reason: str | None = Field(default=None, max_length=500)


class CaseAssignRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    assignee_id: str | None = Field(default=None, max_length=36)
    reason: str | None = Field(default=None, max_length=500)


class CaseAcknowledgeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    note: str | None = Field(default=None, max_length=1000)


class CaseNoteCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    body: str = Field(min_length=1, max_length=MAX_NOTE_LENGTH)

    @field_validator("body")
    @classmethod
    def _clean_body(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Investigation note cannot be blank.")
        return cleaned


class CaseSourceLinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    source: CaseSourceRefInput
    reason: str | None = Field(default=None, max_length=500)


class CaseSourceUnlinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    reason: str = Field(min_length=3, max_length=500)


class CaseTransitionRequest(BaseModel):
    """Explicit server-validated lifecycle transition (start_progress, escalate, deescalate, resolve, reopen)."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    action: Literal["start_progress", "escalate", "deescalate", "resolve", "reopen"]
    reason: str | None = Field(default=None, max_length=1000)
    resolution_category: CaseResolutionCategory | None = None
    resolution_summary: str | None = Field(default=None, max_length=4000)
    human_verification_override_reason: str | None = Field(default=None, max_length=1000)
    target_role: Literal["admin"] | None = None

    @model_validator(mode="after")
    def _validate_requirements(self) -> "CaseTransitionRequest":
        if self.action == "resolve":
            if self.resolution_category is None:
                raise ValueError("Resolving a case requires a resolution_category.")
            if not (self.resolution_summary and self.resolution_summary.strip()):
                raise ValueError("Resolving a case requires a non-empty resolution_summary.")
        elif self.action in {"escalate", "reopen"}:
            if not (self.reason and len(self.reason.strip()) >= 3):
                raise ValueError(f"Action '{self.action}' requires a reason of at least 3 characters.")
        return self


def sanitize_case_text(raw: str | None, *, max_len: int = 4000) -> str:
    """Redact credentials/tokens and strip null bytes while preserving plain text safely."""
    from app.services.connectivity.security import redact_secrets

    if not raw:
        return ""
    cleaned = redact_secrets(str(raw).replace("\x00", "")).strip()
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 3].rstrip() + "..."
    return cleaned


def utc_iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt is not None else None
