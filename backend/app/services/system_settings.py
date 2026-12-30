"""Typed system settings schemas, persistence, runtime resolvers, and UI schema metadata (VIMAS-AUD-FNC-003).

Every persisted group in ``app_settings`` (``site``, ``inference``, ``recording``, ``appearance``,
``vehicle_intelligence``) is strictly validated with Pydantic (``extra="forbid"``) and wired into
real runtime consumers across F06 Search, F07 Reports, Live Monitoring, Video Analysis, Security Log
Retention, and Vehicle Intelligence.
"""

from __future__ import annotations

from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from app.core.ai_containment import (
    VEHICLEDINO_DISABLED_NOTICE,
    assert_vehicledino_allowed_if_requested,
    is_vehicledino_allowed,
    resolve_effective_make_model_enabled,
)
from app.core.config import settings
from app.database.models import AppSetting, AuditLog

VALID_THEME_IDS: tuple[str, ...] = (
    # Light themes (14)
    "iris-silk",
    "arctic-glacier",
    "emerald-mist",
    "peach-sunrise",
    "rose-quartz",
    "golden-sand",
    "nordic-slate",
    "botanical-citrus",
    "ocean-breeze",
    "mint-sorbet",
    "apricot-bloom",
    "lilac-cloud",
    "pearl-ivory",
    "sky-horizon",
    # Dark themes (14)
    "midnight-aurora",
    "obsidian-cyber",
    "emerald-abyss",
    "volcanic-ember",
    "royal-amethyst",
    "crimson-noir",
    "solar-dusk",
    "deep-ocean",
    "copper-espresso",
    "cyber-magenta",
    "forest-moss",
    "arctic-night",
    "velvet-plum",
    "titanium-steel",
)
VALID_THEME_ID_SET = frozenset(VALID_THEME_IDS)

COMMON_TIMEZONES: tuple[str, ...] = (
    "Africa/Dar_es_Salaam",
    "Africa/Nairobi",
    "Africa/Kampala",
    "Africa/Kigali",
    "Africa/Johannesburg",
    "Africa/Lagos",
    "Africa/Cairo",
    "UTC",
    "Europe/London",
    "Europe/Berlin",
    "America/New_York",
    "Asia/Dubai",
)

EDITABLE_SETTING_SECTIONS: tuple[str, ...] = (
    "site",
    "inference",
    "recording",
    "appearance",
    "vehicle_intelligence",
)

DEFAULT_SITE_TIMEZONE = "Africa/Dar_es_Salaam"
DEFAULT_LOG_RETENTION_DAYS = 90


def _validate_iana_timezone(value: str) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        raise ValueError("Timezone must be a non-empty IANA timezone identifier.")
    try:
        ZoneInfo(cleaned)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Unsupported IANA timezone '{cleaned}'.") from exc
    return cleaned


def _validate_theme_id(value: str) -> str:
    cleaned = (value or "").strip()
    if cleaned not in VALID_THEME_ID_SET:
        raise ValueError(
            f"Unsupported theme '{cleaned}'. Choose one of the {len(VALID_THEME_IDS)} supported VIMAS themes."
        )
    return cleaned


# ---------------------------------------------------------------------------
# Full Canonical Section Models (Validated State)
# ---------------------------------------------------------------------------


class SiteSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(default=settings.app_name, min_length=1, max_length=120)
    default_timezone: str = Field(default=DEFAULT_SITE_TIMEZONE, max_length=80)

    @field_validator("name")
    @classmethod
    def _clean_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Site display name cannot be blank.")
        return cleaned

    @field_validator("default_timezone")
    @classmethod
    def _check_tz(cls, v: str) -> str:
        return _validate_iana_timezone(v)


class InferenceSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confidence_threshold: float = Field(default=0.35, ge=0.05, le=0.99)
    frame_interval: float = Field(default=1.0, ge=0.1, le=30.0)
    fire_smoke_enabled: bool = True
    fire_smoke_interval: float = Field(default=2.0, ge=0.2, le=60.0)
    analysis_default_sampling_fps: float = Field(default=2.0, ge=0.1, le=30.0)


class RecordingSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pre_event_seconds: int = Field(default=5, ge=1, le=60)
    post_event_seconds: int = Field(default=8, ge=1, le=120)
    retention_days: int = Field(default=DEFAULT_LOG_RETENTION_DAYS, ge=1, le=3650)


class AppearanceSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    default_locale: Literal["en", "sw"] = "en"
    default_theme_id: str = Field(default="iris-silk", max_length=64)

    @field_validator("default_theme_id")
    @classmethod
    def _check_theme(cls, v: str) -> str:
        return _validate_theme_id(v)


class VehicleIntelligenceSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    anpr_enabled: bool = True
    ocr_model: Literal["cct-s-v2-global-model", "cct-xs-v2-global-model"] = "cct-s-v2-global-model"
    attributes_enabled: bool = True
    make_model_enabled: bool = False
    execution_provider: Literal["auto", "cpu", "cuda", "openvino"] = "auto"
    min_crop_width: int = Field(default=72, ge=32, le=400)
    retention_days: int = Field(default=90, ge=7, le=365)


# ---------------------------------------------------------------------------
# Partial Update Patch Models (extra="forbid" — rejects unknown keys cleanly)
# ---------------------------------------------------------------------------


class SiteSettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    default_timezone: str | None = Field(default=None, max_length=80)

    @field_validator("name")
    @classmethod
    def _clean_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Site display name cannot be blank.")
        return cleaned

    @field_validator("default_timezone")
    @classmethod
    def _check_tz(cls, v: str | None) -> str | None:
        return None if v is None else _validate_iana_timezone(v)


class InferenceSettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confidence_threshold: float | None = Field(default=None, ge=0.05, le=0.99)
    frame_interval: float | None = Field(default=None, ge=0.1, le=30.0)
    fire_smoke_enabled: bool | None = None
    fire_smoke_interval: float | None = Field(default=None, ge=0.2, le=60.0)
    analysis_default_sampling_fps: float | None = Field(default=None, ge=0.1, le=30.0)


class RecordingSettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pre_event_seconds: int | None = Field(default=None, ge=1, le=60)
    post_event_seconds: int | None = Field(default=None, ge=1, le=120)
    retention_days: int | None = Field(default=None, ge=1, le=3650)


class AppearanceSettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    default_locale: Literal["en", "sw"] | None = None
    default_theme_id: str | None = Field(default=None, max_length=64)

    @field_validator("default_theme_id")
    @classmethod
    def _check_theme(cls, v: str | None) -> str | None:
        return None if v is None else _validate_theme_id(v)


class VehicleIntelligenceSettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    anpr_enabled: bool | None = None
    ocr_model: Literal["cct-s-v2-global-model", "cct-xs-v2-global-model"] | None = None
    attributes_enabled: bool | None = None
    make_model_enabled: bool | None = None
    execution_provider: Literal["auto", "cpu", "cuda", "openvino"] | None = None
    min_crop_width: int | None = Field(default=None, ge=32, le=400)
    retention_days: int | None = Field(default=None, ge=7, le=365)


class SystemSettingsUpdate(BaseModel):
    """Typed partial-update request schema for ``PUT /api/settings``."""

    model_config = ConfigDict(extra="forbid")

    site: SiteSettingsPatch | None = None
    inference: InferenceSettingsPatch | None = None
    recording: RecordingSettingsPatch | None = None
    appearance: AppearanceSettingsPatch | None = None
    vehicle_intelligence: VehicleIntelligenceSettingsPatch | None = None


# ---------------------------------------------------------------------------
# Defaults & Runtime Resolvers
# ---------------------------------------------------------------------------


def _default_site_settings() -> SiteSettings:
    return SiteSettings(
        name=(settings.app_name or "VIMAS").strip() or "VIMAS",
        default_timezone=DEFAULT_SITE_TIMEZONE,
    )


def _default_inference_settings() -> InferenceSettings:
    return InferenceSettings(
        confidence_threshold=max(0.05, min(0.99, float(settings.confidence_threshold))),
        frame_interval=max(0.1, min(30.0, float(settings.frame_interval))),
        fire_smoke_enabled=bool(settings.fire_smoke_enabled),
        fire_smoke_interval=max(0.2, min(60.0, float(settings.fire_smoke_interval))),
        analysis_default_sampling_fps=max(0.1, min(30.0, float(settings.analysis_default_sampling_fps))),
    )


def _default_recording_settings() -> RecordingSettings:
    return RecordingSettings(
        pre_event_seconds=max(1, min(60, int(settings.pre_event_seconds))),
        post_event_seconds=max(1, min(120, int(settings.post_event_seconds))),
        retention_days=max(1, min(3650, DEFAULT_LOG_RETENTION_DAYS)),
    )


def _default_appearance_settings() -> AppearanceSettings:
    return AppearanceSettings(default_locale="en", default_theme_id="iris-silk")


def _default_vehicle_intelligence_settings() -> VehicleIntelligenceSettings:
    ocr = (
        settings.vehicle_ocr_model
        if settings.vehicle_ocr_model in {"cct-s-v2-global-model", "cct-xs-v2-global-model"}
        else "cct-s-v2-global-model"
    )
    provider = (
        settings.vehicle_execution_provider
        if settings.vehicle_execution_provider in {"auto", "cpu", "cuda", "openvino"}
        else "auto"
    )
    return VehicleIntelligenceSettings(
        enabled=bool(settings.vehicle_intelligence_enabled),
        anpr_enabled=bool(settings.vehicle_anpr_enabled),
        ocr_model=ocr,  # type: ignore[arg-type]
        attributes_enabled=bool(settings.vehicle_attributes_enabled),
        make_model_enabled=resolve_effective_make_model_enabled(settings.vehicle_make_model_enabled),
        execution_provider=provider,  # type: ignore[arg-type]
        min_crop_width=max(32, min(400, int(settings.vehicle_min_crop_width))),
        retention_days=max(7, min(365, int(settings.vehicle_retention_days))),
    )


def _merge_section(raw_db_val: Any, default_model: BaseModel, model_cls: type[BaseModel]) -> Any:
    base = default_model.model_dump()
    if isinstance(raw_db_val, dict):
        # Merge only known keys so legacy/corrupt keys never break reads
        known_fields = set(model_cls.model_fields.keys())
        for k, v in raw_db_val.items():
            if k in known_fields and v is not None:
                base[k] = v
    try:
        return model_cls.model_validate(base)
    except Exception:
        return default_model


def resolve_site_settings(db: Session) -> SiteSettings:
    row = db.get(AppSetting, "site")
    return _merge_section(row.value if row else None, _default_site_settings(), SiteSettings)


def resolve_default_timezone(db: Session) -> str:
    return resolve_site_settings(db).default_timezone


def resolve_inference_settings(db: Session) -> InferenceSettings:
    row = db.get(AppSetting, "inference")
    return _merge_section(row.value if row else None, _default_inference_settings(), InferenceSettings)


def resolve_recording_settings(db: Session) -> RecordingSettings:
    row = db.get(AppSetting, "recording")
    return _merge_section(row.value if row else None, _default_recording_settings(), RecordingSettings)


def resolve_log_retention_days(db: Session) -> int:
    return resolve_recording_settings(db).retention_days


def resolve_appearance_settings(db: Session) -> AppearanceSettings:
    row = db.get(AppSetting, "appearance")
    return _merge_section(row.value if row else None, _default_appearance_settings(), AppearanceSettings)


def resolve_default_locale(db: Session) -> str:
    return resolve_appearance_settings(db).default_locale


def resolve_vehicle_intelligence_settings(db: Session) -> VehicleIntelligenceSettings:
    row = db.get(AppSetting, "vehicle_intelligence")
    merged: VehicleIntelligenceSettings = _merge_section(
        row.value if row else None,
        _default_vehicle_intelligence_settings(),
        VehicleIntelligenceSettings,
    )
    eff_mm = resolve_effective_make_model_enabled(merged.make_model_enabled)
    if eff_mm != merged.make_model_enabled:
        merged = merged.model_copy(update={"make_model_enabled": eff_mm})
    return merged


def get_public_preferences(db: Session) -> dict[str, Any]:
    """Return non-sensitive org-wide defaults safe for any authenticated user."""
    site = resolve_site_settings(db)
    appearance = resolve_appearance_settings(db)
    return {
        "site": site.model_dump(),
        "appearance": appearance.model_dump(),
    }


def build_settings_schema_metadata(
    site: SiteSettings,
    inference: InferenceSettings,
    recording: RecordingSettings,
    appearance: AppearanceSettings,
    vehicle_intelligence: VehicleIntelligenceSettings,
) -> list[dict[str, Any]]:
    """Return structured UI field descriptors for all 5 validated setting sections."""
    dino_allowed = is_vehicledino_allowed()
    tz_options = list(COMMON_TIMEZONES)
    if site.default_timezone not in tz_options:
        tz_options.insert(0, site.default_timezone)

    return [
        # --- Site & Timezone ---
        {
            "section": "site",
            "section_label": "Site & Timezone",
            "key": "name",
            "label": "Installation Name",
            "type": "string",
            "value": site.name,
            "description": "Organization or deployment display name used across VIMAS preferences.",
            "requires_restart": False,
            "runtime_consumer": "GET /api/system/preferences",
        },
        {
            "section": "site",
            "section_label": "Site & Timezone",
            "key": "default_timezone",
            "label": "Default IANA Timezone",
            "type": "select",
            "value": site.default_timezone,
            "options": tz_options,
            "allow_custom": True,
            "description": "Default timezone applied to F06 event search and F07 operational reports when callers omit timezone_name.",
            "requires_restart": False,
            "runtime_consumer": "F06 Search (/api/search/*) & F07 Reports (/api/reports/*)",
        },
        # --- AI Inference ---
        {
            "section": "inference",
            "section_label": "AI Inference",
            "key": "confidence_threshold",
            "label": "Default Confidence Threshold",
            "type": "number",
            "value": inference.confidence_threshold,
            "min": 0.05,
            "max": 0.99,
            "step": 0.05,
            "description": "Fallback detection confidence threshold (0.05–0.99) when a model does not specify an override.",
            "requires_restart": False,
            "runtime_consumer": "Live Monitoring & Fire/Smoke Detector",
        },
        {
            "section": "inference",
            "section_label": "AI Inference",
            "key": "frame_interval",
            "label": "Live Frame Interval (seconds)",
            "type": "number",
            "value": inference.frame_interval,
            "min": 0.1,
            "max": 30.0,
            "step": 0.1,
            "description": "Target delay in seconds between live-camera inference ticks.",
            "requires_restart": False,
            "runtime_consumer": "MonitoringService live loop & clip FPS",
        },
        {
            "section": "inference",
            "section_label": "AI Inference",
            "key": "fire_smoke_enabled",
            "label": "Enable Fire & Smoke Model on Live Streams",
            "type": "boolean",
            "value": inference.fire_smoke_enabled,
            "description": "Run the active Fire & Smoke ONNX model alongside general detection during default live monitoring.",
            "requires_restart": False,
            "runtime_consumer": "MonitoringService detector loader & live loop",
        },
        {
            "section": "inference",
            "section_label": "AI Inference",
            "key": "fire_smoke_interval",
            "label": "Fire & Smoke Cadence (seconds)",
            "type": "number",
            "value": inference.fire_smoke_interval,
            "min": 0.2,
            "max": 60.0,
            "step": 0.2,
            "description": "Minimum interval between live Fire & Smoke inferences when paired with general detection.",
            "requires_restart": False,
            "runtime_consumer": "MonitoringService live loop",
        },
        {
            "section": "inference",
            "section_label": "AI Inference",
            "key": "analysis_default_sampling_fps",
            "label": "Default Video Analysis Sampling FPS",
            "type": "number",
            "value": inference.analysis_default_sampling_fps,
            "min": 0.1,
            "max": 30.0,
            "step": 0.5,
            "description": "Default frame sampling rate for new recorded video analysis jobs when sampling_fps is omitted.",
            "requires_restart": False,
            "runtime_consumer": "GET /api/analysis/config & POST /api/analysis*",
        },
        # --- Recording & Retention ---
        {
            "section": "recording",
            "section_label": "Recording & Retention",
            "key": "pre_event_seconds",
            "label": "Pre-Event Buffer (seconds)",
            "type": "integer",
            "value": recording.pre_event_seconds,
            "min": 1,
            "max": 60,
            "step": 1,
            "description": "Rolling pre-event ring buffer duration included at the start of recorded alert clips.",
            "requires_restart": False,
            "runtime_consumer": "MonitoringService clip ring buffer",
        },
        {
            "section": "recording",
            "section_label": "Recording & Retention",
            "key": "post_event_seconds",
            "label": "Post-Event Recording Tail (seconds)",
            "type": "integer",
            "value": recording.post_event_seconds,
            "min": 1,
            "max": 120,
            "step": 1,
            "description": "Additional recording duration captured after a live alert triggers.",
            "requires_restart": False,
            "runtime_consumer": "MonitoringService clip writer",
        },
        {
            "section": "recording",
            "section_label": "Recording & Retention",
            "key": "retention_days",
            "label": "Security & System Log Retention (days)",
            "type": "integer",
            "value": recording.retention_days,
            "min": 1,
            "max": 3650,
            "step": 1,
            "description": "Number of days to retain audit logs, system logs, and expired auth history before pruning.",
            "requires_restart": False,
            "runtime_consumer": "security_logs.prune_expired_security_logs & GET /api/security/logs",
        },
        # --- Appearance & Defaults ---
        {
            "section": "appearance",
            "section_label": "Appearance & Defaults",
            "key": "default_locale",
            "label": "Default Workspace Language",
            "type": "select",
            "value": appearance.default_locale,
            "options": ["en", "sw"],
            "option_labels": {"en": "English (EN)", "sw": "Kiswahili (SW)"},
            "description": "Default UI language for new browsers and fallback language for F06 natural-language search.",
            "requires_restart": False,
            "runtime_consumer": "F06 Search language fallback & frontend bootstrap",
        },
        {
            "section": "appearance",
            "section_label": "Appearance & Defaults",
            "key": "default_theme_id",
            "label": "Default Workspace Theme",
            "type": "select",
            "value": appearance.default_theme_id,
            "options": list(VALID_THEME_IDS),
            "description": "Default linear-gradient theme applied to sessions without a local browser preference.",
            "requires_restart": False,
            "runtime_consumer": "GET /api/system/preferences & App workspace bootstrap",
        },
        # --- Vehicle Intelligence & ANPR ---
        {
            "section": "vehicle_intelligence",
            "section_label": "Vehicle Intelligence & ANPR",
            "key": "enabled",
            "label": "Enable Vehicle Intelligence Pipeline",
            "type": "boolean",
            "value": vehicle_intelligence.enabled,
            "description": "Master switch for running ANPR and vehicle attribute extraction on detected vehicles.",
            "requires_restart": False,
            "runtime_consumer": "Live Monitoring & Recorded Video Analysis",
        },
        {
            "section": "vehicle_intelligence",
            "section_label": "Vehicle Intelligence & ANPR",
            "key": "anpr_enabled",
            "label": "Enable FastALPR Plate Detection & OCR",
            "type": "boolean",
            "value": vehicle_intelligence.anpr_enabled,
            "description": "Run FastALPR license-plate detection and OCR (UNVALIDATED_PROTOTYPE; human review required).",
            "requires_restart": False,
            "runtime_consumer": "F11 Vehicle Intelligence worker",
        },
        {
            "section": "vehicle_intelligence",
            "section_label": "Vehicle Intelligence & ANPR",
            "key": "ocr_model",
            "label": "FastPlateOCR Model",
            "type": "select",
            "value": vehicle_intelligence.ocr_model,
            "options": ["cct-s-v2-global-model", "cct-xs-v2-global-model"],
            "description": "OCR backbone used for license-plate transcription.",
            "requires_restart": False,
            "runtime_consumer": "F11 Vehicle Intelligence worker",
        },
        {
            "section": "vehicle_intelligence",
            "section_label": "Vehicle Intelligence & ANPR",
            "key": "attributes_enabled",
            "label": "Enable Colour & Body-Type Attributes",
            "type": "boolean",
            "value": vehicle_intelligence.attributes_enabled,
            "description": "Run OpenVINO vehicle colour and body-type classifier (~4ms/crop on CPU).",
            "requires_restart": False,
            "runtime_consumer": "F11 Vehicle Intelligence worker",
        },
        {
            "section": "vehicle_intelligence",
            "section_label": "Vehicle Intelligence & ANPR",
            "key": "make_model_enabled",
            "label": "Enable VehicleDINO Make & Model (Experimental)",
            "type": "boolean",
            "value": vehicle_intelligence.make_model_enabled,
            "disabled": not dino_allowed,
            "disabled_reason": None if dino_allowed else VEHICLEDINO_DISABLED_NOTICE,
            "description": "Hard-gated OFF by Phase 0 containment (ENABLE_EXPERIMENTAL_VEHICLEDINO=false).",
            "requires_restart": False,
            "runtime_consumer": "F11 Vehicle Intelligence worker (Phase 0 gated)",
        },
        {
            "section": "vehicle_intelligence",
            "section_label": "Vehicle Intelligence & ANPR",
            "key": "execution_provider",
            "label": "Execution Provider",
            "type": "select",
            "value": vehicle_intelligence.execution_provider,
            "options": ["auto", "cpu", "cuda", "openvino"],
            "description": "ONNX Runtime execution provider requested by the isolated Vehicle AI worker.",
            "requires_restart": False,
            "runtime_consumer": "F11 Vehicle Intelligence worker",
        },
        {
            "section": "vehicle_intelligence",
            "section_label": "Vehicle Intelligence & ANPR",
            "key": "min_crop_width",
            "label": "Minimum Vehicle Crop Width (px)",
            "type": "integer",
            "value": vehicle_intelligence.min_crop_width,
            "min": 32,
            "max": 400,
            "step": 4,
            "description": "Skip ANPR/attribute inference on distant vehicle crops narrower than this threshold.",
            "requires_restart": False,
            "runtime_consumer": "F11 Vehicle Intelligence worker",
        },
        {
            "section": "vehicle_intelligence",
            "section_label": "Vehicle Intelligence & ANPR",
            "key": "retention_days",
            "label": "Vehicle Sightings Retention (days)",
            "type": "integer",
            "value": vehicle_intelligence.retention_days,
            "min": 7,
            "max": 365,
            "step": 1,
            "description": "Automatic expiration window for stored VehicleSighting rows and plate/vehicle crops.",
            "requires_restart": False,
            "runtime_consumer": "security_logs.prune_expired_vehicle_sightings",
        },
    ]


def get_effective_system_settings(db: Session) -> dict[str, Any]:
    """Return all 5 validated setting groups, read-only extra policies, and UI field metadata."""
    all_rows = {row.key: row.value for row in db.query(AppSetting).all()}

    site = _merge_section(all_rows.get("site"), _default_site_settings(), SiteSettings)
    inference = _merge_section(all_rows.get("inference"), _default_inference_settings(), InferenceSettings)
    recording = _merge_section(all_rows.get("recording"), _default_recording_settings(), RecordingSettings)
    appearance = _merge_section(all_rows.get("appearance"), _default_appearance_settings(), AppearanceSettings)
    vi: VehicleIntelligenceSettings = _merge_section(
        all_rows.get("vehicle_intelligence"),
        _default_vehicle_intelligence_settings(),
        VehicleIntelligenceSettings,
    )
    eff_mm = resolve_effective_make_model_enabled(vi.make_model_enabled)
    if eff_mm != vi.make_model_enabled:
        vi = vi.model_copy(update={"make_model_enabled": eff_mm})

    result: dict[str, Any] = {
        "site": site.model_dump(),
        "inference": inference.model_dump(),
        "recording": recording.model_dump(),
        "appearance": appearance.model_dump(),
        "vehicle_intelligence": vi.model_dump(),
        "schema": build_settings_schema_metadata(site, inference, recording, appearance, vi),
    }

    # Preserve visibility of read-only domain policies (e.g. F09 health_monitoring_policy)
    extra_policies = {
        k: v for k, v in all_rows.items() if k not in EDITABLE_SETTING_SECTIONS
    }
    if extra_policies:
        result["extra_policies"] = extra_policies
        for k, v in extra_policies.items():
            if k not in result:
                result[k] = v

    return result


def update_system_settings(
    db: Session,
    payload: SystemSettingsUpdate,
    *,
    actor_user_id: str | None = None,
) -> dict[str, Any]:
    """Merge, validate, persist, audit, and propagate updates for any subset of the 5 setting groups."""
    updated_sections: list[str] = []

    if payload.vehicle_intelligence is not None:
        vi_patch = payload.vehicle_intelligence.model_dump(exclude_none=True)
        if "make_model_enabled" in vi_patch:
            assert_vehicledino_allowed_if_requested(bool(vi_patch["make_model_enabled"]))
            vi_patch["make_model_enabled"] = resolve_effective_make_model_enabled(
                bool(vi_patch["make_model_enabled"])
            )
        current_vi = resolve_vehicle_intelligence_settings(db)
        merged_vi = VehicleIntelligenceSettings.model_validate({**current_vi.model_dump(), **vi_patch})
        _upsert_app_setting(db, "vehicle_intelligence", merged_vi.model_dump())
        updated_sections.append("vehicle_intelligence")

    if payload.site is not None:
        patch = payload.site.model_dump(exclude_none=True)
        current_site = resolve_site_settings(db)
        merged_site = SiteSettings.model_validate({**current_site.model_dump(), **patch})
        _upsert_app_setting(db, "site", merged_site.model_dump())
        updated_sections.append("site")

    if payload.inference is not None:
        patch = payload.inference.model_dump(exclude_none=True)
        current_inf = resolve_inference_settings(db)
        merged_inf = InferenceSettings.model_validate({**current_inf.model_dump(), **patch})
        _upsert_app_setting(db, "inference", merged_inf.model_dump())
        updated_sections.append("inference")

    if payload.recording is not None:
        patch = payload.recording.model_dump(exclude_none=True)
        current_rec = resolve_recording_settings(db)
        merged_rec = RecordingSettings.model_validate({**current_rec.model_dump(), **patch})
        _upsert_app_setting(db, "recording", merged_rec.model_dump())
        updated_sections.append("recording")

    if payload.appearance is not None:
        patch = payload.appearance.model_dump(exclude_none=True)
        current_app = resolve_appearance_settings(db)
        merged_app = AppearanceSettings.model_validate({**current_app.model_dump(), **patch})
        _upsert_app_setting(db, "appearance", merged_app.model_dump())
        updated_sections.append("appearance")

    if updated_sections:
        db.add(
            AuditLog(
                user_id=actor_user_id,
                action="settings.updated",
                entity_type="app_settings",
                entity_id=",".join(updated_sections),
                details={"sections": updated_sections},
            )
        )
        db.commit()

    return get_effective_system_settings(db)


def _upsert_app_setting(db: Session, key: str, value: dict[str, Any]) -> None:
    row = db.get(AppSetting, key)
    if row is None:
        db.add(AppSetting(key=key, value=value))
    else:
        row.value = value
