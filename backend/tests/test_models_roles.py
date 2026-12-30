"""Phase 1 tests for multi-role ModelConfig support and Alembic migration."""

from pathlib import Path
from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.api.routes import models as models_route
from app.core.config import settings
from app.database.models import ModelConfig
from app.database.session import get_db


def _register_admin(client) -> dict[str, str]:
    response = client.post(
        "/api/auth/register",
        json={
            "name": "Test Operator",
            "email": "models-admin@example.com",
            "password": "correct-horse-battery",
        },
    )
    assert response.status_code == 201
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _setup_mock_weights(monkeypatch, tmp_path: Path, class_map_by_name: dict[str, dict[str, str]]):
    models_dir = tmp_path / "weights"
    models_dir.mkdir(parents=True, exist_ok=True)
    for filename in class_map_by_name:
        (models_dir / filename).write_bytes(b"stub-weights")

    monkeypatch.setattr(settings, "models_dir", models_dir)
    # Unit-test stub .pt files contain plain bytes, not real checkpoints (SEC-005).
    monkeypatch.setattr(settings, "allow_unsafe_pytorch_pickle", True)

    def fake_validate(path: Path, expected_sha256: str | None = None) -> dict[str, str]:
        if not path.is_file():
            raise AssertionError(f"Expected weights file to exist: {path}")
        return class_map_by_name[path.name]

    monkeypatch.setattr(models_route, "validate_weights", fake_validate)
    return models_dir


def test_model_registration_defaults_to_general_and_rejects_invalid_role(client, monkeypatch, tmp_path):
    headers = _register_admin(client)
    _setup_mock_weights(monkeypatch, tmp_path, {"yolo26n.pt": {"0": "person", "1": "car"}})

    # Backward-compatible registration without role defaults to "general"
    res = client.post(
        "/api/models/register",
        headers=headers,
        json={"name": "General Default", "weights_path": "yolo26n.pt"},
    )
    assert res.status_code == 201
    body = res.json()
    assert body["role"] == "general"
    assert body["is_active"] is False

    # Invalid roles are rejected
    for bad_role in ("unknown", "", "thermal"):
        invalid = client.post(
            "/api/models/register",
            headers=headers,
            json={"name": "Invalid", "weights_path": "yolo26n.pt", "role": bad_role},
        )
        assert invalid.status_code == 422


def test_role_scoped_activation_preserves_other_role(client, monkeypatch, tmp_path):
    headers = _register_admin(client)
    _setup_mock_weights(
        monkeypatch,
        tmp_path,
        {
            "general_a.pt": {"0": "person"},
            "general_b.pt": {"0": "person", "1": "vehicle"},
            "fire_a.pt": {"0": "fire", "1": "smoke"},
            "fire_b.pt": {"0": "fire", "1": "smoke"},
        },
    )

    gen_a = client.post(
        "/api/models/register",
        headers=headers,
        json={"name": "General A", "path": "general_a.pt"},
    ).json()
    gen_b = client.post(
        "/api/models/register",
        headers=headers,
        json={"name": "General B", "weights_path": "general_b.pt", "role": "general"},
    ).json()
    fire_a = client.post(
        "/api/models/register",
        headers=headers,
        json={"name": "Fire A", "weights_path": "fire_a.pt", "role": "fire_smoke"},
    ).json()
    fire_b = client.post(
        "/api/models/register",
        headers=headers,
        json={"name": "Fire B", "weights_path": "fire_b.pt", "role": "fire_smoke"},
    ).json()

    assert fire_a["role"] == "fire_smoke"
    assert fire_b["role"] == "fire_smoke"

    # Activate general A
    res = client.post(f"/api/models/{gen_a['id']}/load", headers=headers)
    assert res.status_code == 200
    assert res.json()["is_active"] is True
    assert res.json()["role"] == "general"

    # Activate fire_smoke A -> general A must stay active
    res = client.post(f"/api/models/{fire_a['id']}/load", headers=headers)
    assert res.status_code == 200
    assert res.json()["is_active"] is True
    assert res.json()["role"] == "fire_smoke"

    models = {m["id"]: m for m in client.get("/api/models", headers=headers).json()}
    assert models[gen_a["id"]]["is_active"] is True
    assert models[fire_a["id"]]["is_active"] is True

    # Activate general B -> general A deactivated, fire_smoke A stays active
    res = client.post(f"/api/models/{gen_b['id']}/load", headers=headers)
    assert res.status_code == 200
    models = {m["id"]: m for m in client.get("/api/models", headers=headers).json()}
    assert models[gen_a["id"]]["is_active"] is False
    assert models[gen_b["id"]]["is_active"] is True
    assert models[fire_a["id"]]["is_active"] is True
    assert models[fire_b["id"]]["is_active"] is False

    # Activate fire_smoke B -> fire_smoke A deactivated, general B stays active
    res = client.post(f"/api/models/{fire_b['id']}/load", headers=headers)
    assert res.status_code == 200
    models = {m["id"]: m for m in client.get("/api/models", headers=headers).json()}
    assert models[gen_b["id"]]["is_active"] is True
    assert models[fire_a["id"]]["is_active"] is False
    assert models[fire_b["id"]]["is_active"] is True

    # Unload fire_smoke B -> general B remains active
    res = client.post(f"/api/models/{fire_b['id']}/unload", headers=headers)
    assert res.status_code == 200 and res.json()["loaded"] is False
    models = {m["id"]: m for m in client.get("/api/models", headers=headers).json()}
    assert models[gen_b["id"]]["is_active"] is True
    assert models[fire_b["id"]]["is_active"] is False


def test_db_constraint_prevents_multiple_active_models_per_role(client):
    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        m1 = ModelConfig(name="G1", weights_path="/tmp/g1.pt", role="general", is_active=True)
        m2 = ModelConfig(name="F1", weights_path="/tmp/f1.pt", role="fire_smoke", is_active=True)
        db.add_all([m1, m2])
        db.commit()

        # Two active models with different roles are allowed,
        # but a second active model in the same role must fail at DB level.
        m3 = ModelConfig(name="G2", weights_path="/tmp/g2.pt", role="general", is_active=True)
        db.add(m3)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
    finally:
        db_gen.close()


def test_alembic_migration_assigns_general_role_and_supports_downgrade(monkeypatch, tmp_path):
    db_file = tmp_path / "migration_test.db"
    db_url = f"sqlite:///{db_file}"
    backend_dir = Path(__file__).resolve().parents[1]

    monkeypatch.setattr(settings, "database_url", db_url)
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)

    # Upgrade to previous head before role migration
    command.upgrade(alembic_cfg, "d3a85c1907be")

    engine = create_engine(db_url)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO model_configs "
                    "(id, name, weights_path, model_type, confidence, iou, image_size, device, is_active, created_at) "
                    "VALUES (:id, :name, :path, :mtype, :conf, :iou, :imgsz, :dev, :active, :created)"
                ),
                {
                    "id": "existing-model-1",
                    "name": "Existing General YOLO",
                    "path": "/app/models/weights/yolo26n.pt",
                    "mtype": "ultralytics-yolo",
                    "conf": 0.35,
                    "iou": 0.45,
                    "imgsz": 640,
                    "dev": "cpu",
                    "active": 1,
                    "created": "2026-11-01T00:00:00+00:00",
                },
            )

        # Upgrade to head (0004_model_config_roles)
        command.upgrade(alembic_cfg, "head")

        inspector = inspect(engine)
        columns = {col["name"] for col in inspector.get_columns("model_configs")}
        assert "role" in columns

        with engine.connect() as conn:
            row = conn.execute(
                text("SELECT id, name, weights_path, confidence, is_active, role FROM model_configs WHERE id = :id"),
                {"id": "existing-model-1"},
            ).mappings().one()
            assert row["name"] == "Existing General YOLO"
            assert row["weights_path"] == "/app/models/weights/yolo26n.pt"
            assert row["confidence"] == 0.35
            assert bool(row["is_active"]) is True
            assert row["role"] == "general"

        # Downgrade back to d3a85c1907be
        command.downgrade(alembic_cfg, "d3a85c1907be")
        inspector = inspect(engine)
        columns_after_downgrade = {col["name"] for col in inspector.get_columns("model_configs")}
        assert "role" not in columns_after_downgrade

        # Re-upgrade to head cleanly
        command.upgrade(alembic_cfg, "head")
    finally:
        engine.dispose()
