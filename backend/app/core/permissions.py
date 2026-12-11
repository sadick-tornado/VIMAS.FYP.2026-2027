"""Role-to-permission mapping for the VIMAS API."""

from collections.abc import Callable

from fastapi import Depends, HTTPException

from app.api.dependencies import current_user
from app.database.models import User

PERMISSIONS: dict[str, frozenset[str]] = {
    "admin": frozenset(
        {
            "cameras.manage",
            "rules.manage",
            "monitoring.control",
            "analysis.manage",
            "events.update",
            "models.manage",
            "settings.manage",
            "users.manage",
            "security_logs.read",
        }
    ),
    "operator": frozenset(
        {
            "cameras.manage",
            "rules.manage",
            "monitoring.control",
            "analysis.manage",
            "events.update",
        }
    ),
    "viewer": frozenset(),
}

ROLE_LABELS = {
    "admin": "Administrator",
    "operator": "Operator",
    "viewer": "Viewer",
}

PERMISSION_LABELS = {
    "cameras.manage": "Create, configure, test, and remove cameras",
    "rules.manage": "Create, edit, and remove rules and zones",
    "monitoring.control": "Start and stop live monitoring",
    "analysis.manage": "Upload, run, cancel, and delete video analyses",
    "events.update": "Review and update camera event records",
    "models.manage": "Register, load, and remove detection models",
    "settings.manage": "Change application settings",
    "users.manage": "Manage accounts, roles, and account status",
    "security_logs.read": "Read, search, and purge expired security logs",
}


def has_permission(user: User, permission: str) -> bool:
    return permission in PERMISSIONS.get(user.role, frozenset())


def require_permission(permission: str) -> Callable:
    def check(user: User = Depends(current_user)) -> User:
        if not has_permission(user, permission):
            raise HTTPException(
                status_code=403,
                detail=f"The {user.role} role cannot perform this action.",
            )
        return user

    return check


def require_admin(user: User = Depends(current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(
            status_code=403,
            detail="Administrator access is required.",
        )
    return user
