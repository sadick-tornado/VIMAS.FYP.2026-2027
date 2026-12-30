"""Administrator APIs for users, roles, and security/system logs."""

from collections import deque
from datetime import datetime, timedelta, timezone
import math
import threading
import time
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.permissions import (
    PERMISSION_LABELS,
    PERMISSIONS,
    ROLE_LABELS,
    require_admin,
)
from app.core.security import hash_password, validate_user_password
from app.core.sql_safety import LIKE_ESCAPE_CHAR, like_contains
from app.api.dependencies import current_user
from app.database.models import (
    AuditLog,
    EvidenceAsset,
    IncidentCase,
    ReviewRecord,
    Site,
    SystemLog,
    User,
    UserSiteMembership,
    VehicleSightingReview,
    VideoAnalysisBatch,
    VideoAnalysisJob,
)
from app.database.session import get_db
from app.services.audit_integrity import verify_audit_log_hash_chain
from app.services.auth_sessions import revoke_all_user_sessions
from app.services.live_revocation import live_connection_registry
from app.services.security_logs import prune_expired_security_logs

router = APIRouter(prefix="/api/security", tags=["security administration"])

LOG_RETENTION_DAYS = 90
ROLE_NAMES = tuple(ROLE_LABELS)

# VIMAS-AUD-PRV-005: Bounded per-user sliding-window throttle on client-submitted
# screen-navigation telemetry so an authenticated user cannot flood ``audit_logs``.
ACTIVITY_RATE_LIMIT_MAX_PER_MIN = 30
ACTIVITY_RATE_LIMIT_WINDOW_SECONDS = 60.0
_activity_rate_lock = threading.Lock()
_activity_rate_buckets: dict[str, deque[float]] = {}


def reset_activity_rate_limiter() -> None:
    """Clear in-memory screen-activity rate-limit buckets (for isolated tests)."""
    with _activity_rate_lock:
        _activity_rate_buckets.clear()


def _check_activity_rate_limit(user_id: str) -> None:
    now = time.monotonic()
    cutoff = now - ACTIVITY_RATE_LIMIT_WINDOW_SECONDS
    with _activity_rate_lock:
        bucket = _activity_rate_buckets.get(user_id)
        if bucket is None:
            bucket = deque()
            _activity_rate_buckets[user_id] = bucket
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= ACTIVITY_RATE_LIMIT_MAX_PER_MIN:
            retry_after = max(1, int(math.ceil(ACTIVITY_RATE_LIMIT_WINDOW_SECONDS - (now - bucket[0]))))
            raise HTTPException(
                status_code=429,
                detail="Too many navigation activity events; try again shortly.",
                headers={"Retry-After": str(retry_after)},
            )
        bucket.append(now)


class UserCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    password: str = Field(min_length=10, max_length=256)
    role: Literal["operator", "viewer"] = "operator"


class UserUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    email: EmailStr | None = None
    role: Literal["admin", "operator", "viewer"] | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=10, max_length=256)


class SiteMembershipItem(BaseModel):
    site_id: str = Field(min_length=1, max_length=36)
    site_role: Literal["site_admin", "operator", "viewer"] = "operator"


class UserSiteMembershipsUpdate(BaseModel):
    memberships: list[SiteMembershipItem] = Field(default_factory=list)


def public_user(user: User) -> dict:
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "role": user.role,
        "is_active": user.is_active,
        "mfa_enabled": bool(user.mfa_enabled),
        "created_at": user.created_at.isoformat(),
    }


def _ensure_not_last_admin(db: Session, target: User, new_role: str, active: bool) -> None:
    if target.role != "admin" or not target.is_active:
        return
    if new_role == "admin" and active:
        return

    active_admins = db.scalar(
        select(func.count())
        .select_from(User)
        .where(User.role == "admin", User.is_active.is_(True))
    )
    if active_admins <= 1:
        raise HTTPException(
            status_code=409,
            detail="The last active administrator cannot be disabled, demoted, or deleted.",
        )


@router.get("/roles")
def list_roles(_: User = Depends(require_admin)):
    return [
        {
            "id": role,
            "name": ROLE_LABELS[role],
            "permissions": sorted(PERMISSIONS[role]),
            "permission_descriptions": {
                permission: PERMISSION_LABELS[permission]
                for permission in sorted(PERMISSIONS[role])
            },
        }
        for role in ROLE_NAMES
    ]


@router.get("/users")
def list_users(
    include_inactive: bool = True,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    query = select(User).order_by(User.created_at.desc())
    if not include_inactive:
        query = query.where(User.is_active.is_(True))
    return [public_user(user) for user in db.scalars(query).all()]


@router.post("/users", status_code=201)
def create_user(
    data: UserCreate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_admin),
):
    email = str(data.email).strip().lower()
    normalized_name = data.name.strip()
    try:
        validate_user_password(data.password, email=email, name=normalized_name)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    existing = db.scalar(select(User).where(func.lower(User.email) == email))
    if existing is not None:
        raise HTTPException(status_code=409, detail="An account with this email already exists.")

    user = User(
        name=normalized_name,
        email=email,
        password_hash=hash_password(data.password),
        role=data.role,
        is_active=True,
    )
    db.add(user)
    db.flush()
    db.add(
        AuditLog(
            user_id=actor.id,
            action="security.user.created",
            entity_type="user",
            entity_id=user.id,
            details={
                "target_email": user.email,
                "target_name": user.name,
                "role": user.role,
                "is_active": bool(user.is_active),
            },
        )
    )
    db.commit()
    db.refresh(user)
    return public_user(user)


@router.patch("/users/{user_id}")
def update_user(
    user_id: str,
    data: UserUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_admin),
):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found.")

    changes = data.model_dump(exclude_unset=True)
    role = changes.get("role", user.role)
    active = changes.get("is_active", user.is_active)
    if user.id == actor.id and (not active or role != "admin"):
        raise HTTPException(
            status_code=409,
            detail="You cannot disable or demote your own administrator account.",
        )

    _ensure_not_last_admin(db, user, role, active)

    email = changes.get("email")
    if email is not None:
        normalized_email = str(email).lower()
        existing = db.scalar(
            select(User).where(
                func.lower(User.email) == normalized_email,
                User.id != user.id,
            )
        )
        if existing is not None:
            raise HTTPException(status_code=409, detail="An account with this email already exists.")
        changes["email"] = normalized_email

    old_name = user.name
    old_email = user.email
    old_role = user.role
    old_active = bool(user.is_active)
    password_changed = False

    for key, value in changes.items():
        if key == "password":
            if value is not None:
                try:
                    validate_user_password(
                        value,
                        email=changes.get("email", user.email),
                        name=changes.get("name", user.name),
                    )
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
                user.password_hash = hash_password(value)
                password_changed = True
        elif value is not None:
            setattr(user, key, value.strip() if key == "name" else value)

    # SEC-010: Immediately revoke all active sessions & bump token_version on
    # password reset, role change, or account deactivation.
    revoke_reasons: list[str] = []
    if password_changed:
        revoke_reasons.append("password_reset")
    if user.role != old_role:
        revoke_reasons.append("role_changed")
    if old_active and not user.is_active:
        revoke_reasons.append("deactivated")
    if revoke_reasons:
        revoke_all_user_sessions(
            db,
            user,
            reason=",".join(revoke_reasons),
            bump_token_version=True,
        )

    db.add(
        AuditLog(
            user_id=actor.id,
            action="security.user.updated",
            entity_type="user",
            entity_id=user.id,
            details={
                "before": {
                    "name": old_name,
                    "email": old_email,
                    "role": old_role,
                    "is_active": old_active,
                },
                "after": {
                    "name": user.name,
                    "email": user.email,
                    "role": user.role,
                    "is_active": bool(user.is_active),
                },
                "password_changed": password_changed,
                "revoke_reasons": revoke_reasons,
            },
        )
    )

    db.commit()
    db.refresh(user)
    if revoke_reasons:
        live_connection_registry.disconnect_user(
            user.id,
            reason=",".join(revoke_reasons),
            code=4401,
        )
    return public_user(user)


def _user_has_evidentiary_history(db: Session, user_id: str) -> list[str]:
    """Return non-empty list of evidentiary record categories owned/authored by ``user_id``."""
    reasons: list[str] = []
    if db.scalar(select(VideoAnalysisJob.id).where(VideoAnalysisJob.user_id == user_id).limit(1)):
        reasons.append("video_analysis_jobs")
    if db.scalar(select(VideoAnalysisBatch.id).where(VideoAnalysisBatch.user_id == user_id).limit(1)):
        reasons.append("video_analysis_batches")
    if db.scalar(select(ReviewRecord.id).where(ReviewRecord.reviewer_id == user_id).limit(1)):
        reasons.append("review_records")
    if db.scalar(
        select(IncidentCase.id)
        .where(
            or_(
                IncidentCase.created_by_id == user_id,
                IncidentCase.owner_user_id == user_id,
                IncidentCase.assignee_id == user_id,
                IncidentCase.acknowledged_by_id == user_id,
                IncidentCase.escalated_by_id == user_id,
                IncidentCase.resolved_by_id == user_id,
            )
        )
        .limit(1)
    ):
        reasons.append("incident_cases")
    if db.scalar(
        select(EvidenceAsset.id)
        .where(
            or_(
                EvidenceAsset.created_by_id == user_id,
                EvidenceAsset.owner_user_id == user_id,
            )
        )
        .limit(1)
    ):
        reasons.append("evidence_assets")
    if db.scalar(
        select(VehicleSightingReview.id).where(VehicleSightingReview.actor_id == user_id).limit(1)
    ):
        reasons.append("vehicle_sighting_reviews")
    return reasons


@router.delete("/users/{user_id}")
def delete_user(
    user_id: str,
    db: Session = Depends(get_db),
    actor: User = Depends(require_admin),
):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found.")
    if user.id == actor.id:
        raise HTTPException(status_code=409, detail="You cannot delete your own account.")
    _ensure_not_last_admin(db, user, "viewer", False)

    # DB-003: Hard-deleting a user with evidentiary history destroys provenance or violates
    # ON DELETE RESTRICT. Require account deactivation (is_active=false) instead.
    evidentiary_refs = _user_has_evidentiary_history(db, user.id)
    if evidentiary_refs:
        raise HTTPException(
            status_code=409,
            detail=(
                "Cannot permanently delete user with existing evidentiary history "
                f"({', '.join(evidentiary_refs)}). Deactivate the account instead "
                "(PATCH /api/security/users/{user_id} with is_active=false) to preserve provenance."
            ),
        )

    deleted_snapshot = {
        "target_email": user.email,
        "target_name": user.name,
        "role": user.role,
        "was_active": bool(user.is_active),
    }
    try:
        db.delete(user)
        db.add(
            AuditLog(
                user_id=actor.id,
                action="security.user.deleted",
                entity_type="user",
                entity_id=user_id,
                details=deleted_snapshot,
            )
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail=(
                "Cannot permanently delete user because dependent evidentiary records still "
                "reference this account. Deactivate the account instead."
            ),
        ) from exc

    live_connection_registry.disconnect_user(
        user_id,
        reason="account_deleted",
        code=4401,
    )
    return {"id": user_id, "deleted": True}


@router.get("/users/{user_id}/sites")
def list_user_site_memberships(
    user_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")
    rows = db.scalars(
        select(UserSiteMembership)
        .where(UserSiteMembership.user_id == target.id)
        .order_by(UserSiteMembership.created_at.asc())
    ).all()
    return {
        "user_id": target.id,
        "role": target.role,
        "memberships": [
            {
                "id": m.id,
                "site_id": m.site_id,
                "site_role": m.site_role,
                "created_at": m.created_at.isoformat(),
            }
            for m in rows
        ],
    }


@router.put("/users/{user_id}/sites")
def replace_user_site_memberships(
    user_id: str,
    data: UserSiteMembershipsUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_admin),
):
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")

    deduped: dict[str, str] = {}
    for item in data.memberships:
        site = db.get(Site, item.site_id)
        if site is None:
            raise HTTPException(status_code=404, detail=f"Site '{item.site_id}' not found.")
        deduped[site.id] = item.site_role

    db.execute(delete(UserSiteMembership).where(UserSiteMembership.user_id == target.id))
    for site_id, site_role in deduped.items():
        db.add(
            UserSiteMembership(
                user_id=target.id,
                site_id=site_id,
                site_role=site_role,
                created_by_id=actor.id,
            )
        )
    db.add(
        AuditLog(
            user_id=actor.id,
            action="security.user_sites_updated",
            entity_type="user",
            entity_id=target.id,
            details={"site_ids": sorted(deduped.keys())},
        )
    )
    db.commit()
    return list_user_site_memberships(user_id=target.id, db=db, _=actor)


@router.post("/users/{user_id}/sites", status_code=201)
def add_user_site_membership(
    user_id: str,
    data: SiteMembershipItem,
    db: Session = Depends(get_db),
    actor: User = Depends(require_admin),
):
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")
    site = db.get(Site, data.site_id)
    if site is None:
        raise HTTPException(status_code=404, detail=f"Site '{data.site_id}' not found.")

    existing = db.scalar(
        select(UserSiteMembership).where(
            UserSiteMembership.user_id == target.id,
            UserSiteMembership.site_id == site.id,
        )
    )
    if existing is not None:
        existing.site_role = data.site_role
    else:
        db.add(
            UserSiteMembership(
                user_id=target.id,
                site_id=site.id,
                site_role=data.site_role,
                created_by_id=actor.id,
            )
        )
    db.add(
        AuditLog(
            user_id=actor.id,
            action="security.user_site_assigned",
            entity_type="user",
            entity_id=target.id,
            details={"site_id": site.id, "site_role": data.site_role},
        )
    )
    db.commit()
    return list_user_site_memberships(user_id=target.id, db=db, _=actor)


@router.delete("/users/{user_id}/sites/{site_id}")
def remove_user_site_membership(
    user_id: str,
    site_id: str,
    db: Session = Depends(get_db),
    actor: User = Depends(require_admin),
):
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")
    res = db.execute(
        delete(UserSiteMembership).where(
            UserSiteMembership.user_id == target.id,
            UserSiteMembership.site_id == site_id,
        )
    )
    db.add(
        AuditLog(
            user_id=actor.id,
            action="security.user_site_removed",
            entity_type="user",
            entity_id=target.id,
            details={"site_id": site_id, "removed": (res.rowcount or 0) > 0},
        )
    )
    db.commit()
    return {"user_id": target.id, "site_id": site_id, "removed": (res.rowcount or 0) > 0}


@router.get("/logs")
def list_security_logs(
    type: Literal["audit", "system"] = "audit",
    search: str | None = Query(default=None, max_length=200),
    level: Literal["debug", "info", "warning", "error", "critical"] | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Strictly read-only log viewer (VIMAS-AUD-PRV-005).

    Retention pruning is performed exclusively by explicit ``DELETE /api/security/logs/expired``
    or scheduled maintenance — never as a hidden side effect of a ``GET`` request.
    """
    from app.services.system_settings import resolve_log_retention_days

    retention_days = resolve_log_retention_days(db)
    cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)

    if type == "audit":
        query = (
            select(AuditLog, User.name, User.email)
            .outerjoin(User, AuditLog.user_id == User.id)
            .where(AuditLog.created_at >= cutoff)
            .order_by(AuditLog.created_at.desc())
        )
        count_query = select(func.count()).select_from(AuditLog).where(AuditLog.created_at >= cutoff)
        if search:
            term = like_contains(search)
            predicate = or_(
                AuditLog.action.ilike(term, escape=LIKE_ESCAPE_CHAR),
                AuditLog.entity_type.ilike(term, escape=LIKE_ESCAPE_CHAR),
                AuditLog.entity_id.ilike(term, escape=LIKE_ESCAPE_CHAR),
                User.name.ilike(term, escape=LIKE_ESCAPE_CHAR),
                User.email.ilike(term, escape=LIKE_ESCAPE_CHAR),
            )
            query = query.where(predicate)
            count_query = (
                select(func.count())
                .select_from(AuditLog)
                .outerjoin(User, AuditLog.user_id == User.id)
                .where(AuditLog.created_at >= cutoff, predicate)
            )

        total = db.scalar(count_query) or 0
        rows = db.execute(query.offset(offset).limit(limit)).all()
        entries = [
            {
                "id": row.id,
                "type": "audit",
                "action": row.action,
                "entity_type": row.entity_type,
                "entity_id": row.entity_id,
                "user_id": row.user_id,
                "user_name": actor_name,
                "user_email": actor_email,
                "details": row.details,
                "chain_seq": row.chain_seq,
                "entry_hash": row.entry_hash,
                "created_at": row.created_at.isoformat(),
            }
            for row, actor_name, actor_email in rows
        ]
    else:
        query = select(SystemLog).where(SystemLog.created_at >= cutoff)
        count_query = select(func.count()).select_from(SystemLog).where(SystemLog.created_at >= cutoff)
        if level:
            query = query.where(SystemLog.level == level)
            count_query = count_query.where(SystemLog.level == level)
        if search:
            term = like_contains(search)
            predicate = or_(
                SystemLog.source.ilike(term, escape=LIKE_ESCAPE_CHAR),
                SystemLog.message.ilike(term, escape=LIKE_ESCAPE_CHAR),
            )
            query = query.where(predicate)
            count_query = count_query.where(predicate)

        total = db.scalar(count_query) or 0
        rows = db.scalars(query.order_by(SystemLog.created_at.desc()).offset(offset).limit(limit)).all()
        entries = [
            {
                "id": row.id,
                "type": "system",
                "level": row.level,
                "source": row.source,
                "message": row.message,
                "user_id": row.user_id,
                "details": row.details,
                "created_at": row.created_at.isoformat(),
            }
            for row in rows
        ]

    return {
        "entries": entries,
        "total": total,
        "limit": limit,
        "offset": offset,
        "retention_days": retention_days,
    }


@router.get("/logs/verify-chain")
def verify_security_log_chain(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Verify cryptographic SHA-256 hash-chain continuity over ``audit_logs``."""
    return verify_audit_log_hash_chain(db)


@router.delete("/logs/expired")
def delete_expired_logs(
    db: Session = Depends(get_db),
    actor: User = Depends(require_admin),
):
    from app.services.system_settings import resolve_log_retention_days

    retention_days = resolve_log_retention_days(db)
    audit_deleted, system_deleted = prune_expired_security_logs(db)
    db.add(
        AuditLog(
            user_id=actor.id,
            action="security.logs.expired_pruned",
            entity_type="audit_log",
            details={
                "audit_deleted": audit_deleted,
                "system_deleted": system_deleted,
                "retention_days": retention_days,
            },
        )
    )
    db.commit()
    return {
        "audit_deleted": audit_deleted,
        "system_deleted": system_deleted,
        "retention_days": retention_days,
    }


class ScreenActivity(BaseModel):
    screen: Literal[
        "overview",
        "live",
        "analysis",
        "events",
        "cameras",
        "resources",
        "settings",
        "users",
        "security-logs",
        "auth",
    ]


@router.post("/activity", status_code=204)
def record_screen_activity(
    data: ScreenActivity,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    _check_activity_rate_limit(str(user.id))
    db.add(
        AuditLog(
            user_id=user.id,
            action="navigation.viewed",
            entity_type="screen",
            entity_id=data.screen,
            details={"screen": data.screen},
        )
    )
    db.commit()
