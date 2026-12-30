"""F05 — Zone & Motion Intelligence API routes (/api/analytics/*).

Provides camera-relative normalized polygon/line analytics region CRUD,
geometry/rule validation, truthful live camera analytics status, batched
summaries with cross-camera overlap disclaimers, on-demand recorded job
evaluation over canonical F02 tracks, and filtered F05 analytics events.

Permissions:
- Read endpoints require an authenticated user (`current_user`).
- Mutation and evaluation endpoints require `rules.manage` (admin/operator;
  viewer remains read-only).
- Private recorded-job events and on-demand job evaluation enforce F02
  job-ownership isolation for non-admin users.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.dependencies import current_user
from app.core.permissions import require_permission
from app.core.tenancy import assert_site_access, site_scope_sql_condition
from app.database.models import (
    AuditLog,
    CameraAnalyticsRegion,
    CameraInventory,
    Event,
    Site,
    SiteArea,
    SiteZone,
    User,
    VideoAnalysisJob,
)
from app.database.session import get_db
from app.services.analytics.geometry import (
    GEOMETRY_SCHEMA_VERSION,
    GeometryType,
    GeometryValidationError,
    validate_region_geometry,
)
from app.services.observations.authorization import visible_event_condition
from app.services.analytics.regions import (
    list_supported_model_classes,
    serialize_region,
    validate_region_f01_links,
    validate_rule_config,
)
from app.services.analytics.service import (
    F05_EVENT_TYPES,
    MULTI_CAMERA_DISCLAIMER,
    evaluate_recorded_job_analytics,
    get_analytics_summary,
    get_camera_analytics_status,
    live_spatial_analytics,
)

router = APIRouter(prefix="/api/analytics", tags=["zone-motion-analytics"])

MANAGE_PERM = "rules.manage"
ACTIVE = "ACTIVE"
ARCHIVED = "ARCHIVED"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _record_audit(
    db: Session,
    *,
    user_id: str | None,
    action: str,
    entity_id: str | None,
    details: dict[str, Any] | None = None,
) -> None:
    db.add(
        AuditLog(
            user_id=user_id,
            action=action,
            entity_type="camera_analytics_region",
            entity_id=entity_id,
            details=details or {},
        )
    )


def _batch_serialize_regions(
    db: Session,
    regions: list[CameraAnalyticsRegion],
) -> list[dict[str, Any]]:
    if not regions:
        return []
    cam_ids = {r.camera_inventory_id for r in regions}
    site_ids = {r.site_id for r in regions}
    area_ids = {r.area_id for r in regions if r.area_id}
    zone_ids = {r.site_zone_id for r in regions if r.site_zone_id}

    cams = {
        c.id: c
        for c in db.scalars(select(CameraInventory).where(CameraInventory.id.in_(cam_ids))).all()
    }
    sites = {
        s.id: s
        for s in db.scalars(select(Site).where(Site.id.in_(site_ids))).all()
    }
    areas = (
        {
            a.id: a
            for a in db.scalars(select(SiteArea).where(SiteArea.id.in_(area_ids))).all()
        }
        if area_ids
        else {}
    )
    zones = (
        {
            z.id: z
            for z in db.scalars(select(SiteZone).where(SiteZone.id.in_(zone_ids))).all()
        }
        if zone_ids
        else {}
    )
    return [
        serialize_region(
            r,
            cameras_by_id=cams,
            sites_by_id=sites,
            areas_by_id=areas,
            zones_by_id=zones,
        )
        for r in regions
    ]


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------


class RegionValidateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    geometry_type: str = Field(pattern="^(POLYGON|LINE|polygon|line)$")
    geometry: dict[str, Any]
    rule_config: dict[str, Any] | None = None


class RegionCreateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    camera_inventory_id: str = Field(min_length=1, max_length=36)
    area_id: str | None = Field(default=None, max_length=36)
    site_zone_id: str | None = Field(default=None, max_length=36)
    name: str = Field(min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=1000)
    geometry_type: str = Field(pattern="^(POLYGON|LINE|polygon|line)$")
    geometry: dict[str, Any]
    rule_config: dict[str, Any] | None = None
    enabled: bool = True


class RegionUpdateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_config_version: int | None = Field(default=None, ge=1)
    area_id: str | None = Field(default=None, max_length=36)
    site_zone_id: str | None = Field(default=None, max_length=36)
    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=1000)
    geometry: dict[str, Any] | None = None
    rule_config: dict[str, Any] | None = None
    enabled: bool | None = None


class EvaluateJobInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    camera_inventory_id: str | None = Field(default=None, max_length=36)


# ---------------------------------------------------------------------------
# Metadata & validation endpoints
# ---------------------------------------------------------------------------


@router.get("/meta")
def analytics_meta(
    db: Session = Depends(get_db),
    _: User = Depends(current_user),
):
    """Return real supported model classes, rule types, policies, and geometry schema info."""
    info = list_supported_model_classes(db)
    return {
        **info,
        "geometry_schema_version": GEOMETRY_SCHEMA_VERSION,
        "f05_event_types": sorted(F05_EVENT_TYPES),
        "coordinate_frame_note": (
            "All region polygons and virtual lines use normalized [0.0, 1.0] camera-image "
            "coordinates (top-left origin). Directional movement is strictly image-relative "
            "and never calibrated to geographic compass bearings or physical speed units."
        ),
        "multi_camera_disclaimer": MULTI_CAMERA_DISCLAIMER,
    }


@router.post("/regions/validate")
def validate_region_payload(
    payload: RegionValidateInput,
    _: User = Depends(current_user),
):
    """Validate candidate polygon/line geometry and rule configuration without persisting."""
    try:
        gtype = GeometryType(payload.geometry_type.upper())
        norm_geom = validate_region_geometry(gtype, payload.geometry)
        norm_rule = validate_rule_config(gtype, payload.rule_config)
    except (GeometryValidationError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return {
        "valid": True,
        "geometry_type": gtype.value,
        "geometry_schema_version": GEOMETRY_SCHEMA_VERSION,
        "normalized_geometry": norm_geom,
        "normalized_rule_config": norm_rule,
    }


# ---------------------------------------------------------------------------
# Region CRUD & archive/restore lifecycle
# ---------------------------------------------------------------------------


@router.get("/regions")
def list_regions(
    site_id: str | None = Query(default=None),
    area_id: str | None = Query(default=None),
    zone_id: str | None = Query(default=None),
    camera_inventory_id: str | None = Query(default=None),
    geometry_type: str | None = Query(default=None),
    enabled: bool | None = Query(default=None),
    status: str = Query(default=ACTIVE),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    """List camera-relative F05 analytics regions with pagination and batched F01 context."""
    if site_id:
        assert_site_access(db, user, site_id)
    stmt = select(CameraAnalyticsRegion)
    site_cond = site_scope_sql_condition(CameraAnalyticsRegion.site_id, user, allow_null=False)
    if site_cond is not None:
        stmt = stmt.where(site_cond)
    st_upper = status.strip().upper()
    if st_upper in (ACTIVE, ARCHIVED):
        stmt = stmt.where(CameraAnalyticsRegion.status == st_upper)
    elif st_upper != "ALL":
        raise HTTPException(status_code=422, detail="status must be ACTIVE, ARCHIVED, or ALL.")

    if site_id:
        stmt = stmt.where(CameraAnalyticsRegion.site_id == site_id)
    if area_id:
        stmt = stmt.where(CameraAnalyticsRegion.area_id == area_id)
    if zone_id:
        stmt = stmt.where(CameraAnalyticsRegion.site_zone_id == zone_id)
    if camera_inventory_id:
        stmt = stmt.where(CameraAnalyticsRegion.camera_inventory_id == camera_inventory_id)
    if geometry_type:
        gt_u = geometry_type.strip().upper()
        if gt_u not in (GeometryType.POLYGON.value, GeometryType.LINE.value):
            raise HTTPException(status_code=422, detail="geometry_type must be POLYGON or LINE.")
        stmt = stmt.where(CameraAnalyticsRegion.geometry_type == gt_u)
    if enabled is not None:
        stmt = stmt.where(CameraAnalyticsRegion.enabled.is_(enabled))

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = db.scalars(
        stmt.order_by(
            CameraAnalyticsRegion.created_at.desc(),
            CameraAnalyticsRegion.id.asc(),
        )
        .limit(limit)
        .offset(offset)
    ).all()

    return {
        "items": _batch_serialize_regions(db, rows),
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/regions/{region_id}")
def get_region(
    region_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    region = db.get(CameraAnalyticsRegion, region_id)
    if region is None:
        raise HTTPException(status_code=404, detail="Analytics region not found.")
    assert_site_access(db, user, region.site_id)
    return _batch_serialize_regions(db, [region])[0]


@router.post("/regions", status_code=201)
def create_region(
    payload: RegionCreateInput,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission(MANAGE_PERM)),
):
    """Create a validated camera-relative polygon or virtual line analytics region."""
    try:
        cam, eff_site_id, eff_area_id, eff_zone_id = validate_region_f01_links(
            db,
            camera_inventory_id=payload.camera_inventory_id,
            area_id=payload.area_id,
            site_zone_id=payload.site_zone_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    assert_site_access(db, actor, eff_site_id)

    try:
        gtype = GeometryType(payload.geometry_type.upper())
        norm_geom = validate_region_geometry(gtype, payload.geometry)
        norm_rule = validate_rule_config(gtype, payload.rule_config)
    except (GeometryValidationError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    clean_name = payload.name.strip()
    if not clean_name:
        raise HTTPException(status_code=422, detail="Region name cannot be blank.")

    region = CameraAnalyticsRegion(
        camera_inventory_id=cam.id,
        site_id=eff_site_id,
        area_id=eff_area_id,
        site_zone_id=eff_zone_id,
        name=clean_name,
        description=(payload.description.strip() if payload.description else None),
        geometry_type=gtype.value,
        geometry_schema_version=GEOMETRY_SCHEMA_VERSION,
        geometry_json=norm_geom,
        rule_config_json=norm_rule,
        config_version=1,
        enabled=payload.enabled,
        status=ACTIVE,
        created_by_id=str(actor.id),
        updated_by_id=str(actor.id),
    )
    db.add(region)
    db.flush()
    _record_audit(
        db,
        user_id=str(actor.id),
        action="analytics.region.created",
        entity_id=region.id,
        details={
            "camera_inventory_id": region.camera_inventory_id,
            "site_id": region.site_id,
            "geometry_type": region.geometry_type,
            "name": region.name,
            "config_version": region.config_version,
            "enabled": region.enabled,
        },
    )
    db.commit()
    db.refresh(region)
    live_spatial_analytics.invalidate_camera(region.camera_inventory_id)
    return _batch_serialize_regions(db, [region])[0]


@router.patch("/regions/{region_id}")
def update_region(
    region_id: str,
    payload: RegionUpdateInput,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission(MANAGE_PERM)),
):
    """Update geometry, rules, metadata, or enabled state with optimistic version checking."""
    region = db.scalar(
        select(CameraAnalyticsRegion)
        .where(CameraAnalyticsRegion.id == region_id)
        .with_for_update()
    )
    if region is None:
        raise HTTPException(status_code=404, detail="Analytics region not found.")
    assert_site_access(db, actor, region.site_id)
    if region.status == ARCHIVED:
        raise HTTPException(
            status_code=409,
            detail="Archived analytics regions cannot be edited; restore the region first.",
        )

    if payload.expected_config_version is None:
        raise HTTPException(
            status_code=409,
            detail=(
                "expected_config_version is required when updating an analytics region "
                f"(current version is {region.config_version})."
            ),
        )
    if int(payload.expected_config_version) != int(region.config_version):
        raise HTTPException(
            status_code=409,
            detail=(
                f"Optimistic concurrency conflict: expected config_version "
                f"{payload.expected_config_version}, current version is {region.config_version}."
            ),
        )

    fields_set = payload.model_fields_set
    if "area_id" in fields_set or "site_zone_id" in fields_set:
        try:
            _, _, eff_area_id, eff_zone_id = validate_region_f01_links(
                db,
                camera_inventory_id=region.camera_inventory_id,
                area_id=payload.area_id if "area_id" in fields_set else region.area_id,
                site_zone_id=(
                    payload.site_zone_id if "site_zone_id" in fields_set else region.site_zone_id
                ),
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        region.area_id = eff_area_id
        region.site_zone_id = eff_zone_id

    if "name" in fields_set and payload.name is not None:
        clean_name = payload.name.strip()
        if not clean_name:
            raise HTTPException(status_code=422, detail="Region name cannot be blank.")
        region.name = clean_name

    if "description" in fields_set:
        region.description = payload.description.strip() if payload.description else None

    gtype = GeometryType(region.geometry_type)
    if "geometry" in fields_set and payload.geometry is not None:
        try:
            region.geometry_json = validate_region_geometry(gtype, payload.geometry)
        except (GeometryValidationError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    if "rule_config" in fields_set and payload.rule_config is not None:
        try:
            region.rule_config_json = validate_rule_config(gtype, payload.rule_config)
        except (GeometryValidationError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    if "enabled" in fields_set and payload.enabled is not None:
        region.enabled = bool(payload.enabled)

    region.config_version = int(region.config_version) + 1
    region.updated_by_id = str(actor.id)
    region.updated_at = _utcnow()

    _record_audit(
        db,
        user_id=str(actor.id),
        action="analytics.region.updated",
        entity_id=region.id,
        details={
            "camera_inventory_id": region.camera_inventory_id,
            "changed_fields": sorted(fields_set - {"expected_config_version"}),
            "config_version": region.config_version,
            "enabled": region.enabled,
        },
    )
    db.commit()
    db.refresh(region)
    live_spatial_analytics.invalidate_region(region.camera_inventory_id, region.id)
    return _batch_serialize_regions(db, [region])[0]


@router.post("/regions/{region_id}/archive")
def archive_region(
    region_id: str,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission(MANAGE_PERM)),
):
    """Archive an analytics region without deleting historical F02 events."""
    region = db.get(CameraAnalyticsRegion, region_id)
    if region is None:
        raise HTTPException(status_code=404, detail="Analytics region not found.")
    assert_site_access(db, actor, region.site_id)
    if region.status != ARCHIVED:
        region.status = ARCHIVED
        region.enabled = False
        region.archived_at = _utcnow()
        region.config_version = int(region.config_version) + 1
        region.updated_by_id = str(actor.id)
        _record_audit(
            db,
            user_id=str(actor.id),
            action="analytics.region.archived",
            entity_id=region.id,
            details={
                "camera_inventory_id": region.camera_inventory_id,
                "config_version": region.config_version,
            },
        )
        db.commit()
        db.refresh(region)
        live_spatial_analytics.invalidate_region(region.camera_inventory_id, region.id)
    return _batch_serialize_regions(db, [region])[0]


@router.post("/regions/{region_id}/restore")
def restore_region(
    region_id: str,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission(MANAGE_PERM)),
):
    """Restore an archived analytics region (restored disabled until explicitly enabled)."""
    region = db.get(CameraAnalyticsRegion, region_id)
    if region is None:
        raise HTTPException(status_code=404, detail="Analytics region not found.")
    assert_site_access(db, actor, region.site_id)
    cam = db.get(CameraInventory, region.camera_inventory_id)
    if cam is None or cam.status != ACTIVE:
        raise HTTPException(
            status_code=409,
            detail="Cannot restore analytics region while its parent camera inventory record is archived.",
        )
    if region.status != ACTIVE:
        region.status = ACTIVE
        region.archived_at = None
        region.config_version = int(region.config_version) + 1
        region.updated_by_id = str(actor.id)
        _record_audit(
            db,
            user_id=str(actor.id),
            action="analytics.region.restored",
            entity_id=region.id,
            details={
                "camera_inventory_id": region.camera_inventory_id,
                "config_version": region.config_version,
            },
        )
        db.commit()
        db.refresh(region)
        live_spatial_analytics.invalidate_region(region.camera_inventory_id, region.id)
    return _batch_serialize_regions(db, [region])[0]


# ---------------------------------------------------------------------------
# Camera status, scoped summary, recorded job evaluation & F05 events feed
# ---------------------------------------------------------------------------


@router.get("/cameras/{camera_inventory_id}/status")
def camera_analytics_status(
    camera_inventory_id: str,
    window_hours: int = Query(default=24, ge=1, le=720),
    db: Session = Depends(get_db),
    actor: User = Depends(current_user),
):
    """Truthful status and live occupancy/rule snapshots for a single F01 camera."""
    cam = db.get(CameraInventory, camera_inventory_id)
    if cam is not None:
        assert_site_access(db, actor, cam.site_id)
    try:
        return get_camera_analytics_status(
            db,
            camera_inventory_id=camera_inventory_id,
            user=actor,
            window_hours=window_hours,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/summary")
def analytics_summary(
    site_id: str | None = Query(default=None),
    area_id: str | None = Query(default=None),
    zone_id: str | None = Query(default=None),
    camera_inventory_id: str | None = Query(default=None),
    window_hours: int = Query(default=24, ge=1, le=720),
    db: Session = Depends(get_db),
    actor: User = Depends(current_user),
):
    """Scoped occupancy and F05 event summary with explicit multi-camera overlap disclaimer."""
    if site_id:
        assert_site_access(db, actor, site_id)
    return get_analytics_summary(
        db,
        user=actor,
        site_id=site_id,
        area_id=area_id,
        zone_id=zone_id,
        camera_inventory_id=camera_inventory_id,
        window_hours=window_hours,
    )


@router.post("/evaluate-job/{job_id}")
def evaluate_job(
    job_id: str,
    payload: EvaluateJobInput | None = None,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission(MANAGE_PERM)),
):
    """Evaluate enabled F05 regions over an accessible completed VideoAnalysisJob's canonical F02 tracks."""
    job = db.get(VideoAnalysisJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Video analysis job not found.")
    if actor.role != "admin" and str(job.user_id) != str(actor.id):
        raise HTTPException(
            status_code=403,
            detail="You do not have permission to evaluate another user's private analysis job.",
        )

    eff_cam_id = (payload.camera_inventory_id if payload else None) or job.camera_inventory_id
    if not eff_cam_id:
        raise HTTPException(
            status_code=422,
            detail="A camera_inventory_id is required when the analysis job is not linked to a camera.",
        )
    cam = db.get(CameraInventory, eff_cam_id)
    if cam is None:
        raise HTTPException(status_code=404, detail="Camera inventory record not found.")

    result = evaluate_recorded_job_analytics(
        db,
        job=job,
        camera_inventory_id=eff_cam_id,
    )
    _record_audit(
        db,
        user_id=str(actor.id),
        action="analytics.job.evaluated",
        entity_id=job.id,
        details={
            "camera_inventory_id": eff_cam_id,
            "evaluated_regions": result.get("evaluated_regions", 0),
            "observations_evaluated": result.get("observations_evaluated", 0),
            "events_created": result.get("events_created", 0),
        },
    )
    db.commit()
    return result


@router.get("/events")
def list_analytics_events(
    site_id: str | None = Query(default=None),
    area_id: str | None = Query(default=None),
    zone_id: str | None = Query(default=None),
    camera_inventory_id: str | None = Query(default=None),
    region_id: str | None = Query(default=None),
    event_type: str | None = Query(default=None),
    window_hours: int = Query(default=168, ge=1, le=2160),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    actor: User = Depends(current_user),
):
    """List canonical F02 events derived by F05 spatial analytics with ownership isolation."""
    if site_id:
        assert_site_access(db, actor, site_id)
    cutoff = _utcnow() - timedelta(hours=window_hours)
    stmt = select(Event).where(
        Event.event_type.in_(F05_EVENT_TYPES),
        Event.occurred_at >= cutoff,
    )
    vis_cond = visible_event_condition(actor)
    if vis_cond is not None:
        stmt = stmt.where(vis_cond)

    if site_id:
        stmt = stmt.where(Event.site_id == site_id)
    if area_id:
        stmt = stmt.where(Event.area_id == area_id)
    if zone_id:
        stmt = stmt.where(Event.site_zone_id == zone_id)
    if camera_inventory_id:
        stmt = stmt.where(Event.camera_inventory_id == camera_inventory_id)
    if event_type:
        et_u = event_type.strip().upper()
        if et_u not in F05_EVENT_TYPES:
            raise HTTPException(status_code=422, detail=f"Unsupported F05 event_type '{event_type}'.")
        stmt = stmt.where(Event.event_type == et_u)

    if region_id:
        stmt = stmt.where(Event.analytics_region_id == region_id)

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    page_rows = db.scalars(
        stmt.order_by(Event.occurred_at.desc(), Event.id.asc())
        .limit(limit)
        .offset(offset)
    ).all()

    items = [
        {
            "id": ev.id,
            "event_type": ev.event_type,
            "origin": ev.origin,
            "provenance_status": ev.provenance_status,
            "effective_review_status": ev.effective_review_status,
            "status": ev.status,
            "severity": ev.severity,
            "title": ev.title,
            "explanation": ev.explanation,
            "object_class": ev.object_class,
            "confidence": ev.confidence,
            "site_id": ev.site_id,
            "area_id": ev.area_id,
            "site_zone_id": ev.site_zone_id,
            "camera_inventory_id": ev.camera_inventory_id,
            "camera_id": ev.camera_id,
            "job_id": ev.job_id,
            "start_timestamp_s": ev.start_timestamp_s,
            "end_timestamp_s": ev.end_timestamp_s,
            "timestamp_quality": ev.timestamp_quality,
            "occurred_at": ev.occurred_at.isoformat() if ev.occurred_at else None,
            "ended_at": ev.ended_at.isoformat() if ev.ended_at else None,
            "region_id": (ev.metadata_json or {}).get("region_id"),
            "region_name": (ev.metadata_json or {}).get("region_name"),
            "region_config_version": (ev.metadata_json or {}).get("region_config_version"),
            "metadata": dict(ev.metadata_json or {}),
        }
        for ev in page_rows
    ]
    return {
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
    }
