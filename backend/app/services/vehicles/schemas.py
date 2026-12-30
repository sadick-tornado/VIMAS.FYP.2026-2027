"""Typed Pydantic schemas for F11 Vehicle Intelligence & ANPR endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

VEHICLE_PRIVACY_DISCLAIMER = (
    "A recognized registration plate is a model-proposed visual observation and is not proof "
    "of a vehicle owner's identity. Human verification is required before operational action."
)

EXPERIMENTAL_MAKE_MODEL_NOTICE = (
    "Vehicle make and model predictions come from VehicleDINO (CompCars-trained) and are "
    "experimental until validated on local Tanzanian vehicle imagery."
)

WATCHLIST_CATEGORIES = ("AUTHORIZED", "VISITOR", "ATTENTION_ALERT")
REVIEW_ACTIONS = ("CONFIRM", "CORRECT", "REJECT", "MARK_UNCERTAIN", "ADD_NOTE")
OCR_MODELS = ("cct-s-v2-global-model", "cct-xs-v2-global-model")
OPENVINO_COLORS = ("white", "gray", "yellow", "red", "green", "blue", "black")
OPENVINO_TYPES = ("car", "van", "truck", "bus")


class VehicleSightingSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plate_query: str | None = Field(default=None, max_length=40)
    plate_format_class: str | None = Field(default=None, max_length=32)
    vehicle_color: str | None = Field(default=None, max_length=32)
    vehicle_type: str | None = Field(default=None, max_length=32)
    vehicle_make: str | None = Field(default=None, max_length=64)
    vehicle_model: str | None = Field(default=None, max_length=96)
    review_status: str | None = Field(default=None, max_length=24)
    watchlist_category: str | None = Field(default=None, max_length=24)
    watchlist_only: bool = False
    site_id: str | None = Field(default=None, max_length=36)
    area_id: str | None = Field(default=None, max_length=36)
    zone_id: str | None = Field(default=None, max_length=36)
    camera_id: str | None = Field(default=None, max_length=36)
    job_id: str | None = Field(default=None, max_length=36)
    track_id: str | None = Field(default=None, max_length=36)
    from_time: datetime | None = None
    to_time: datetime | None = None
    timezone_name: str = Field(default="UTC", max_length=80)
    limit: int = Field(default=25, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=100_000)

    @field_validator(
        "plate_query",
        "plate_format_class",
        "vehicle_color",
        "vehicle_type",
        "vehicle_make",
        "vehicle_model",
        "review_status",
        "watchlist_category",
    )
    @classmethod
    def _strip_optional(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        return cleaned or None


class VehicleSightingReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["CONFIRM", "CORRECT", "REJECT", "MARK_UNCERTAIN", "ADD_NOTE"]
    verified_plate: str | None = Field(default=None, max_length=40)
    verified_color: str | None = Field(default=None, max_length=32)
    verified_type: str | None = Field(default=None, max_length=32)
    verified_make: str | None = Field(default=None, max_length=64)
    verified_model: str | None = Field(default=None, max_length=96)
    notes: str | None = Field(default=None, max_length=1000)


class PlateWatchlistCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plate: str = Field(min_length=2, max_length=40)
    category: Literal["AUTHORIZED", "VISITOR", "ATTENTION_ALERT"] = "ATTENTION_ALERT"
    label: str = Field(min_length=1, max_length=140)
    notes: str | None = Field(default=None, max_length=1000)
    site_id: str | None = Field(default=None, max_length=36)
    enabled: bool = True


class PlateWatchlistUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plate: str | None = Field(default=None, min_length=2, max_length=40)
    category: Literal["AUTHORIZED", "VISITOR", "ATTENTION_ALERT"] | None = None
    label: str | None = Field(default=None, min_length=1, max_length=140)
    notes: str | None = Field(default=None, max_length=1000)
    site_id: str | None = Field(default=None, max_length=36)
    enabled: bool | None = None


class WorkerReloadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ocr_model: Literal["cct-s-v2-global-model", "cct-xs-v2-global-model"] | None = None
    anpr_enabled: bool | None = None
    attributes_enabled: bool | None = None
    make_model_enabled: bool | None = None
    execution_provider: Literal["auto", "openvino", "cpu"] | None = None
