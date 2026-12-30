"""Multi-site tenancy & site-scope authorization helpers (VIMAS-AUD-SEC-012).

Tenancy rules:
- Global administrators (``user.role == 'admin'``) have cross-site administrative access.
- Whenever ``settings.enforce_strict_site_tenancy`` is True OR at least one row exists in
  ``user_site_memberships``, multi-site tenancy is active and fail-closed:
  non-admin users may ONLY read or mutate resources belonging to sites explicitly assigned
  to them in ``user_site_memberships`` (an unassigned non-admin sees 0 site-scoped resources).
- When ``enforce_strict_site_tenancy`` is False AND ``user_site_memberships`` is completely
  empty (unpartitioned single-site installation), non-admin users retain legacy single-site
  visibility until an administrator assigns site memberships.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import exists, false, not_, or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.database.models import User, UserSiteMembership

VALID_SITE_ROLES = frozenset({"site_admin", "operator", "viewer"})


def is_global_admin(user: User | None) -> bool:
    return user is not None and str(user.role or "").lower() == "admin"


def is_tenancy_active(db: Session) -> bool:
    """Return True if strict site tenancy is configured or any membership exists in the DB."""
    if settings.enforce_strict_site_tenancy:
        return True
    return db.scalar(select(UserSiteMembership.id).limit(1)) is not None


def get_allowed_site_ids(db: Session, user: User | None) -> set[str] | None:
    """Return allowed site IDs for ``user``, or ``None`` when unrestricted (global admin / unpartitioned)."""
    if user is None or is_global_admin(user):
        return None
    if not is_tenancy_active(db):
        return None
    rows = db.scalars(
        select(UserSiteMembership.site_id).where(UserSiteMembership.user_id == str(user.id))
    ).all()
    return {str(sid) for sid in rows if sid}


def has_site_access(db: Session, user: User | None, site_id: str | None) -> bool:
    """Return True if ``user`` is permitted to access ``site_id``."""
    if user is None:
        return False
    if is_global_admin(user):
        return True
    if not site_id:
        return True
    allowed = get_allowed_site_ids(db, user)
    if allowed is None:
        return True
    return str(site_id) in allowed


def assert_site_access(
    db: Session,
    user: User,
    site_id: str | None,
    *,
    require_site_id: bool = False,
) -> None:
    """Raise HTTP 403 if ``user`` does not have access to ``site_id``."""
    if is_global_admin(user):
        return
    if not site_id:
        if require_site_id and is_tenancy_active(db):
            raise HTTPException(
                status_code=403,
                detail="A valid assigned site_id is required when multi-site tenancy is active.",
            )
        return
    allowed = get_allowed_site_ids(db, user)
    if allowed is not None and str(site_id) not in allowed:
        raise HTTPException(
            status_code=403,
            detail="You do not have permission to access resources in this site.",
        )


def assert_can_create_top_level_site(db: Session, user: User) -> None:
    """Restrict creating new top-level sites to global admins once multi-site tenancy is active."""
    if not is_global_admin(user) and is_tenancy_active(db):
        raise HTTPException(
            status_code=403,
            detail="Only a global administrator can create new sites while multi-site tenancy is active.",
        )


def site_scope_sql_condition(
    site_id_col: Any,
    user: User | None,
    *,
    allow_null: bool = True,
):
    """Return a SQLAlchemy predicate restricting ``site_id_col`` to ``user``'s assigned sites.

    Returns ``None`` when ``user`` is a global admin.
    """
    if user is None or is_global_admin(user):
        return None
    uid = str(user.id)
    user_sites = select(UserSiteMembership.site_id).where(UserSiteMembership.user_id == uid)
    if settings.enforce_strict_site_tenancy:
        return or_(site_id_col.is_(None), site_id_col.in_(user_sites)) if allow_null else site_id_col.in_(user_sites)

    any_memberships = exists(select(UserSiteMembership.id))
    if allow_null:
        return or_(not_(any_memberships), site_id_col.is_(None), site_id_col.in_(user_sites))
    return or_(not_(any_memberships), site_id_col.in_(user_sites))
