"""F01 — Sites, installation profiles, areas, zones and camera inventory API.

All reads require an authenticated user. All writes require ``sites.manage`` (admin and
operator roles, consistent with ``cameras.manage``). VIMAS has no multi-tenant/workspace
model, so records are shared across the single local installation and carry a
``created_by_id`` reference only.

Records are never hard-deleted: archive/restore is the only lifecycle operation, so
historical evidence that may reference a site, zone or camera can never be orphaned.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.dependencies import current_user
from app.core.permissions import require_permission
from app.core.tenancy import (
    assert_can_create_top_level_site,
    assert_site_access,
    site_scope_sql_condition,
)
from app.database.models import (
    Camera,
    CameraAnalyticsRegion,
    CameraConnection,
    CameraInventory,
    RecorderDevice,
    RecordingRetrievalTask,
    Site,
    SiteArea,
    SiteZone,
    User,
)
from app.database.session import get_db
from app.services.site_registry import (
    ADVISORY_NOTICE,
    RECOMMENDED_USE_CASES,
    AreaCreate,
    AreaType,
    AreaUpdate,
    CameraCreate,
    CameraPurpose,
    CameraType,
    CameraUpdate,
    CapabilityCertainty,
    ConnectionState,
    OperatorPriority,
    ProfileInput,
    RecordStatus,
    SiteCreate,
    SiteType,
    SiteUpdate,
    UseCase,
    ZoneCreate,
    ZoneType,
    ZoneUpdate,
    apply_changes,
    capability_certainty_for,
    record_audit,
)

sites_router = APIRouter(prefix="/api/sites", tags=["sites"])
areas_router = APIRouter(prefix="/api/site-areas", tags=["site areas"])
zones_router = APIRouter(prefix="/api/site-zones", tags=["site zones"])
cameras_router = APIRouter(prefix="/api/camera-inventory", tags=["camera inventory"])

ACTIVE = RecordStatus.ACTIVE.value
ARCHIVED = RecordStatus.ARCHIVED.value
MANAGE = "sites.manage"


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _like(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _page(items: list[dict], total: int, limit: int, offset: int) -> dict[str, Any]:
    return {"items": items, "total": total, "limit": limit, "offset": offset}


def _get(db: Session, model: type, record_id: str, label: str):
    obj = db.get(model, record_id)
    if obj is None:
        raise HTTPException(404, f"{label} not found")
    return obj


def _get_for_update(db: Session, model: type, record_id: str, label: str):
    """Fetch a row with SELECT ... FOR UPDATE (row-locked on PostgreSQL) for concurrency-safe mutations."""
    obj = db.scalar(select(model).where(model.id == record_id).with_for_update())
    if obj is None:
        raise HTTPException(404, f"{label} not found")
    return obj


def _require_active(obj: Any, label: str) -> None:
    if obj.status != ACTIVE:
        raise HTTPException(409, f"{label} is archived. Restore it before using or editing it.")


def _updates(data: Any, non_nullable: tuple[str, ...] = ()) -> dict[str, Any]:
    values = {k: getattr(data, k) for k in data.model_fields_set}
    for key in non_nullable:
        if key in values and values[key] is None:
            raise HTTPException(422, f"'{key}' cannot be cleared")
    return values


def _commit(db: Session, conflict_message: str) -> None:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, conflict_message) from exc


def _sort(column_map: dict[str, Any], sort: str, order: str):
    column = column_map.get(sort)
    if column is None:
        raise HTTPException(422, f"sort must be one of: {', '.join(sorted(column_map))}")
    return column.desc() if order == "desc" else column.asc()


def _status_filter(stmt, column, status: str):
    if status == "ALL":
        return stmt
    if status not in (ACTIVE, ARCHIVED):
        raise HTTPException(422, "status must be ACTIVE, ARCHIVED or ALL")
    return stmt.where(column == status)


# ---------------------------------------------------------------------------
# Serialisers
# ---------------------------------------------------------------------------


def _profile_dict(site: Site) -> dict[str, Any]:
    environment = site.profile_environment or site.facility_type
    return {
        "environment": environment,
        "description": site.profile_description,
        "notes": site.profile_notes,
        "use_cases": list(site.profile_use_cases or []),
        "recommended_use_cases": RECOMMENDED_USE_CASES.get(environment, ["GENERAL_MONITORING"]),
        "advisory_notice": ADVISORY_NOTICE,
        "version": site.profile_version,
        "updated_at": _iso(site.profile_updated_at),
    }


def site_dict(site: Site, counts: dict[str, int] | None = None) -> dict[str, Any]:
    data = {
        "id": site.id,
        "name": site.name,
        "code": site.code,
        "site_type": site.facility_type,
        "timezone": site.timezone,
        "description": site.description,
        "address": site.address,
        "status": site.status,
        "archived_at": _iso(site.archived_at),
        "created_by_id": site.created_by_id,
        "created_at": _iso(site.created_at),
        "updated_at": _iso(site.updated_at),
        "profile": _profile_dict(site),
    }
    if counts is not None:
        data["counts"] = counts
    return data


def area_dict(area: SiteArea, parent_name: str | None = None) -> dict[str, Any]:
    return {
        "id": area.id,
        "site_id": area.site_id,
        "parent_area_id": area.parent_area_id,
        "parent_area_name": parent_name,
        "name": area.name,
        "area_type": area.area_type,
        "description": area.description,
        "status": area.status,
        "archived_at": _iso(area.archived_at),
        "created_by_id": area.created_by_id,
        "created_at": _iso(area.created_at),
        "updated_at": _iso(area.updated_at),
    }


def zone_dict(zone: SiteZone, area_name: str | None = None) -> dict[str, Any]:
    return {
        "id": zone.id,
        "site_id": zone.site_id,
        "area_id": zone.area_id,
        "area_name": area_name,
        "name": zone.name,
        "code": zone.code,
        "zone_type": zone.zone_type,
        "description": zone.description,
        "operator_priority": zone.operator_priority,
        "status": zone.status,
        "archived_at": _iso(zone.archived_at),
        "created_by_id": zone.created_by_id,
        "created_at": _iso(zone.created_at),
        "updated_at": _iso(zone.updated_at),
    }


def camera_dict(
    cam: CameraInventory,
    site_name: str | None = None,
    site_code: str | None = None,
    area_name: str | None = None,
    zone_name: str | None = None,
) -> dict[str, Any]:
    return {
        "id": cam.id,
        "site_id": cam.site_id,
        "site_name": site_name,
        "site_code": site_code,
        "area_id": cam.area_id,
        "area_name": area_name,
        "zone_id": cam.zone_id,
        "zone_name": zone_name,
        "code": cam.code,
        "name": cam.name,
        "description": cam.description,
        "purpose": cam.purpose,
        "purpose_custom": cam.purpose_custom,
        "camera_type": cam.camera_type,
        "capability_certainty": cam.capability_certainty,
        "connection_state": cam.connection_state,
        "view_direction": cam.view_direction,
        "mounting_notes": cam.mounting_notes,
        "manufacturer": cam.manufacturer,
        "device_model": cam.device_model,
        "firmware_version": cam.firmware_version,
        "recorder_channel_ref": cam.recorder_channel_ref,
        "status": cam.status,
        "archived_at": _iso(cam.archived_at),
        "created_by_id": cam.created_by_id,
        "created_at": _iso(cam.created_at),
        "updated_at": _iso(cam.updated_at),
    }


def _camera_by_id(db: Session, camera_id: str) -> dict[str, Any]:
    row = db.execute(_camera_select().where(CameraInventory.id == camera_id)).first()
    if row is None:
        raise HTTPException(404, "Camera inventory record not found")
    return camera_dict(*row)


def _camera_select():
    area_alias = SiteArea
    return (
        select(CameraInventory, Site.name, Site.code, area_alias.name, SiteZone.name)
        .join(Site, Site.id == CameraInventory.site_id)
        .outerjoin(area_alias, area_alias.id == CameraInventory.area_id)
        .outerjoin(SiteZone, SiteZone.id == CameraInventory.zone_id)
    )


def _site_counts(db: Session, site_ids: list[str]) -> dict[str, dict[str, int]]:
    result = {sid: {"areas": 0, "zones": 0, "cameras": 0} for sid in site_ids}
    if not site_ids:
        return result
    for key, model in (("areas", SiteArea), ("zones", SiteZone), ("cameras", CameraInventory)):
        rows = db.execute(
            select(model.site_id, func.count())
            .where(model.site_id.in_(site_ids), model.status == ACTIVE)
            .group_by(model.site_id)
        ).all()
        for site_id, count in rows:
            result[site_id][key] = count
    return result


def _count(db: Session, model: type, *conditions) -> int:
    return db.scalar(select(func.count()).select_from(model).where(*conditions)) or 0


# ---------------------------------------------------------------------------
# Metadata
# ---------------------------------------------------------------------------


@sites_router.get("/meta")
def registry_meta(_: User = Depends(current_user)) -> dict[str, Any]:
    """Enumerations used by the UI. Machine values only; labels are a UI concern."""
    return {
        "site_types": [e.value for e in SiteType],
        "use_cases": [e.value for e in UseCase],
        "area_types": [e.value for e in AreaType],
        "zone_types": [e.value for e in ZoneType],
        "operator_priorities": [e.value for e in OperatorPriority],
        "camera_purposes": [e.value for e in CameraPurpose],
        "camera_types": [e.value for e in CameraType],
        "capability_certainties": [e.value for e in CapabilityCertainty],
        "connection_states": [e.value for e in ConnectionState],
        "recommended_use_cases": RECOMMENDED_USE_CASES,
        "advisory_notice": ADVISORY_NOTICE,
    }


# ---------------------------------------------------------------------------
# Sites + installation profile
# ---------------------------------------------------------------------------


@sites_router.get("")
def list_sites(
    q: str | None = Query(default=None, max_length=100),
    site_type: SiteType | None = None,
    status: str = Query(default=ACTIVE),
    sort: str = "name",
    order: str = Query(default="asc", pattern="^(asc|desc)$"),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    stmt = select(Site)
    stmt = _status_filter(stmt, Site.status, status)
    site_cond = site_scope_sql_condition(Site.id, user, allow_null=False)
    if site_cond is not None:
        stmt = stmt.where(site_cond)
    if site_type:
        stmt = stmt.where(Site.facility_type == site_type.value)
    if q and q.strip():
        pattern = _like(q.strip())
        stmt = stmt.where(
            Site.name.ilike(pattern, escape="\\")
            | Site.code.ilike(pattern, escape="\\")
            | Site.address.ilike(pattern, escape="\\")
            | Site.description.ilike(pattern, escape="\\")
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    sort_col = _sort(
        {"name": Site.name, "code": Site.code, "created_at": Site.created_at, "updated_at": Site.updated_at},
        sort,
        order,
    )
    rows = db.scalars(stmt.order_by(sort_col, Site.id).limit(limit).offset(offset)).all()
    counts = _site_counts(db, [s.id for s in rows])
    return _page([site_dict(s, counts[s.id]) for s in rows], total, limit, offset)


@sites_router.post("", status_code=201)
def create_site(
    data: SiteCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(MANAGE)),
):
    assert_can_create_top_level_site(db, user)
    if db.scalar(select(Site.id).where(Site.code == data.code)):
        raise HTTPException(409, f"A site with code '{data.code}' already exists")
    now = _now()
    profile = data.profile or ProfileInput()
    site = Site(
        name=data.name,
        code=data.code,
        facility_type=data.site_type.value,
        timezone=data.timezone,
        description=data.description,
        address=data.address,
        status=ACTIVE,
        created_by_id=user.id,
        created_at=now,
        updated_at=now,
        profile_environment=(profile.environment or data.site_type).value,
        profile_description=profile.description,
        profile_notes=profile.notes,
        profile_use_cases=[u.value for u in profile.use_cases],
        profile_version=1,
        profile_updated_at=now,
    )
    db.add(site)
    db.flush()
    record_audit(
        db,
        user,
        action="sites.site.create",
        entity_type="site",
        entity_id=site.id,
        details={
            "code": site.code,
            "name": site.name,
            "site_type": site.facility_type,
            "use_cases": list(site.profile_use_cases),
        },
    )
    _commit(db, f"A site with code '{data.code}' already exists")
    db.refresh(site)
    return site_dict(site, _site_counts(db, [site.id])[site.id])


@sites_router.get("/{site_id}")
def get_site(site_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    site = _get(db, Site, site_id, "Site")
    assert_site_access(db, user, site.id)
    return site_dict(site, _site_counts(db, [site.id])[site.id])


@sites_router.patch("/{site_id}")
def update_site(
    site_id: str,
    data: SiteUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(MANAGE)),
):
    site = _get(db, Site, site_id, "Site")
    assert_site_access(db, user, site.id)
    _require_active(site, "Site")
    values = _updates(data, non_nullable=("name", "code", "site_type", "timezone"))
    if "site_type" in values:
        values["facility_type"] = values.pop("site_type")
    if "code" in values and values["code"] != site.code:
        if db.scalar(select(Site.id).where(Site.code == values["code"], Site.id != site.id)):
            raise HTTPException(409, f"A site with code '{values['code']}' already exists")
    changes = apply_changes(site, values)
    if changes:
        record_audit(
            db, user, action="sites.site.update", entity_type="site", entity_id=site.id,
            details={"changes": changes},
        )
        _commit(db, "A site with this code already exists")
        db.refresh(site)
    return site_dict(site, _site_counts(db, [site.id])[site.id])


@sites_router.get("/{site_id}/profile")
def get_profile(site_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    site = _get(db, Site, site_id, "Site")
    assert_site_access(db, user, site.id)
    return _profile_dict(site)


@sites_router.put("/{site_id}/profile")
def update_profile(
    site_id: str,
    data: ProfileInput,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(MANAGE)),
):
    site = _get(db, Site, site_id, "Site")
    assert_site_access(db, user, site.id)
    _require_active(site, "Site")
    changes = apply_changes(
        site,
        {
            "profile_environment": (data.environment or SiteType(site.facility_type)).value,
            "profile_description": data.description,
            "profile_notes": data.notes,
            "profile_use_cases": [u.value for u in data.use_cases],
        },
    )
    if changes:
        site.profile_version += 1
        site.profile_updated_at = _now()
        record_audit(
            db, user, action="sites.profile.update", entity_type="site", entity_id=site.id,
            details={"changes": changes, "profile_version": site.profile_version},
        )
        db.commit()
        db.refresh(site)
    return _profile_dict(site)


@sites_router.post("/{site_id}/archive")
def archive_site(
    site_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(MANAGE)),
):
    site = _get_for_update(db, Site, site_id, "Site")
    assert_site_access(db, user, site.id)
    _require_active(site, "Site")
    active_conn_count = int(
        db.scalar(
            select(func.count(CameraConnection.id))
            .join(CameraInventory, CameraInventory.id == CameraConnection.camera_inventory_id)
            .where(CameraInventory.site_id == site.id, CameraConnection.enabled.is_(True))
        )
        or 0
    )
    blockers = {
        "areas": _count(db, SiteArea, SiteArea.site_id == site.id, SiteArea.status == ACTIVE),
        "zones": _count(db, SiteZone, SiteZone.site_id == site.id, SiteZone.status == ACTIVE),
        "cameras": _count(
            db, CameraInventory, CameraInventory.site_id == site.id, CameraInventory.status == ACTIVE
        ),
        "recorders": _count(
            db, RecorderDevice, RecorderDevice.site_id == site.id, RecorderDevice.status == ACTIVE
        ),
        "analytics regions": _count(
            db,
            CameraAnalyticsRegion,
            CameraAnalyticsRegion.site_id == site.id,
            CameraAnalyticsRegion.status == ACTIVE,
        ),
        "enabled runtime cameras": _count(
            db, Camera, Camera.site_id == site.id, Camera.enabled.is_(True)
        ),
        "enabled camera connections": active_conn_count,
    }
    if any(blockers.values()):
        raise HTTPException(
            409,
            "Archive or disable the active "
            + ", ".join(f"{n} {k}" for k, n in blockers.items() if n)
            + " in this site first.",
        )
    site.status = ARCHIVED
    site.archived_at = _now()
    record_audit(db, user, action="sites.site.archive", entity_type="site", entity_id=site.id,
                 details={"code": site.code})
    db.commit()
    db.refresh(site)
    return site_dict(site, _site_counts(db, [site.id])[site.id])


@sites_router.post("/{site_id}/restore")
def restore_site(
    site_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(MANAGE)),
):
    site = _get(db, Site, site_id, "Site")
    assert_site_access(db, user, site.id)
    if site.status == ACTIVE:
        raise HTTPException(409, "Site is already active")
    site.status = ACTIVE
    site.archived_at = None
    record_audit(db, user, action="sites.site.restore", entity_type="site", entity_id=site.id,
                 details={"code": site.code})
    db.commit()
    db.refresh(site)
    return site_dict(site, _site_counts(db, [site.id])[site.id])


# ---------------------------------------------------------------------------
# Areas / buildings
# ---------------------------------------------------------------------------


def _validate_parent_area(db: Session, site_id: str, parent_id: str, self_id: str | None) -> SiteArea:
    # Lock all areas in the site in deterministic ID order so concurrent reparents cannot form a cycle.
    locked_areas = {
        a.id: a
        for a in db.scalars(
            select(SiteArea)
            .where(SiteArea.site_id == site_id)
            .order_by(SiteArea.id.asc())
            .with_for_update()
        ).all()
    }
    parent = locked_areas.get(parent_id) or db.get(SiteArea, parent_id)
    if parent is None:
        raise HTTPException(404, "Parent area not found")
    if parent.site_id != site_id:
        raise HTTPException(422, "Parent area belongs to a different site")
    _require_active(parent, "Parent area")
    if self_id is not None:
        cursor: SiteArea | None = parent
        seen: set[str] = set()
        while cursor is not None and cursor.id not in seen:
            if cursor.id == self_id:
                raise HTTPException(422, "An area cannot be nested inside itself or its own descendants")
            seen.add(cursor.id)
            next_id = cursor.parent_area_id
            cursor = locked_areas.get(next_id) if next_id else None
    return parent


@areas_router.get("")
def list_areas(
    site_id: str | None = None,
    parent_area_id: str | None = None,
    top_level: bool = False,
    area_type: AreaType | None = None,
    q: str | None = Query(default=None, max_length=100),
    status: str = Query(default=ACTIVE),
    sort: str = "name",
    order: str = Query(default="asc", pattern="^(asc|desc)$"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    from sqlalchemy.orm import aliased

    if site_id:
        assert_site_access(db, user, site_id)
    parent = aliased(SiteArea)
    stmt = select(SiteArea, parent.name).outerjoin(parent, parent.id == SiteArea.parent_area_id)
    stmt = _status_filter(stmt, SiteArea.status, status)
    site_cond = site_scope_sql_condition(SiteArea.site_id, user, allow_null=False)
    if site_cond is not None:
        stmt = stmt.where(site_cond)
    if site_id:
        stmt = stmt.where(SiteArea.site_id == site_id)
    if parent_area_id:
        stmt = stmt.where(SiteArea.parent_area_id == parent_area_id)
    if top_level:
        stmt = stmt.where(SiteArea.parent_area_id.is_(None))
    if area_type:
        stmt = stmt.where(SiteArea.area_type == area_type.value)
    if q and q.strip():
        stmt = stmt.where(SiteArea.name.ilike(_like(q.strip()), escape="\\"))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    sort_col = _sort(
        {"name": SiteArea.name, "created_at": SiteArea.created_at, "area_type": SiteArea.area_type},
        sort, order,
    )
    rows = db.execute(stmt.order_by(sort_col, SiteArea.id).limit(limit).offset(offset)).all()
    return _page([area_dict(a, pn) for a, pn in rows], total, limit, offset)


@areas_router.post("", status_code=201)
def create_area(
    data: AreaCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(MANAGE)),
):
    site = _get(db, Site, data.site_id, "Site")
    assert_site_access(db, user, site.id)
    _require_active(site, "Site")
    parent = None
    if data.parent_area_id:
        parent = _validate_parent_area(db, site.id, data.parent_area_id, None)
    now = _now()
    area = SiteArea(
        site_id=site.id,
        parent_area_id=parent.id if parent else None,
        name=data.name,
        area_type=data.area_type.value,
        description=data.description,
        status=ACTIVE,
        created_by_id=user.id,
        created_at=now,
        updated_at=now,
    )
    db.add(area)
    db.flush()
    record_audit(db, user, action="sites.area.create", entity_type="site_area", entity_id=area.id,
                 details={"site_id": site.id, "name": area.name, "area_type": area.area_type})
    db.commit()
    db.refresh(area)
    return area_dict(area, parent.name if parent else None)


@areas_router.get("/{area_id}")
def get_area(area_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    area = _get(db, SiteArea, area_id, "Area")
    assert_site_access(db, user, area.site_id)
    parent = db.get(SiteArea, area.parent_area_id) if area.parent_area_id else None
    return area_dict(area, parent.name if parent else None)


@areas_router.patch("/{area_id}")
def update_area(
    area_id: str,
    data: AreaUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(MANAGE)),
):
    area = _get(db, SiteArea, area_id, "Area")
    assert_site_access(db, user, area.site_id)
    _require_active(area, "Area")
    values = _updates(data, non_nullable=("name", "area_type"))
    if values.get("parent_area_id"):
        _validate_parent_area(db, area.site_id, values["parent_area_id"], area.id)
    changes = apply_changes(area, values)
    if changes:
        record_audit(db, user, action="sites.area.update", entity_type="site_area",
                     entity_id=area.id, details={"changes": changes})
        db.commit()
        db.refresh(area)
    parent = db.get(SiteArea, area.parent_area_id) if area.parent_area_id else None
    return area_dict(area, parent.name if parent else None)


@areas_router.post("/{area_id}/archive")
def archive_area(
    area_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(MANAGE)),
):
    area = _get_for_update(db, SiteArea, area_id, "Area")
    assert_site_access(db, user, area.site_id)
    _require_active(area, "Area")
    blockers = {
        "child areas": _count(db, SiteArea, SiteArea.parent_area_id == area.id, SiteArea.status == ACTIVE),
        "zones": _count(db, SiteZone, SiteZone.area_id == area.id, SiteZone.status == ACTIVE),
        "cameras": _count(
            db, CameraInventory, CameraInventory.area_id == area.id, CameraInventory.status == ACTIVE
        ),
        "analytics regions": _count(
            db,
            CameraAnalyticsRegion,
            CameraAnalyticsRegion.area_id == area.id,
            CameraAnalyticsRegion.status == ACTIVE,
        ),
    }
    if any(blockers.values()):
        raise HTTPException(
            409,
            "Archive or reassign the active "
            + ", ".join(f"{n} {k}" for k, n in blockers.items() if n)
            + " in this area first.",
        )
    area.status = ARCHIVED
    area.archived_at = _now()
    record_audit(db, user, action="sites.area.archive", entity_type="site_area",
                 entity_id=area.id, details={"name": area.name})
    db.commit()
    db.refresh(area)
    return area_dict(area)


@areas_router.post("/{area_id}/restore")
def restore_area(
    area_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(MANAGE)),
):
    area = _get(db, SiteArea, area_id, "Area")
    assert_site_access(db, user, area.site_id)
    if area.status == ACTIVE:
        raise HTTPException(409, "Area is already active")
    _require_active(_get(db, Site, area.site_id, "Site"), "Site")
    if area.parent_area_id:
        _require_active(_get(db, SiteArea, area.parent_area_id, "Parent area"), "Parent area")
    area.status = ACTIVE
    area.archived_at = None
    record_audit(db, user, action="sites.area.restore", entity_type="site_area",
                 entity_id=area.id, details={"name": area.name})
    db.commit()
    db.refresh(area)
    return area_dict(area)


# ---------------------------------------------------------------------------
# Zones
# ---------------------------------------------------------------------------


def _validate_area_in_site(db: Session, site_id: str, area_id: str) -> SiteArea:
    area = db.get(SiteArea, area_id)
    if area is None:
        raise HTTPException(404, "Area not found")
    if area.site_id != site_id:
        raise HTTPException(422, "Area belongs to a different site")
    _require_active(area, "Area")
    return area


@zones_router.get("")
def list_zones(
    site_id: str | None = None,
    area_id: str | None = None,
    zone_type: ZoneType | None = None,
    operator_priority: OperatorPriority | None = None,
    q: str | None = Query(default=None, max_length=100),
    status: str = Query(default=ACTIVE),
    sort: str = "name",
    order: str = Query(default="asc", pattern="^(asc|desc)$"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    if site_id:
        assert_site_access(db, user, site_id)
    stmt = select(SiteZone, SiteArea.name).outerjoin(SiteArea, SiteArea.id == SiteZone.area_id)
    stmt = _status_filter(stmt, SiteZone.status, status)
    site_cond = site_scope_sql_condition(SiteZone.site_id, user, allow_null=False)
    if site_cond is not None:
        stmt = stmt.where(site_cond)
    if site_id:
        stmt = stmt.where(SiteZone.site_id == site_id)
    if area_id:
        stmt = stmt.where(SiteZone.area_id == area_id)
    if zone_type:
        stmt = stmt.where(SiteZone.zone_type == zone_type.value)
    if operator_priority:
        stmt = stmt.where(SiteZone.operator_priority == operator_priority.value)
    if q and q.strip():
        pattern = _like(q.strip())
        stmt = stmt.where(
            SiteZone.name.ilike(pattern, escape="\\") | SiteZone.code.ilike(pattern, escape="\\")
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    sort_col = _sort(
        {"name": SiteZone.name, "code": SiteZone.code, "created_at": SiteZone.created_at,
         "zone_type": SiteZone.zone_type},
        sort, order,
    )
    rows = db.execute(stmt.order_by(sort_col, SiteZone.id).limit(limit).offset(offset)).all()
    return _page([zone_dict(z, an) for z, an in rows], total, limit, offset)


@zones_router.post("", status_code=201)
def create_zone(
    data: ZoneCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(MANAGE)),
):
    site = _get(db, Site, data.site_id, "Site")
    assert_site_access(db, user, site.id)
    _require_active(site, "Site")
    area = _validate_area_in_site(db, site.id, data.area_id) if data.area_id else None
    if data.code and db.scalar(
        select(SiteZone.id).where(SiteZone.site_id == site.id, SiteZone.code == data.code)
    ):
        raise HTTPException(409, f"A zone with code '{data.code}' already exists in this site")
    now = _now()
    zone = SiteZone(
        site_id=site.id,
        area_id=area.id if area else None,
        name=data.name,
        code=data.code,
        zone_type=data.zone_type.value,
        description=data.description,
        operator_priority=data.operator_priority.value,
        status=ACTIVE,
        created_by_id=user.id,
        created_at=now,
        updated_at=now,
    )
    db.add(zone)
    db.flush()
    record_audit(db, user, action="sites.zone.create", entity_type="site_zone", entity_id=zone.id,
                 details={"site_id": site.id, "name": zone.name, "zone_type": zone.zone_type})
    _commit(db, "A zone with this code already exists in this site")
    db.refresh(zone)
    return zone_dict(zone, area.name if area else None)


@zones_router.get("/{zone_id}")
def get_zone(zone_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    zone = _get(db, SiteZone, zone_id, "Zone")
    assert_site_access(db, user, zone.site_id)
    area = db.get(SiteArea, zone.area_id) if zone.area_id else None
    return zone_dict(zone, area.name if area else None)


@zones_router.patch("/{zone_id}")
def update_zone(
    zone_id: str,
    data: ZoneUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(MANAGE)),
):
    zone = _get_for_update(db, SiteZone, zone_id, "Zone")
    assert_site_access(db, user, zone.site_id)
    _require_active(zone, "Zone")
    values = _updates(data, non_nullable=("name", "zone_type", "operator_priority"))
    if "area_id" in values and values["area_id"] != zone.area_id:
        if values["area_id"] is not None:
            _validate_area_in_site(db, zone.site_id, values["area_id"])
        linked_cams = _count(
            db,
            CameraInventory,
            CameraInventory.zone_id == zone.id,
            CameraInventory.status == ACTIVE,
            CameraInventory.area_id.is_distinct_from(values["area_id"]),
        )
        if linked_cams:
            raise HTTPException(
                409,
                f"Cannot change zone area while {linked_cams} active camera(s) in this zone belong to another area; "
                "reassign or archive those camera(s) first.",
            )
    if values.get("code") and values["code"] != zone.code and db.scalar(
        select(SiteZone.id).where(
            SiteZone.site_id == zone.site_id, SiteZone.code == values["code"], SiteZone.id != zone.id
        )
    ):
        raise HTTPException(409, f"A zone with code '{values['code']}' already exists in this site")
    changes = apply_changes(zone, values)
    if changes:
        record_audit(db, user, action="sites.zone.update", entity_type="site_zone",
                     entity_id=zone.id, details={"changes": changes})
        _commit(db, "A zone with this code already exists in this site")
        db.refresh(zone)
    area = db.get(SiteArea, zone.area_id) if zone.area_id else None
    return zone_dict(zone, area.name if area else None)


@zones_router.post("/{zone_id}/archive")
def archive_zone(
    zone_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(MANAGE)),
):
    zone = _get_for_update(db, SiteZone, zone_id, "Zone")
    assert_site_access(db, user, zone.site_id)
    _require_active(zone, "Zone")
    blockers = {
        "cameras": _count(
            db, CameraInventory, CameraInventory.zone_id == zone.id, CameraInventory.status == ACTIVE
        ),
        "analytics regions": _count(
            db,
            CameraAnalyticsRegion,
            CameraAnalyticsRegion.site_zone_id == zone.id,
            CameraAnalyticsRegion.status == ACTIVE,
        ),
    }
    if any(blockers.values()):
        raise HTTPException(
            409,
            "Archive or reassign the active "
            + ", ".join(f"{n} {k}" for k, n in blockers.items() if n)
            + " assigned to this zone first.",
        )
    zone.status = ARCHIVED
    zone.archived_at = _now()
    record_audit(db, user, action="sites.zone.archive", entity_type="site_zone",
                 entity_id=zone.id, details={"name": zone.name})
    db.commit()
    db.refresh(zone)
    return zone_dict(zone)


@zones_router.post("/{zone_id}/restore")
def restore_zone(
    zone_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(MANAGE)),
):
    zone = _get(db, SiteZone, zone_id, "Zone")
    assert_site_access(db, user, zone.site_id)
    if zone.status == ACTIVE:
        raise HTTPException(409, "Zone is already active")
    _require_active(_get(db, Site, zone.site_id, "Site"), "Site")
    if zone.area_id:
        _require_active(_get(db, SiteArea, zone.area_id, "Area"), "Area")
    zone.status = ACTIVE
    zone.archived_at = None
    record_audit(db, user, action="sites.zone.restore", entity_type="site_zone",
                 entity_id=zone.id, details={"name": zone.name})
    db.commit()
    db.refresh(zone)
    return zone_dict(zone)


# ---------------------------------------------------------------------------
# Camera inventory (metadata only)
# ---------------------------------------------------------------------------


def _resolve_camera_location(
    db: Session,
    site_id: str,
    area_id: str | None,
    zone_id: str | None,
    area_explicit: bool,
) -> tuple[str | None, str | None]:
    """Validate area/zone belong to the same site and to each other."""
    if area_id:
        _validate_area_in_site(db, site_id, area_id)
    if zone_id:
        zone = db.get(SiteZone, zone_id)
        if zone is None:
            raise HTTPException(404, "Zone not found")
        if zone.site_id != site_id:
            raise HTTPException(422, "Zone belongs to a different site")
        _require_active(zone, "Zone")
        if zone.area_id:
            if area_id is None and not area_explicit:
                area_id = zone.area_id
            elif area_id != zone.area_id:
                raise HTTPException(422, "Zone belongs to a different area than the one selected")
    return area_id, zone_id


@cameras_router.get("")
def list_cameras(
    site_id: str | None = None,
    area_id: str | None = None,
    zone_id: str | None = None,
    purpose: CameraPurpose | None = None,
    camera_type: CameraType | None = None,
    q: str | None = Query(default=None, max_length=100),
    status: str = Query(default=ACTIVE),
    sort: str = "code",
    order: str = Query(default="asc", pattern="^(asc|desc)$"),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    if site_id:
        assert_site_access(db, user, site_id)
    stmt = _camera_select()
    stmt = _status_filter(stmt, CameraInventory.status, status)
    site_cond = site_scope_sql_condition(CameraInventory.site_id, user, allow_null=False)
    if site_cond is not None:
        stmt = stmt.where(site_cond)
    if site_id:
        stmt = stmt.where(CameraInventory.site_id == site_id)
    if area_id:
        stmt = stmt.where(CameraInventory.area_id == area_id)
    if zone_id:
        stmt = stmt.where(CameraInventory.zone_id == zone_id)
    if purpose:
        stmt = stmt.where(CameraInventory.purpose == purpose.value)
    if camera_type:
        stmt = stmt.where(CameraInventory.camera_type == camera_type.value)
    if q and q.strip():
        pattern = _like(q.strip())
        stmt = stmt.where(
            CameraInventory.name.ilike(pattern, escape="\\")
            | CameraInventory.code.ilike(pattern, escape="\\")
            | CameraInventory.manufacturer.ilike(pattern, escape="\\")
            | CameraInventory.device_model.ilike(pattern, escape="\\")
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    sort_col = _sort(
        {
            "code": CameraInventory.code,
            "name": CameraInventory.name,
            "created_at": CameraInventory.created_at,
            "updated_at": CameraInventory.updated_at,
        },
        sort, order,
    )
    rows = db.execute(stmt.order_by(sort_col, CameraInventory.id).limit(limit).offset(offset)).all()
    return _page([camera_dict(*row) for row in rows], total, limit, offset)


@cameras_router.post("", status_code=201)
def create_camera(
    data: CameraCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(MANAGE)),
):
    site = _get(db, Site, data.site_id, "Site")
    assert_site_access(db, user, site.id)
    _require_active(site, "Site")
    if db.scalar(
        select(CameraInventory.id).where(
            CameraInventory.site_id == site.id, CameraInventory.code == data.code
        )
    ):
        raise HTTPException(409, f"A camera with code '{data.code}' already exists in this site")
    area_id, zone_id = _resolve_camera_location(
        db, site.id, data.area_id, data.zone_id, "area_id" in data.model_fields_set
    )
    now = _now()
    cam = CameraInventory(
        site_id=site.id,
        area_id=area_id,
        zone_id=zone_id,
        code=data.code,
        name=data.name,
        description=data.description,
        purpose=data.purpose.value,
        purpose_custom=data.purpose_custom if data.purpose == CameraPurpose.OTHER else None,
        camera_type=data.camera_type.value,
        capability_certainty=capability_certainty_for(data.camera_type.value),
        connection_state=ConnectionState.NOT_CONFIGURED.value,
        view_direction=data.view_direction,
        mounting_notes=data.mounting_notes,
        manufacturer=data.manufacturer,
        device_model=data.device_model,
        firmware_version=data.firmware_version,
        recorder_channel_ref=data.recorder_channel_ref,
        status=ACTIVE,
        created_by_id=user.id,
        created_at=now,
        updated_at=now,
    )
    db.add(cam)
    db.flush()
    record_audit(db, user, action="sites.camera.create", entity_type="camera_inventory",
                 entity_id=cam.id,
                 details={"site_id": site.id, "code": cam.code, "name": cam.name,
                          "purpose": cam.purpose, "camera_type": cam.camera_type})
    _commit(db, "A camera with this code already exists in this site")
    return _camera_by_id(db, cam.id)


@cameras_router.get("/{camera_id}")
def get_camera(camera_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    cam = _get(db, CameraInventory, camera_id, "Camera inventory record")
    assert_site_access(db, user, cam.site_id)
    return _camera_by_id(db, camera_id)


@cameras_router.patch("/{camera_id}")
def update_camera(
    camera_id: str,
    data: CameraUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(MANAGE)),
):
    cam = _get_for_update(db, CameraInventory, camera_id, "Camera inventory record")
    assert_site_access(db, user, cam.site_id)
    _require_active(cam, "Camera")
    values = _updates(data, non_nullable=("code", "name", "purpose", "camera_type"))
    if values.get("code") and values["code"] != cam.code and db.scalar(
        select(CameraInventory.id).where(
            CameraInventory.site_id == cam.site_id,
            CameraInventory.code == values["code"],
            CameraInventory.id != cam.id,
        )
    ):
        raise HTTPException(409, f"A camera with code '{values['code']}' already exists in this site")

    if {"area_id", "zone_id"} & values.keys():
        new_area = values["area_id"] if "area_id" in values else cam.area_id
        new_zone = values["zone_id"] if "zone_id" in values else cam.zone_id
        # Only re-validate references that are actually changing.
        area_changing = "area_id" in values and values["area_id"] != cam.area_id
        zone_changing = "zone_id" in values and values["zone_id"] != cam.zone_id
        if area_changing or zone_changing:
            new_area, new_zone = _resolve_camera_location(
                db, cam.site_id, new_area, new_zone, "area_id" in values
            )
            values["area_id"], values["zone_id"] = new_area, new_zone
        else:
            values.pop("area_id", None)
            values.pop("zone_id", None)

    if "camera_type" in values:
        new_cam_type = getattr(values["camera_type"], "value", values["camera_type"])
        # Preserve VERIFIED / DISCOVERED certainty from F03 probes; only recalculate when
        # camera_type actually changes and certainty has not been protocol-verified.
        if (
            new_cam_type != cam.camera_type
            and cam.capability_certainty not in {
                CapabilityCertainty.VERIFIED.value,
                CapabilityCertainty.DISCOVERED.value,
            }
        ):
            values["capability_certainty"] = capability_certainty_for(new_cam_type)
    final_purpose = values.get("purpose", cam.purpose)
    final_purpose = getattr(final_purpose, "value", final_purpose)
    if final_purpose != CameraPurpose.OTHER.value:
        values["purpose_custom"] = None

    changes = apply_changes(cam, values)
    if changes:
        record_audit(db, user, action="sites.camera.update", entity_type="camera_inventory",
                     entity_id=cam.id, details={"changes": changes})
        _commit(db, "A camera with this code already exists in this site")
    return _camera_by_id(db, cam.id)


@cameras_router.post("/{camera_id}/archive")
def archive_camera(
    camera_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(MANAGE)),
):
    cam = _get_for_update(db, CameraInventory, camera_id, "Camera inventory record")
    assert_site_access(db, user, cam.site_id)
    _require_active(cam, "Camera")
    blockers = {
        "analytics regions": _count(
            db,
            CameraAnalyticsRegion,
            CameraAnalyticsRegion.camera_inventory_id == cam.id,
            CameraAnalyticsRegion.status == ACTIVE,
        ),
        "enabled camera connections": _count(
            db,
            CameraConnection,
            CameraConnection.camera_inventory_id == cam.id,
            CameraConnection.enabled.is_(True),
        ),
        "active recording retrievals": _count(
            db,
            RecordingRetrievalTask,
            RecordingRetrievalTask.camera_inventory_id == cam.id,
            RecordingRetrievalTask.state.in_(("queued", "downloading")),
        ),
        "enabled runtime cameras": _count(
            db,
            Camera,
            Camera.camera_inventory_id == cam.id,
            Camera.enabled.is_(True),
        ),
    }
    if any(blockers.values()):
        raise HTTPException(
            409,
            "Archive or disable the active "
            + ", ".join(f"{n} {k}" for k, n in blockers.items() if n)
            + " linked to this camera first.",
        )
    cam.status = ARCHIVED
    cam.archived_at = _now()
    # FNC-011: Auto-close any open F09 health incidents so archiving a camera never strands OPEN incidents
    from app.services.health_monitoring.schemas import MonitoredDeviceType
    from app.services.health_monitoring.service import close_open_health_incidents_for_device

    close_open_health_incidents_for_device(
        db,
        device_type=MonitoredDeviceType.CAMERA,
        device_id=cam.id,
        reason_code="RESOLVED_DEVICE_ARCHIVED",
        reason_text=f"Camera '{cam.code}' was archived.",
    )
    record_audit(db, user, action="sites.camera.archive", entity_type="camera_inventory",
                 entity_id=cam.id, details={"code": cam.code})
    db.commit()
    return _camera_by_id(db, cam.id)


@cameras_router.post("/{camera_id}/restore")
def restore_camera(
    camera_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(MANAGE)),
):
    cam = _get(db, CameraInventory, camera_id, "Camera inventory record")
    assert_site_access(db, user, cam.site_id)
    if cam.status == ACTIVE:
        raise HTTPException(409, "Camera is already active")
    _require_active(_get(db, Site, cam.site_id, "Site"), "Site")
    if cam.area_id:
        _require_active(_get(db, SiteArea, cam.area_id, "Area"), "Area")
    if cam.zone_id:
        _require_active(_get(db, SiteZone, cam.zone_id, "Zone"), "Zone")
    cam.status = ACTIVE
    cam.archived_at = None
    record_audit(db, user, action="sites.camera.restore", entity_type="camera_inventory",
                 entity_id=cam.id, details={"code": cam.code})
    db.commit()
    return _camera_by_id(db, cam.id)


routers = (sites_router, areas_router, zones_router, cameras_router)
