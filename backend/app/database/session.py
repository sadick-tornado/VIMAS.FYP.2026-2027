"""Database engine, production PostgreSQL pooling/timeouts, SQLite PRAGMA hooks, and sessions."""

from __future__ import annotations

from collections.abc import Generator
from typing import Any

from sqlalchemy import Engine, create_engine, event as sa_event
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings


def attach_sqlite_pragmas(eng: Engine) -> None:
    """Enforce SQLite referential integrity, WAL journaling, and busy timeout on every connection."""
    url_str = str(eng.url)
    is_memory = ":memory:" in url_str or url_str in {"sqlite://", "sqlite:///"}

    @sa_event.listens_for(eng, "connect")
    def _set_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.execute("PRAGMA synchronous=NORMAL")
            if not is_memory:
                cursor.execute("PRAGMA journal_mode=WAL")
        finally:
            cursor.close()


def create_vimas_engine(database_url: str | None = None) -> Engine:
    """Construct a dialect-hardened SQLAlchemy engine (VIMAS-AUD-DB-004)."""
    url = (database_url or settings.database_url).strip()
    engine_kwargs: dict[str, Any] = {"pool_pre_ping": True}

    if url.startswith("sqlite"):
        engine_kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
        eng = create_engine(url, **engine_kwargs)
        attach_sqlite_pragmas(eng)
        return eng

    # PostgreSQL production pool limits & server-side query/lock/idle timeouts
    stmt_ms = max(1000, int(settings.db_statement_timeout_ms))
    lock_ms = max(1000, int(settings.db_lock_timeout_ms))
    idle_ms = max(5000, int(settings.db_idle_in_transaction_timeout_ms))
    pg_options = (
        f"-c statement_timeout={stmt_ms} "
        f"-c lock_timeout={lock_ms} "
        f"-c idle_in_transaction_session_timeout={idle_ms}"
    )
    engine_kwargs.update(
        {
            "pool_size": max(1, int(settings.db_pool_size)),
            "max_overflow": max(0, int(settings.db_max_overflow)),
            "pool_timeout": max(1, int(settings.db_pool_timeout)),
            "pool_recycle": max(60, int(settings.db_pool_recycle)),
            "connect_args": {"options": pg_options},
        }
    )
    return create_engine(url, **engine_kwargs)


engine = create_vimas_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, class_=Session)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
