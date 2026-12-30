"""Persistence helpers for operational errors and log retention."""

import logging
from datetime import datetime, timedelta, timezone

from pathlib import Path
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session
from sqlalchemy.orm.session import sessionmaker

from app.core.config import settings
from app.database.models import (
    AppSetting,
    AuditLog,
    AuthLoginAttempt,
    EvidenceAsset,
    MediaTicket,
    SystemLog,
    User,
    UserSession,
    VehicleSighting,
)
from app.database.session import SessionLocal

logger = logging.getLogger(__name__)
LOG_RETENTION_DAYS = 90


def resolve_vehicle_retention_days(db: Session) -> int:
    """Return persisted vehicle_retention_days (7–365) or configured default."""
    row = db.get(AppSetting, "vehicle_intelligence")
    if row and isinstance(row.value, dict):
        raw = row.value.get("retention_days")
        if raw is not None:
            try:
                return max(7, min(365, int(raw)))
            except (TypeError, ValueError):
                pass
    return max(7, min(365, int(settings.vehicle_retention_days)))


def prune_expired_vehicle_sightings(db: Session | None = None) -> int:
    """Delete expired unheld VehicleSighting records & ref-counted crops/full-frames via outbox."""
    from app.services.retention_worker import prune_expired_vehicle_sightings_dynamic
    from app.services.storage_outbox import drain_file_deletion_outbox

    if db is not None:
        stats = prune_expired_vehicle_sightings_dynamic(db)
        return int(stats["sightings_deleted"])

    with SessionLocal() as session:
        stats = prune_expired_vehicle_sightings_dynamic(session)
        session.commit()
    drain_file_deletion_outbox(session_factory=SessionLocal)
    return int(stats["sightings_deleted"])


def record_system_error(
    *,
    message: str,
    source: str,
    details: dict,
    user_id: str | None = None,
    session_factory: sessionmaker | None = None,
) -> None:
    try:
        factory = session_factory or SessionLocal
        with factory() as db:
            resolved_uid = user_id
            payload = dict(details or {})
            if resolved_uid and db.get(User, resolved_uid) is None:
                payload["deleted_actor_id"] = resolved_uid
                resolved_uid = None
            db.add(
                SystemLog(
                    user_id=resolved_uid,
                    level="error",
                    source=source,
                    message=message,
                    details=payload,
                )
            )
            db.commit()
    except Exception:
        logger.exception("Could not persist a system error record")


def prune_expired_security_logs(db: Session | None = None) -> tuple[int, int]:
    from app.services.system_settings import resolve_log_retention_days

    def prune(session: Session) -> tuple[int, int]:
        now = datetime.now(timezone.utc)
        retention_days = resolve_log_retention_days(session)
        cutoff = now - timedelta(days=retention_days)
        bind = session.get_bind()
        dialect_name = bind.dialect.name if bind is not None else ""
        if dialect_name == "postgresql":
            session.execute(text("SET LOCAL vimas.allow_audit_retention_prune = 'on'"))
            audit_result = session.execute(delete(AuditLog).where(AuditLog.created_at < cutoff))
        else:
            # SQLite controlled retention flag inside the same transaction so ad-hoc DELETE stays blocked
            ctx_row = session.get(AppSetting, "__audit_retention_ctx")
            if ctx_row is None:
                session.add(AppSetting(key="__audit_retention_ctx", value={"allow_prune": 1}))
            else:
                ctx_row.value = {"allow_prune": 1}
            session.flush()
            try:
                audit_result = session.execute(delete(AuditLog).where(AuditLog.created_at < cutoff))
            finally:
                session.execute(delete(AppSetting).where(AppSetting.key == "__audit_retention_ctx"))
                session.flush()
        system_result = session.execute(delete(SystemLog).where(SystemLog.created_at < cutoff))
        session.execute(delete(AuthLoginAttempt).where(AuthLoginAttempt.created_at < cutoff))
        session.execute(
            delete(UserSession)
            .where(
                (UserSession.expires_at < now)
                | (UserSession.revoked_at.is_not(None) & (UserSession.revoked_at < cutoff))
            )
            .execution_options(synchronize_session=False)
        )
        session.execute(
            delete(MediaTicket)
            .where(
                (MediaTicket.expires_at < now)
                | (MediaTicket.consumed_at.is_not(None) & (MediaTicket.consumed_at < now - timedelta(hours=1)))
            )
            .execution_options(synchronize_session=False)
        )
        return audit_result.rowcount or 0, system_result.rowcount or 0

    if db is not None:
        return prune(db)

    with SessionLocal() as session:
        result = prune(session)
        session.commit()
        return result
