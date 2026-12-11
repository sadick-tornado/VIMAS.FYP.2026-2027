"""Phase 4 API compatibility tests for Fire & Smoke rule presets and events."""

from app.core.config import settings
from app.database.models import Event as Incident
from app.database.session import get_db


def _register_admin(client) -> dict[str, str]:
    res = client.post(
        "/api/auth/register",
        json={
            "name": "Phase 4 Operator",
            "email": "phase4-admin@example.com",
            "password": "correct-horse-battery",
        },
    )
    assert res.status_code == 201
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def test_fire_smoke_rule_presets_are_disabled_by_default_and_toggleable(client):
    headers = _register_admin(client)
    cam = client.post(
        "/api/cameras",
        headers=headers,
        json={"name": "Warehouse Cam", "source": "0"},
    ).json()
    zone = client.post(
        "/api/zones",
        headers=headers,
        json={
            "name": "Storage Bay",
            "camera_id": cam["id"],
            "polygon": [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9]],
        },
    ).json()

    presets = [
        {
            "name": "Fire Detection",
            "rule_type": "object_presence",
            "camera_ids": [cam["id"]],
            "target_classes": ["fire"],
            "conditions": {"min_confidence": 0.45},
            "severity": "critical",
            "cooldown_seconds": 60,
            "enabled": False,
        },
        {
            "name": "Smoke Detection",
            "rule_type": "object_presence",
            "camera_ids": [cam["id"]],
            "target_classes": ["smoke"],
            "conditions": {"min_confidence": 0.4},
            "severity": "high",
            "cooldown_seconds": 60,
            "enabled": False,
        },
        {
            "name": "Fire in Restricted Zone",
            "rule_type": "restricted_zone",
            "camera_ids": [cam["id"]],
            "zone_id": zone["id"],
            "target_classes": ["fire"],
            "conditions": {"min_confidence": 0.45},
            "severity": "critical",
            "cooldown_seconds": 45,
            "enabled": False,
        },
        {
            "name": "Smoke in Restricted Zone",
            "rule_type": "restricted_zone",
            "camera_ids": [cam["id"]],
            "zone_id": zone["id"],
            "target_classes": ["smoke"],
            "conditions": {"min_confidence": 0.4},
            "severity": "high",
            "cooldown_seconds": 45,
            "enabled": False,
        },
    ]

    created_rules = []
    for preset in presets:
        res = client.post("/api/rules", headers=headers, json=preset)
        assert res.status_code == 201
        body = res.json()
        assert body["enabled"] is False
        assert body["target_classes"] == preset["target_classes"]
        created_rules.append(body)

    # Enable one preset independently via PATCH /api/rules/{id}
    first = created_rules[0]
    toggled = client.patch(
        f"/api/rules/{first['id']}",
        headers=headers,
        json={**first, "enabled": True},
    )
    assert toggled.status_code == 200
    assert toggled.json()["enabled"] is True


def test_fire_smoke_event_display_acknowledgement_and_evidence(client, monkeypatch, tmp_path):
    headers = _register_admin(client)
    monkeypatch.setattr(settings, "storage_dir", tmp_path)
    snapshots = tmp_path / "snapshots"
    snapshots.mkdir(parents=True, exist_ok=True)
    snap_file = snapshots / "fire_obs.jpg"
    snap_file.write_bytes(b"\xff\xd8\xff\xe0stub-jpeg")

    cam = client.post(
        "/api/cameras",
        headers=headers,
        json={"name": "Boiler Room", "source": "0"},
    ).json()

    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        ev = Incident(
            camera_id=cam["id"],
            object_class="fire",
            confidence=0.91,
            severity="critical",
            title="Fire Detection",
            explanation="fire detected",
            snapshot_path=str(snap_file),
            metadata_json={"source_model": "fire_smoke", "tracking_id": "fs1"},
        )
        db.add(ev)
        db.commit()
        db.refresh(ev)
        ev_id = ev.id
    finally:
        db_gen.close()

    listed = client.get("/api/events", headers=headers)
    assert listed.status_code == 200
    row = listed.json()[0]
    assert row["object_class"] == "fire"
    assert row["metadata"]["source_model"] == "fire_smoke"
    assert row["confidence"] == 0.91

    ack = client.patch(
        f"/api/events/{ev_id}",
        headers=headers,
        json={"status": "acknowledged"},
    )
    assert ack.status_code == 200
    assert ack.json()["status"] == "acknowledged"
    assert ack.json()["acknowledged_at"] is not None

    resolved = client.patch(
        f"/api/events/{ev_id}",
        headers=headers,
        json={"status": "resolved"},
    )
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "resolved"

    snap_res = client.get(f"/api/events/{ev_id}/evidence/snapshot", headers=headers)
    assert snap_res.status_code == 200
    assert snap_res.content == b"\xff\xd8\xff\xe0stub-jpeg"
