"""F10 — Incident & Case Management API routes (/api/cases/*).

All endpoints enforce authentication, RBAC (cases.manage / cases.reopen), private-job
isolation, cross-site validation, optimistic concurrency (409 Conflict), and immutable
activity/audit logging.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.dependencies import current_user
from app.core.permissions import require_permission
from app.core.tenancy import assert_site_access
from app.database.models import User
from app.database.session import get_db
from app.services.cases.lifecycle import CaseConflictError, CaseValidationError
from app.services.cases.schemas import (
    CaseAcknowledgeRequest,
    CaseAssignRequest,
    CaseCategory,
    CaseCreateRequest,
    CaseNoteCreateRequest,
    CasePriority,
    CaseSortOrder,
    CaseSourceLinkRequest,
    CaseSourceType,
    CaseSourceUnlinkRequest,
    CaseStatus,
    CaseTransitionRequest,
    CaseUpdateRequest,
    DEFAULT_CASE_PAGE_SIZE,
    MAX_ACTIVITY_PAGE_SIZE,
    MAX_CASE_PAGE_SIZE,
)
from app.services.cases.service import (
    acknowledge_case,
    add_case_note,
    assign_case,
    create_case,
    get_case_activity,
    get_case_detail,
    get_cases_meta,
    link_case_source,
    list_cases,
    transition_case,
    unlink_case_source,
    update_case_metadata,
)

router = APIRouter(prefix="/api/cases", tags=["incident-case-management"])


@router.get("/meta")
def cases_meta(
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Return F10 enums, authorized site/camera scopes, eligible assignees, and permissions."""
    return get_cases_meta(db, user=user)


@router.get("")
def cases_inbox(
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
    limit: int = Query(default=DEFAULT_CASE_PAGE_SIZE, ge=1, le=MAX_CASE_PAGE_SIZE),
    offset: int = Query(default=0, ge=0, le=50000),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Return scoped, paginated operator case inbox with summary counters."""
    if site_id:
        assert_site_access(db, user, site_id)
    return list_cases(
        db,
        user=user,
        status=status,
        priority=priority,
        category=category,
        assignee_id=assignee_id,
        unassigned_only=unassigned_only,
        escalated_only=escalated_only,
        site_id=site_id,
        area_id=area_id,
        camera_inventory_id=camera_inventory_id,
        source_type=source_type,
        from_time=from_time,
        to_time=to_time,
        sort_by=sort_by,
        limit=limit,
        offset=offset,
    )


@router.post("", status_code=201)
def cases_create(
    payload: CaseCreateRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("cases.manage")),
) -> dict[str, Any]:
    """Create a new operator case referencing zero or more authorized F02 events / F09 incidents."""
    if payload.site_id:
        assert_site_access(db, actor, payload.site_id)
    try:
        return create_case(db, req=payload, actor=actor)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except CaseConflictError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/{case_id}")
def cases_detail(
    case_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Return full case detail, separated F02/F09 sources, evidence availability, and chronology."""
    try:
        return get_case_detail(db, case_id=case_id, user=user)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.patch("/{case_id}")
def cases_update(
    case_id: str,
    payload: CaseUpdateRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("cases.manage")),
) -> dict[str, Any]:
    """Update safe case metadata (title, description, category, priority) with version check."""
    try:
        return update_case_metadata(db, case_id=case_id, req=payload, actor=actor)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except CaseConflictError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/{case_id}/activity")
def cases_activity(
    case_id: str,
    notes_only: bool = False,
    limit: int = Query(default=50, ge=1, le=MAX_ACTIVITY_PAGE_SIZE),
    offset: int = Query(default=0, ge=0, le=50000),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Return paginated append-only operator chronology and investigation notes."""
    try:
        return get_case_activity(db, case_id=case_id, user=user, notes_only=notes_only, limit=limit, offset=offset)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/{case_id}/assign")
def cases_assign(
    case_id: str,
    payload: CaseAssignRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("cases.manage")),
) -> dict[str, Any]:
    """Assign, reassign, or unassign a case to an eligible active user."""
    try:
        return assign_case(db, case_id=case_id, req=payload, actor=actor)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except CaseConflictError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/{case_id}/acknowledge")
def cases_acknowledge(
    case_id: str,
    payload: CaseAcknowledgeRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("cases.manage")),
) -> dict[str, Any]:
    """Idempotently acknowledge a case without silently changing assignment."""
    try:
        return acknowledge_case(db, case_id=case_id, req=payload, actor=actor)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except CaseConflictError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/{case_id}/notes", status_code=201)
def cases_add_note(
    case_id: str,
    payload: CaseNoteCreateRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("cases.manage")),
) -> dict[str, Any]:
    """Append an immutable investigation note to an active case."""
    try:
        return add_case_note(db, case_id=case_id, req=payload, actor=actor)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except CaseConflictError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/{case_id}/sources", status_code=201)
def cases_link_source(
    case_id: str,
    payload: CaseSourceLinkRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("cases.manage")),
) -> dict[str, Any]:
    """Link an authorized F02 event or F09 health incident to an active case."""
    try:
        return link_case_source(db, case_id=case_id, req=payload, actor=actor)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except CaseConflictError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _parse_if_match_version(if_match: str | None) -> int | None:
    if not if_match:
        return None
    cleaned = if_match.strip()
    if cleaned.startswith("W/"):
        cleaned = cleaned[2:].strip()
    cleaned = cleaned.strip('"').strip()
    if not cleaned:
        return None
    try:
        val = int(cleaned)
    except ValueError as exc:
        raise HTTPException(422, "If-Match header must contain a positive integer case version.") from exc
    if val < 1:
        raise HTTPException(422, "If-Match version must be >= 1.")
    return val


@router.delete("/{case_id}/sources/{link_id}")
def cases_unlink_source(
    case_id: str,
    link_id: str,
    reason: str = Query(..., min_length=3, max_length=500),
    expected_version: int | None = Query(default=None, ge=1),
    if_match: str | None = Header(default=None, alias="If-Match"),
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("cases.manage")),
) -> dict[str, Any]:
    """Audited unlink of a source association from an active case (RFC 9110 bodyless DELETE)."""
    header_version = _parse_if_match_version(if_match)
    if expected_version is not None and header_version is not None and expected_version != header_version:
        raise HTTPException(
            422,
            "Conflicting expected_version query parameter and If-Match header.",
        )
    resolved_version = expected_version if expected_version is not None else header_version
    if resolved_version is None:
        raise HTTPException(
            422,
            "expected_version query parameter or If-Match header is required.",
        )
    req = CaseSourceUnlinkRequest(expected_version=resolved_version, reason=reason)
    try:
        return unlink_case_source(db, case_id=case_id, link_id=link_id, req=req, actor=actor)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except CaseConflictError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/{case_id}/transition")
def cases_transition(
    case_id: str,
    payload: CaseTransitionRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("cases.manage")),
) -> dict[str, Any]:
    """Execute a server-validated case lifecycle transition (start_progress, escalate, deescalate, resolve, reopen)."""
    try:
        return transition_case(db, case_id=case_id, req=payload, actor=actor)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except CaseConflictError as exc:
        raise HTTPException(409, str(exc)) from exc
    except CaseValidationError as exc:
        raise HTTPException(400, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
