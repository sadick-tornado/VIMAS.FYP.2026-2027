"""F06 — Typed, strictly validated search query, parser, result, and evidence availability contracts."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_SEARCH_PAGE_SIZE = 100
DEFAULT_SEARCH_PAGE_SIZE = 25
MAX_SEARCH_RANGE_DAYS = 366
MAX_CSV_EXPORT_ROWS = 1000
MAX_NL_QUERY_LENGTH = 500


class SearchSortOrder(str, Enum):
    NEWEST_FIRST = "occurred_at_desc"
    OLDEST_FIRST = "occurred_at_asc"
    SEVERITY_DESC = "severity_desc"


class EvidenceAvailabilityState(str, Enum):
    PLAYABLE_VIDEO = "PLAYABLE_VIDEO"
    IMAGE_PREVIEW = "IMAGE_PREVIEW"
    DOWNLOAD_ONLY = "DOWNLOAD_ONLY"
    MISSING_ON_DISK = "MISSING_ON_DISK"
    UNAVAILABLE = "UNAVAILABLE"


DEFAULT_SEARCH_TIMEZONE = "Africa/Dar_es_Salaam"


class SearchFilterSpec(BaseModel):
    """Canonical structured filter specification shared by both UI filters and NL parser."""

    model_config = ConfigDict(extra="forbid")

    site_id: str | None = Field(default=None, max_length=36)
    area_id: str | None = Field(default=None, max_length=36)
    zone_id: str | None = Field(default=None, max_length=36)
    analytics_region_id: str | None = Field(default=None, max_length=36)
    camera_id: str | None = Field(default=None, max_length=36)
    source_id: str | None = Field(default=None, max_length=36)
    job_id: str | None = Field(default=None, max_length=36)
    track_id: str | None = Field(default=None, max_length=36)
    source_type: str | None = Field(default=None, max_length=40)

    event_types: list[str] = Field(default_factory=list, max_length=20)
    f05_rule_types: list[str] = Field(default_factory=list, max_length=10)
    object_classes: list[str] = Field(default_factory=list, max_length=20)
    severities: list[str] = Field(default_factory=list, max_length=10)
    provenance_statuses: list[str] = Field(default_factory=list, max_length=10)
    review_statuses: list[str] = Field(default_factory=list, max_length=10)
    lifecycle_statuses: list[str] = Field(default_factory=list, max_length=10)

    # F11 Vehicle Intelligence & ANPR filters
    plate_query: str | None = Field(default=None, max_length=40)
    vehicle_colors: list[str] = Field(default_factory=list, max_length=10)
    vehicle_types: list[str] = Field(default_factory=list, max_length=10)
    vehicle_makes: list[str] = Field(default_factory=list, max_length=10)
    vehicle_models: list[str] = Field(default_factory=list, max_length=10)

    from_time: datetime | None = None
    to_time: datetime | None = None
    timezone_name: str = Field(default=DEFAULT_SEARCH_TIMEZONE, max_length=80)
    text_query: str | None = Field(default=None, max_length=200)
    has_evidence: bool | None = None

    @field_validator("timezone_name")
    @classmethod
    def _validate_tz(cls, v: str) -> str:
        cleaned = (v or DEFAULT_SEARCH_TIMEZONE).strip() or DEFAULT_SEARCH_TIMEZONE
        try:
            ZoneInfo(cleaned)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Unsupported IANA timezone '{cleaned}'.") from exc
        return cleaned

    @field_validator(
        "event_types",
        "f05_rule_types",
        "object_classes",
        "severities",
        "lifecycle_statuses",
        "vehicle_colors",
        "vehicle_types",
        "vehicle_makes",
        "vehicle_models",
    )
    @classmethod
    def _normalize_lower_list(cls, items: list[str]) -> list[str]:
        out: list[str] = []
        for raw in items:
            cleaned = str(raw).strip().lower()
            if cleaned and cleaned not in out:
                out.append(cleaned)
        return out

    @field_validator("provenance_statuses", "review_statuses")
    @classmethod
    def _normalize_upper_list(cls, items: list[str]) -> list[str]:
        out: list[str] = []
        for raw in items:
            cleaned = str(raw).strip().upper()
            if cleaned and cleaned not in out:
                out.append(cleaned)
        return out

    @field_validator("source_type")
    @classmethod
    def _normalize_source_type(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip().upper()
        if cleaned == "RETRIEVED_RECORDING":
            return "NVR_RECORDING"
        return cleaned or None

    @field_validator("text_query", "plate_query")
    @classmethod
    def _normalize_text_query(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = " ".join(v.split())
        return cleaned or None

    @model_validator(mode="after")
    def _validate_time_range(self) -> "SearchFilterSpec":
        if self.from_time and self.to_time:
            tz = ZoneInfo(self.timezone_name)
            ft = (
                self.from_time.replace(tzinfo=tz)
                if self.from_time.tzinfo is None
                else self.from_time
            ).astimezone(timezone.utc)
            tt = (
                self.to_time.replace(tzinfo=tz)
                if self.to_time.tzinfo is None
                else self.to_time
            ).astimezone(timezone.utc)
            if ft > tt:
                raise ValueError("from_time must be earlier than or equal to to_time.")
            span_days = (tt - ft).total_seconds() / 86400.0
            if span_days > MAX_SEARCH_RANGE_DAYS:
                raise ValueError(
                    f"Time range ({span_days:.1f} days) exceeds the maximum allowed window of {MAX_SEARCH_RANGE_DAYS} days."
                )
        return self


class StructuredSearchRequest(BaseModel):
    """Typed request payload for POST /api/search/events."""

    model_config = ConfigDict(extra="forbid")

    filters: SearchFilterSpec = Field(default_factory=SearchFilterSpec)
    sort: SearchSortOrder = SearchSortOrder.NEWEST_FIRST
    limit: int = Field(default=DEFAULT_SEARCH_PAGE_SIZE, ge=1, le=MAX_SEARCH_PAGE_SIZE)
    offset: int = Field(default=0, ge=0, le=100_000)


class ParseSearchRequest(BaseModel):
    """Typed request payload for POST /api/search/parse."""

    model_config = ConfigDict(extra="forbid")

    query_text: str = Field(min_length=1, max_length=MAX_NL_QUERY_LENGTH)
    timezone_name: str = Field(default=DEFAULT_SEARCH_TIMEZONE, max_length=80)
    reference_time: datetime | None = None
    language: Literal["en", "sw"] | None = None

    @field_validator("timezone_name")
    @classmethod
    def _validate_tz(cls, v: str) -> str:
        cleaned = (v or DEFAULT_SEARCH_TIMEZONE).strip() or DEFAULT_SEARCH_TIMEZONE
        try:
            ZoneInfo(cleaned)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Unsupported IANA timezone '{cleaned}'.") from exc
        return cleaned


class ParserAmbiguity(BaseModel):
    field: str
    term: str
    message: str
    candidates: list[dict[str, str]] = Field(default_factory=list)


class ParsedQueryProposal(BaseModel):
    """Transparent, validated result of parsing natural-language user input."""

    raw_query: str
    parser_provider: str = "deterministic_v1"
    intent: Literal["search_events", "clarification_required", "unsupported_request"]
    ready_to_execute: bool
    filters: SearchFilterSpec
    interpretation: str
    matched_clauses: list[str] = Field(default_factory=list)
    unresolved_terms: list[str] = Field(default_factory=list)
    ambiguities: list[ParserAmbiguity] = Field(default_factory=list)
    unsupported_concepts: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class CsvExportRequest(BaseModel):
    """Typed request payload for POST /api/search/export.csv."""

    model_config = ConfigDict(extra="forbid")

    filters: SearchFilterSpec = Field(default_factory=SearchFilterSpec)
    sort: SearchSortOrder = SearchSortOrder.NEWEST_FIRST
    max_rows: int = Field(default=500, ge=1, le=MAX_CSV_EXPORT_ROWS)
