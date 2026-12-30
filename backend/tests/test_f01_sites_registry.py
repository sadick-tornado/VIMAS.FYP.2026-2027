"""F01 tests: sites, installation profile, areas, zones and camera inventory."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from app.core.config import settings

PW = "correct-horse-battery"


def _admin(client) -> dict[str, str]:
    res = client.post(
        "/api/auth/register", json={"name": "Admin", "email": "f01-admin@example.com", "password": PW}
    )
    assert res.status_code == 201
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _user(client, admin: dict, role: str, email: str) -> dict[str, str]:
    created = client.post(
        "/api/security/users",
        headers=admin,
        json={"name": role, "email": email, "password": PW, "role": role},
    )
    assert created.status_code == 201, created.text
    token = client.post("/api/auth/login", json={"email": email, "password": PW}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _site(client, h, code="HQ-1", **extra):
    body = {"name": "Head Office", "code": code, "site_type": "OFFICE", "timezone": "Africa/Nairobi"}
    body.update(extra)
    res = client.post("/api/sites", headers=h, json=body)
    assert res.status_code == 201, res.text
    return res.json()


def _area(client, h, site_id, name="Main Building", **extra):
    res = client.post(
        "/api/site-areas", headers=h, json={"site_id": site_id, "name": name, "area_type": "BUILDING", **extra}
    )
    assert res.status_code == 201, res.text
    return res.json()


def _zone(client, h, site_id, name="Main entrance", **extra):
    res = client.post(
        "/api/site-zones", headers=h, json={"site_id": site_id, "name": name, "zone_type": "ENTRANCE", **extra}
    )
    assert res.status_code == 201, res.text
    return res.json()


def _cam(client, h, site_id, code="CAM-01", **extra):
    res = client.post(
        "/api/camera-inventory",
        headers=h,
        json={"site_id": site_id, "code": code, "name": f"Camera {code}", **extra},
    )
    return res


def test_site_crud_validation_and_unique_code(client):
    h = _admin(client)
    site = _site(client, h, code="hq-1", description="Main campus")
    assert site["code"] == "HQ-1"  # normalised
    assert site["status"] == "ACTIVE" and site["counts"] == {"areas": 0, "zones": 0, "cameras": 0}
    assert site["profile"]["use_cases"] == [] and site["profile"]["version"] == 1

    assert client.post("/api/sites", headers=h, json={"name": "Dup", "code": "HQ-1"}).status_code == 409
    bad_type = client.post("/api/sites", headers=h, json={"name": "X", "code": "X1", "site_type": "CASTLE"})
    assert bad_type.status_code == 422
    bad_tz = client.post("/api/sites", headers=h, json={"name": "X", "code": "X2", "timezone": "Mars/Base"})
    assert bad_tz.status_code == 422
    bad_code = client.post("/api/sites", headers=h, json={"name": "X", "code": "bad code!"})
    assert bad_code.status_code == 422

    got = client.get(f"/api/sites/{site['id']}", headers=h)
    assert got.status_code == 200 and got.json()["name"] == "Head Office"

    upd = client.patch(
        f"/api/sites/{site['id']}", headers=h, json={"name": "HQ Campus", "site_type": "SCHOOL", "description": ""}
    )
    assert upd.status_code == 200
    assert upd.json()["name"] == "HQ Campus" and upd.json()["site_type"] == "SCHOOL"
    assert upd.json()["description"] is None
    assert client.patch(f"/api/sites/{site['id']}", headers=h, json={"name": None}).status_code == 422

    other = _site(client, h, code="HQ-2")
    clash = client.patch(f"/api/sites/{other['id']}", headers=h, json={"code": "hq-1"})
    assert clash.status_code == 409
    assert client.get("/api/sites/does-not-exist", headers=h).status_code == 404

    arch = client.post(f"/api/sites/{other['id']}/archive", headers=h)
    assert arch.status_code == 200 and arch.json()["status"] == "ARCHIVED" and arch.json()["archived_at"]
    assert client.post(f"/api/sites/{other['id']}/archive", headers=h).status_code == 409
    assert client.patch(f"/api/sites/{other['id']}", headers=h, json={"name": "Nope"}).status_code == 409
    rest = client.post(f"/api/sites/{other['id']}/restore", headers=h)
    assert rest.status_code == 200 and rest.json()["status"] == "ACTIVE"


def test_profile_is_advisory_and_versioned(client):
    h = _admin(client)
    site = _site(
        client, h, site_type="WAREHOUSE",
        profile={"use_cases": ["FIRE_SMOKE_MONITORING", "FIRE_SMOKE_MONITORING"], "notes": "Night shifts"},
    )
    profile = site["profile"]
    assert profile["use_cases"] == ["FIRE_SMOKE_MONITORING"]  # deduplicated
    assert profile["environment"] == "WAREHOUSE"
    assert "FIRE_SMOKE_MONITORING" in profile["recommended_use_cases"]
    assert "advisory" in profile["advisory_notice"].lower()

    # A site with no selected use cases stays empty even though recommendations exist.
    plain = _site(client, h, code="PLAIN", site_type="FACTORY")
    assert plain["profile"]["use_cases"] == []
    assert plain["profile"]["recommended_use_cases"]

    upd = client.put(
        f"/api/sites/{site['id']}/profile",
        headers=h,
        json={"environment": "FACTORY", "use_cases": ["RESTRICTED_ZONE_MONITORING", "PEOPLE_COUNTING"]},
    )
    assert upd.status_code == 200
    assert upd.json()["version"] == 2 and upd.json()["environment"] == "FACTORY"
    same = client.put(
        f"/api/sites/{site['id']}/profile",
        headers=h,
        json={"environment": "FACTORY", "use_cases": ["RESTRICTED_ZONE_MONITORING", "PEOPLE_COUNTING"]},
    )
    assert same.json()["version"] == 2  # unchanged profile does not bump the version
    assert client.put(
        f"/api/sites/{site['id']}/profile", headers=h, json={"use_cases": ["FACE_RECOGNITION"]}
    ).status_code == 422
    assert client.get(f"/api/sites/{site['id']}/profile", headers=h).json()["version"] == 2


def test_area_zone_hierarchy_and_cross_site_rejection(client):
    h = _admin(client)
    a, b = _site(client, h, code="SITE-A"), _site(client, h, code="SITE-B")
    building = _area(client, h, a["id"])
    floor = _area(client, h, a["id"], name="Floor 1", area_type="FLOOR", parent_area_id=building["id"])
    assert floor["parent_area_id"] == building["id"] and floor["parent_area_name"] == "Main Building"

    # parent in another site, cycles, unknown parent
    other_area = _area(client, h, b["id"], name="B-Building")
    r = client.post("/api/site-areas", headers=h,
                    json={"site_id": a["id"], "name": "X", "parent_area_id": other_area["id"]})
    assert r.status_code == 422
    cyc = client.patch(f"/api/site-areas/{building['id']}", headers=h, json={"parent_area_id": floor["id"]})
    assert cyc.status_code == 422
    selfp = client.patch(f"/api/site-areas/{building['id']}", headers=h, json={"parent_area_id": building["id"]})
    assert selfp.status_code == 422
    assert client.post("/api/site-areas", headers=h,
                       json={"site_id": a["id"], "name": "X", "area_type": "SPACESHIP"}).status_code == 422

    zone = _zone(client, h, a["id"], code="ent-1", area_id=floor["id"], operator_priority="HIGH")
    assert zone["code"] == "ENT-1" and zone["area_name"] == "Floor 1" and zone["operator_priority"] == "HIGH"
    assert client.post("/api/site-zones", headers=h,
                       json={"site_id": a["id"], "name": "dup", "code": "ENT-1"}).status_code == 409
    # same code allowed in another site
    assert client.post("/api/site-zones", headers=h,
                       json={"site_id": b["id"], "name": "ok", "code": "ENT-1"}).status_code == 201
    assert client.post("/api/site-zones", headers=h,
                       json={"site_id": a["id"], "name": "wrong", "area_id": other_area["id"]}).status_code == 422
    assert client.patch(f"/api/site-zones/{zone['id']}", headers=h,
                        json={"area_id": other_area["id"]}).status_code == 422
    upd = client.patch(f"/api/site-zones/{zone['id']}", headers=h, json={"name": "Front entrance"})
    assert upd.status_code == 200 and upd.json()["name"] == "Front entrance"

    counts = client.get(f"/api/sites/{a['id']}", headers=h).json()["counts"]
    assert counts == {"areas": 2, "zones": 1, "cameras": 0}


def test_camera_inventory_assignment_uniqueness_and_honest_state(client):
    h = _admin(client)
    a, b = _site(client, h, code="SITE-A"), _site(client, h, code="SITE-B")
    area = _area(client, h, a["id"])
    zone = _zone(client, h, a["id"], area_id=area["id"])
    foreign_area = _area(client, h, b["id"], name="B area")
    foreign_zone = _zone(client, h, b["id"], name="B zone")

    res = _cam(client, h, a["id"], code="cam-01", zone_id=zone["id"], camera_type="PTZ", purpose="ENTRANCE",
               manufacturer="Acme", device_model="X1")
    assert res.status_code == 201, res.text
    cam = res.json()
    assert cam["code"] == "CAM-01"
    assert cam["area_id"] == area["id"]  # inherited from the zone
    assert cam["site_name"] == "Head Office" and cam["zone_name"] == "Main entrance"
    assert cam["camera_type"] == "PTZ"
    assert cam["capability_certainty"] == "DECLARED_BY_OPERATOR"  # never VERIFIED/DISCOVERED
    assert cam["connection_state"] == "NOT_CONFIGURED"  # never ONLINE

    unknown = _cam(client, h, a["id"], code="CAM-02").json()
    assert unknown["camera_type"] == "UNKNOWN" and unknown["capability_certainty"] == "UNKNOWN"

    assert _cam(client, h, a["id"], code="CAM-01").status_code == 409
    assert _cam(client, h, b["id"], code="CAM-01").status_code == 201  # unique per site only
    assert _cam(client, h, a["id"], code="CAM-X", area_id=foreign_area["id"]).status_code == 422
    assert _cam(client, h, a["id"], code="CAM-Y", zone_id=foreign_zone["id"]).status_code == 422
    other_area = _area(client, h, a["id"], name="Annex")
    assert _cam(client, h, a["id"], code="CAM-Z", area_id=other_area["id"], zone_id=zone["id"]).status_code == 422
    assert _cam(client, h, a["id"], code="CAM-T", camera_type="DRONE").status_code == 422

    upd = client.patch(f"/api/camera-inventory/{cam['id']}", headers=h,
                       json={"camera_type": "FIXED", "firmware_version": "1.2.3"})
    assert upd.status_code == 200 and upd.json()["camera_type"] == "FIXED"
    assert client.patch(f"/api/camera-inventory/{cam['id']}", headers=h, json={"code": "cam-02"}).status_code == 409
    moved = client.patch(f"/api/camera-inventory/{cam['id']}", headers=h, json={"zone_id": foreign_zone["id"]})
    assert moved.status_code == 422
    cleared = client.patch(f"/api/camera-inventory/{cam['id']}", headers=h, json={"zone_id": None})
    assert cleared.status_code == 200 and cleared.json()["zone_id"] is None


def test_camera_rejects_credentials_and_unknown_fields(client):
    h = _admin(client)
    site = _site(client, h)
    for field in ("password", "username", "rtsp_url", "source_uri", "stream_url", "token"):
        res = _cam(client, h, site["id"], **{field: "x"})
        assert res.status_code == 422, field
    res = _cam(client, h, site["id"], code="C2", description="see rtsp://admin:secret@10.0.0.5/stream")
    assert res.status_code == 422
    assert "credential" in res.text.lower()
    assert _cam(client, h, site["id"], code="C3", mounting_notes="bad\x00char").status_code == 422
    ok = _cam(client, h, site["id"], code="C4", recorder_channel_ref="NVR-1 / channel 4")
    assert ok.status_code == 201
    body = ok.json()
    assert not {"password", "username", "source_uri", "stream_url", "rtsp_url"} & body.keys()


def test_archive_protection_restore_rules_and_no_hard_delete(client):
    h = _admin(client)
    site = _site(client, h)
    area = _area(client, h, site["id"])
    zone = _zone(client, h, site["id"], area_id=area["id"])
    cam = _cam(client, h, site["id"], zone_id=zone["id"]).json()

    assert client.post(f"/api/sites/{site['id']}/archive", headers=h).status_code == 409
    assert client.post(f"/api/site-areas/{area['id']}/archive", headers=h).status_code == 409
    assert client.post(f"/api/site-zones/{zone['id']}/archive", headers=h).status_code == 409
    for prefix, rid in (("sites", site["id"]), ("site-areas", area["id"]),
                        ("site-zones", zone["id"]), ("camera-inventory", cam["id"])):
        assert client.delete(f"/api/{prefix}/{rid}", headers=h).status_code == 405  # no hard delete

    # Archive bottom-up
    assert client.post(f"/api/camera-inventory/{cam['id']}/archive", headers=h).json()["status"] == "ARCHIVED"
    assert client.post(f"/api/site-zones/{zone['id']}/archive", headers=h).status_code == 200
    assert client.post(f"/api/site-areas/{area['id']}/archive", headers=h).status_code == 200
    # archived records stay readable and keep their IDs
    assert client.get(f"/api/camera-inventory/{cam['id']}", headers=h).json()["status"] == "ARCHIVED"
    assert client.patch(f"/api/camera-inventory/{cam['id']}", headers=h, json={"name": "x"}).status_code == 409
    # cannot place a new camera into archived zone/area
    assert _cam(client, h, site["id"], code="NEW", zone_id=zone["id"]).status_code == 409

    # Restore must go top-down
    assert client.post(f"/api/camera-inventory/{cam['id']}/restore", headers=h).status_code == 409
    assert client.post(f"/api/site-zones/{zone['id']}/restore", headers=h).status_code == 409
    assert client.post(f"/api/site-areas/{area['id']}/restore", headers=h).status_code == 200
    assert client.post(f"/api/site-zones/{zone['id']}/restore", headers=h).status_code == 200
    assert client.post(f"/api/camera-inventory/{cam['id']}/restore", headers=h).json()["status"] == "ACTIVE"

    # Archiving everything allows archiving the site, and an archived site rejects new children
    for path in (f"camera-inventory/{cam['id']}", f"site-zones/{zone['id']}", f"site-areas/{area['id']}"):
        assert client.post(f"/api/{path}/archive", headers=h).status_code == 200
    assert client.post(f"/api/sites/{site['id']}/archive", headers=h).status_code == 200
    assert client.post("/api/site-areas", headers=h, json={"site_id": site["id"], "name": "N"}).status_code == 409
    assert client.post(f"/api/site-areas/{area['id']}/restore", headers=h).status_code == 409


def test_pagination_filtering_search_and_sorting(client):
    h = _admin(client)
    site = _site(client, h)
    other = _site(client, h, code="OTHER", name="Warehouse Depot", site_type="WAREHOUSE")
    zone = _zone(client, h, site["id"])
    for i in range(1, 8):
        res = _cam(
            client, h, site["id"], code=f"CAM-{i:02d}",
            purpose="PARKING" if i % 2 else "ENTRANCE",
            camera_type="PTZ" if i % 3 == 0 else "FIXED",
            **({"zone_id": zone["id"]} if i <= 2 else {}),
        )
        assert res.status_code == 201
    _cam(client, h, other["id"], code="CAM-99")

    page1 = client.get("/api/camera-inventory", headers=h, params={"site_id": site["id"], "limit": 3}).json()
    assert page1["total"] == 7 and len(page1["items"]) == 3 and page1["limit"] == 3
    page3 = client.get("/api/camera-inventory", headers=h,
                       params={"site_id": site["id"], "limit": 3, "offset": 6}).json()
    assert len(page3["items"]) == 1
    codes = [c["code"] for c in client.get("/api/camera-inventory", headers=h,
             params={"site_id": site["id"], "sort": "code", "order": "desc"}).json()["items"]]
    assert codes == sorted(codes, reverse=True)
    parking = client.get("/api/camera-inventory", headers=h,
                         params={"site_id": site["id"], "purpose": "PARKING"}).json()
    assert parking["total"] == 4
    ptz = client.get("/api/camera-inventory", headers=h, params={"camera_type": "PTZ"}).json()
    assert ptz["total"] == 2 and all(c["camera_type"] == "PTZ" for c in ptz["items"])
    in_zone = client.get("/api/camera-inventory", headers=h, params={"zone_id": zone["id"]}).json()
    assert in_zone["total"] == 2
    assert client.get("/api/camera-inventory", headers=h, params={"q": "cam-05"}).json()["total"] == 1
    assert client.get("/api/camera-inventory", headers=h, params={"q": "100%"}).json()["total"] == 0  # LIKE escaped
    assert client.get("/api/camera-inventory", headers=h, params={"sort": "password"}).status_code == 422
    assert client.get("/api/camera-inventory", headers=h, params={"limit": 1000}).status_code == 422

    sites = client.get("/api/sites", headers=h, params={"q": "depot"}).json()
    assert sites["total"] == 1 and sites["items"][0]["code"] == "OTHER"
    assert sites["items"][0]["counts"]["cameras"] == 1
    assert client.get("/api/sites", headers=h, params={"site_type": "WAREHOUSE"}).json()["total"] == 1
    client.post(f"/api/camera-inventory/{page1['items'][0]['id']}/archive", headers=h)
    assert client.get("/api/camera-inventory", headers=h, params={"site_id": site["id"]}).json()["total"] == 6
    assert client.get("/api/camera-inventory", headers=h,
                      params={"site_id": site["id"], "status": "ALL"}).json()["total"] == 7
    assert client.get("/api/camera-inventory", headers=h,
                      params={"site_id": site["id"], "status": "ARCHIVED"}).json()["total"] == 1


def test_authorization_and_audit(client):
    admin = _admin(client)
    operator = _user(client, admin, "operator", "f01-op@example.com")
    viewer = _user(client, admin, "viewer", "f01-viewer@example.com")

    assert client.get("/api/sites", headers=viewer).status_code == 200
    assert client.get("/api/sites/meta", headers=viewer).status_code == 200
    denied = client.post("/api/sites", headers=viewer, json={"name": "N", "code": "N1"})
    assert denied.status_code == 403
    client.cookies.clear()
    assert client.get("/api/sites").status_code == 401
    assert client.post("/api/sites", json={"name": "N", "code": "N1"}).status_code == 401

    site = _site(client, operator, code="OP-1")  # operators hold sites.manage like cameras.manage
    assert client.patch(f"/api/sites/{site['id']}", headers=viewer, json={"name": "hack"}).status_code == 403
    assert client.post(f"/api/sites/{site['id']}/archive", headers=viewer).status_code == 403
    assert client.post("/api/site-areas", headers=viewer, json={"site_id": site["id"], "name": "x"}).status_code == 403
    assert client.post("/api/camera-inventory", headers=viewer,
                       json={"site_id": site["id"], "code": "A", "name": "a"}).status_code == 403

    client.patch(f"/api/sites/{site['id']}", headers=operator, json={"name": "Renamed"})
    client.put(f"/api/sites/{site['id']}/profile", headers=operator, json={"use_cases": ["GENERAL_MONITORING"]})
    cam = _cam(client, operator, site["id"], code="A1").json()
    client.post(f"/api/camera-inventory/{cam['id']}/archive", headers=operator)

    logs = client.get("/api/security/logs?type=audit&search=sites.&limit=100", headers=admin).json()["entries"]
    actions = {e["action"] for e in logs}
    assert {
        "sites.site.create", "sites.site.update", "sites.profile.update",
        "sites.camera.create", "sites.camera.archive",
    } <= actions
    update = next(e for e in logs if e["action"] == "sites.site.update")
    assert update["entity_type"] == "site" and update["entity_id"] == site["id"]
    assert update["user_id"] is not None
    assert update["details"]["changes"]["name"] == {"from": "Head Office", "to": "Renamed"}
    # nothing secret-like is ever written
    assert "password" not in str(logs).lower()


def test_existing_runtime_cameras_and_zones_are_untouched(client):
    h = _admin(client)
    site = _site(client, h)
    _cam(client, h, site["id"], code="INV-1")
    # The runtime camera registry is separate and unaffected by inventory records.
    assert client.get("/api/cameras", headers=h).json() == []
    assert client.get("/api/zones", headers=h).status_code in (200, 404)


def test_migration_extends_sites_and_is_reversible(monkeypatch, tmp_path):
    db_file = tmp_path / "f01_migration.db"
    url = f"sqlite:///{db_file}"
    backend_dir = Path(__file__).resolve().parents[1]
    monkeypatch.setattr(settings, "database_url", url)
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)

    command.upgrade(cfg, "f8a4c2d91b05")
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO sites (id, name, facility_type, timezone, created_at) "
                    "VALUES ('legacy-site-0001', 'Legacy', 'Other', 'UTC', '2026-11-01T00:00:00+00:00')"
                )
            )
        command.upgrade(cfg, "head")
        insp = inspect(engine)
        site_cols = {c["name"] for c in insp.get_columns("sites")}
        assert {"code", "status", "profile_use_cases", "profile_version", "updated_at"} <= site_cols
        assert {"site_areas", "site_zones", "camera_inventory"} <= set(insp.get_table_names())
        cam_cols = {c["name"] for c in insp.get_columns("camera_inventory")}
        assert not {"password", "username", "source_uri", "rtsp_url", "stream_url"} & cam_cols
        uniques = {u["name"] for u in insp.get_unique_constraints("camera_inventory")}
        assert "uq_camera_inventory_site_code" in uniques
        with engine.connect() as conn:
            row = conn.execute(text("SELECT code, status, facility_type FROM sites")).mappings().one()
            assert row["code"] == "SITE-legacy-s" and row["status"] == "ACTIVE"
            assert row["facility_type"] == "OTHER"
        command.downgrade(cfg, "f8a4c2d91b05")
        insp = inspect(engine)
        assert "camera_inventory" not in insp.get_table_names()
        assert "code" not in {c["name"] for c in insp.get_columns("sites")}
        command.upgrade(cfg, "head")
    finally:
        engine.dispose()
