"""Security regression tests for VIMAS-AUD-SEC-012.

Covers:
1. Phase 0 RBAC tightening:
   - `GET /api/system/health`, `GET /api/settings`, `GET /api/vehicles/worker/status` return 403
     to `viewer` and `operator`, and 200 to `admin`.
   - `GET /api/models` and `GET /api/analysis/config` omit host `weights_path` for non-admins.
   - `GET /api/vehicles/meta` omits host `python_executable`, `weights_dir`, and `last_error`
     for non-admins.
   - Legacy `/api/cameras` writes (`POST`, `PUT`, `DELETE`, `POST /test`) require `admin`
     (matching Sidebar `adminOnly: true`), and `GET /api/cameras` / `/{id}/status` strip
     `source_uri`, `source`, `url`, `username`, and `last_error` for `viewer`.
   - F10 `GET /api/cases/meta` hides `assignable_users` from `viewer`, and `GET /api/cases/{id}`
     / `/activity` hide internal investigation notes (`is_note=True`) from `viewer`.
2. Multi-site tenancy (`user_site_memberships`):
   - Admin membership CRUD (`GET`/`PUT`/`POST`/`DELETE /api/security/users/{id}/sites`).
   - Strict isolation of `site_a_operator` from `site_b` across F01, F02, F03, F05, F06, F07,
     F08, F09, F10, F11, and Legacy Cameras.
   - Fail-closed behavior for unassigned non-admin users once any membership exists OR when
     `settings.enforce_strict_site_tenancy=True`.
   - Immediate effect upon revoking a site membership.
3. Alembic migration `0019` (`d7a83f1c9e42`) upgrade -> downgrade -> re-upgrade cycle.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from app.core.config import settings
from app.database.models import (
    Camera,
    CameraAnalyticsRegion,
    CameraInventory,
    DeviceHealthIncident,
    Event,
    EvidenceAsset,
    IncidentCase,
    MediaSource,
    ModelConfig,
    ObjectTrack,
    PlateWatchlistEntry,
    RecorderDevice,
    Site,
    SiteArea,
    SiteZone,
    VehicleSighting,
)
from app.database.session import get_db

PW = "Sec012StrongPassphrase!2026"


def _db_session(client):
    gen = client.app.dependency_overrides[get_db]()
    return gen, next(gen)


def _setup_users(client):
    reg = client.post(
        "/api/auth/register",
        json={"name": "SEC012 Admin", "email": "sec012-admin@example.com", "password": PW},
    )
    assert reg.status_code == 201, reg.text
    admin_hdr = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    admin_user = reg.json()["user"]

    def _mk(name: str, email: str, role: str):
        c = client.post(
            "/api/security/users",
            headers=admin_hdr,
            json={"name": name, "email": email, "password": PW, "role": role},
        )
        assert c.status_code == 201, c.text
        lg = client.post("/api/auth/login", json={"email": email, "password": PW})
        assert lg.status_code == 200, lg.text
        return c.json(), {"Authorization": f"Bearer {lg.json()['access_token']}"}

    op_user, op_hdr = _mk("SEC012 Operator", "sec012-op@example.com", "operator")
    vw_user, vw_hdr = _mk("SEC012 Viewer", "sec012-viewer@example.com", "viewer")
    return admin_user, admin_hdr, op_user, op_hdr, vw_user, vw_hdr


def test_viewer_and_operator_denied_admin_telemetry_settings_paths_and_case_notes(client):
    admin_user, admin_hdr, op_user, op_hdr, vw_user, vw_hdr = _setup_users(client)

    # Seed a ModelConfig, Legacy Camera, and IncidentCase with an internal note
    gen, db = _db_session(client)
    try:
        db.add(
            ModelConfig(
                id="mdl-sec012-1",
                name="General Model",
                weights_path="/opt/vimas/secret_host_path/yolo26n.onnx",
                model_type="onnx-yolo",
                model_format="onnx",
                role="general",
                is_active=True,
            )
        )
        cam = Camera(
            id="lcam-sec012-1",
            name="Gate Legacy Cam",
            source_type="rtsp",
            source_uri="rtsp://10.20.30.40:554/stream1",
            username="camadmin",
            location="North Gate",
            last_error="RTSP 401 unauthorized on 10.20.30.40",
        )
        db.add(cam)
        db.commit()
    finally:
        gen.close()

    # Create a case and add an internal operator note
    case_res = client.post(
        "/api/cases",
        headers=op_hdr,
        json={"title": "Gate Investigation", "category": "SECURITY_REVIEW", "priority": "HIGH"},
    )
    assert case_res.status_code == 201, case_res.text
    case_id = case_res.json()["id"]
    note_res = client.post(
        f"/api/cases/{case_id}/notes",
        headers=op_hdr,
        json={"expected_version": 1, "body": "CONFIDENTIAL_INTERNAL_STAFF_NOTE"},
    )
    assert note_res.status_code == 201, note_res.text

    # 1. Admin telemetry, settings, and worker status are admin-only (403 for viewer & operator)
    for url in ("/api/system/health", "/api/settings", "/api/vehicles/worker/status"):
        assert client.get(url, headers=vw_hdr).status_code == 403, f"Viewer allowed on {url}"
        assert client.get(url, headers=op_hdr).status_code == 403, f"Operator allowed on {url}"
        assert client.get(url, headers=admin_hdr).status_code == 200, f"Admin denied on {url}"

    # 2. /api/models and /api/analysis/config omit host weights_path for viewer & operator
    for hdr in (vw_hdr, op_hdr):
        m_resp = client.get("/api/models", headers=hdr)
        assert m_resp.status_code == 200
        assert len(m_resp.json()) == 1
        assert "weights_path" not in m_resp.json()[0]
        assert "secret_host_path" not in m_resp.text

        cfg_resp = client.get("/api/analysis/config", headers=hdr)
        assert cfg_resp.status_code == 200
        assert "secret_host_path" not in cfg_resp.text
        assert all("weights_path" not in m for m in cfg_resp.json()["models"])

    admin_models = client.get("/api/models", headers=admin_hdr)
    assert admin_models.status_code == 200
    assert admin_models.json()[0]["weights_path"] == "/opt/vimas/secret_host_path/yolo26n.onnx"

    # 3. /api/vehicles/meta strips host python_executable, weights_dir, and last_error for non-admins
    for hdr in (vw_hdr, op_hdr):
        vm = client.get("/api/vehicles/meta", headers=hdr)
        assert vm.status_code == 200
        worker = vm.json()["worker"]
        assert "python_executable" not in worker
        assert "weights_dir" not in worker
        assert "last_error" not in worker
    vm_admin = client.get("/api/vehicles/meta", headers=admin_hdr)
    assert "python_executable" in vm_admin.json()["worker"]

    # 4. Legacy /api/cameras: writes are admin-only; viewer reads strip URIs/username/last_error
    for hdr in (vw_hdr, op_hdr):
        assert (
            client.post(
                "/api/cameras",
                headers=hdr,
                json={"name": "Blocked Cam", "source": "0"},
            ).status_code
            == 403
        )
        assert (
            client.put(
                "/api/cameras/lcam-sec012-1",
                headers=hdr,
                json={"name": "Hacked", "source": "0"},
            ).status_code
            == 403
        )
        assert client.post("/api/cameras/lcam-sec012-1/test", headers=hdr).status_code == 403
        assert client.delete("/api/cameras/lcam-sec012-1", headers=hdr).status_code == 403

    vw_cams = client.get("/api/cameras", headers=vw_hdr)
    assert vw_cams.status_code == 200
    cam_item = vw_cams.json()[0]
    for forbidden_key in ("source_uri", "source", "url", "username", "last_error"):
        assert forbidden_key not in cam_item
    assert "10.20.30.40" not in vw_cams.text
    assert "camadmin" not in vw_cams.text

    vw_cam_st = client.get("/api/cameras/lcam-sec012-1/status", headers=vw_hdr)
    assert vw_cam_st.status_code == 200
    assert "10.20.30.40" not in vw_cam_st.text

    # 5. F10 Cases: viewer cannot enumerate staff assignable_users or read internal operator notes
    vw_case_meta = client.get("/api/cases/meta", headers=vw_hdr)
    assert vw_case_meta.status_code == 200
    assert vw_case_meta.json()["assignable_users"] == []
    op_case_meta = client.get("/api/cases/meta", headers=op_hdr)
    assert len(op_case_meta.json()["assignable_users"]) >= 2

    vw_detail = client.get(f"/api/cases/{case_id}", headers=vw_hdr)
    assert vw_detail.status_code == 200
    assert "CONFIDENTIAL_INTERNAL_STAFF_NOTE" not in vw_detail.text
    vw_act = client.get(f"/api/cases/{case_id}/activity?notes_only=true", headers=vw_hdr)
    assert vw_act.status_code == 200
    assert vw_act.json()["items"] == []

    op_act = client.get(f"/api/cases/{case_id}/activity?notes_only=true", headers=op_hdr)
    assert op_act.status_code == 200
    assert any("CONFIDENTIAL_INTERNAL_STAFF_NOTE" in i["body"] for i in op_act.json()["items"])


def test_multi_site_tenancy_isolates_site_a_operator_from_site_b_across_f01_to_f11(client):
    admin_user, admin_hdr, op_a, op_a_hdr, _, _ = _setup_users(client)

    # Create a second operator for Site B and an unassigned operator
    def _mk_op(name: str, email: str):
        c = client.post(
            "/api/security/users",
            headers=admin_hdr,
            json={"name": name, "email": email, "password": PW, "role": "operator"},
        )
        assert c.status_code == 201
        lg = client.post("/api/auth/login", json={"email": email, "password": PW})
        assert lg.status_code == 200
        return c.json(), {"Authorization": f"Bearer {lg.json()['access_token']}"}

    op_b, op_b_hdr = _mk_op("Site B Op", "siteb-op@example.com")
    op_unassigned, op_unassigned_hdr = _mk_op("Unassigned Op", "unassigned-op@example.com")

    # Seed Site A and Site B full resource trees
    now = datetime.now(timezone.utc)
    evd_dir = settings.storage_dir / "snapshots"
    evd_dir.mkdir(parents=True, exist_ok=True)
    (evd_dir / "site_a.jpg").write_bytes(b"\xff\xd8\xff\xe0SITE_A")
    (evd_dir / "site_b.jpg").write_bytes(b"\xff\xd8\xff\xe0SITE_B")

    gen, db = _db_session(client)
    try:
        for tag, sid, aid, zid, cid, rid, regid, srcid, trid, evid, evdid, hid, caseid, vsid, wlid, lcid in (
            (
                "A", "site-a", "area-a", "zone-a", "cam-a", "rec-a", "reg-a",
                "src-a", "tr-a", "ev-a", "evd-a", "hinc-a", "case-a", "vs-a", "wl-a", "lcam-a",
            ),
            (
                "B", "site-b", "area-b", "zone-b", "cam-b", "rec-b", "reg-b",
                "src-b", "tr-b", "ev-b", "evd-b", "hinc-b", "case-b", "vs-b", "wl-b", "lcam-b",
            ),
        ):
            db.add(Site(id=sid, name=f"Site {tag}", code=f"SITE-{tag}", facility_type="OFFICE", timezone="UTC", status="ACTIVE"))
            db.flush()
            db.add(SiteArea(id=aid, site_id=sid, name=f"Area {tag}", area_type="BUILDING", status="ACTIVE"))
            db.flush()
            db.add(SiteZone(id=zid, site_id=sid, area_id=aid, name=f"Zone {tag}", code=f"Z-{tag}", zone_type="ENTRANCE", status="ACTIVE"))
            db.flush()
            db.add(CameraInventory(id=cid, site_id=sid, area_id=aid, zone_id=zid, code=f"CAM-{tag}", name=f"Camera {tag}", purpose="GENERAL_MONITORING", camera_type="FIXED", status="ACTIVE"))
            db.flush()
            db.add(Camera(id=lcid, name=f"Legacy {tag}", source_type="webcam", source_uri="0", site_id=sid, area_id=aid, site_zone_id=zid, camera_inventory_id=cid))
            db.add(RecorderDevice(id=rid, site_id=sid, code=f"NVR-{tag}", name=f"Recorder {tag}", host="192.168.10.20", status="ACTIVE"))
            db.add(
                CameraAnalyticsRegion(
                    id=regid,
                    camera_inventory_id=cid,
                    site_id=sid,
                    area_id=aid,
                    site_zone_id=zid,
                    name=f"Region {tag}",
                    geometry_type="POLYGON",
                    geometry_json={"points": [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]]},
                    rule_config_json={"rule_type": "ZONE_INTRUSION"},
                    status="ACTIVE",
                )
            )
            db.add(
                MediaSource(
                    id=srcid,
                    source_fingerprint=f"live-{tag.lower()}",
                    source_type="LIVE_CAMERA",
                    display_name=f"Live {tag}",
                    storage_domain="live",
                    original_key=f"live/{cid}",
                    site_id=sid,
                    area_id=aid,
                    site_zone_id=zid,
                    camera_inventory_id=cid,
                )
            )
            db.flush()
            db.add(
                ObjectTrack(
                    id=trid,
                    track_scope=f"scope-{tag.lower()}",
                    tracker_track_id=f"tk-{tag}",
                    tracker_type="bytetrack",
                    source_id=srcid,
                    model_role="general",
                    class_id=2,
                    class_name="car",
                    site_id=sid,
                    area_id=aid,
                    site_zone_id=zid,
                    camera_inventory_id=cid,
                    first_observed_at=now,
                    last_observed_at=now,
                    visibility_scope="SHARED_SITE",
                )
            )
            db.add(
                Event(
                    id=evid,
                    source_id=srcid,
                    camera_id=lcid,
                    site_id=sid,
                    area_id=aid,
                    site_zone_id=zid,
                    camera_inventory_id=cid,
                    analytics_region_id=regid,
                    event_type="zone_intrusion",
                    title=f"Site {tag} Event",
                    object_class="car",
                    severity="high",
                    status="new",
                    occurred_at=now,
                    visibility_scope="SHARED_SITE",
                )
            )
            db.flush()
            db.add(
                EvidenceAsset(
                    id=evdid,
                    asset_type="SNAPSHOT",
                    storage_domain="storage",
                    storage_key=f"snapshots/site_{tag.lower()}.jpg",
                    display_name=f"site_{tag.lower()}.jpg",
                    mime_type="image/jpeg",
                    source_id=srcid,
                    event_id=evid,
                    visibility_scope="SHARED_SITE",
                )
            )
            db.add(
                DeviceHealthIncident(
                    id=hid,
                    device_type="CAMERA",
                    device_id=cid,
                    camera_inventory_id=cid,
                    site_id=sid,
                    area_id=aid,
                    check_type="RTSP",
                    severity="HIGH",
                    state="OPEN",
                    opened_at=now,
                    first_failure_at=now,
                )
            )
            db.add(
                IncidentCase(
                    id=caseid,
                    reference_code=f"CASE-SEC12-{tag}",
                    title=f"Case Site {tag}",
                    category="SECURITY_REVIEW",
                    priority="HIGH",
                    status="OPEN",
                    site_id=sid,
                    area_id=aid,
                    camera_inventory_id=cid,
                    visibility_scope="SHARED_SITE",
                )
            )
            db.add(
                VehicleSighting(
                    id=vsid,
                    source_scope_key=f"vs-scope-{tag.lower()}",
                    source_id=srcid,
                    track_id=trid,
                    site_id=sid,
                    area_id=aid,
                    site_zone_id=zid,
                    camera_inventory_id=cid,
                    vehicle_type="car",
                    vehicle_color="white",
                    normalized_plate=f"T 100 AA{tag}",
                    plate_compact=f"T100AA{tag}",
                    first_seen_at=now,
                    last_seen_at=now,
                    visibility_scope="SHARED_SITE",
                )
            )
            db.add(
                PlateWatchlistEntry(
                    id=wlid,
                    plate_compact=f"T100AA{tag}",
                    plate_display=f"T 100 AA{tag}",
                    category="ATTENTION_ALERT",
                    label=f"Watchlist {tag}",
                    site_id=sid,
                    enabled=True,
                )
            )
        db.commit()
    finally:
        gen.close()

    # Assign Site A to op_a and Site B to op_b via admin membership API
    r_assign_a = client.put(
        f"/api/security/users/{op_a['id']}/sites",
        headers=admin_hdr,
        json={"memberships": [{"site_id": "site-a", "site_role": "operator"}]},
    )
    assert r_assign_a.status_code == 200, r_assign_a.text
    assert [m["site_id"] for m in r_assign_a.json()["memberships"]] == ["site-a"]

    r_assign_b = client.post(
        f"/api/security/users/{op_b['id']}/sites",
        headers=admin_hdr,
        json={"site_id": "site-b", "site_role": "operator"},
    )
    assert r_assign_b.status_code == 201

    # Non-admin cannot manage site memberships
    assert client.get(f"/api/security/users/{op_a['id']}/sites", headers=op_a_hdr).status_code == 403

    # --- F01: Sites, Areas, Zones, Camera Inventory ---
    sites_a = client.get("/api/sites", headers=op_a_hdr).json()
    assert [s["id"] for s in sites_a["items"]] == ["site-a"]
    assert client.get("/api/sites/site-b", headers=op_a_hdr).status_code == 403
    assert client.patch("/api/sites/site-b", headers=op_a_hdr, json={"name": "Pwned"}).status_code == 403
    assert client.post("/api/sites", headers=op_a_hdr, json={"name": "Rogue", "code": "ROGUE", "site_type": "OFFICE"}).status_code == 403
    assert client.get("/api/site-areas/area-b", headers=op_a_hdr).status_code == 403
    assert client.post("/api/site-areas", headers=op_a_hdr, json={"site_id": "site-b", "name": "Bad Area", "area_type": "BUILDING"}).status_code == 403
    assert client.get("/api/site-zones/zone-b", headers=op_a_hdr).status_code == 403
    assert client.get("/api/camera-inventory/cam-b", headers=op_a_hdr).status_code == 403
    assert [c["id"] for c in client.get("/api/camera-inventory", headers=op_a_hdr).json()["items"]] == ["cam-a"]

    # Fail-closed unassigned non-admin sees 0 sites and gets 403 on Site A and Site B
    assert client.get("/api/sites", headers=op_unassigned_hdr).json()["total"] == 0
    assert client.get("/api/sites/site-a", headers=op_unassigned_hdr).status_code == 403
    assert client.get("/api/sites/site-b", headers=op_unassigned_hdr).status_code == 403

    # --- Legacy Cameras ---
    assert [c["id"] for c in client.get("/api/cameras", headers=op_a_hdr).json()] == ["lcam-a"]
    assert client.get("/api/cameras/lcam-b/status", headers=op_a_hdr).status_code == 403

    # --- F02: Events & Evidence ---
    evs_a = client.get("/api/events", headers=op_a_hdr).json()
    assert [e["id"] for e in evs_a] == ["ev-a"]
    assert client.get("/api/events/ev-b", headers=op_a_hdr).status_code == 403
    assert client.get("/api/observations/evidence/evd-b/content", headers=op_a_hdr).status_code == 403
    assert client.get("/api/observations/evidence/evd-a/content", headers=op_a_hdr).status_code == 200

    # --- F03: Camera Connectivity & Recorders ---
    assert client.get("/api/connectivity/cameras/cam-b", headers=op_a_hdr).status_code == 403
    assert client.get("/api/connectivity/cameras/cam-b/health", headers=op_a_hdr).status_code == 403
    assert [r["id"] for r in client.get("/api/connectivity/recorders", headers=op_a_hdr).json()["items"]] == ["rec-a"]
    assert client.get("/api/connectivity/recorders/rec-b", headers=op_a_hdr).status_code == 403

    # --- F04: Multi-Camera Wall & Monitoring Context ---
    assert [c["id"] for c in client.get("/api/wall/cameras", headers=op_a_hdr).json()["items"]] == ["cam-a"]
    assert client.get("/api/wall/cameras?site_id=site-b", headers=op_a_hdr).status_code == 403
    assert client.get("/api/wall/priority-events?site_id=site-b", headers=op_a_hdr).status_code == 403
    assert client.get("/api/monitoring/context/lcam-b", headers=op_a_hdr).status_code == 403
    assert client.get("/api/monitoring/context/lcam-a", headers=op_a_hdr).status_code == 200

    # --- F05: Zone Analytics ---
    assert [r["id"] for r in client.get("/api/analytics/regions", headers=op_a_hdr).json()["items"]] == ["reg-a"]
    assert client.get("/api/analytics/regions/reg-b", headers=op_a_hdr).status_code == 403
    assert client.get("/api/analytics/summary?site_id=site-b", headers=op_a_hdr).status_code == 403

    # --- F06 Event Search, F07 Reports, F08 Tracks ---
    srch_a = client.post("/api/search/events", headers=op_a_hdr, json={}).json()
    assert [e["id"] for e in srch_a["items"]] == ["ev-a"]
    assert client.post("/api/search/events", headers=op_a_hdr, json={"filters": {"site_id": "site-b"}}).status_code == 403
    assert client.post("/api/reports/dashboard", headers=op_a_hdr, json={"site_id": "site-b"}).status_code == 403
    tr_a = client.post("/api/tracks/search", headers=op_a_hdr, json={}).json()
    assert [t["id"] for t in tr_a["items"]] == ["tr-a"]
    assert client.post("/api/tracks/search", headers=op_a_hdr, json={"site_id": "site-b"}).status_code == 403
    assert client.get("/api/tracks/tr-b", headers=op_a_hdr).status_code == 403

    # --- F09: Health Monitoring ---
    devs_a = client.get("/api/health-monitoring/devices", headers=op_a_hdr).json()["items"]
    assert {d["device_id"] for d in devs_a} == {"cam-a", "rec-a"}
    assert client.get("/api/health-monitoring/devices/cam-b", headers=op_a_hdr).status_code == 403
    assert client.get("/api/health-monitoring/devices/cam-b/history", headers=op_a_hdr).status_code == 403
    assert client.post("/api/health-monitoring/devices/cam-b/check", headers=op_a_hdr).status_code == 403
    assert [i["id"] for i in client.get("/api/health-monitoring/incidents", headers=op_a_hdr).json()["items"]] == ["hinc-a"]

    # --- F10: Cases ---
    cases_a = client.get("/api/cases", headers=op_a_hdr).json()["items"]
    assert [c["id"] for c in cases_a] == ["case-a"]
    assert client.get("/api/cases/case-b", headers=op_a_hdr).status_code == 404
    assert client.post("/api/cases", headers=op_a_hdr, json={"title": "Cross Site", "site_id": "site-b"}).status_code == 403
    assert [s["id"] for s in client.get("/api/cases/meta", headers=op_a_hdr).json()["sites"]] == ["site-a"]

    # --- F11: Vehicle Sightings & Watchlist ---
    vs_a = client.post("/api/vehicles/sightings/search", headers=op_a_hdr, json={}).json()["items"]
    assert [v["id"] for v in vs_a] == ["vs-a"]
    assert client.post("/api/vehicles/sightings/search", headers=op_a_hdr, json={"site_id": "site-b"}).status_code == 403
    assert client.get("/api/vehicles/sightings/vs-b", headers=op_a_hdr).status_code == 403
    assert [w["id"] for w in client.get("/api/vehicles/watchlist", headers=op_a_hdr).json()["items"]] == ["wl-a"]
    assert client.delete("/api/vehicles/watchlist/wl-b", headers=op_a_hdr).status_code == 403

    # --- Immediate Revocation of Site Membership ---
    rev = client.delete(f"/api/security/users/{op_a['id']}/sites/site-a", headers=admin_hdr)
    assert rev.status_code == 200 and rev.json()["removed"] is True
    assert client.get("/api/sites/site-a", headers=op_a_hdr).status_code == 403

    # --- Global Admin retains visibility across BOTH sites ---
    admin_sites = client.get("/api/sites", headers=admin_hdr).json()
    assert {s["id"] for s in admin_sites["items"]} == {"site-a", "site-b"}


def test_strict_site_tenancy_flag_fails_closed_even_with_zero_memberships(client, monkeypatch):
    _, admin_hdr, _, op_hdr, _, _ = _setup_users(client)
    site_res = client.post(
        "/api/sites",
        headers=admin_hdr,
        json={"name": "Strict Site", "code": "STRICT-1", "site_type": "OFFICE"},
    )
    assert site_res.status_code == 201
    site_id = site_res.json()["id"]

    monkeypatch.setattr(settings, "enforce_strict_site_tenancy", True)
    assert client.get("/api/sites", headers=op_hdr).json()["total"] == 0
    assert client.get(f"/api/sites/{site_id}", headers=op_hdr).status_code == 403


def test_alembic_0019_user_site_memberships_upgrade_downgrade_cycle(tmp_path, monkeypatch):
    backend_dir = Path(__file__).resolve().parents[1]
    db_path = tmp_path / "alembic_0019_cycle.db"
    db_url = f"sqlite:///{db_path}"

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setattr(settings, "database_url", db_url)
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "c6f20e9b4a17")
    command.upgrade(cfg, "d7a83f1c9e42")

    eng = create_engine(db_url)
    try:
        insp = inspect(eng)
        assert "user_site_memberships" in insp.get_table_names()
        cols = {c["name"] for c in insp.get_columns("user_site_memberships")}
        assert {"id", "user_id", "site_id", "site_role", "created_by_id", "created_at"}.issubset(cols)
    finally:
        eng.dispose()

    command.downgrade(cfg, "c6f20e9b4a17")
    eng = create_engine(db_url)
    try:
        assert "user_site_memberships" not in inspect(eng).get_table_names()
    finally:
        eng.dispose()

    command.upgrade(cfg, "head")
    eng = create_engine(db_url)
    try:
        assert "user_site_memberships" in inspect(eng).get_table_names()
    finally:
        eng.dispose()
