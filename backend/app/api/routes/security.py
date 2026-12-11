"""Administrator APIs for users, roles, and security/system logs."""

from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.core.permissions import (
    PERMISSION_LABELS,
    PERMISSIONS,
    ROLE_LABELS,
    require_admin,
)
from app.core.security import hash_password
from app.api.dependencies import current_user
from app.database.models import AuditLog, SystemLog, User
from app.database.session import get_db
from app.services.analysis.jobs import analysis_manager
from app.services.security_logs import prune_expired_security_logs

router = APIRouter(prefix="/api/security", tags=["security administration"])

LOG_RETENTION_DAYS = 90
ROLE_NAMES = tuple(ROLE_LABELS)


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


def public_user(user: User) -> dict:
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "role": user.role,
        "is_active": user.is_active,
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
    _: User = Depends(require_admin),
):
    email = str(data.email).lower()
    existing = db.scalar(select(User).where(func.lower(User.email) == email))
    if existing is not None:
        raise HTTPException(status_code=409, detail="An account with this email already exists.")

    user = User(
        name=data.name.strip(),
        email=email,
        password_hash=hash_password(data.password),
        role=data.role,
        is_active=True,
    )
    db.add(user)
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

    for key, value in changes.items():
        if key == "password":
            user.password_hash = hash_password(value)
        elif value is not None:
            setattr(user, key, value.strip() if key == "name" else value)

    db.commit()
    db.refresh(user)
    return public_user(user)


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

    try:
        analysis_manager.delete_for_user(user.id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    db.delete(user)
    db.commit()
    return {"id": user_id, "deleted": True}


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
    prune_expired_security_logs(db)
    cutoff = datetime.now(timezone.utc) - timedelta(days=LOG_RETENTION_DAYS)

    if type == "audit":
        query = (
            select(AuditLog, User.name, User.email)
            .outerjoin(User, AuditLog.user_id == User.id)
            .where(AuditLog.created_at >= cutoff)
            .order_by(AuditLog.created_at.desc())
        )
        count_query = select(func.count()).select_from(AuditLog).where(AuditLog.created_at >= cutoff)
        if search:
            term = f"%{search}%"
            predicate = or_(
                AuditLog.action.ilike(term),
                AuditLog.entity_type.ilike(term),
                AuditLog.entity_id.ilike(term),
                User.name.ilike(term),
                User.email.ilike(term),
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
            term = f"%{search}%"
            predicate = or_(SystemLog.source.ilike(term), SystemLog.message.ilike(term))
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

    db.commit()
    return {
        "entries": entries,
        "total": total,
        "limit": limit,
        "offset": offset,
        "retention_days": LOG_RETENTION_DAYS,
    }


@router.delete("/logs/expired")
def delete_expired_logs(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    audit_deleted, system_deleted = prune_expired_security_logs(db)
    db.commit()
    return {
        "audit_deleted": audit_deleted,
        "system_deleted": system_deleted,
        "retention_days": LOG_RETENTION_DAYS,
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
