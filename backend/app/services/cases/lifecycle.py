"""F10 — Explicit, server-validated Case Lifecycle State Machine & Duration Helpers.

Rules:
- Invalid transitions raise ``CaseTransitionConflictError`` (mapped to HTTP 409).
- Resolved cases cannot be silently mutated as active; must be reopened explicitly.
- Acknowledgement never silently assigns a case.
- F09 device recovery and F02 event review never automatically resolve a case.
- Calendar elapsed durations exclude missing/negative intervals and never claim SLA compliance.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.services.cases.schemas import CaseStatus


class CaseConflictError(RuntimeError):
    """Raised on optimistic concurrency version mismatch or invalid lifecycle transition (HTTP 409)."""


class CaseValidationError(ValueError):
    """Raised on domain/governance rule violations that require HTTP 400 Bad Request."""


# Permitted transitions for explicit workflow actions
ALLOWED_ACTION_FROM_STATES: dict[str, frozenset[CaseStatus]] = {
    "acknowledge": frozenset({CaseStatus.OPEN, CaseStatus.ACKNOWLEDGED, CaseStatus.IN_PROGRESS, CaseStatus.ESCALATED}),
    "start_progress": frozenset({CaseStatus.OPEN, CaseStatus.ACKNOWLEDGED}),
    "escalate": frozenset({CaseStatus.OPEN, CaseStatus.ACKNOWLEDGED, CaseStatus.IN_PROGRESS}),
    "deescalate": frozenset({CaseStatus.ESCALATED}),
    "resolve": frozenset({CaseStatus.OPEN, CaseStatus.ACKNOWLEDGED, CaseStatus.IN_PROGRESS, CaseStatus.ESCALATED}),
    "reopen": frozenset({CaseStatus.RESOLVED}),
}

TARGET_STATUS_FOR_ACTION: dict[str, CaseStatus] = {
    "start_progress": CaseStatus.IN_PROGRESS,
    "escalate": CaseStatus.ESCALATED,
    "deescalate": CaseStatus.IN_PROGRESS,
    "resolve": CaseStatus.RESOLVED,
    "reopen": CaseStatus.IN_PROGRESS,
}


def validate_case_transition(current_status: CaseStatus, action: str) -> CaseStatus:
    """Validate action against current_status and return the next CaseStatus or raise CaseConflictError."""
    allowed = ALLOWED_ACTION_FROM_STATES.get(action)
    if allowed is None:
        raise CaseConflictError(f"Unsupported case transition action '{action}'.")
    if current_status not in allowed:
        raise CaseConflictError(
            f"Cannot perform '{action}' while case is in status '{current_status.value}'."
        )
    if action == "acknowledge":
        return CaseStatus.ACKNOWLEDGED if current_status == CaseStatus.OPEN else current_status
    return TARGET_STATUS_FOR_ACTION[action]


def assert_case_editable(current_status: CaseStatus, operation: str) -> None:
    """Prevent silent mutations on resolved cases without explicit reopening."""
    if current_status == CaseStatus.RESOLVED:
        raise CaseConflictError(
            f"Cannot {operation} on a RESOLVED case. Reopen the case explicitly first."
        )


def assert_version_matches(actual_version: int, expected_version: int) -> None:
    if int(actual_version) != int(expected_version):
        raise CaseConflictError(
            f"Case was modified by another request (expected version {expected_version}, current version {actual_version}). Reload and retry."
        )


def compute_elapsed_seconds(
    start_dt: datetime | None,
    end_dt: datetime | None,
) -> float | None:
    """Compute elapsed calendar seconds when both timestamps are valid and monotonic, else None."""
    if start_dt is None or end_dt is None:
        return None
    s = start_dt if start_dt.tzinfo is not None else start_dt.replace(tzinfo=timezone.utc)
    e = end_dt if end_dt.tzinfo is not None else end_dt.replace(tzinfo=timezone.utc)
    delta = (e - s).total_seconds()
    if delta < 0:
        return None
    return round(delta, 2)
