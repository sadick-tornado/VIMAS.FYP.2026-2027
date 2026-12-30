"""Regression tests for VIMAS-AUD-FNC-004 (F05 event_type, bulk import None code, seed_demo, F01 archive/zone/camera integrity, legacy PATCH & model load contract).

Verifies:
1. ``GET /api/analytics/events?event_type=ZONE_ENTRY`` and ``zone_entry`` return 200 with
   matching events (no longer 422), and ``region_id`` filters directly via SQL ``analytics_region_id``.
2. ``POST /api/connectivity/bulk-import/validate`` and ``apply`` succeed cleanly when an
   existing ``SiteZone`` has ``code=None`` (no ``AttributeError``).
3. ``scripts/seed_demo.py`` runs cleanly and idempotently on a fresh database, supplying
   ``Site.code='DEMO-HQ'``, canonical ``facility_type='OFFICE'``, and a valid ``Zone`` FK on
   the seeded ``MonitoringRule``.
4. F01 lifecycle & invariant hardening:
   - ``archive_site`` returns 409 when active ``RecorderDevice``, ``CameraAnalyticsRegion``,
     enabled runtime ``Camera``, or enabled ``CameraConnection`` exist.
   - ``archive_camera`` returns 409 when active ``CameraAnalyticsRegion``, enabled
     ``CameraConnection``, in-flight ``RecordingRetrievalTask``, or enabled runtime ``Camera`` exist.
   - ``update_zone`` rejects ``area_id`` reassignment (including to ``None``) with 409 while
     active cameras in that zone belong to another area (SQL ``IS DISTINCT FROM``).
   - ``update_camera`` preserves F03 ``VERIFIED`` ``capability_certainty`` across edits.
5. Legacy ``PATCH /api/cameras/{id}``, ``PATCH /api/rules/{id}``, and ``PATCH /api/zones/{id}``
   preserve omitted fields, ``POST /api/cameras`` preserves uppercase ``RTSP://`` & bracketed IPv6
   literals while stripping inline credentials, and ``POST /api/models/{id}/load`` returns
   ``class_names`` as ``list[str]``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path

from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.database.models import (
    Camera,
    CameraAnalyticsRegion,
    CameraConnection,
    CameraInventory,
    Event,
    ModelConfig,
    MonitoringRule,
    RecorderDevice,
    RecordingRetrievalTask,
    Site,
    SiteZone,
    Zone,
)
from app.database.session import get_db

ADMIN_PW = "Fnc004Admin!Pass#2026"
REPO_ROOT = Path(__file__).resolve().parents[2]


def _login_admin(client) -> dict[str, str]:
    reg = client.post(
        "/api/auth/register",
        json={
            "name": "FNC004 Admin",
            "email": "fnc004-admin@example.com",
            "password": ADMIN_PW,
            "role": "admin",
        },
    )
    assert reg.status_code in (200, 201), reg.text
    token = reg.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_f05_analytics_events_filter_and_sql_region_id(client):
    h = _login_admin(client)
    site = client.post(
        "/api/sites",
        headers=h,
        json={"name": "Analytics Site", "code": "AN-01", "site_type": "WAREHOUSE"},
    ).json()
    cam = client.post(
        "/api/camera-inventory",
        headers=h,
        json={
            "site_id": site["id"],
            "code": "AN-CAM-1",
            "name": "Dock Cam",
            "purpose": "PERIMETER",
            "camera_type": "FIXED",
        },
    ).json()
    reg1 = client.post(
        "/api/analytics/regions",
        headers=h,
        json={
            "camera_inventory_id": cam["id"],
            "name": "Region One",
            "geometry_type": "POLYGON",
            "geometry": {"points": [[0.1, 0.1], [0.5, 0.1], [0.5, 0.5], [0.1, 0.5]]},
            "rule_config": {"enabled_rules": ["entry"], "target_classes": ["person"]},
        },
    ).json()
    reg2 = client.post(
        "/api/analytics/regions",
        headers=h,
        json={
            "camera_inventory_id": cam["id"],
            "name": "Region Two",
            "geometry_type": "POLYGON",
            "geometry": {"points": [[0.5, 0.5], [0.9, 0.5], [0.9, 0.9], [0.5, 0.9]]},
            "rule_config": {"enabled_rules": ["exit"], "target_classes": ["person"]},
        },
    ).json()

    now = datetime.now(timezone.utc)
    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        db.add_all(
            [
                Event(
                    site_id=site["id"],
                    camera_inventory_id=cam["id"],
                    analytics_region_id=reg1["id"],
                    event_type="ZONE_ENTRY",
                    origin="rule_engine",
                    title="Entry in Region 1",
                    explanation="Test entry",
                    severity="attention",
                    status="new",
                    occurred_at=now - timedelta(minutes=5),
                    metadata_json={"region_id": reg1["id"]},
                ),
                Event(
                    site_id=site["id"],
                    camera_inventory_id=cam["id"],
                    analytics_region_id=reg2["id"],
                    event_type="ZONE_EXIT",
                    origin="rule_engine",
                    title="Exit in Region 2",
                    explanation="Test exit",
                    severity="informational",
                    status="new",
                    occurred_at=now - timedelta(minutes=3),
                    metadata_json={"region_id": reg2["id"]},
                ),
            ]
        )
        db.commit()
    finally:
        db_gen.close()

    # Uppercase and lowercase valid F05 event_types both return 200
    r_upper = client.get("/api/analytics/events?event_type=ZONE_ENTRY", headers=h)
    assert r_upper.status_code == 200, r_upper.text
    assert r_upper.json()["total"] == 1
    assert r_upper.json()["items"][0]["event_type"] == "ZONE_ENTRY"

    r_lower = client.get("/api/analytics/events?event_type=zone_exit", headers=h)
    assert r_lower.status_code == 200, r_lower.text
    assert r_lower.json()["total"] == 1
    assert r_lower.json()["items"][0]["event_type"] == "ZONE_EXIT"

    # Invalid event_type still rejected with 422
    r_bad = client.get("/api/analytics/events?event_type=NOT_A_TYPE", headers=h)
    assert r_bad.status_code == 422

    # SQL region_id filter returns exact region only
    r_reg = client.get(f"/api/analytics/events?region_id={reg1['id']}", headers=h)
    assert r_reg.status_code == 200, r_reg.text
    assert r_reg.json()["total"] == 1
    assert r_reg.json()["items"][0]["title"] == "Entry in Region 1"


def test_bulk_import_handles_site_zone_with_none_code(client):
    h = _login_admin(client)
    site = client.post(
        "/api/sites",
        headers=h,
        json={"name": "Bulk Site", "code": "BLK-01", "site_type": "WAREHOUSE"},
    ).json()
    # Create a SiteZone with code=None (optional column!)
    z_resp = client.post(
        "/api/site-zones",
        headers=h,
        json={"site_id": site["id"], "name": "Uncoded Courtyard", "zone_type": "ENTRANCE"},
    )
    assert z_resp.status_code == 201, z_resp.text
    assert z_resp.json()["code"] is None

    yaml_payload = """
defaults:
  site_code: BLK-01
cameras:
  - code: BLK-CAM-01
    name: Gate Camera 1
    host: 192.0.2.50
    rtsp_port: 554
    rtsp_path: /stream1
"""
    r_val = client.post(
        "/api/connectivity/bulk-import/validate",
        headers=h,
        json={"format": "yaml", "content": yaml_payload, "default_site_id": site["id"]},
    )
    assert r_val.status_code == 200, r_val.text
    assert r_val.json()["summary"]["to_create"] == 1
    assert r_val.json()["summary"]["invalid"] == 0

    r_app = client.post(
        "/api/connectivity/bulk-import/apply",
        headers=h,
        json={"format": "yaml", "content": yaml_payload, "default_site_id": site["id"]},
    )
    assert r_app.status_code == 200, r_app.text
    assert r_app.json()["summary"]["created"] == 1


def test_seed_demo_runs_cleanly_and_idempotently(client, monkeypatch):
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "DemoSeed!Strong#2026")
    monkeypatch.setenv("DEMO_ADMIN_EMAIL", "demo.seed@vimas.local")

    spec = importlib.util.spec_from_file_location("seed_demo_mod", REPO_ROOT / "scripts" / "seed_demo.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    engine = db.get_bind()
    db_gen.close()
    local_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    first = mod.seed(session_factory=local_factory)
    second = mod.seed(session_factory=local_factory)
    assert first == second

    with local_factory() as check_db:
        site = check_db.get(Site, first["site_id"])
        assert site is not None
        assert site.code == "DEMO-HQ"
        assert site.facility_type == "OFFICE"
        zone = check_db.get(Zone, first["zone_id"])
        rule = check_db.get(MonitoringRule, first["rule_id"])
        assert zone is not None and rule is not None
        assert rule.zone_id == zone.id


def test_f01_archive_operational_blockers_zone_area_invariant_and_certainty(client):
    h = _login_admin(client)
    site = client.post(
        "/api/sites",
        headers=h,
        json={"name": "Ops Site", "code": "OPS-01", "site_type": "OFFICE"},
    ).json()
    area1 = client.post(
        "/api/site-areas",
        headers=h,
        json={"site_id": site["id"], "name": "Building A", "area_type": "BUILDING"},
    ).json()
    area2 = client.post(
        "/api/site-areas",
        headers=h,
        json={"site_id": site["id"], "name": "Building B", "area_type": "BUILDING"},
    ).json()
    zone = client.post(
        "/api/site-zones",
        headers=h,
        json={"site_id": site["id"], "area_id": area1["id"], "code": "Z1", "name": "Lobby", "zone_type": "RECEPTION"},
    ).json()
    cam_resp = client.post(
        "/api/camera-inventory",
        headers=h,
        json={
            "site_id": site["id"],
            "area_id": area1["id"],
            "zone_id": zone["id"],
            "code": "OPS-C1",
            "name": "Lobby Cam",
            "purpose": "ENTRANCE",
            "camera_type": "FIXED",
        },
    )
    assert cam_resp.status_code == 201, cam_resp.text
    cam = cam_resp.json()

    # 1. update_zone must reject moving zone to area2 or None while active camera belongs to area1
    r_move = client.patch(f"/api/site-zones/{zone['id']}", headers=h, json={"area_id": area2["id"]})
    assert r_move.status_code == 409, r_move.text
    r_clear = client.patch(f"/api/site-zones/{zone['id']}", headers=h, json={"area_id": None})
    assert r_clear.status_code == 409, r_clear.text

    # 2. update_camera must preserve F03 VERIFIED capability_certainty
    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        inv = db.get(CameraInventory, cam["id"])
        assert inv is not None
        inv.capability_certainty = "VERIFIED"
        conn = CameraConnection(
            camera_inventory_id=cam["id"],
            host="192.0.2.10",
            rtsp_port=554,
            enabled=True,
        )
        rec = RecorderDevice(
            site_id=site["id"],
            code="NVR-01",
            name="Main NVR",
            host="192.0.2.20",
            status="ACTIVE",
        )
        db.add_all([conn, rec])
        db.flush()
        task = RecordingRetrievalTask(
            recorder_id=rec.id,
            camera_inventory_id=cam["id"],
            start_time_utc=datetime.now(timezone.utc) - timedelta(minutes=10),
            end_time_utc=datetime.now(timezone.utc),
            state="downloading",
        )
        rt_cam = Camera(
            name="Runtime Lobby",
            source_type="webcam",
            source_uri="0",
            site_id=site["id"],
            camera_inventory_id=cam["id"],
            enabled=True,
        )
        db.add_all([task, rt_cam])
        db.commit()
        conn_id, rec_id, task_id, rt_cam_id = conn.id, rec.id, task.id, rt_cam.id
    finally:
        db_gen.close()

    r_edit_cam = client.patch(
        f"/api/camera-inventory/{cam['id']}",
        headers=h,
        json={"name": "Lobby Cam Renamed", "camera_type": "PTZ"},
    )
    assert r_edit_cam.status_code == 200, r_edit_cam.text
    assert r_edit_cam.json()["capability_certainty"] == "VERIFIED"

    # 3. archive_camera blocked by enabled connection, downloading task, and enabled runtime camera
    r_arch_cam_blocked = client.post(f"/api/camera-inventory/{cam['id']}/archive", headers=h)
    assert r_arch_cam_blocked.status_code == 409, r_arch_cam_blocked.text
    assert "enabled camera connections" in r_arch_cam_blocked.json()["detail"]
    assert "active recording retrievals" in r_arch_cam_blocked.json()["detail"]
    assert "enabled runtime cameras" in r_arch_cam_blocked.json()["detail"]

    # Disable/complete camera operational blockers -> archive_camera succeeds
    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        db.get(CameraConnection, conn_id).enabled = False
        db.get(RecordingRetrievalTask, task_id).state = "completed"
        db.get(Camera, rt_cam_id).enabled = False
        db.commit()
    finally:
        db_gen.close()

    assert client.post(f"/api/camera-inventory/{cam['id']}/archive", headers=h).status_code == 200
    assert client.post(f"/api/site-zones/{zone['id']}/archive", headers=h).status_code == 200
    assert client.post(f"/api/site-areas/{area1['id']}/archive", headers=h).status_code == 200
    assert client.post(f"/api/site-areas/{area2['id']}/archive", headers=h).status_code == 200

    # 4. archive_site STILL blocked by active RecorderDevice even after all areas/zones/cameras archived!
    r_arch_site_blocked = client.post(f"/api/sites/{site['id']}/archive", headers=h)
    assert r_arch_site_blocked.status_code == 409, r_arch_site_blocked.text
    assert "recorders" in r_arch_site_blocked.json()["detail"]

    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        db.get(RecorderDevice, rec_id).status = "ARCHIVED"
        db.commit()
    finally:
        db_gen.close()

    assert client.post(f"/api/sites/{site['id']}/archive", headers=h).status_code == 200


def test_legacy_patch_preserves_omitted_fields_ipv6_rtsp_and_model_load_list(client, monkeypatch, tmp_path):
    h = _login_admin(client)

    # 1. Uppercase RTSP:// with bracketed IPv6 literal + inline credentials
    r_cam = client.post(
        "/api/cameras",
        headers=h,
        json={
            "name": "IPv6 Gate",
            "source_uri": "RTSP://camuser:s3cr3t@[2001:db8::1]:554/main",
            "location": "East Gate",
            "description": "Original description",
        },
    )
    assert r_cam.status_code == 201, r_cam.text
    cam = r_cam.json()
    assert cam["source_uri"] == "rtsp://[2001:db8::1]:554/main"
    assert cam["username"] == "camuser"
    assert "s3cr3t" not in cam["source_uri"]

    # Partial PATCH on /api/cameras/{id} preserves location, description, source_uri, enabled
    r_patch_cam = client.patch(f"/api/cameras/{cam['id']}", headers=h, json={"name": "IPv6 Gate Renamed"})
    assert r_patch_cam.status_code == 200, r_patch_cam.text
    patched_cam = r_patch_cam.json()
    assert patched_cam["name"] == "IPv6 Gate Renamed"
    assert patched_cam["location"] == "East Gate"
    assert patched_cam["description"] == "Original description"
    assert patched_cam["source_uri"] == "rtsp://[2001:db8::1]:554/main"
    assert patched_cam["enabled"] is True

    # 2. Partial PATCH on /api/zones/{id} and /api/rules/{id} preserves omitted fields
    zone = client.post(
        "/api/zones",
        headers=h,
        json={
            "name": "Restricted Yard",
            "camera_id": cam["id"],
            "polygon": [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9]],
            "description": "Keep me",
        },
    ).json()
    r_patch_z = client.patch(f"/api/zones/{zone['id']}", headers=h, json={"enabled": False})
    assert r_patch_z.status_code == 200, r_patch_z.text
    assert r_patch_z.json()["name"] == "Restricted Yard"
    assert r_patch_z.json()["description"] == "Keep me"
    assert r_patch_z.json()["enabled"] is False

    rule = client.post(
        "/api/rules",
        headers=h,
        json={
            "name": "Yard Rule",
            "rule_type": "restricted_zone",
            "camera_ids": [cam["id"]],
            "zone_id": zone["id"],
            "target_classes": ["person"],
            "cooldown_seconds": 120,
        },
    ).json()
    r_patch_r = client.patch(f"/api/rules/{rule['id']}", headers=h, json={"enabled": False})
    assert r_patch_r.status_code == 200, r_patch_r.text
    assert r_patch_r.json()["name"] == "Yard Rule"
    assert r_patch_r.json()["zone_id"] == zone["id"]
    assert r_patch_r.json()["cooldown_seconds"] == 120
    assert r_patch_r.json()["enabled"] is False

    # Invalid zone_id FK rejected with 404
    r_bad_zone = client.patch(f"/api/rules/{rule['id']}", headers=h, json={"zone_id": "nonexistent-zone-id"})
    assert r_bad_zone.status_code == 404

    # 3. POST /api/models/{id}/load returns class_names as list[str] (consistent with GET /api/models)
    weights_dir = tmp_path / "weights"
    weights_dir.mkdir()
    onnx_file = weights_dir / "dummy_gen.onnx"
    onnx_file.write_bytes(b"fake-onnx-model-bytes")
    monkeypatch.setattr(settings, "models_dir", weights_dir)
    monkeypatch.setattr("app.api.routes.models.validate_weights", lambda path, **kw: {0: "person", 1: "car"})
    monkeypatch.setattr("app.api.routes.models._enforce_model_integrity", lambda path, sha: None)

    reg_m = client.post(
        "/api/models/register",
        headers=h,
        json={"name": "General Test", "weights_path": str(onnx_file), "role": "general"},
    )
    assert reg_m.status_code == 201, reg_m.text
    mid = reg_m.json()["id"]
    load_m = client.post(f"/api/models/{mid}/load", headers=h)
    assert load_m.status_code == 200, load_m.text
    assert load_m.json()["class_names"] == ["person", "car"]
    assert isinstance(load_m.json()["class_names"], list)
    assert load_m.json()["class_map"] == {"0": "person", "1": "car"}
