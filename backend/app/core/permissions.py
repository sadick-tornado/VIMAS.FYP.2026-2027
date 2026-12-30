"""Role-to-permission mapping for the VIMAS API."""

from collections.abc import Callable

from fastapi import Depends, HTTPException

from app.api.dependencies import current_user
from app.core.config import settings
from app.database.models import User

PERMISSIONS: dict[str, frozenset[str]] = {
    "admin": frozenset(
        {
            "cameras.manage",
            "cameras.ptz.control",
            "sites.manage",
            "rules.manage",
            "monitoring.control",
            "analysis.manage",
            "events.update",
            "cases.manage",
            "cases.reopen",
            "vehicles.read_full",
            "vehicles.review",
            "vehicles.export",
            "vehicles.watchlist.manage",
            "models.manage",
            "settings.manage",
            "users.manage",
            "security_logs.read",
        }
    ),
    "operator": frozenset(
        {
            "cameras.manage",
            "cameras.ptz.control",
            "sites.manage",
            "rules.manage",
            "monitoring.control",
            "analysis.manage",
            "events.update",
            "cases.manage",
            "vehicles.read_full",
            "vehicles.review",
            "vehicles.export",
            "vehicles.watchlist.manage",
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
    "cameras.ptz.control": "Send bounded manual PTZ movement, zoom, preset, and stop commands to PTZ-capable cameras",
    "sites.manage": "Create, edit, archive, and restore sites, areas, zones, and camera inventory records",
    "rules.manage": "Create, edit, and remove rules and zones",
    "monitoring.control": "Start and stop live monitoring",
    "analysis.manage": "Upload, run, cancel, and delete video analyses",
    "events.update": "Review and update camera event records",
    "cases.manage": "Create, acknowledge, assign, investigate, escalate, and resolve operator cases",
    "cases.reopen": "Reopen resolved operator cases with an audited reason",
    "vehicles.read_full": "View and search full unmasked vehicle registration numbers",
    "vehicles.review": "Confirm, correct, mark uncertain, or reject vehicle and plate sightings",
    "vehicles.export": "Export vehicle sighting reports with full registration numbers",
    "vehicles.watchlist.manage": "Create, edit, enable/disable, and remove license plate watchlist entries",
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
    if settings.require_admin_mfa and not user.mfa_enabled:
        raise HTTPException(
            status_code=403,
            detail="Administrator MFA must be enabled before accessing administrative endpoints.",
            headers={"X-MFA-Setup-Required": "true"},
        )
    return user
