"""F10 — Authorized Incident & Case Management service layer.

Strict invariants:
- Never duplicates or mutates F02 Event provenance/review state, F09 DeviceHealthIncident state,
  or F11 VehicleSighting state.
- Enforces private VideoAnalysisJob isolation on case listing, summary counts, detail, activity,
  source linking, and assignment eligibility (non-admins never infer private cases/sources).
- Persists sticky PRIVATE_JOB ownership on IncidentCase permanently even after source unlink,
  and blocks mixing incompatible private-job owners or hijacking another operator's case.
- Enforces atomic optimistic concurrency via SQLAlchemy ``version_id_col = version`` plus
  ``SELECT ... FOR UPDATE`` (converting stale writes into HTTP 409 Conflict).
- Appends immutable CaseActivity entries (protected by DB triggers) for operator chronology
  and AuditLog entries for all security-sensitive workflow actions including notes.
- Enforces human-verification oversight before closing as ``CONFIRMED_ACTION_TAKEN``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from secrets import token_hex
from typing import Any

from sqlalchemy import case as sa_case, exists, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified
from sqlalchemy.orm.exc import StaleDataError

from app.core.permissions import has_permission
from app.core.tenancy import has_site_access
from app.database.models import (
    CameraAnalyticsRegion,
    CameraInventory,
    CaseActivity,
    CaseSourceLink,
    DeviceHealthIncident,
    DeviceHealthState,
    Event,
    EventTrack,
    EvidenceAsset,
    IncidentCase,
    ObjectTrack,
    RecorderDevice,
    Site,
    SiteArea,
    User,
    VehicleSighting,
    VideoAnalysisJob,
)
from app.services.cases.lifecycle import (
    CaseConflictError,
    CaseValidationError,
    assert_case_editable,
    assert_version_matches,
    compute_elapsed_seconds,
    validate_case_transition,
)
from app.services.cases.schemas import (
    CaseAcknowledgeRequest,
    CaseAssignRequest,
    CaseCategory,
    CaseCreateRequest,
    CaseNoteCreateRequest,
    CasePriority,
    CaseResolutionCategory,
    CaseSortOrder,
    CaseSourceLinkRequest,
    CaseSourceRefInput,
    CaseSourceType,
    CaseSourceUnlinkRequest,
    CaseStatus,
    CaseTransitionRequest,
    CaseUpdateRequest,
    DEFAULT_CASE_PAGE_SIZE,
    F10_SCHEMA_VERSION,
    MAX_ACTIVITY_PAGE_SIZE,
    MAX_CASE_PAGE_SIZE,
    sanitize_case_text,
    utc_iso,
)
from app.services.connectivity.state_machine import utcnow
from app.services.health_monitoring.classifier import compute_freshness
from app.services.health_monitoring.schemas import DeviceHealthStatus
from app.services.health_monitoring.service import get_health_policy
from app.services.observations.authorization import (
    VISIBILITY_PRIVATE_JOB,
    VISIBILITY_SHARED_SITE,
    assert_vehicle_sighting_visible,
    visible_case_condition,
)
from app.services.observations.service import validate_f01_context
from app.services.search.service import _classify_evidence_asset, assert_event_visible
from app.services.site_registry import record_audit

_MAX_REF_CODE_ATTEMPTS = 5
_HUMAN_VERIFIED_EVENT_REVIEW_STATUSES = frozenset({"CONFIRMED", "CORRECTED", "MANUAL"})
_HUMAN_VERIFIED_SIGHTING_REVIEW_STATUSES = frozenset({"CONFIRMED", "CORRECTED"})
_VIEWER_REDACTED_DETAIL_KEYS = frozenset(
    {
        "human_verification_override_reason",
        "prior_escalation_reason",
        "reopen_reason",
    }
)


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _generate_reference_code(now: datetime) -> str:
    """Generate a 32-bit random suffix reference code (CASE-YYYYMMDD-XXXXXXXX, 22 chars)."""
    return f"CASE-{now.strftime('%Y%m%d')}-{token_hex(4).upper()}"


def _touch_case_for_version_bump(c: IncidentCase, now: datetime) -> datetime:
    """Ensure ``IncidentCase`` is marked dirty so SQLAlchemy ``version_id_col`` always emits
    an atomic ``UPDATE ... WHERE id = :id AND version = :expected`` incrementing ``version``.
    """
    prev_ts = _ensure_utc(c.updated_at)
    eff_now = (
        now
        if (prev_ts is None or now > prev_ts)
        else (prev_ts + timedelta(microseconds=1))
    )
    c.updated_at = eff_now
    flag_modified(c, "updated_at")
    return eff_now


def _commit_case_mutation(db: Session) -> None:
    """Commit a case mutation and map SQLAlchemy optimistic-lock ``StaleDataError`` to 409."""
    try:
        db.commit()
    except StaleDataError as exc:
        db.rollback()
        raise CaseConflictError(
            "Case was modified by another request. Reload and retry."
        ) from exc


def _case_visibility_condition(user: User) -> Any | None:
    """Return SQL predicate excluding cases with foreign sticky PRIVATE_JOB ownership or foreign private sources."""
    return visible_case_condition(user)


def _get_visible_case_or_404(
    db: Session,
    case_id: str,
    user: User,
    *,
    for_update: bool = False,
) -> IncidentCase:
    conds: list[Any] = [IncidentCase.id == case_id]
    vis = _case_visibility_condition(user)
    if vis is not None:
        conds.append(vis)
    stmt = select(IncidentCase).where(*conds)
    if for_update:
        stmt = stmt.with_for_update()
    row = db.scalar(stmt)
    if row is None:
        raise LookupError("Case not found.")
    return row


def _case_private_job_owners(db: Session, case_id: str) -> set[str]:
    owners: set[str] = set()
    case_row = db.get(IncidentCase, case_id)
    if (
        case_row is not None
        and case_row.visibility_scope == VISIBILITY_PRIVATE_JOB
        and case_row.owner_user_id
    ):
        owners.add(str(case_row.owner_user_id))
    rows = db.scalars(
        select(VideoAnalysisJob.user_id)
        .select_from(CaseSourceLink)
        .join(Event, Event.id == CaseSourceLink.event_id)
        .join(VideoAnalysisJob, VideoAnalysisJob.id == Event.job_id)
        .where(CaseSourceLink.case_id == case_id)
    ).all()
    owners.update(str(uid) for uid in rows if uid)
    persisted_rows = db.scalars(
        select(Event.owner_user_id)
        .select_from(CaseSourceLink)
        .join(Event, Event.id == CaseSourceLink.event_id)
        .where(
            CaseSourceLink.case_id == case_id,
            Event.visibility_scope == VISIBILITY_PRIVATE_JOB,
            Event.owner_user_id.is_not(None),
        )
    ).all()
    owners.update(str(uid) for uid in persisted_rows if uid)
    vs_job_rows = db.scalars(
        select(VideoAnalysisJob.user_id)
        .select_from(CaseSourceLink)
        .join(VehicleSighting, VehicleSighting.id == CaseSourceLink.vehicle_sighting_id)
        .join(VideoAnalysisJob, VideoAnalysisJob.id == VehicleSighting.job_id)
        .where(CaseSourceLink.case_id == case_id)
    ).all()
    owners.update(str(uid) for uid in vs_job_rows if uid)
    vs_persisted_rows = db.scalars(
        select(VehicleSighting.owner_user_id)
        .select_from(CaseSourceLink)
        .join(VehicleSighting, VehicleSighting.id == CaseSourceLink.vehicle_sighting_id)
        .where(
            CaseSourceLink.case_id == case_id,
            VehicleSighting.visibility_scope == VISIBILITY_PRIVATE_JOB,
            VehicleSighting.owner_user_id.is_not(None),
        )
    ).all()
    owners.update(str(uid) for uid in vs_persisted_rows if uid)
    return owners


def _apply_legal_hold_for_case_sources(
    db: Session,
    *,
    event: Event | None = None,
    sighting: VehicleSighting | None = None,
) -> None:
    """PRV-002: Automatically mark case-linked events, sightings, and their evidence assets under legal_hold."""
    asset_ids: set[str] = set()
    if event is not None:
        event.legal_hold = True
        for aid in db.scalars(select(EvidenceAsset.id).where(EvidenceAsset.event_id == event.id)).all():
            asset_ids.add(str(aid))
    if sighting is not None:
        sighting.legal_hold = True
        for aid in (
            sighting.vehicle_crop_evidence_id,
            sighting.plate_crop_evidence_id,
            sighting.full_frame_evidence_id,
        ):
            if aid:
                asset_ids.add(str(aid))
    if asset_ids:
        for asset in db.scalars(select(EvidenceAsset).where(EvidenceAsset.id.in_(asset_ids))).all():
            asset.legal_hold = True


def _validate_active_f01_entities(
    db: Session,
    *,
    site_id: str | None,
    area_id: str | None,
    camera_inventory_id: str | None,
) -> None:
    """Reject archived F01 sites, areas, or cameras when creating a new case."""
    if site_id:
        site = db.get(Site, site_id)
        if site is not None and (site.status or "").upper() != "ACTIVE":
            raise ValueError("Cannot create a case scoped to an archived site.")
    if area_id:
        area = db.get(SiteArea, area_id)
        if area is not None and (area.status or "").upper() != "ACTIVE":
            raise ValueError("Cannot create a case scoped to an archived area.")
    if camera_inventory_id:
        cam = db.get(CameraInventory, camera_inventory_id)
        if cam is not None and (cam.status or "").upper() != "ACTIVE":
            raise ValueError("Cannot create a case scoped to an archived camera.")


def _validate_assignee(
    db: Session,
    assignee_id: str | None,
    *,
    private_job_owners: set[str],
) -> User | None:
    if not assignee_id:
        return None
    target = db.get(User, assignee_id)
    if target is None or not target.is_active:
        raise ValueError("Selected assignee is not an active user.")
    if target.role not in {"admin", "operator"}:
        raise ValueError("Only active administrators or operators can be assigned cases.")
    if (
        target.role != "admin"
        and private_job_owners
        and any(o != str(target.id) for o in private_job_owners)
    ):
        raise ValueError(
            "Selected assignee does not have access to a private analysis source linked to this case."
        )
    return target


def _assert_private_source_link_safe(
    db: Session,
    *,
    case_row: IncidentCase,
    priv_owner: str,
) -> None:
    """Prevent locking out a case's creator/assignee/collaborators or mixing two users' private jobs."""
    if (
        case_row.visibility_scope == VISIBILITY_PRIVATE_JOB
        and case_row.owner_user_id
        and str(case_row.owner_user_id) != priv_owner
    ):
        raise ValueError(
            "Cannot link a private analysis source owned by a different user into this private case."
        )
    existing_owners = _case_private_job_owners(db, case_row.id)
    if any(o != priv_owner for o in existing_owners):
        raise ValueError(
            "Cannot mix private analysis sources owned by different users in the same case."
        )
    if case_row.assignee_id:
        assignee = db.get(User, case_row.assignee_id)
        if assignee is not None and assignee.role != "admin" and str(assignee.id) != priv_owner:
            raise ValueError(
                "Cannot link a private analysis source to a case assigned to a user without access to that job."
            )
    if case_row.created_by_id:
        creator = db.get(User, case_row.created_by_id)
        if creator is not None and creator.role != "admin" and str(creator.id) != priv_owner:
            raise ValueError(
                "Cannot link another user's private analysis source into a case created by a different operator."
            )
    note_author_ids = {
        str(uid)
        for uid in db.scalars(
            select(CaseActivity.actor_id)
            .where(
                CaseActivity.case_id == case_row.id,
                CaseActivity.is_note.is_(True),
                CaseActivity.actor_id.is_not(None),
            )
            .distinct()
        ).all()
        if uid
    }
    foreign_authors = note_author_ids - {priv_owner}
    if foreign_authors:
        non_admin_author = db.scalar(
            select(User.id).where(User.id.in_(foreign_authors), User.role != "admin").limit(1)
        )
        if non_admin_author is not None:
            raise ValueError(
                "Cannot convert a collaborative case containing another operator's notes into a different user's private case."
            )


def _validate_source_for_case(
    db: Session,
    *,
    source_ref: CaseSourceRefInput,
    actor: User,
    case_site_id: str | None,
    existing_event_ids: set[str],
    existing_health_ids: set[str],
    existing_sighting_ids: set[str],
) -> tuple[
    Event | None,
    DeviceHealthIncident | None,
    VehicleSighting | None,
    str | None,
    str | None,
    str | None,
    str | None,
]:
    """Validate source existence, actor authorization, active status, cross-site consistency, and deduplication.

    Returns: ``(event, health_incident, vehicle_sighting, inferred_site_id, inferred_area_id, inferred_cam_id, private_owner_id)``.
    """
    if source_ref.source_type == CaseSourceType.F02_EVENT:
        if source_ref.source_id in existing_event_ids:
            raise CaseConflictError("This F02 event is already linked to the case.")
        ev = db.get(Event, source_ref.source_id)
        if ev is None:
            raise LookupError("Referenced F02 event was not found.")
        try:
            assert_event_visible(db, ev, actor)
        except PermissionError as exc:
            # Never leak private event existence via 403 difference
            raise LookupError("Referenced F02 event was not found.") from exc
        if (ev.status or "").strip().lower() == "archived":
            raise ValueError("Cannot link an archived F02 event to a case.")
        if case_site_id and ev.site_id and ev.site_id != case_site_id:
            raise ValueError("Cannot link an F02 event belonging to a different site.")
        priv_owner: str | None = None
        if ev.visibility_scope == VISIBILITY_PRIVATE_JOB and ev.owner_user_id:
            priv_owner = str(ev.owner_user_id)
        elif ev.job_id:
            job = db.get(VideoAnalysisJob, ev.job_id)
            if job is not None:
                priv_owner = str(job.user_id)
        return ev, None, None, ev.site_id, ev.area_id, ev.camera_inventory_id, priv_owner

    if source_ref.source_type == CaseSourceType.F11_VEHICLE_SIGHTING:
        if source_ref.source_id in existing_sighting_ids:
            raise CaseConflictError("This F11 vehicle sighting is already linked to the case.")
        vs = db.get(VehicleSighting, source_ref.source_id)
        if vs is None:
            raise LookupError("Referenced F11 vehicle sighting was not found.")
        try:
            assert_vehicle_sighting_visible(db, vs, actor)
        except PermissionError as exc:
            raise LookupError("Referenced F11 vehicle sighting was not found.") from exc
        if case_site_id and vs.site_id and vs.site_id != case_site_id:
            raise ValueError("Cannot link an F11 vehicle sighting belonging to a different site.")
        vs_priv_owner: str | None = None
        if vs.visibility_scope == VISIBILITY_PRIVATE_JOB and vs.owner_user_id:
            vs_priv_owner = str(vs.owner_user_id)
        elif vs.job_id:
            job = db.get(VideoAnalysisJob, vs.job_id)
            if job is not None:
                vs_priv_owner = str(job.user_id)
        return None, None, vs, vs.site_id, vs.area_id, vs.camera_inventory_id, vs_priv_owner

    # F09_HEALTH_INCIDENT (explicitly kept separate from F02 Event!)
    if source_ref.source_id in existing_health_ids:
        raise CaseConflictError("This F09 health incident is already linked to the case.")
    inc = db.get(DeviceHealthIncident, source_ref.source_id)
    if inc is None:
        raise LookupError("Referenced F09 health incident was not found.")
    if inc.site_id and not has_site_access(db, actor, inc.site_id):
        raise LookupError("Referenced F09 health incident was not found.")
    if case_site_id and inc.site_id and inc.site_id != case_site_id:
        raise ValueError("Cannot link an F09 health incident belonging to a different site.")
    return None, inc, None, inc.site_id, inc.area_id, inc.camera_inventory_id, None


def _event_is_human_verified(ev: Event) -> bool:
    """Return True iff an F02 event has been affirmatively human-verified (not unreviewed/uncertain/rejected)."""
    prov = (ev.provenance_status or "").strip().upper()
    rev = (ev.effective_review_status or "").strip().upper()
    return prov == "HUMAN_VERIFIED" and rev in _HUMAN_VERIFIED_EVENT_REVIEW_STATUSES


def _sighting_is_human_verified(vs: VehicleSighting) -> bool:
    rev = (vs.review_status or "").strip().upper()
    return rev in _HUMAN_VERIFIED_SIGHTING_REVIEW_STATUSES


def _append_activity(
    db: Session,
    *,
    case_id: str,
    actor: User,
    action: str,
    is_note: bool = False,
    body: str | None = None,
    details: dict[str, Any] | None = None,
    created_at: datetime | None = None,
) -> CaseActivity:
    act = CaseActivity(
        case_id=case_id,
        actor_id=str(actor.id),
        action=action,
        is_note=is_note,
        body=sanitize_case_text(body) if body else None,
        details_json=dict(details or {}),
        created_at=created_at or utcnow(),
    )
    db.add(act)
    return act


def _live_source_link_exists_expr(source_type: CaseSourceType) -> Any:
    """SQL predicate matching only live (non-dangling) CaseSourceLink rows of ``source_type``."""
    if source_type == CaseSourceType.F02_EVENT:
        return exists(
            select(1)
            .select_from(CaseSourceLink)
            .join(Event, Event.id == CaseSourceLink.event_id)
            .where(
                CaseSourceLink.case_id == IncidentCase.id,
                CaseSourceLink.source_type == CaseSourceType.F02_EVENT.value,
            )
        )
    if source_type == CaseSourceType.F11_VEHICLE_SIGHTING:
        return exists(
            select(1)
            .select_from(CaseSourceLink)
            .join(VehicleSighting, VehicleSighting.id == CaseSourceLink.vehicle_sighting_id)
            .where(
                CaseSourceLink.case_id == IncidentCase.id,
                CaseSourceLink.source_type == CaseSourceType.F11_VEHICLE_SIGHTING.value,
            )
        )
    return exists(
        select(1)
        .select_from(CaseSourceLink)
        .join(
            DeviceHealthIncident,
            DeviceHealthIncident.id == CaseSourceLink.health_incident_id,
        )
        .where(
            CaseSourceLink.case_id == IncidentCase.id,
            CaseSourceLink.source_type == CaseSourceType.F09_HEALTH_INCIDENT.value,
        )
    )


# ---------------------------------------------------------------------------
# Metadata & Inbox Summary / Listing
# ---------------------------------------------------------------------------


def get_cases_meta(db: Session, *, user: User) -> dict[str, Any]:
    from app.core.tenancy import site_scope_sql_condition

    site_stmt = select(Site).where(Site.status == "ACTIVE").order_by(Site.name.asc())
    sc = site_scope_sql_condition(Site.id, user, allow_null=False)
    if sc is not None:
        site_stmt = site_stmt.where(sc)
    sites = [{"id": s.id, "name": s.name, "code": s.code} for s in db.scalars(site_stmt).all()]

    area_stmt = select(SiteArea).where(SiteArea.status == "ACTIVE").order_by(SiteArea.name.asc())
    ac = site_scope_sql_condition(SiteArea.site_id, user, allow_null=False)
    if ac is not None:
        area_stmt = area_stmt.where(ac)
    areas = [{"id": a.id, "site_id": a.site_id, "name": a.name} for a in db.scalars(area_stmt).all()]

    cam_stmt = select(CameraInventory).where(CameraInventory.status == "ACTIVE").order_by(CameraInventory.name.asc())
    cc = site_scope_sql_condition(CameraInventory.site_id, user, allow_null=False)
    if cc is not None:
        cam_stmt = cam_stmt.where(cc)
    cameras = [
        {"id": c.id, "site_id": c.site_id, "area_id": c.area_id, "name": c.name, "code": c.code}
        for c in db.scalars(cam_stmt).all()
    ]

    # SEC-012 / PRV-006: Only users with cases.manage (admin/operator) may list assignable staff;
    # read-only viewers do not receive internal staff directory listings.
    if has_permission(user, "cases.manage"):
        assignable_users = [
            {"id": u.id, "name": u.name, "role": u.role}
            for u in db.scalars(
                select(User)
                .where(User.is_active.is_(True), User.role.in_(["admin", "operator"]))
                .order_by(User.name.asc())
            ).all()
        ]
    else:
        assignable_users = []
    return {
        "schema_version": F10_SCHEMA_VERSION,
        "sites": sites,
        "areas": areas,
        "cameras": cameras,
        "assignable_users": assignable_users,
        "statuses": [s.value for s in CaseStatus],
        "priorities": [p.value for p in CasePriority],
        "categories": [c.value for c in CaseCategory],
        "source_types": [t.value for t in CaseSourceType],
        "resolution_categories": [r.value for r in CaseResolutionCategory],
        "permissions": {
            "can_manage": has_permission(user, "cases.manage"),
            "can_reopen": has_permission(user, "cases.reopen"),
            "can_resolve_escalated": user.role == "admin",
        },
        "disclosures": [
            "A case is an operator investigation/accountability record — not proof that an event occurred or of real-world threat/identity.",
            "Updating or resolving a case never rewrites F02 event provenance/review state or F09 health-incident telemetry.",
            "Device recovery in F09 or event review in F02 never automatically resolves an operator case.",
            "Closing a case as CONFIRMED_ACTION_TAKEN requires at least one human-verified linked event (or an audited administrator override).",
        ],
    }


def list_cases(
    db: Session,
    *,
    user: User,
    status: CaseStatus | None = None,
    priority: CasePriority | None = None,
    category: CaseCategory | None = None,
    assignee_id: str | None = None,
    unassigned_only: bool = False,
    escalated_only: bool = False,
    site_id: str | None = None,
    area_id: str | None = None,
    camera_inventory_id: str | None = None,
    source_type: CaseSourceType | None = None,
    from_time: datetime | None = None,
    to_time: datetime | None = None,
    sort_by: CaseSortOrder = CaseSortOrder.UPDATED_DESC,
    limit: int = DEFAULT_CASE_PAGE_SIZE,
    offset: int = 0,
) -> dict[str, Any]:
    """Authorized paginated inbox with summary counters and zero N+1 batched enrichment."""
    can_manage = has_permission(user, "cases.manage")
    base_conds: list[Any] = []
    vis = _case_visibility_condition(user)
    if vis is not None:
        base_conds.append(vis)

    # Scoped summary counters across visible cases (before pagination/status filter)
    summary_conds = list(base_conds)
    if site_id:
        summary_conds.append(IncidentCase.site_id == site_id)
    if area_id:
        summary_conds.append(IncidentCase.area_id == area_id)
    if camera_inventory_id:
        summary_conds.append(IncidentCase.camera_inventory_id == camera_inventory_id)

    status_rows = db.execute(
        select(IncidentCase.status, func.count(IncidentCase.id))
        .where(*summary_conds)
        .group_by(IncidentCase.status)
    ).all()
    counts_by_status = {s.value: 0 for s in CaseStatus}
    for st_k, cnt in status_rows:
        counts_by_status[str(st_k)] = int(cnt)

    unassigned_open = int(
        db.scalar(
            select(func.count(IncidentCase.id)).where(
                *summary_conds,
                IncidentCase.status != CaseStatus.RESOLVED.value,
                IncidentCase.assignee_id.is_(None),
            )
        )
        or 0
    )

    # Apply inbox filters
    conds = list(summary_conds)
    if status is not None:
        conds.append(IncidentCase.status == status.value)
    if priority is not None:
        conds.append(IncidentCase.priority == priority.value)
    if category is not None:
        conds.append(IncidentCase.category == category.value)
    if unassigned_only:
        conds.append(IncidentCase.assignee_id.is_(None))
    elif assignee_id:
        conds.append(IncidentCase.assignee_id == assignee_id)
    if escalated_only:
        conds.append(IncidentCase.status == CaseStatus.ESCALATED.value)
    if source_type is not None:
        conds.append(_live_source_link_exists_expr(source_type))
    if from_time is not None:
        conds.append(IncidentCase.created_at >= _ensure_utc(from_time))
    if to_time is not None:
        conds.append(IncidentCase.created_at <= _ensure_utc(to_time))

    total = int(db.scalar(select(func.count(IncidentCase.id)).where(*conds)) or 0)

    if sort_by == CaseSortOrder.CREATED_DESC:
        order_cols = [IncidentCase.created_at.desc(), IncidentCase.id.asc()]
    elif sort_by == CaseSortOrder.CREATED_ASC:
        order_cols = [IncidentCase.created_at.asc(), IncidentCase.id.asc()]
    elif sort_by == CaseSortOrder.PRIORITY_DESC:
        prio_rank = sa_case(
            {"CRITICAL": 4, "HIGH": 3, "NORMAL": 2, "LOW": 1},
            value=IncidentCase.priority,
            else_=0,
        )
        order_cols = [prio_rank.desc(), IncidentCase.updated_at.desc(), IncidentCase.id.asc()]
    else:
        order_cols = [IncidentCase.updated_at.desc(), IncidentCase.id.asc()]

    lim = max(1, min(MAX_CASE_PAGE_SIZE, int(limit)))
    off = max(0, int(offset))
    rows = list(
        db.scalars(select(IncidentCase).where(*conds).order_by(*order_cols).offset(off).limit(lim)).all()
    )

    items = _serialize_case_rows_batched(db, rows, can_manage=can_manage)
    return {
        "schema_version": F10_SCHEMA_VERSION,
        "summary": {
            "total_visible": sum(counts_by_status.values()),
            "by_status": counts_by_status,
            "unassigned_open": unassigned_open,
            "escalated_open": counts_by_status.get(CaseStatus.ESCALATED.value, 0),
        },
        "items": items,
        "total": total,
        "limit": lim,
        "offset": off,
    }


def _serialize_case_rows_batched(
    db: Session,
    rows: list[IncidentCase],
    *,
    can_manage: bool = True,
) -> list[dict[str, Any]]:
    if not rows:
        return []
    case_ids = [r.id for r in rows]
    site_ids = {r.site_id for r in rows if r.site_id}
    area_ids = {r.area_id for r in rows if r.area_id}
    cam_ids = {r.camera_inventory_id for r in rows if r.camera_inventory_id}
    user_ids = {
        uid
        for r in rows
        for uid in (r.created_by_id, r.assignee_id, r.acknowledged_by_id, r.escalated_by_id, r.resolved_by_id)
        if uid
    }

    sites = {s.id: s.name for s in db.scalars(select(Site).where(Site.id.in_(site_ids))).all()} if site_ids else {}
    areas = {a.id: a.name for a in db.scalars(select(SiteArea).where(SiteArea.id.in_(area_ids))).all()} if area_ids else {}
    cams = {c.id: c.name for c in db.scalars(select(CameraInventory).where(CameraInventory.id.in_(cam_ids))).all()} if cam_ids else {}
    users = {u.id: {"id": u.id, "name": u.name, "role": u.role} for u in db.scalars(select(User).where(User.id.in_(user_ids))).all()} if user_ids else {}

    # Count ONLY live (non-dangling) source links via outer joins to target tables so list_cases
    # source_counts always equals get_case_detail even if legacy ghost links exist.
    live_link_rows = db.execute(
        select(
            CaseSourceLink.case_id,
            func.count(Event.id).label("f02_cnt"),
            func.count(DeviceHealthIncident.id).label("f09_cnt"),
            func.count(VehicleSighting.id).label("f11_cnt"),
        )
        .select_from(CaseSourceLink)
        .outerjoin(Event, Event.id == CaseSourceLink.event_id)
        .outerjoin(
            DeviceHealthIncident,
            DeviceHealthIncident.id == CaseSourceLink.health_incident_id,
        )
        .outerjoin(
            VehicleSighting,
            VehicleSighting.id == CaseSourceLink.vehicle_sighting_id,
        )
        .where(CaseSourceLink.case_id.in_(case_ids))
        .group_by(CaseSourceLink.case_id)
    ).all()
    links_by_case: dict[str, tuple[int, int, int]] = {
        str(cid): (int(f02_cnt or 0), int(f09_cnt or 0), int(f11_cnt or 0))
        for cid, f02_cnt, f09_cnt, f11_cnt in live_link_rows
    }

    out: list[dict[str, Any]] = []
    for c in rows:
        f02_cnt, f09_cnt, f11_cnt = links_by_case.get(c.id, (0, 0, 0))
        out.append(
            {
                "id": c.id,
                "reference_code": c.reference_code,
                "title": c.title,
                "description": c.description,
                "category": c.category,
                "priority": c.priority,
                "status": c.status,
                "version": c.version,
                "site_id": c.site_id,
                "site_name": sites.get(c.site_id or ""),
                "area_id": c.area_id,
                "area_name": areas.get(c.area_id or ""),
                "camera_inventory_id": c.camera_inventory_id,
                "camera_name": cams.get(c.camera_inventory_id or ""),
                "created_by": users.get(c.created_by_id or ""),
                "assignee": users.get(c.assignee_id or ""),
                "assigned_at": utc_iso(c.assigned_at),
                "acknowledged_by": users.get(c.acknowledged_by_id or ""),
                "acknowledged_at": utc_iso(c.acknowledged_at),
                "escalation_level": c.escalation_level,
                "escalated_by": users.get(c.escalated_by_id or ""),
                "escalated_at": utc_iso(c.escalated_at),
                "escalation_target_role": c.escalation_target_role,
                # PRV-006: Withhold internal escalation/resolution prose from read-only viewers.
                "escalation_reason": c.escalation_reason if can_manage else None,
                "resolved_by": users.get(c.resolved_by_id or ""),
                "resolved_at": utc_iso(c.resolved_at),
                "resolution_category": c.resolution_category,
                "resolution_summary": c.resolution_summary if can_manage else None,
                "reopen_count": c.reopen_count,
                "source_counts": {
                    "f02_events": f02_cnt,
                    "f09_health_incidents": f09_cnt,
                    "f11_vehicle_sightings": f11_cnt,
                    "total": f02_cnt + f09_cnt + f11_cnt,
                },
                "created_at": utc_iso(c.created_at),
                "updated_at": utc_iso(c.updated_at),
            }
        )
    return out


# ---------------------------------------------------------------------------
# Case Detail & Activity Timeline
# ---------------------------------------------------------------------------


def get_case_detail(db: Session, *, case_id: str, user: User) -> dict[str, Any]:
    can_manage = has_permission(user, "cases.manage")
    c = _get_visible_case_or_404(db, case_id, user)
    base = _serialize_case_rows_batched(db, [c], can_manage=can_manage)[0]

    links = list(
        db.scalars(
            select(CaseSourceLink)
            .where(CaseSourceLink.case_id == c.id)
            .order_by(CaseSourceLink.linked_at.asc())
        ).all()
    )

    event_links = [
        lk for lk in links if lk.source_type == CaseSourceType.F02_EVENT.value and lk.event_id
    ]
    health_links = [
        lk
        for lk in links
        if lk.source_type == CaseSourceType.F09_HEALTH_INCIDENT.value and lk.health_incident_id
    ]
    sighting_links = [
        lk
        for lk in links
        if lk.source_type == CaseSourceType.F11_VEHICLE_SIGHTING.value and lk.vehicle_sighting_id
    ]

    from app.services.vehicles.privacy import (
        asset_contains_plate_pii,
        can_read_full_plate,
        redact_plate_text_for_viewer,
    )

    can_full_plate = can_read_full_plate(user)

    # Enrich F02 Events (batched, read-only, no artificial .limit(100) truncation)
    f02_sources: list[dict[str, Any]] = []
    if event_links:
        ev_ids = [lk.event_id for lk in event_links if lk.event_id]
        events_map = {e.id: e for e in db.scalars(select(Event).where(Event.id.in_(ev_ids))).all()}
        reg_ids = {e.analytics_region_id for e in events_map.values() if e.analytics_region_id}
        regs = (
            {r.id: r for r in db.scalars(select(CameraAnalyticsRegion).where(CameraAnalyticsRegion.id.in_(reg_ids))).all()}
            if reg_ids
            else {}
        )

        ev_assets = list(
            db.scalars(
                select(EvidenceAsset)
                .where(EvidenceAsset.event_id.in_(ev_ids))
                .order_by(EvidenceAsset.created_at.asc(), EvidenceAsset.id.asc())
            ).all()
        )
        assets_by_ev: dict[str, list[dict[str, Any]]] = {}
        for asset in ev_assets:
            if not can_full_plate and asset_contains_plate_pii(asset):
                continue
            if asset.event_id:
                assets_by_ev.setdefault(asset.event_id, []).append(_classify_evidence_asset(asset))

        track_rows = db.execute(
            select(
                EventTrack.event_id,
                ObjectTrack.id,
                ObjectTrack.track_scope,
                ObjectTrack.tracker_track_id,
                ObjectTrack.class_name,
                ObjectTrack.model_role,
            )
            .join(ObjectTrack, ObjectTrack.id == EventTrack.track_id)
            .where(EventTrack.event_id.in_(ev_ids))
            .order_by(ObjectTrack.id.asc())
        ).all()
        tracks_by_ev: dict[str, list[dict[str, Any]]] = {}
        for ev_id, tid, scope, local_id, cname, role in track_rows:
            tracks_by_ev.setdefault(str(ev_id), []).append(
                {
                    "id": tid,
                    "source_scoped_label": f"{scope} · {local_id}",
                    "class_name": cname,
                    "model_role": role,
                }
            )

        for lk in event_links:
            ev = events_map.get(lk.event_id or "")
            if ev is None:
                continue
            reg = regs.get(ev.analytics_region_id or "")
            proposal = ev.original_proposal_json if isinstance(ev.original_proposal_json, dict) else {}
            f02_sources.append(
                {
                    "link_id": lk.id,
                    "source_type": CaseSourceType.F02_EVENT.value,
                    "linked_at": utc_iso(lk.linked_at),
                    "event_id": ev.id,
                    "title": ev.title if can_full_plate else redact_plate_text_for_viewer(ev.title),
                    "event_type": ev.event_type,
                    "severity": ev.severity,
                    "origin": ev.origin,
                    "provenance_status": ev.provenance_status,
                    "effective_review_status": ev.effective_review_status,
                    "object_class": ev.object_class,
                    "confidence": ev.confidence,
                    "occurred_at": utc_iso(ev.occurred_at),
                    "timestamp_quality": ev.timestamp_quality,
                    "site_id": ev.site_id,
                    "camera_inventory_id": ev.camera_inventory_id,
                    "analytics_region_id": ev.analytics_region_id,
                    "analytics_region_name": reg.name if reg else proposal.get("region_name"),
                    "analytics_region_config_version": proposal.get("region_config_version") or (reg.config_version if reg else None),
                    "linked_tracks": tracks_by_ev.get(ev.id, []),
                    "evidence_assets": assets_by_ev.get(ev.id, []),
                    "provenance_notice": "Original F02 event provenance and review state are read-only and never overwritten by case status.",
                }
            )

    # Enrich F09 Health Incidents separately with LIVE freshness evaluation (stale HEALTHY -> UNKNOWN!)
    f09_sources: list[dict[str, Any]] = []
    if health_links:
        now = utcnow()
        health_policy = get_health_policy(db)
        inc_ids = [lk.health_incident_id for lk in health_links if lk.health_incident_id]
        incs_map = {
            i.id: i
            for i in db.scalars(
                select(DeviceHealthIncident).where(DeviceHealthIncident.id.in_(inc_ids))
            ).all()
        }
        cam_ids = {i.camera_inventory_id for i in incs_map.values() if i.camera_inventory_id}
        rec_ids = {i.recorder_id for i in incs_map.values() if i.recorder_id}
        cam_names = (
            {x.id: x.name for x in db.scalars(select(CameraInventory).where(CameraInventory.id.in_(cam_ids))).all()}
            if cam_ids
            else {}
        )
        rec_names = (
            {x.id: x.name for x in db.scalars(select(RecorderDevice).where(RecorderDevice.id.in_(rec_ids))).all()}
            if rec_ids
            else {}
        )
        dev_ids = {i.device_id for i in incs_map.values()}
        states = (
            {
                (s.device_type, s.device_id): s
                for s in db.scalars(
                    select(DeviceHealthState).where(DeviceHealthState.device_id.in_(dev_ids))
                ).all()
            }
            if dev_ids
            else {}
        )

        for lk in health_links:
            inc = incs_map.get(lk.health_incident_id or "")
            if inc is None:
                continue
            cur_st = states.get((inc.device_type, inc.device_id))
            if cur_st is not None:
                try:
                    stored_enum = DeviceHealthStatus(cur_st.health_status)
                except ValueError:
                    stored_enum = DeviceHealthStatus.UNKNOWN
                freshness = compute_freshness(
                    cur_st.checked_at,
                    now=now,
                    stale_threshold_seconds=health_policy.stale_threshold_seconds,
                    stored_status=stored_enum,
                )
                eff_health_status = freshness["effective_status"]
                raw_health_status = cur_st.health_status
                is_stale = bool(freshness["is_stale"])
                freshness_label = str(freshness["freshness_label"])
            else:
                eff_health_status = "UNKNOWN"
                raw_health_status = "UNKNOWN"
                is_stale = True
                freshness_label = "never_checked"

            f09_sources.append(
                {
                    "link_id": lk.id,
                    "source_type": CaseSourceType.F09_HEALTH_INCIDENT.value,
                    "linked_at": utc_iso(lk.linked_at),
                    "health_incident_id": inc.id,
                    "device_type": inc.device_type,
                    "device_id": inc.device_id,
                    "device_name": cam_names.get(inc.camera_inventory_id or "") or rec_names.get(inc.recorder_id or "") or inc.device_id,
                    "incident_state": inc.state,
                    "check_type": inc.check_type,
                    "opened_at": utc_iso(inc.opened_at),
                    "resolved_at": utc_iso(inc.resolved_at),
                    "duration_seconds": inc.duration_seconds,
                    "duration_uncertain": inc.duration_uncertain,
                    "open_reason_code": inc.open_reason_code,
                    "open_sanitized_reason": inc.open_sanitized_reason,
                    "current_device_health_status": eff_health_status,
                    "current_device_raw_status": raw_health_status,
                    "current_device_is_stale": is_stale,
                    "current_device_freshness_label": freshness_label,
                    "current_device_checked_at": utc_iso(cur_st.checked_at) if cur_st else None,
                    "recovery_notice": "F09 device recovery is operational telemetry only and never auto-resolves this case.",
                }
            )

    # Enrich F11 Vehicle Sightings (respecting PRV-001 viewer plate masking)
    f11_sources: list[dict[str, Any]] = []
    if sighting_links:
        from app.services.vehicles.plates import mask_plate_for_viewer

        vs_ids = [lk.vehicle_sighting_id for lk in sighting_links if lk.vehicle_sighting_id]
        vs_map = {
            s.id: s
            for s in db.scalars(
                select(VehicleSighting).where(VehicleSighting.id.in_(vs_ids))
            ).all()
        }
        for lk in sighting_links:
            vs = vs_map.get(lk.vehicle_sighting_id or "")
            if vs is None:
                continue
            raw_plate = vs.verified_plate or vs.normalized_plate or vs.raw_ocr_text
            display_plate = (
                raw_plate
                if can_full_plate
                else (mask_plate_for_viewer(raw_plate) if raw_plate else None)
            )
            f11_sources.append(
                {
                    "link_id": lk.id,
                    "source_type": CaseSourceType.F11_VEHICLE_SIGHTING.value,
                    "linked_at": utc_iso(lk.linked_at),
                    "vehicle_sighting_id": vs.id,
                    "plate_display": display_plate,
                    "plate_masked": not can_full_plate,
                    "plate_confidence": vs.plate_confidence,
                    "vehicle_type": vs.vehicle_type,
                    "vehicle_color": vs.vehicle_color,
                    "review_status": vs.review_status,
                    "first_seen_at": utc_iso(vs.first_seen_at),
                    "last_seen_at": utc_iso(vs.last_seen_at),
                    "site_id": vs.site_id,
                    "camera_inventory_id": vs.camera_inventory_id,
                    "provenance_notice": "ANPR reads are probabilistic model proposals — never proof of vehicle ownership or driver identity.",
                }
            )

    # Align source_counts strictly with live returned sources (zero ghost-link drift)
    base["source_counts"] = {
        "f02_events": len(f02_sources),
        "f09_health_incidents": len(f09_sources),
        "f11_vehicle_sightings": len(f11_sources),
        "total": len(f02_sources) + len(f09_sources) + len(f11_sources),
    }

    act_page = get_case_activity(db, case_id=c.id, user=user, limit=50, offset=0)
    raw_prior = list(c.prior_resolutions_json or [])

    return {
        **base,
        # PRV-006: Withhold internal prior resolution summaries & reopen reasons from viewers.
        "prior_resolutions": raw_prior if can_manage else [],
        "prior_resolutions_count": len(raw_prior),
        "f02_event_sources": f02_sources,
        "f09_health_sources": f09_sources,
        "f11_vehicle_sources": f11_sources,
        "recent_activity": act_page["items"],
        "activity_total": act_page["total"],
        "elapsed_metrics": {
            "time_to_acknowledge_seconds": compute_elapsed_seconds(c.created_at, c.acknowledged_at),
            "time_to_resolve_seconds": compute_elapsed_seconds(c.created_at, c.resolved_at),
            "metric_note": "Elapsed calendar time only (not business-hours SLA compliance).",
        },
    }


def get_case_activity(
    db: Session,
    *,
    case_id: str,
    user: User,
    notes_only: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    _get_visible_case_or_404(db, case_id, user)
    can_manage = has_permission(user, "cases.manage")
    conds: list[Any] = [CaseActivity.case_id == case_id]
    # SEC-012 / PRV-006: Internal investigation notes are hidden from read-only viewers.
    if not can_manage:
        conds.append(CaseActivity.is_note.is_(False))
    if notes_only:
        conds.append(CaseActivity.is_note.is_(True))

    lim = max(1, min(MAX_ACTIVITY_PAGE_SIZE, int(limit)))
    off = max(0, int(offset))
    total = int(db.scalar(select(func.count(CaseActivity.id)).where(*conds)) or 0)
    rows = list(
        db.scalars(
            select(CaseActivity)
            .where(*conds)
            .order_by(CaseActivity.created_at.asc(), CaseActivity.id.asc())
            .offset(off)
            .limit(lim)
        ).all()
    )
    actor_ids = {r.actor_id for r in rows if r.actor_id}
    actors = (
        {u.id: {"id": u.id, "name": u.name, "role": u.role} for u in db.scalars(select(User).where(User.id.in_(actor_ids))).all()}
        if actor_ids
        else {}
    )
    items: list[dict[str, Any]] = []
    for r in rows:
        raw_details = dict(r.details_json or {})
        if not can_manage:
            safe_details = {
                k: v for k, v in raw_details.items() if k not in _VIEWER_REDACTED_DETAIL_KEYS
            }
        else:
            safe_details = raw_details
        items.append(
            {
                "id": r.id,
                "action": r.action,
                "is_note": r.is_note,
                # PRV-006: Redact free-text operator notes/reasons/resolution summaries for viewers.
                "body": r.body if can_manage else None,
                "details": safe_details,
                "actor": actors.get(r.actor_id or ""),
                "created_at": utc_iso(r.created_at),
            }
        )
    return {
        "case_id": case_id,
        "items": items,
        "total": total,
        "limit": lim,
        "offset": off,
    }


# ---------------------------------------------------------------------------
# Case Mutations (Atomic Optimistic Concurrency + Audit + Append-Only Activity)
# ---------------------------------------------------------------------------


def create_case(db: Session, *, req: CaseCreateRequest, actor: User) -> dict[str, Any]:
    now = utcnow()
    ctx = validate_f01_context(
        db,
        site_id=req.site_id,
        area_id=req.area_id,
        camera_inventory_id=req.camera_inventory_id,
    )
    eff_site = ctx["site_id"]
    eff_area = ctx["area_id"]
    eff_cam = ctx["camera_inventory_id"]
    _validate_active_f01_entities(
        db,
        site_id=eff_site,
        area_id=eff_area,
        camera_inventory_id=eff_cam,
    )

    # Validate all initial source links before persisting anything
    validated_links: list[
        tuple[CaseSourceType, Event | None, DeviceHealthIncident | None, VehicleSighting | None]
    ] = []
    seen_events: set[str] = set()
    seen_health: set[str] = set()
    seen_sightings: set[str] = set()
    private_owners: set[str] = set()

    for src_ref in req.sources:
        ev, inc, vs, s_site, s_area, s_cam, priv_owner = _validate_source_for_case(
            db,
            source_ref=src_ref,
            actor=actor,
            case_site_id=eff_site,
            existing_event_ids=seen_events,
            existing_health_ids=seen_health,
            existing_sighting_ids=seen_sightings,
        )
        if not eff_site and s_site:
            eff_site = s_site
        if not eff_area and s_area and (not eff_site or s_site == eff_site):
            eff_area = s_area
        if not eff_cam and s_cam and (not eff_site or s_site == eff_site):
            eff_cam = s_cam
        if ev is not None:
            seen_events.add(ev.id)
        if inc is not None:
            seen_health.add(inc.id)
        if vs is not None:
            seen_sightings.add(vs.id)
        if priv_owner:
            private_owners.add(priv_owner)
        validated_links.append((src_ref.source_type, ev, inc, vs))

    _validate_active_f01_entities(
        db,
        site_id=eff_site,
        area_id=eff_area,
        camera_inventory_id=eff_cam,
    )

    if len(private_owners) > 1:
        raise ValueError(
            "Cannot mix private analysis sources owned by different users in the same case."
        )

    assignee = _validate_assignee(db, req.assignee_id, private_job_owners=private_owners)

    case_vis_scope = VISIBILITY_PRIVATE_JOB if private_owners else VISIBILITY_SHARED_SITE
    case_owner_id = next(iter(private_owners)) if private_owners else None

    case_row: IncidentCase | None = None
    ref_code = ""
    for attempt in range(_MAX_REF_CODE_ATTEMPTS):
        ref_code = _generate_reference_code(now)
        candidate = IncidentCase(
            reference_code=ref_code,
            title=sanitize_case_text(req.title, max_len=200),
            description=sanitize_case_text(req.description, max_len=4000) if req.description else None,
            category=req.category.value,
            priority=req.priority.value,
            status=CaseStatus.OPEN.value,
            version=1,
            site_id=eff_site,
            area_id=eff_area,
            camera_inventory_id=eff_cam,
            created_by_id=str(actor.id),
            visibility_scope=case_vis_scope,
            owner_user_id=case_owner_id,
            assignee_id=str(assignee.id) if assignee else None,
            assigned_at=now if assignee else None,
            prior_resolutions_json=[],
            created_at=now,
            updated_at=now,
        )
        try:
            with db.begin_nested():
                db.add(candidate)
                db.flush()
            case_row = candidate
            break
        except IntegrityError as exc:
            if attempt + 1 >= _MAX_REF_CODE_ATTEMPTS:
                raise CaseConflictError(
                    "Unable to allocate a unique case reference code after retries."
                ) from exc
    assert case_row is not None

    for stype, ev, inc, vs in validated_links:
        _apply_legal_hold_for_case_sources(db, event=ev, sighting=vs)
        db.add(
            CaseSourceLink(
                case_id=case_row.id,
                source_type=stype.value,
                event_id=ev.id if ev else None,
                health_incident_id=inc.id if inc else None,
                vehicle_sighting_id=vs.id if vs else None,
                linked_by_id=str(actor.id),
                linked_at=now,
            )
        )

    _append_activity(
        db,
        case_id=case_row.id,
        actor=actor,
        action="CASE_CREATED",
        details={
            "reference_code": ref_code,
            "priority": case_row.priority,
            "category": case_row.category,
            "initial_sources_count": len(validated_links),
            "assignee_id": case_row.assignee_id,
            "visibility_scope": case_vis_scope,
        },
        created_at=now,
    )
    record_audit(
        db,
        user=actor,
        action="cases.created",
        entity_type="incident_case",
        entity_id=case_row.id,
        details={"reference_code": ref_code, "priority": case_row.priority, "sources": len(validated_links)},
    )
    db.commit()
    return get_case_detail(db, case_id=case_row.id, user=actor)


def update_case_metadata(db: Session, *, case_id: str, req: CaseUpdateRequest, actor: User) -> dict[str, Any]:
    c = _get_visible_case_or_404(db, case_id, actor, for_update=True)
    assert_case_editable(CaseStatus(c.status), "update metadata")
    assert_version_matches(c.version, req.expected_version)

    changes: dict[str, Any] = {}
    if req.title is not None:
        cleaned = sanitize_case_text(req.title, max_len=200)
        if cleaned != c.title:
            changes["title"] = {"from": c.title, "to": cleaned}
            c.title = cleaned
    if req.description is not None:
        cleaned_d = sanitize_case_text(req.description, max_len=4000) or None
        if cleaned_d != c.description:
            changes["description"] = "updated"
            c.description = cleaned_d
    if req.category is not None and req.category.value != c.category:
        changes["category"] = {"from": c.category, "to": req.category.value}
        c.category = req.category.value
    if req.priority is not None and req.priority.value != c.priority:
        changes["priority"] = {"from": c.priority, "to": req.priority.value}
        c.priority = req.priority.value

    if changes:
        now = _touch_case_for_version_bump(c, utcnow())
        _append_activity(
            db,
            case_id=c.id,
            actor=actor,
            action="METADATA_UPDATED",
            body=req.reason,
            details={"changes": changes},
            created_at=now,
        )
        record_audit(
            db,
            user=actor,
            action="cases.updated",
            entity_type="incident_case",
            entity_id=c.id,
            details={"changes": changes},
        )
        _commit_case_mutation(db)
    return get_case_detail(db, case_id=c.id, user=actor)


def assign_case(db: Session, *, case_id: str, req: CaseAssignRequest, actor: User) -> dict[str, Any]:
    c = _get_visible_case_or_404(db, case_id, actor, for_update=True)
    assert_case_editable(CaseStatus(c.status), "change assignment")
    assert_version_matches(c.version, req.expected_version)

    priv_owners = _case_private_job_owners(db, c.id)
    target_user = _validate_assignee(db, req.assignee_id, private_job_owners=priv_owners)

    prev_assignee = c.assignee_id
    new_assignee = str(target_user.id) if target_user else None
    if prev_assignee == new_assignee:
        return get_case_detail(db, case_id=c.id, user=actor)

    now = _touch_case_for_version_bump(c, utcnow())
    c.assignee_id = new_assignee
    c.assigned_at = now if new_assignee else None

    action_name = "UNASSIGNED" if new_assignee is None else ("REASSIGNED" if prev_assignee else "ASSIGNED")
    _append_activity(
        db,
        case_id=c.id,
        actor=actor,
        action=action_name,
        body=req.reason,
        details={"previous_assignee_id": prev_assignee, "new_assignee_id": new_assignee},
        created_at=now,
    )
    record_audit(
        db,
        user=actor,
        action=f"cases.{action_name.lower()}",
        entity_type="incident_case",
        entity_id=c.id,
        details={"previous_assignee_id": prev_assignee, "new_assignee_id": new_assignee},
    )
    _commit_case_mutation(db)
    return get_case_detail(db, case_id=c.id, user=actor)


def acknowledge_case(db: Session, *, case_id: str, req: CaseAcknowledgeRequest, actor: User) -> dict[str, Any]:
    """Record acknowledgement idempotently without silently assigning the case or discarding notes."""
    c = _get_visible_case_or_404(db, case_id, actor, for_update=True)
    assert_case_editable(CaseStatus(c.status), "acknowledge")
    assert_version_matches(c.version, req.expected_version)

    cleaned_note = sanitize_case_text(req.note, max_len=1000) if req.note else ""

    # Already acknowledged: stay idempotent if no note; otherwise persist note instead of discarding!
    if c.acknowledged_at is not None:
        if cleaned_note:
            now = _touch_case_for_version_bump(c, utcnow())
            _append_activity(
                db,
                case_id=c.id,
                actor=actor,
                action="ACKNOWLEDGEMENT_NOTE_ADDED",
                is_note=True,
                body=cleaned_note,
                details={"already_acknowledged": True},
                created_at=now,
            )
            record_audit(
                db,
                user=actor,
                action="cases.note_added",
                entity_type="incident_case",
                entity_id=c.id,
                details={"via": "repeat_acknowledge", "note_length": len(cleaned_note)},
            )
            _commit_case_mutation(db)
        return get_case_detail(db, case_id=c.id, user=actor)

    next_status = validate_case_transition(CaseStatus(c.status), "acknowledge")
    prev_status = c.status
    now = _touch_case_for_version_bump(c, utcnow())
    c.status = next_status.value
    c.acknowledged_by_id = str(actor.id)
    c.acknowledged_at = now

    _append_activity(
        db,
        case_id=c.id,
        actor=actor,
        action="ACKNOWLEDGED",
        body=cleaned_note or None,
        details={"previous_status": prev_status, "new_status": c.status},
        created_at=now,
    )
    record_audit(
        db,
        user=actor,
        action="cases.acknowledged",
        entity_type="incident_case",
        entity_id=c.id,
        details={"previous_status": prev_status, "new_status": c.status},
    )
    _commit_case_mutation(db)
    return get_case_detail(db, case_id=c.id, user=actor)


def add_case_note(db: Session, *, case_id: str, req: CaseNoteCreateRequest, actor: User) -> dict[str, Any]:
    """Append an immutable, version-checked, audited investigation note (never modifies source records)."""
    c = _get_visible_case_or_404(db, case_id, actor, for_update=True)
    assert_case_editable(CaseStatus(c.status), "add investigation note")
    assert_version_matches(c.version, req.expected_version)

    now = _touch_case_for_version_bump(c, utcnow())
    cleaned = sanitize_case_text(req.body, max_len=4000)
    _append_activity(
        db,
        case_id=c.id,
        actor=actor,
        action="NOTE_ADDED",
        is_note=True,
        body=cleaned,
        created_at=now,
    )
    record_audit(
        db,
        user=actor,
        action="cases.note_added",
        entity_type="incident_case",
        entity_id=c.id,
        details={"note_length": len(cleaned)},
    )
    _commit_case_mutation(db)
    return get_case_detail(db, case_id=c.id, user=actor)


def link_case_source(db: Session, *, case_id: str, req: CaseSourceLinkRequest, actor: User) -> dict[str, Any]:
    c = _get_visible_case_or_404(db, case_id, actor, for_update=True)
    assert_case_editable(CaseStatus(c.status), "link source")
    assert_version_matches(c.version, req.expected_version)

    existing_links = list(db.scalars(select(CaseSourceLink).where(CaseSourceLink.case_id == c.id)).all())
    ev_ids = {lk.event_id for lk in existing_links if lk.event_id}
    hi_ids = {lk.health_incident_id for lk in existing_links if lk.health_incident_id}
    vs_ids = {lk.vehicle_sighting_id for lk in existing_links if lk.vehicle_sighting_id}

    ev, inc, vs, s_site, _, _, priv_owner = _validate_source_for_case(
        db,
        source_ref=req.source,
        actor=actor,
        case_site_id=c.site_id,
        existing_event_ids=ev_ids,
        existing_health_ids=hi_ids,
        existing_sighting_ids=vs_ids,
    )
    # PRV-006: Prevent private-source linking from locking out another operator or mixing private owners!
    if priv_owner:
        _assert_private_source_link_safe(db, case_row=c, priv_owner=priv_owner)

    now = _touch_case_for_version_bump(c, utcnow())
    if not c.site_id and s_site:
        c.site_id = s_site
    if priv_owner:
        c.visibility_scope = VISIBILITY_PRIVATE_JOB
        c.owner_user_id = priv_owner
    _apply_legal_hold_for_case_sources(db, event=ev, sighting=vs)
    db.add(
        CaseSourceLink(
            case_id=c.id,
            source_type=req.source.source_type.value,
            event_id=ev.id if ev else None,
            health_incident_id=inc.id if inc else None,
            vehicle_sighting_id=vs.id if vs else None,
            linked_by_id=str(actor.id),
            linked_at=now,
        )
    )

    _append_activity(
        db,
        case_id=c.id,
        actor=actor,
        action="SOURCE_LINKED",
        body=req.reason,
        details={
            "source_type": req.source.source_type.value,
            "source_id": req.source.source_id,
            "visibility_scope": c.visibility_scope,
        },
        created_at=now,
    )
    record_audit(
        db,
        user=actor,
        action="cases.source_linked",
        entity_type="incident_case",
        entity_id=c.id,
        details={"source_type": req.source.source_type.value, "source_id": req.source.source_id},
    )
    _commit_case_mutation(db)
    return get_case_detail(db, case_id=c.id, user=actor)


def unlink_case_source(
    db: Session,
    *,
    case_id: str,
    link_id: str,
    req: CaseSourceUnlinkRequest,
    actor: User,
) -> dict[str, Any]:
    c = _get_visible_case_or_404(db, case_id, actor, for_update=True)
    assert_case_editable(CaseStatus(c.status), "unlink source")
    assert_version_matches(c.version, req.expected_version)

    lk = db.scalar(
        select(CaseSourceLink).where(CaseSourceLink.id == link_id, CaseSourceLink.case_id == c.id)
    )
    if lk is None:
        raise LookupError("Case source link not found.")

    # PRV-006: Sticky privacy — if any linked source ever belonged to a private job, preserve
    # PRIVATE_JOB ownership on IncidentCase permanently even after unlinking!
    if c.visibility_scope != VISIBILITY_PRIVATE_JOB:
        priv_owners = _case_private_job_owners(db, c.id)
        if priv_owners:
            c.visibility_scope = VISIBILITY_PRIVATE_JOB
            c.owner_user_id = next(iter(priv_owners))

    now = _touch_case_for_version_bump(c, utcnow())
    meta = {
        "link_id": lk.id,
        "source_type": lk.source_type,
        "source_id": lk.event_id or lk.health_incident_id or lk.vehicle_sighting_id,
        "visibility_scope_preserved": c.visibility_scope,
    }
    db.delete(lk)

    _append_activity(
        db,
        case_id=c.id,
        actor=actor,
        action="SOURCE_UNLINKED",
        body=req.reason,
        details=meta,
        created_at=now,
    )
    record_audit(
        db,
        user=actor,
        action="cases.source_unlinked",
        entity_type="incident_case",
        entity_id=c.id,
        details=meta,
    )
    _commit_case_mutation(db)
    return get_case_detail(db, case_id=c.id, user=actor)


def transition_case(db: Session, *, case_id: str, req: CaseTransitionRequest, actor: User) -> dict[str, Any]:
    c = _get_visible_case_or_404(db, case_id, actor, for_update=True)
    assert_version_matches(c.version, req.expected_version)

    if req.action == "reopen" and not has_permission(actor, "cases.reopen"):
        raise PermissionError("Reopening a resolved case requires the cases.reopen permission.")

    cur_status = CaseStatus(c.status)
    next_status = validate_case_transition(cur_status, req.action)
    details: dict[str, Any] = {"previous_status": cur_status.value, "new_status": next_status.value}

    if req.action == "escalate":
        if c.escalation_level >= 1:
            raise CaseConflictError("Case is already escalated to the highest configured role tier.")
        now = _touch_case_for_version_bump(c, utcnow())
        c.escalation_level = 1
        c.escalated_by_id = str(actor.id)
        c.escalated_at = now
        c.escalation_target_role = req.target_role or "admin"
        c.escalation_reason = sanitize_case_text(req.reason, max_len=1000)
        details["escalation_level"] = 1
        details["target_role"] = c.escalation_target_role
    elif req.action == "deescalate":
        if actor.role != "admin":
            raise PermissionError("Only administrators can de-escalate an escalated case.")
        now = _touch_case_for_version_bump(c, utcnow())
        if c.escalation_level > 0:
            details["prior_escalation_level"] = c.escalation_level
        c.escalation_level = 0
        c.escalation_target_role = None
        c.escalation_reason = None
        details["escalation_level"] = 0
    elif req.action == "resolve":
        assert req.resolution_category is not None
        # FNC-012: Separation of duties — operators cannot unilaterally close an ESCALATED case.
        if cur_status == CaseStatus.ESCALATED and actor.role != "admin":
            raise PermissionError(
                "Only administrators can resolve an ESCALATED case. Wait for supervisor review or admin de-escalation."
            )

        # PRV-006: Human-in-the-loop verification gate before CONFIRMED_ACTION_TAKEN closure.
        if req.resolution_category == CaseResolutionCategory.CONFIRMED_ACTION_TAKEN:
            linked_events = list(
                db.scalars(
                    select(Event)
                    .join(CaseSourceLink, CaseSourceLink.event_id == Event.id)
                    .where(CaseSourceLink.case_id == c.id)
                ).all()
            )
            linked_sightings = list(
                db.scalars(
                    select(VehicleSighting)
                    .join(CaseSourceLink, CaseSourceLink.vehicle_sighting_id == VehicleSighting.id)
                    .where(CaseSourceLink.case_id == c.id)
                ).all()
            )
            verified_events = [ev for ev in linked_events if _event_is_human_verified(ev)]
            verified_sightings = [vs for vs in linked_sightings if _sighting_is_human_verified(vs)]
            if not verified_events and not verified_sightings:
                override_raw = (req.human_verification_override_reason or "").strip()
                if override_raw and actor.role != "admin":
                    raise PermissionError(
                        "Only administrators may override the human-verification requirement for CONFIRMED_ACTION_TAKEN."
                    )
                if actor.role == "admin" and len(override_raw) >= 10:
                    clean_override = sanitize_case_text(override_raw, max_len=1000)
                    details["human_verification_override"] = True
                    details["human_verification_override_reason"] = clean_override
                    details["unverified_event_ids"] = [ev.id for ev in linked_events]
                    details["rejected_event_ids"] = [
                        ev.id
                        for ev in linked_events
                        if (ev.provenance_status or "").upper() == "HUMAN_REJECTED"
                        or (ev.effective_review_status or "").upper() == "REJECTED"
                    ]
                else:
                    raise CaseValidationError(
                        "Cannot resolve as CONFIRMED_ACTION_TAKEN without at least one HUMAN_VERIFIED linked event "
                        "(or an administrator override with human_verification_override_reason of at least 10 characters)."
                    )
            else:
                details["verified_event_ids"] = [ev.id for ev in verified_events]
                if verified_sightings:
                    details["verified_sighting_ids"] = [vs.id for vs in verified_sightings]

        now = _touch_case_for_version_bump(c, utcnow())
        # FNC-012: Record prior peak escalation and reset escalation_level on resolution so
        # reopened cases are never permanently trapped.
        if c.escalation_level > 0:
            details["prior_escalation_level"] = c.escalation_level
            if c.escalation_reason:
                details["prior_escalation_reason"] = c.escalation_reason
        c.escalation_level = 0
        c.escalation_target_role = None
        c.escalation_reason = None
        c.resolved_by_id = str(actor.id)
        c.resolved_at = now
        c.resolution_category = req.resolution_category.value
        c.resolution_summary = sanitize_case_text(req.resolution_summary, max_len=4000)
        details["resolution_category"] = c.resolution_category
    elif req.action == "reopen":
        now = _touch_case_for_version_bump(c, utcnow())
        prior = list(c.prior_resolutions_json or [])
        if c.resolved_at is not None or c.resolution_category is not None:
            prior.append(
                {
                    "resolved_by_id": c.resolved_by_id,
                    "resolved_at": utc_iso(c.resolved_at),
                    "resolution_category": c.resolution_category,
                    "resolution_summary": c.resolution_summary,
                    "prior_escalation_level": int(c.escalation_level or 0),
                    "reopened_by_id": str(actor.id),
                    "reopened_at": utc_iso(now),
                    "reopen_reason": sanitize_case_text(req.reason, max_len=1000),
                }
            )
        c.prior_resolutions_json = prior
        c.reopen_count = int(c.reopen_count or 0) + 1
        if c.escalation_level > 0:
            details["prior_escalation_level"] = c.escalation_level
        c.escalation_level = 0
        c.escalation_target_role = None
        c.escalation_reason = None
        c.resolved_by_id = None
        c.resolved_at = None
        c.resolution_category = None
        c.resolution_summary = None
        details["reopen_count"] = c.reopen_count
    else:
        now = _touch_case_for_version_bump(c, utcnow())

    c.status = next_status.value

    action_label = req.action.upper()
    _append_activity(
        db,
        case_id=c.id,
        actor=actor,
        action=action_label,
        body=req.resolution_summary if req.action == "resolve" else req.reason,
        details=details,
        created_at=now,
    )
    record_audit(
        db,
        user=actor,
        action=f"cases.{req.action}",
        entity_type="incident_case",
        entity_id=c.id,
        details=details,
    )
    _commit_case_mutation(db)
    return get_case_detail(db, case_id=c.id, user=actor)
