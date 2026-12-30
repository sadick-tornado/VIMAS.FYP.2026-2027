import atexit
import os
from pathlib import Path
import secrets
import shutil
import tempfile

_TEST_SESSION_STORAGE = Path(tempfile.mkdtemp(prefix="vimas_pytest_storage_")).resolve()
atexit.register(shutil.rmtree, _TEST_SESSION_STORAGE, True)

os.environ["VIMAS_TESTING"] = "1"
os.environ["DATABASE_URL"] = "sqlite://"
os.environ["STORAGE_DIR"] = str(_TEST_SESSION_STORAGE)
os.environ["APP_SECRET"] = secrets.token_urlsafe(48)
os.environ["DEVICE_CREDENTIAL_KEY"] = secrets.token_urlsafe(48)
os.environ["ACCESS_TOKEN_MINUTES"] = "30"

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.core.config import settings
from app.database.base import Base
from app.database.session import attach_sqlite_pragmas, get_db
from app.main import app
from app.services.analysis.jobs import analysis_manager


@pytest.fixture(autouse=True)
def _isolate_test_storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Guarantee every test runs against an isolated temporary storage_dir, never live ./data."""
    isolated_storage = (tmp_path / "vimas_storage").resolve()
    for sub in ("uploads", "snapshots", "recordings", "logs", "evidence", "analysis"):
        (isolated_storage / sub).mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "storage_dir", isolated_storage)
    monkeypatch.setenv("STORAGE_DIR", str(isolated_storage))
    return isolated_storage


@pytest.fixture()
def client(tmp_path):
    db_file = tmp_path / "test_vimas.sqlite3"
    engine=create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread":False, "timeout": 30},
    )
    attach_sqlite_pragmas(engine)
    TestingSession=sessionmaker(bind=engine,autoflush=False,expire_on_commit=False)
    Base.metadata.create_all(engine)
    def override_get_db():
        db=TestingSession()
        try:yield db
        finally:db.close()
    app.dependency_overrides[get_db]=override_get_db
    original_security_session_factory = getattr(
        app.state,
        "security_log_session_factory",
        None,
    )
    original_analysis_session_factory = analysis_manager._session_factory
    app.state.security_log_session_factory = TestingSession
    analysis_manager._session_factory = TestingSession
    with TestClient(app) as test_client:yield test_client
    app.dependency_overrides.clear()
    with engine.begin() as conn:
        conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
        Base.metadata.drop_all(bind=conn)
    engine.dispose()
    app.state.security_log_session_factory = original_security_session_factory
    analysis_manager._session_factory = original_analysis_session_factory
