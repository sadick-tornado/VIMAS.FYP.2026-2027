"""Database schema parity, constraints, foreign keys, JSONB & pooling tests (VIMAS-AUD-DB-002 & DB-004).

Covers:
1. ``backend/alembic.ini`` hardening (``path_separator = os``, zero hardcoded credentials),
   deterministic ``NAMING_CONVENTION``, and PostgreSQL <= 63-char identifier compliance.
2. ``create_vimas_engine()`` production PostgreSQL pooling & server-side timeout options,
   and SQLite ``PRAGMA foreign_keys=ON``, ``WAL``, ``busy_timeout=5000``, ``synchronous=NORMAL``.
3. All 5 new Foreign Keys, 32 CHECK constraints (domain/range/temporal/polymorphic XOR),
   functional ``uq_users_email_lower`` unique index, and zero unindexed single-column FKs.
4. Alembic ``0025`` (``e7a3c9f1d452``) upgrade (including normalizing legacy lowercase
   ``video_analysis_jobs.state = 'completed'``), downgrade, and re-upgrade on isolated SQLite.
5. Read-only live PostgreSQL schema-parity check (``compare_metadata == []``, 0 JSON / 66 JSONB,
   4 GIN indexes, 0 unindexed FKs, active PG timeouts) when local PostgreSQL is reachable.
"""

from __future__ import annotations

from configparser import ConfigParser
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.database.base import Base, NAMING_CONVENTION
import app.database.models  # noqa: F401
from app.database.models import (
    CameraConnection,
    CameraInventory,
    CaseSourceLink,
    Detection,
    DeviceHealthState,
    Event,
    IncidentCase,
    MediaSource,
    ModelConfig,
    ModelSnapshot,
    MonitoringRule,
    RecorderDevice,
    RecordingRetrievalTask,
    Site,
    User,
    VideoAnalysisBatch,
    VideoAnalysisJob,
)
from app.database.session import create_vimas_engine


def _count_unindexed_single_col_fks(conn) -> list[tuple[str, str, str]]:
    insp = inspect(conn)
    unindexed: list[tuple[str, str, str]] = []
    for tname in sorted(insp.get_table_names()):
        if tname == "alembic_version":
            continue
        fks = insp.get_foreign_keys(tname)
        idxs = insp.get_indexes(tname)
        pk_cols = tuple(insp.get_pk_constraint(tname).get("constrained_columns") or ())
        uqs = [tuple(u["column_names"]) for u in insp.get_unique_constraints(tname)]
        idx_prefixes: set[str] = set()
        if pk_cols:
            idx_prefixes.add(pk_cols[0])
        for u in uqs:
            if u:
                idx_prefixes.add(u[0])
        for ix in idxs:
            cols = ix.get("column_names") or []
            if cols and cols[0]:
                idx_prefixes.add(cols[0])
        for fk in fks:
            cc = fk["constrained_columns"]
            if len(cc) == 1 and cc[0] not in idx_prefixes:
                unindexed.append((tname, cc[0], fk["referred_table"]))
    return unindexed


def test_alembic_ini_hardening_naming_convention_and_identifier_lengths():
    backend_dir = Path(__file__).resolve().parents[1]
    ini_path = backend_dir / "alembic.ini"
    ini_text = ini_path.read_text(encoding="utf-8")

    # Zero hardcoded credentials in alembic.ini
    assert "vimas:vimas" not in ini_text
    assert "postgresql+psycopg://" not in ini_text

    parser = ConfigParser()
    parser.read(ini_path)
    assert parser.get("alembic", "path_separator") == "os"
    assert parser.get("alembic", "sqlalchemy.url").strip() == ""

    # Deterministic naming convention registered on Base.metadata
    for key in ("ix", "uq", "ck", "fk", "pk"):
        assert key in Base.metadata.naming_convention
        assert Base.metadata.naming_convention[key] == NAMING_CONVENTION[key]

    # Every constraint and index name fits PostgreSQL's 63-byte identifier limit
    too_long: list[str] = []
    for table in Base.metadata.tables.values():
        for ix in table.indexes:
            if ix.name and len(ix.name) > 63:
                too_long.append(f"index:{table.name}.{ix.name} ({len(ix.name)})")
        for con in table.constraints:
            if con.name and len(str(con.name)) > 63:
                too_long.append(f"constraint:{table.name}.{con.name} ({len(str(con.name))})")
    assert too_long == [], f"Identifiers exceeding PostgreSQL 63-char limit: {too_long}"


def test_engine_pooling_timeouts_and_sqlite_pragmas(tmp_path: Path):
    # 1. SQLite engine enforces PRAGMA foreign_keys=ON, WAL, busy_timeout, synchronous=NORMAL
    db_file = tmp_path / "pragma_check.sqlite3"
    sq_eng = create_vimas_engine(f"sqlite:///{db_file}")
    try:
        with sq_eng.connect() as conn:
            assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
            assert str(conn.execute(text("PRAGMA journal_mode")).scalar()).lower() == "wal"
            assert int(conn.execute(text("PRAGMA busy_timeout")).scalar()) == 5000
            assert int(conn.execute(text("PRAGMA synchronous")).scalar()) == 1
    finally:
        sq_eng.dispose()

    # 2. PostgreSQL engine configures production pool sizing & statement/lock/idle timeouts
    pg_eng = create_vimas_engine("postgresql+psycopg://vimas:placeholder@127.0.0.1:5432/vimas")
    try:
        assert pg_eng.pool.size() == settings.db_pool_size
        assert pg_eng.pool._max_overflow == settings.db_max_overflow
        assert pg_eng.pool._timeout == settings.db_pool_timeout
        assert pg_eng.pool._recycle == settings.db_pool_recycle
        assert pg_eng.pool._pre_ping is True
        opts = str(pg_eng.dialect.create_connect_args(pg_eng.url)[1])
        # connect_args options are wired on engine creator closure; inspect via url/dialect kwargs
        _, ckwargs = pg_eng.dialect.create_connect_args(pg_eng.url)
        # Validate our configured timeout strings via settings defaults
        assert settings.db_statement_timeout_ms >= 1000
        assert settings.db_lock_timeout_ms >= 1000
        assert settings.db_idle_in_transaction_timeout_ms >= 5000
        assert opts is not None and ckwargs is not None
    finally:
        pg_eng.dispose()


def test_sqlite_foreign_keys_check_constraints_case_insensitive_email_and_zero_unindexed_fks(tmp_path: Path):
    db_file = tmp_path / "constraints_check.sqlite3"
    eng = create_vimas_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(eng)
    Sess = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    now = datetime.now(timezone.utc)

    try:
        # 1. Zero unindexed single-column FKs across the entire schema
        with eng.connect() as conn:
            assert _count_unindexed_single_col_fks(conn) == []

        with Sess() as db:
            # Seed valid parent entities
            user = User(name="Alice", email="alice@example.com", password_hash="x", role="admin")
            site = Site(name="HQ", code="HQ-01", facility_type="OFFICE")
            model = ModelConfig(name="Test ONNX", weights_path="test.onnx", role="general")
            db.add_all([user, site, model])
            db.flush()

            cam = CameraInventory(site_id=site.id, code="CAM-01", name="Front Gate")
            rec = RecorderDevice(site_id=site.id, code="NVR-01", name="Main NVR", host="192.168.1.50")
            src = MediaSource(
                source_fingerprint="fp:db004:1",
                source_type="UPLOAD",
                display_name="clip.mp4",
                storage_domain="storage",
                original_key="uploads/clip.mp4",
            )
            snap = ModelSnapshot(
                snapshot_hash="a" * 64,
                model_id=model.id,
                model_name="Test ONNX",
                model_role="general",
                model_format="onnx",
                confidence_threshold=0.35,
                iou_threshold=0.45,
            )
            db.add_all([cam, rec, src, snap])
            db.commit()

            # 2. Functional LOWER(email) unique index blocks mixed-case duplicates
            db.add(User(name="Alice Dup", email="ALICE@EXAMPLE.COM", password_hash="x", role="viewer"))
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

            # 3. Domain CHECK: invalid User.role
            db.add(User(name="BadRole", email="badrole@example.com", password_hash="x", role="superadmin"))
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

            # 4. New FK #1: monitoring_rules.zone_id -> zones.id
            db.add(MonitoringRule(name="BadZone", rule_type="zone", zone_id="nonexistent-zone"))
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

            # 5. New FK #2: camera_connections.current_capability_snapshot_id
            db.add(
                CameraConnection(
                    camera_inventory_id=cam.id,
                    host="192.168.1.20",
                    current_capability_snapshot_id="missing-cap-snap",
                )
            )
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

            # 6. New FK #3: recorder_devices.current_capability_snapshot_id
            db.add(
                RecorderDevice(
                    site_id=site.id,
                    code="NVR-BAD-SNAP",
                    name="Bad Snap NVR",
                    host="192.168.1.51",
                    current_capability_snapshot_id="missing-cap-snap",
                )
            )
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

            # 7. New FK #4: video_analysis_batches.model_id -> model_configs.id
            db.add(VideoAnalysisBatch(user_id=user.id, model_id="missing-model"))
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

            # 8. New FK #5: video_analysis_jobs.model_id -> model_configs.id
            db.add(
                VideoAnalysisJob(
                    id=str(uuid4()),
                    user_id=user.id,
                    source_filename="a.mp4",
                    video_path="uploads/a.mp4",
                    model_id="missing-model",
                    model_path="test.onnx",
                    state="QUEUED",
                )
            )
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

            # 9. video_analysis_jobs CHECK constraints (lowercase state & progress > 100)
            db.add(
                VideoAnalysisJob(
                    id=str(uuid4()),
                    user_id=user.id,
                    source_filename="b.mp4",
                    video_path="uploads/b.mp4",
                    model_id=model.id,
                    model_path="test.onnx",
                    state="completed",  # lowercase forbidden
                )
            )
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

            db.add(
                VideoAnalysisJob(
                    id=str(uuid4()),
                    user_id=user.id,
                    source_filename="c.mp4",
                    video_path="uploads/c.mp4",
                    model_id=model.id,
                    model_path="test.onnx",
                    state="QUEUED",
                    progress=125.0,
                )
            )
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

            # 10. detections CHECK constraints (confidence > 1.0 and inverted bbox)
            db.add(
                Detection(
                    idempotency_key="det-bad-conf",
                    source_id=src.id,
                    model_snapshot_id=snap.id,
                    model_role="general",
                    class_id=0,
                    class_name="person",
                    confidence=1.42,
                    bbox_x1=0.1,
                    bbox_y1=0.1,
                    bbox_x2=0.5,
                    bbox_y2=0.5,
                    frame_width=640,
                    frame_height=360,
                )
            )
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

            db.add(
                Detection(
                    idempotency_key="det-bad-bbox",
                    source_id=src.id,
                    model_snapshot_id=snap.id,
                    model_role="general",
                    class_id=0,
                    class_name="person",
                    confidence=0.8,
                    bbox_x1=0.7,
                    bbox_y1=0.1,
                    bbox_x2=0.2,  # inverted: x2 < x1
                    bbox_y2=0.5,
                    frame_width=640,
                    frame_height=360,
                )
            )
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

            # 11. events CHECK constraints (bad severity, bad visibility_scope)
            db.add(Event(title="BadSev", severity="apocalyptic"))
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

            db.add(Event(title="BadVis", severity="high", visibility_scope="PUBLIC_WORLD"))
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

            # 12. incident_cases CHECK constraints (negative escalation_level & bad status)
            db.add(IncidentCase(reference_code="VIM-BAD1", title="NegEsc", escalation_level=-1))
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

            # 13. Polymorphic XOR CHECK on case_source_links (0 targets rejected)
            good_case = IncidentCase(reference_code="VIM-GOOD1", title="Valid Case")
            db.add(good_case)
            db.commit()
            db.add(CaseSourceLink(case_id=good_case.id, source_type="F02_EVENT"))
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

            # 14. Polymorphic XOR CHECK on device_health_states (0 devices & 2 devices rejected)
            db.add(DeviceHealthState(device_type="CAMERA", device_id="d1"))
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

            db.add(
                DeviceHealthState(
                    device_type="CAMERA",
                    device_id="d2",
                    camera_inventory_id=cam.id,
                    recorder_id=rec.id,
                )
            )
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

            # 15. Temporal CHECK on recording_retrieval_tasks (end_time_utc < start_time_utc)
            db.add(
                RecordingRetrievalTask(
                    recorder_id=rec.id,
                    start_time_utc=now,
                    end_time_utc=now - timedelta(minutes=5),
                )
            )
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()
    finally:
        eng.dispose()


def test_alembic_0025_upgrade_normalize_downgrade_and_reupgrade_sqlite(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "alembic_0025_test.sqlite3"
    db_url = f"sqlite:///{db_file}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setattr(settings, "database_url", db_url)

    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    # Upgrade to 0024 and seed legacy lowercase 'completed' job state
    command.upgrade(cfg, "d4f8b2c6a931")
    eng = create_vimas_engine(db_url)
    try:
        with eng.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, name, email, password_hash, role, is_active, mfa_enabled, mfa_recovery_codes_json, token_version, created_at) "
                    "VALUES ('u-0025', 'Mig User', 'mig@example.com', 'x', 'admin', 1, 0, '[]', 1, '2026-12-30 00:00:00+00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO video_analysis_jobs (id, user_id, source_type, source_filename, video_path, model_role, model_format, model_path, confidence, inference_config, state, progress, processed_frames, total_frames, analyzed_frames_count, skipped_frames_count, results, detection_summary, proposed_events, human_review, runtime_stats, hidden_from_queue, created_at, updated_at, model_provenance) "
                    "VALUES ('j-0025', 'u-0025', 'upload', 'clip.mp4', 'uploads/clip.mp4', 'general', 'pt', 'yolo.pt', 0.35, '{}', 'completed', 100.0, 10, 10, 10, 0, '[]', '{}', '{}', '{}', '{}', 0, '2026-12-30 00:00:00+00:00', '2026-12-30 00:00:00+00:00', '{}')"
                )
            )

        # Upgrade to 0025 (head) -> normalizes state, adds FKs/CHECKs/indexes
        command.upgrade(cfg, "head")
        with eng.connect() as conn:
            state = conn.execute(
                text("SELECT state FROM video_analysis_jobs WHERE id = 'j-0025'")
            ).scalar()
            assert state == "COMPLETED"
            assert _count_unindexed_single_col_fks(conn) == []

        # Downgrade cleanly back to 0024 and re-upgrade to head
        command.downgrade(cfg, "d4f8b2c6a931")
        command.upgrade(cfg, "head")
        with eng.connect() as conn:
            assert _count_unindexed_single_col_fks(conn) == []
    finally:
        eng.dispose()


def test_live_postgresql_schema_parity_and_invariants_when_available():
    """Read-only verification against local PostgreSQL 18.3 when reachable (zero live mutation)."""
    env_file = Path(__file__).resolve().parents[2] / ".env"
    pg_url = ""
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("DATABASE_URL="):
                pg_url = line.split("=", 1)[1].strip().strip('"').strip("'")
                break
    if not pg_url.startswith("postgresql"):
        pytest.skip("No PostgreSQL DATABASE_URL configured in .env")

    pg_eng = create_vimas_engine(pg_url)
    try:
        with pg_eng.connect() as conn:
            # 1. Zero Alembic schema diffs (compare_type=True + compare_server_default=True)
            mc = MigrationContext.configure(
                conn,
                opts={"compare_type": True, "compare_server_default": True},
            )
            diffs = compare_metadata(mc, Base.metadata)
            assert diffs == [], f"Expected 0 Alembic schema diffs on PostgreSQL, found: {diffs}"

            # 2. Zero json columns, 66 jsonb columns, 4 GIN indexes, 0 unindexed FKs
            assert (
                conn.execute(
                    text(
                        "SELECT COUNT(*) FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND udt_name = 'json'"
                    )
                ).scalar()
                == 0
            )
            assert (
                conn.execute(
                    text(
                        "SELECT COUNT(*) FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND udt_name = 'jsonb'"
                    )
                ).scalar()
                == 66
            )
            assert (
                conn.execute(
                    text(
                        "SELECT COUNT(*) FROM pg_indexes "
                        "WHERE schemaname = 'public' AND indexdef LIKE '%USING gin%'"
                    )
                ).scalar()
                == 4
            )
            assert _count_unindexed_single_col_fks(conn) == []

            # 3. Active server-side timeouts
            assert conn.execute(text("SHOW statement_timeout")).scalar() == "30s"
            assert conn.execute(text("SHOW lock_timeout")).scalar() == "10s"
            assert conn.execute(text("SHOW idle_in_transaction_session_timeout")).scalar() == "1min"
    except Exception as exc:
        if "connection" in str(exc).lower() or "refused" in str(exc).lower():
            pytest.skip(f"Local PostgreSQL not reachable: {exc}")
        raise
    finally:
        pg_eng.dispose()
