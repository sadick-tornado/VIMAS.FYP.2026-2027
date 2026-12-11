"""Persistence helpers for operational errors and log retention."""

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete
from sqlalchemy.orm import Session
from sqlalchemy.orm.session import sessionmaker

from app.database.models import AuditLog, SystemLog
from app.database.session import SessionLocal

logger = logging.getLogger(__name__)
LOG_RETENTION_DAYS = 90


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
            db.add(
                SystemLog(
                    user_id=user_id,
                    level="error",
                    source=source,
                    message=message,
                    details=details,
                )
            )
            db.commit()
    except Exception:
        logger.exception("Could not persist a system error record")


def prune_expired_security_logs(db: Session | None = None) -> tuple[int, int]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=LOG_RETENTION_DAYS)

    def prune(session: Session) -> tuple[int, int]:
        audit_result = session.execute(delete(AuditLog).where(AuditLog.created_at < cutoff))
        system_result = session.execute(delete(SystemLog).where(SystemLog.created_at < cutoff))
        return audit_result.rowcount or 0, system_result.rowcount or 0

    if db is not None:
        return prune(db)

    with SessionLocal() as session:
        result = prune(session)
        session.commit()
        return result
