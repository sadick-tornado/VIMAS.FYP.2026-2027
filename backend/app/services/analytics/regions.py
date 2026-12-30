"""F05 region rule-configuration validation, serialization, and model-class taxonomy lookup."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import (
    CameraAnalyticsRegion,
    CameraInventory,
    ModelConfig,
    Site,
    SiteArea,
    SiteZone,
)
from app.services.analytics.engine import AnalyticsRuleType, RegionRuleSpec
from app.services.analytics.geometry import (
    AnchorPointPolicy,
    GeometryType,
    GeometryValidationError,
    LineDirectionPolicy,
    validate_region_geometry,
)

POLYGON_RULES = frozenset(
    {
        AnalyticsRuleType.OCCUPANCY.value,
        AnalyticsRuleType.ENTRY.value,
        AnalyticsRuleType.EXIT.value,
        AnalyticsRuleType.DWELL.value,
    }
)
LINE_RULES = frozenset({AnalyticsRuleType.LINE_CROSSING.value})
ALLOWED_SEVERITIES = frozenset({"informational", "low", "medium", "high", "critical"})

# Canonical fallback COCO / Fire-Smoke class taxonomy used only when a registered ModelConfig
# has not yet populated its cached class_names list.
DEFAULT_GENERAL_CLASSES = ("person", "bicycle", "car", "motorcycle", "bus", "truck", "backpack", "handbag")
DEFAULT_FIRE_SMOKE_CLASSES = ("fire", "smoke")


def list_supported_model_classes(db: Session) -> dict[str, Any]:
    """Read actual supported classes from registered ModelConfig rows."""
    models = db.scalars(select(ModelConfig).order_by(ModelConfig.is_active.desc(), ModelConfig.created_at.desc())).all()
    by_role: dict[str, list[str]] = {}
    all_classes: set[str] = set()
    active_models: list[dict[str, Any]] = []

    for m in models:
        names: list[str] = []
        role_key = str(getattr(m, "role", None) or "general").strip().lower() or "general"
        raw_class_names = getattr(m, "class_names", None)
        raw_meta = getattr(m, "metadata_json", None)
        if isinstance(raw_class_names, list) and raw_class_names:
            names = [str(c).strip().lower() for c in raw_class_names if str(c).strip()]
        elif isinstance(raw_meta, dict) and isinstance(raw_meta.get("class_map"), dict):
            names = [str(v).strip().lower() for v in raw_meta["class_map"].values() if str(v).strip()]
        elif role_key == "fire_smoke":
            names = list(DEFAULT_FIRE_SMOKE_CLASSES)
        else:
            names = list(DEFAULT_GENERAL_CLASSES)

        role_set = set(by_role.get(role_key, []))
        role_set.update(names)
        by_role[role_key] = sorted(role_set)
        all_classes.update(names)
        if m.is_active:
            active_models.append(
                {
                    "id": m.id,
                    "name": m.name,
                    "role": role_key,
                    "format": getattr(m, "model_format", None) or "pt",
                    "class_count": len(names),
                    "classes": names,
                }
            )

    if not all_classes:
        all_classes.update(DEFAULT_GENERAL_CLASSES)
        all_classes.update(DEFAULT_FIRE_SMOKE_CLASSES)

    return {
        "classes": sorted(all_classes),
        "by_role": by_role,
        "active_models": active_models,
        "supported_rule_types": {
            GeometryType.POLYGON.value: sorted(POLYGON_RULES),
            GeometryType.LINE.value: sorted(LINE_RULES),
        },
        "line_direction_policies": [e.value for e in LineDirectionPolicy],
        "anchor_policies": [e.value for e in AnchorPointPolicy],
        "severities": sorted(ALLOWED_SEVERITIES),
    }


def validate_rule_config(
    geometry_type: GeometryType | str,
    raw_config: dict[str, Any] | None,
) -> dict[str, Any]:
    """Validate and normalize bounded F05 analytics rule configuration."""
    gtype = GeometryType(str(geometry_type).upper())
    cfg = dict(raw_config or {})

    allowed_rules = POLYGON_RULES if gtype == GeometryType.POLYGON else LINE_RULES
    raw_rules = cfg.get("enabled_rules")
    if raw_rules is None:
        enabled_rules = (
            ["occupancy", "entry", "exit"] if gtype == GeometryType.POLYGON else ["line_crossing"]
        )
    else:
        if not isinstance(raw_rules, list) or not raw_rules:
            raise GeometryValidationError("enabled_rules must be a non-empty list of supported rule types.")
        enabled_rules = []
        for r in raw_rules:
            rv = str(r).strip().lower()
            if rv not in allowed_rules:
                raise GeometryValidationError(
                    f"Rule '{rv}' is not supported for {gtype.value} regions (allowed: {sorted(allowed_rules)})."
                )
            if rv not in enabled_rules:
                enabled_rules.append(rv)

    raw_classes = cfg.get("eligible_classes") or []
    if not isinstance(raw_classes, list) or len(raw_classes) > 100:
        raise GeometryValidationError("eligible_classes must be a list of at most 100 class names.")
    eligible_classes = sorted({str(c).strip().lower() for c in raw_classes if str(c).strip()})

    line_dir = LineDirectionPolicy(str(cfg.get("line_direction") or LineDirectionPolicy.BOTH.value).upper())
    anchor = AnchorPointPolicy(str(cfg.get("anchor_policy") or AnchorPointPolicy.BOTTOM_CENTER.value).lower())

    dwell_s = float(cfg.get("dwell_threshold_seconds", 10.0))
    if not (1.0 <= dwell_s <= 86400.0):
        raise GeometryValidationError("dwell_threshold_seconds must be between 1 and 86400 seconds.")

    occ_thr = cfg.get("occupancy_threshold")
    if occ_thr is not None:
        occ_thr = int(occ_thr)
        if not (1 <= occ_thr <= 500):
            raise GeometryValidationError("occupancy_threshold must be an integer between 1 and 500.")

    min_conf = float(cfg.get("min_confidence", 0.25))
    if not (0.0 <= min_conf <= 1.0):
        raise GeometryValidationError("min_confidence must be between 0.0 and 1.0.")

    cooldown_s = float(cfg.get("cooldown_seconds", 5.0))
    if not (0.0 <= cooldown_s <= 3600.0):
        raise GeometryValidationError("cooldown_seconds must be between 0 and 3600 seconds.")

    debounce_n = int(cfg.get("debounce_observations", 2))
    if not (1 <= debounce_n <= 15):
        raise GeometryValidationError("debounce_observations must be between 1 and 15.")

    max_gap_s = float(cfg.get("max_continuity_gap_seconds", 5.0))
    if not (0.5 <= max_gap_s <= 120.0):
        raise GeometryValidationError("max_continuity_gap_seconds must be between 0.5 and 120 seconds.")

    stale_s = float(cfg.get("stale_timeout_seconds", 10.0))
    if not (1.0 <= stale_s <= 300.0):
        raise GeometryValidationError("stale_timeout_seconds must be between 1 and 300 seconds.")

    dead_band = float(cfg.get("line_dead_band", 0.005))
    if not (0.0 <= dead_band <= 0.1):
        raise GeometryValidationError("line_dead_band must be between 0.0 and 0.1 normalized units.")

    severity = str(cfg.get("severity") or "medium").strip().lower()
    if severity not in ALLOWED_SEVERITIES:
        raise GeometryValidationError(f"Unsupported severity '{severity}'.")

    return {
        "enabled_rules": enabled_rules,
        "eligible_classes": eligible_classes,
        "line_direction": line_dir.value,
        "anchor_policy": anchor.value,
        "dwell_threshold_seconds": round(dwell_s, 2),
        "occupancy_threshold": occ_thr,
        "min_confidence": round(min_conf, 4),
        "cooldown_seconds": round(cooldown_s, 2),
        "debounce_observations": debounce_n,
        "max_continuity_gap_seconds": round(max_gap_s, 2),
        "stale_timeout_seconds": round(stale_s, 2),
        "line_dead_band": round(dead_band, 5),
        "severity": severity,
    }


def region_to_rule_spec(region: CameraAnalyticsRegion) -> RegionRuleSpec:
    geom = region.geometry_json or {}
    cfg = region.rule_config_json or {}
    pts = tuple((float(p[0]), float(p[1])) for p in (geom.get("points") or []))
    return RegionRuleSpec(
        region_id=region.id,
        region_name=region.name,
        camera_inventory_id=region.camera_inventory_id,
        site_id=region.site_id,
        area_id=region.area_id,
        site_zone_id=region.site_zone_id,
        geometry_type=GeometryType(region.geometry_type),
        points=pts,
        config_version=int(region.config_version),
        enabled=bool(region.enabled and region.status == "ACTIVE"),
        enabled_rules=frozenset(cfg.get("enabled_rules") or []),
        eligible_classes=frozenset(str(c).lower() for c in (cfg.get("eligible_classes") or [])),
        line_direction=LineDirectionPolicy(cfg.get("line_direction") or LineDirectionPolicy.BOTH.value),
        dwell_threshold_seconds=float(cfg.get("dwell_threshold_seconds", 10.0)),
        occupancy_threshold=cfg.get("occupancy_threshold"),
        min_confidence=float(cfg.get("min_confidence", 0.25)),
        cooldown_seconds=float(cfg.get("cooldown_seconds", 5.0)),
        debounce_observations=int(cfg.get("debounce_observations", 2)),
        max_continuity_gap_seconds=float(cfg.get("max_continuity_gap_seconds", 5.0)),
        stale_timeout_seconds=float(cfg.get("stale_timeout_seconds", 10.0)),
        line_dead_band=float(cfg.get("line_dead_band", 0.005)),
        anchor_policy=AnchorPointPolicy(cfg.get("anchor_policy") or AnchorPointPolicy.BOTTOM_CENTER.value),
        severity=str(cfg.get("severity") or "medium"),
        side_a_label=str(geom.get("side_a_label") or "Side A"),
        side_b_label=str(geom.get("side_b_label") or "Side B"),
    )


def validate_region_f01_links(
    db: Session,
    *,
    camera_inventory_id: str,
    area_id: str | None = None,
    site_zone_id: str | None = None,
) -> tuple[CameraInventory, str, str | None, str | None]:
    """Validate F01 CameraInventory + optional SiteArea/SiteZone cross-site integrity."""
    cam = db.get(CameraInventory, camera_inventory_id)
    if cam is None:
        raise LookupError("Camera inventory record not found.")
    if cam.status != "ACTIVE":
        raise ValueError("Cannot attach analytics regions to an archived camera inventory record.")

    eff_site_id = cam.site_id
    eff_area_id = area_id if area_id is not None else cam.area_id
    eff_zone_id = site_zone_id if site_zone_id is not None else cam.zone_id

    if eff_area_id:
        area = db.get(SiteArea, eff_area_id)
        if area is None:
            raise LookupError("Site area not found.")
        if area.site_id != eff_site_id:
            raise ValueError("Cross-site mismatch: site area belongs to a different site than the camera.")

    if eff_zone_id:
        zone = db.get(SiteZone, eff_zone_id)
        if zone is None:
            raise LookupError("Site zone not found.")
        if zone.site_id != eff_site_id:
            raise ValueError("Cross-site mismatch: site zone belongs to a different site than the camera.")
        if eff_area_id and zone.area_id and zone.area_id != eff_area_id:
            raise ValueError("Area mismatch: site zone belongs to a different area than selected.")

    return cam, eff_site_id, eff_area_id, eff_zone_id


def serialize_region(
    region: CameraAnalyticsRegion,
    *,
    cameras_by_id: dict[str, CameraInventory] | None = None,
    sites_by_id: dict[str, Site] | None = None,
    areas_by_id: dict[str, SiteArea] | None = None,
    zones_by_id: dict[str, SiteZone] | None = None,
) -> dict[str, Any]:
    cam = cameras_by_id.get(region.camera_inventory_id) if cameras_by_id else None
    site = sites_by_id.get(region.site_id) if sites_by_id else None
    area = areas_by_id.get(region.area_id) if (areas_by_id and region.area_id) else None
    zone = zones_by_id.get(region.site_zone_id) if (zones_by_id and region.site_zone_id) else None
    return {
        "id": region.id,
        "camera_inventory_id": region.camera_inventory_id,
        "camera_code": cam.code if cam else None,
        "camera_name": cam.name if cam else None,
        "site_id": region.site_id,
        "site_name": site.name if site else None,
        "area_id": region.area_id,
        "area_name": area.name if area else None,
        "site_zone_id": region.site_zone_id,
        "site_zone_name": zone.name if zone else None,
        "name": region.name,
        "description": region.description,
        "geometry_type": region.geometry_type,
        "geometry_schema_version": region.geometry_schema_version,
        "geometry": dict(region.geometry_json or {}),
        "rule_config": dict(region.rule_config_json or {}),
        "config_version": region.config_version,
        "enabled": region.enabled,
        "status": region.status,
        "archived_at": region.archived_at.isoformat() if region.archived_at else None,
        "created_at": region.created_at.isoformat() if region.created_at else None,
        "updated_at": region.updated_at.isoformat() if region.updated_at else None,
    }
