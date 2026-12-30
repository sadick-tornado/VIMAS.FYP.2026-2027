"""Automated tests for Bulk Camera Configuration Import (YAML / JSON / CSV)."""

from __future__ import annotations

import json

from app.core.config import settings


def _register_admin(client) -> dict[str, str]:
    res = client.post(
        "/api/auth/register",
        json={
            "name": "Bulk Import Admin",
            "email": "bulk.admin@example.com",
            "password": "StrongAdminPassword1!",
        },
    )
    assert res.status_code == 201
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _create_viewer(client, admin_headers: dict[str, str]) -> dict[str, str]:
    created = client.post(
        "/api/security/users",
        headers=admin_headers,
        json={
            "name": "Bulk Viewer",
            "email": "bulk.viewer@example.com",
            "password": "StrongViewerPassword1!",
            "role": "viewer",
        },
    )
    assert created.status_code == 201
    login = client.post(
        "/api/auth/login",
        json={
            "email": "bulk.viewer@example.com",
            "password": "StrongViewerPassword1!",
        },
    )
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_bulk_import_spec_and_rbac(client, monkeypatch):
    monkeypatch.setattr(settings, "device_credential_key", "unit-test-vault-secret-key-32chars!")
    admin_headers = _register_admin(client)
    viewer_headers = _create_viewer(client, admin_headers)

    spec = client.get("/api/connectivity/bulk-import/spec", headers=admin_headers)
    assert spec.status_code == 200
    body = spec.json()
    assert set(body["supported_formats"]) == {"yaml", "json", "csv"}
    assert "yaml" in body["examples"] and "json" in body["examples"] and "csv" in body["examples"]

    # Viewer can read spec but cannot validate or apply bulk camera imports
    assert client.get("/api/connectivity/bulk-import/spec", headers=viewer_headers).status_code == 200
    assert (
        client.post(
            "/api/connectivity/bulk-import/validate",
            headers=viewer_headers,
            json={"content": "cameras: []", "format": "yaml"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/connectivity/bulk-import/apply",
            headers=viewer_headers,
            json={"content": "cameras: []", "format": "yaml"},
        ).status_code
        == 403
    )


def test_bulk_import_yaml_validate_dry_run_apply_and_secret_redaction(client, monkeypatch):
    monkeypatch.setattr(settings, "device_credential_key", "unit-test-vault-secret-key-32chars!")
    headers = _register_admin(client)

    secret_pw = "SuperSecretCameraPass99!"
    script = f"""
version: 1
defaults:
  site_code: HQ-NORTH
  site_name: North Headquarters
  site_type: OFFICE
  rtsp_port: 554
  rtsp_path: /Streaming/Channels/101
  substream_path: /Streaming/Channels/102
  sync_runtime_camera: true

cameras:
  - code: CAM-ENT-01
    name: Main Entrance
    ip: 192.168.50.11
    camera_type: FIXED
    purpose: ENTRANCE
    area_code: BLDG-A
    area_name: Building A
    zone_code: Z-LOBBY
    zone_name: Main Lobby
    view_direction: Facing north doors
    wall_position: 1
    username: cam_admin
    password: {secret_pw}

  - code: CAM-PRK-02
    name: East Parking PTZ
    stream_url: rtsp://ptz_user:{secret_pw}@192.168.50.12:8554/h264/ch1/main
    camera_type: PTZ
    purpose: PARKING
    protocol_mode: ONVIF
    area_code: PARK-E
    area_name: East Parking
    zone_code: Z-BAYS
    zone_name: Visitor Bays
    wall_position: 2
"""

    # 1. Dry-run validation must NOT write to DB and must NEVER echo passwords
    val = client.post(
        "/api/connectivity/bulk-import/validate",
        headers=headers,
        json={"content": script, "format": "auto", "auto_create_hierarchy": True},
    )
    assert val.status_code == 200
    assert secret_pw not in val.text
    vbody = val.json()
    assert vbody["valid"] is True
    assert vbody["format_detected"] == "yaml"
    assert vbody["summary"] == {"total": 2, "to_create": 2, "to_update": 0, "to_skip": 0, "invalid": 0}
    assert len(vbody["hierarchy_to_create"]["sites"]) == 1
    assert len(vbody["hierarchy_to_create"]["areas"]) == 2
    assert len(vbody["hierarchy_to_create"]["zones"]) == 2
    assert vbody["wall_placement_plan"]["recommended_preset"] == "4"
    assert [s["code"] for s in vbody["wall_placement_plan"]["slots"]] == ["CAM-ENT-01", "CAM-PRK-02"]
    assert vbody["items"][0]["has_credentials"] is True
    assert vbody["items"][1]["rtsp_port"] == 8554
    assert vbody["items"][1]["rtsp_path"] == "/h264/ch1/main"

    # Confirm dry-run wrote zero cameras
    assert client.get("/api/camera-inventory", headers=headers).json()["total"] == 0

    # 2. Apply import
    applied = client.post(
        "/api/connectivity/bulk-import/apply",
        headers=headers,
        json={"content": script, "format": "yaml", "auto_create_hierarchy": True},
    )
    assert applied.status_code == 200
    assert secret_pw not in applied.text
    abody = applied.json()
    assert abody["applied"] is True
    assert abody["summary"] == {"total": 2, "created": 2, "updated": 0, "skipped": 0, "failed": 0}
    assert len(abody["hierarchy_created"]["sites"]) == 1
    assert all(r["camera_inventory_id"] and r["runtime_camera_id"] for r in abody["results"])

    # Verify F01 inventory, F03 connectivity, and synced runtime cameras exist
    inv = client.get("/api/camera-inventory", headers=headers).json()
    assert inv["total"] == 2
    runtime_cams = client.get("/api/cameras", headers=headers).json()
    assert len(runtime_cams) == 2

    cam1_id = abody["results"][0]["camera_inventory_id"]
    conn1 = client.get(f"/api/connectivity/cameras/{cam1_id}", headers=headers).json()
    assert conn1["connection"]["host"] == "192.168.50.11"
    assert conn1["credentials"]["configured"] is True
    assert conn1["credentials"]["has_password"] is True
    assert secret_pw not in json.dumps(conn1)

    # 3. Re-running with duplicate_strategy='skip' skips both cleanly
    reskip = client.post(
        "/api/connectivity/bulk-import/apply",
        headers=headers,
        json={"content": script, "duplicate_strategy": "skip"},
    )
    assert reskip.status_code == 200
    assert reskip.json()["summary"] == {"total": 2, "created": 0, "updated": 0, "skipped": 2, "failed": 0}

    # 4. Re-running with duplicate_strategy='update' updates both cleanly
    reupd = client.post(
        "/api/connectivity/bulk-import/apply",
        headers=headers,
        json={"content": script, "duplicate_strategy": "update"},
    )
    assert reupd.status_code == 200
    assert reupd.json()["summary"] == {"total": 2, "created": 0, "updated": 2, "skipped": 0, "failed": 0}


def test_bulk_import_catches_validation_errors_and_supports_skip_invalid(client, monkeypatch):
    monkeypatch.setattr(settings, "device_credential_key", "unit-test-vault-secret-key-32chars!")
    headers = _register_admin(client)

    # Create target site first so default_site_id works
    site = client.post(
        "/api/sites",
        headers=headers,
        json={"code": "SITE-A", "name": "Site Alpha", "site_type": "WAREHOUSE"},
    )
    assert site.status_code == 201
    site_id = site.json()["id"]

    # JSON array with 1 valid camera + 3 distinct error cases (bad IP, missing name, duplicate code)
    bad_json = json.dumps(
        [
            {"code": "CAM-OK-1", "name": "Valid Camera", "ip": "10.10.0.15", "rtsp_path": "/stream1"},
            {"code": "CAM-BAD-IP", "name": "Bad IP Cam", "ip": "169.254.169.254", "rtsp_path": "/stream1"},
            {"code": "CAM-NO-NAME", "ip": "10.10.0.16", "rtsp_path": "/stream1"},
            {"code": "CAM-OK-1", "name": "Duplicate Code Cam", "ip": "10.10.0.17", "rtsp_path": "/stream1"},
        ]
    )

    val = client.post(
        "/api/connectivity/bulk-import/validate",
        headers=headers,
        json={"content": bad_json, "format": "json", "default_site_id": site_id},
    )
    assert val.status_code == 200
    vb = val.json()
    assert vb["valid"] is False
    assert vb["can_import_valid_only"] is True
    assert vb["summary"] == {"total": 4, "to_create": 1, "to_update": 0, "to_skip": 0, "invalid": 3}

    # Apply with skip_invalid=False blocks cleanly without importing anything
    blocked = client.post(
        "/api/connectivity/bulk-import/apply",
        headers=headers,
        json={"content": bad_json, "format": "json", "default_site_id": site_id, "skip_invalid": False},
    )
    assert blocked.status_code == 200
    assert blocked.json()["applied"] is False
    assert client.get("/api/camera-inventory", headers=headers).json()["total"] == 0

    # Apply with skip_invalid=True imports the valid camera and reports the 3 failed entries cleanly
    partial = client.post(
        "/api/connectivity/bulk-import/apply",
        headers=headers,
        json={"content": bad_json, "format": "json", "default_site_id": site_id, "skip_invalid": True},
    )
    assert partial.status_code == 200
    pb = partial.json()
    assert pb["applied"] is True
    assert pb["summary"] == {"total": 4, "created": 1, "updated": 0, "skipped": 0, "failed": 3}
    assert pb["failed_indices"] == [2, 3, 4]
    assert client.get("/api/camera-inventory", headers=headers).json()["total"] == 1


def test_bulk_import_csv_and_auto_positioning_order(client, monkeypatch):
    monkeypatch.setattr(settings, "device_credential_key", "unit-test-vault-secret-key-32chars!")
    headers = _register_admin(client)

    csv_script = """code,name,ip,camera_type,purpose,site_code,area_code,rtsp_path
CAM-GEN,Corridor General,192.168.70.30,FIXED,CORRIDOR,CAMPUS-1,A1,/stream1
CAM-ENT,Front Entrance,192.168.70.10,FIXED,ENTRANCE,CAMPUS-1,A1,/stream1
CAM-PRK,Parking Lot,192.168.70.20,PTZ,PARKING,CAMPUS-1,A1,/stream1
"""
    res = client.post(
        "/api/connectivity/bulk-import/apply",
        headers=headers,
        json={"content": csv_script, "format": "auto", "auto_create_hierarchy": True},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["format_detected"] == "csv"
    assert body["applied"] is True
    assert body["summary"]["created"] == 3
    # Auto-positioning orders Entrance -> Parking -> Corridor logically inside the same site/area
    ordered_codes = [slot["code"] for slot in body["wall_placement_plan"]["slots"]]
    assert ordered_codes == ["CAM-ENT", "CAM-PRK", "CAM-GEN"]


def test_bulk_import_fail_on_duplicate_and_auto_create_hierarchy_disabled(client, monkeypatch):
    monkeypatch.setattr(settings, "device_credential_key", "unit-test-vault-secret-key-32chars!")
    headers = _register_admin(client)

    # Without auto_create_hierarchy, unknown site_code fails cleanly during validation
    yaml_new_site = """
cameras:
  - code: CAM-X1
    name: Unknown Site Camera
    ip: 192.168.88.10
    site_code: MISSING-SITE
    rtsp_path: /stream1
"""
    val_no_create = client.post(
        "/api/connectivity/bulk-import/validate",
        headers=headers,
        json={"content": yaml_new_site, "auto_create_hierarchy": False},
    )
    assert val_no_create.status_code == 200
    vb = val_no_create.json()
    assert vb["valid"] is False
    assert vb["summary"]["invalid"] == 1
    assert any("MISSING-SITE" in err for err in vb["items"][0]["errors"])

    # Now create it with auto_create_hierarchy=True, then verify fail_on_duplicate rejects re-import
    first = client.post(
        "/api/connectivity/bulk-import/apply",
        headers=headers,
        json={"content": yaml_new_site, "auto_create_hierarchy": True},
    )
    assert first.status_code == 200
    assert first.json()["summary"]["created"] == 1

    dup_fail = client.post(
        "/api/connectivity/bulk-import/validate",
        headers=headers,
        json={
            "content": yaml_new_site,
            "duplicate_strategy": "fail_on_duplicate",
            "auto_create_hierarchy": True,
        },
    )
    assert dup_fail.status_code == 200
    db_body = dup_fail.json()
    assert db_body["valid"] is False
    assert db_body["summary"]["invalid"] == 1
    assert any("already exists" in err for err in db_body["items"][0]["errors"])

