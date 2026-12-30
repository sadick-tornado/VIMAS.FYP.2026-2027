"""Incident & candidate-event API (backward-compatible with legacy rule alerts + F02 provenance)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import current_user
from app.core.config import settings
from app.core.permissions import require_permission
from app.core.tenancy import assert_site_access
from app.services.auth_sessions import authenticate_media_request
from app.database.models import AuditLog, Event, EvidenceAsset, User
from app.database.session import get_db
from app.services.observations.authorization import (
    assert_event_visible,
    assert_job_visible,
    assert_source_visible,
)
from app.services.vehicles.privacy import can_read_full_plate
from app.services.observations.service import (
    ALLOWED_EVENT_STATUSES,
    EffectiveReviewStatus,
    InvalidLifecycleTransitionError,
    ProvenanceStatus,
    ReviewAction,
    ReviewTargetType,
    append_human_review,
    get_event_detail_enriched,
    query_events_enriched,
    serialize_event_summary,
    serialize_review_record,
    validate_event_status_transition,
)

router = APIRouter(prefix="/api/events", tags=["events"])


class EventUpdate(BaseModel):
    status: str
    notes: str | None = Field(default=None, max_length=2000)


class EventReviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: ReviewAction
    new_state: dict[str, Any] = Field(default_factory=dict)
    notes: str | None = Field(default=None, max_length=4000)


def event_dict(e: Event) -> dict[str, Any]:
    return serialize_event_summary(e)


def _resolve_evidence_user(
    request: Request,
    event_id: str,
    ticket: str,
    db: Session,
) -> User:
    return authenticate_media_request(
        request,
        db,
        resource_type="event_evidence",
        resource_id=event_id,
        ticket=ticket,
    )


@router.get("")
def list_events(
    search: str | None = None,
    camera_id: str | None = None,
    site_id: str | None = None,
    area_id: str | None = None,
    zone_id: str | None = None,
    source_id: str | None = None,
    job_id: str | None = None,
    model_id: str | None = None,
    event_type: str | None = None,
    object_class: str | None = None,
    origin: str | None = None,
    severity: str | None = None,
    status: str | None = None,
    review_status: str | None = None,
    provenance_status: str | None = None,
    from_date: datetime | None = None,
    to_date: datetime | None = None,
    paginated: bool = Query(default=False),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    try:
        if site_id:
            assert_site_access(db, user, site_id)
        assert_job_visible(db, job_id, user)
        if source_id:
            assert_source_visible(db, source_id, user)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc

    try:
        res = query_events_enriched(
            db,
            search=search,
            camera_id=camera_id,
            site_id=site_id,
            area_id=area_id,
            zone_id=zone_id,
            source_id=source_id,
            job_id=job_id,
            model_id=model_id,
            event_type=event_type,
            object_class=object_class,
            origin=origin,
            severity=severity,
            status=status,
            review_status=review_status,
            provenance_status=provenance_status,
            from_date=from_date,
            to_date=to_date,
            limit=limit,
            offset=offset,
            viewer_user=user,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    if paginated:
        return {
            "items": res["items"],
            "events": res["items"],
            "total": res["total"],
            "limit": res["limit"],
            "offset": res["offset"],
        }
    return res["items"]


@router.get("/{event_id}")
def get_event(
    event_id: str,
    detections_limit: int = Query(default=50, ge=1, le=500),
    detections_offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    ev = db.get(Event, event_id)
    if ev is None:
        raise HTTPException(404, "Event not found")
    try:
        assert_event_visible(db, ev, user)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    try:
        return get_event_detail_enriched(
            db,
            event_id,
            detections_limit=detections_limit,
            detections_offset=detections_offset,
            viewer_user=user,
        )
    except LookupError as exc:
        raise HTTPException(404, "Event not found") from exc


@router.patch("/{event_id}")
def update_event(
    event_id: str,
    data: EventUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("events.update")),
):
    cleaned = (data.status or "").strip().lower()
    if cleaned not in ALLOWED_EVENT_STATUSES:
        raise HTTPException(422, "Invalid event status")

    e = db.get(Event, event_id)
    if not e:
        raise HTTPException(404, "Event not found")
    try:
        assert_event_visible(db, e, user)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    if e.event_type == "vehicle_watchlist_match" and not can_read_full_plate(user):
        raise HTTPException(
            403,
            "Access to license-plate watchlist evidence requires vehicles.read_full permission.",
        )

    try:
        validate_event_status_transition(e.status, cleaned)
    except InvalidLifecycleTransitionError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    prev_status = e.status
    if cleaned in {"confirmed", "rejected", "acknowledged", "closed"}:
        action_map = {
            "confirmed": ReviewAction.CONFIRM.value,
            "rejected": ReviewAction.REJECT.value,
            "acknowledged": ReviewAction.ACKNOWLEDGE.value,
            "closed": ReviewAction.CLOSE.value,
        }
        append_human_review(
            db,
            reviewer=user,
            target_type=ReviewTargetType.EVENT.value,
            target_id=e.id,
            action=action_map[cleaned],
            new_state={"status": cleaned},
            notes=data.notes,
        )
    else:
        e.status = cleaned
        if cleaned == "acknowledged":
            e.acknowledged_by = user.id
            e.acknowledged_at = datetime.now(timezone.utc)
        audit = AuditLog(
            user_id=user.id,
            action="event.status_updated",
            entity_type="event",
            entity_id=e.id,
            details={"previous_status": prev_status, "new_status": cleaned},
        )
        db.add(audit)

    db.commit()
    db.refresh(e)
    return get_event_detail_enriched(db, e.id, viewer_user=user)


@router.post("/{event_id}/reviews", status_code=201)
def add_event_review(
    event_id: str,
    body: EventReviewInput,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("events.update")),
) -> dict[str, Any]:
    ev = db.get(Event, event_id)
    if ev is None:
        raise HTTPException(404, "Event not found")
    try:
        assert_event_visible(db, ev, user)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    try:
        rev = append_human_review(
            db,
            reviewer=user,
            target_type=ReviewTargetType.EVENT.value,
            target_id=event_id,
            action=body.action.value,
            new_state=body.new_state,
            notes=body.notes,
        )
        db.commit()
        db.refresh(rev)
        return {
            "review": serialize_review_record(rev, reviewer_user=user),
            "event": get_event_detail_enriched(db, event_id, viewer_user=user),
        }
    except LookupError as exc:
        db.rollback()
        raise HTTPException(404, "Event not found") from exc
    except InvalidLifecycleTransitionError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(400, str(exc)) from exc


@router.get("/{event_id}/evidence/{kind}")
def evidence(
    event_id: str,
    kind: str,
    request: Request,
    ticket: str = Query(default=""),
    db: Session = Depends(get_db),
):
    user = _resolve_evidence_user(request, event_id, ticket, db)
    e = db.get(Event, event_id)
    if not e:
        raise HTTPException(404, "Event not found")

    try:
        assert_event_visible(db, e, user)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    if e.event_type == "vehicle_watchlist_match" and not can_read_full_plate(user):
        raise HTTPException(
            403,
            "Access to license-plate watchlist evidence requires vehicles.read_full permission.",
        )
    raw = e.snapshot_path if kind == "snapshot" else e.clip_path if kind == "clip" else None
    if not raw:
        raise HTTPException(404, "Evidence not available")
    path = Path(raw).resolve()
    root = settings.storage_dir.resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(404, "Evidence file not found")

    from app.services.observations.integrity import (
        INTEGRITY_UNVERIFIED,
        EvidenceTamperError,
        build_integrity_headers,
        compute_file_sha256,
        verify_evidence_asset_integrity,
    )

    rel_key = path.relative_to(root).as_posix()
    asset = db.scalar(
        select(EvidenceAsset)
        .where(
            EvidenceAsset.event_id == e.id,
            EvidenceAsset.storage_domain == "storage",
            EvidenceAsset.storage_key == rel_key,
        )
        .limit(1)
    )
    if asset is None:
        asset = db.scalar(
            select(EvidenceAsset)
            .where(
                EvidenceAsset.storage_domain == "storage",
                EvidenceAsset.storage_key == rel_key,
            )
            .limit(1)
        )

    if asset is not None:
        try:
            verified_sha = verify_evidence_asset_integrity(
                db,
                asset,
                path,
                actor=user,
                verify_always=True,
            )
        except EvidenceTamperError as exc:
            raise HTTPException(
                409,
                "Evidence integrity verification failed: on-disk SHA-256 mismatch detected and logged.",
            ) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, "Evidence file not found") from exc
        db.commit()
        headers = {
            "Cache-Control": "private, no-store",
            **build_integrity_headers(asset, sha256=verified_sha),
        }
    else:
        digest, _ = compute_file_sha256(path)
        headers = {
            "Cache-Control": "private, no-store",
            **build_integrity_headers(
                None,
                sha256=digest,
                integrity_status=INTEGRITY_UNVERIFIED,
            ),
        }

    return FileResponse(path, headers=headers)
