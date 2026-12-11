import os
os.environ["DATABASE_URL"]="sqlite://"
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.database.base import Base
from app.database.session import get_db
from app.main import app
from app.services.analysis.jobs import analysis_manager

@pytest.fixture()
def client(tmp_path):
    db_file = tmp_path / "test_vimas.sqlite3"
    engine=create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread":False, "timeout": 30},
    )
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
    app.dependency_overrides.clear();Base.metadata.drop_all(engine);engine.dispose()
    app.state.security_log_session_factory = original_security_session_factory
    analysis_manager._session_factory = original_analysis_session_factory
