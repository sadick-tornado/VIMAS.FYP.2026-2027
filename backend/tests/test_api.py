from app.core.security import read_access_token
from app.database.models import AuditLog, SystemLog, User
from app.database.session import get_db
from app.services.analysis.jobs import AnalysisJob, analysis_manager


def register(client):
    response=client.post("/api/auth/register",json={"name":"Test Operator","email":"test@example.com","password":"correct-horse-battery"})
    assert response.status_code==201
    return response.json()["access_token"]

def test_auth_and_camera_crud(client):
    token=register(client);headers={"Authorization":f"Bearer {token}"}
    assert client.get("/api/auth/me",headers=headers).json()["email"]=="test@example.com"
    login=client.post("/api/auth/login",json={"email":"test@example.com","password":"correct-horse-battery"})
    assert login.status_code==200
    camera=client.post("/api/cameras",headers=headers,json={"name":"Sample webcam","source":"0","location":"Lab"})
    assert camera.status_code==201
    body=camera.json();assert body["source_type"]=="webcam" and body["status"]=="unknown"
    assert client.get("/api/cameras",headers=headers).json()[0]["id"]==body["id"]
    updated=client.put(f"/api/cameras/{body['id']}",headers=headers,json={"name":"Updated","source":"0","location":"North"})
    assert updated.status_code==200 and updated.json()["name"]=="Updated"
    assert client.delete(f"/api/cameras/{body['id']}",headers=headers).status_code==204

def test_rules_zones_and_settings(client):
    token=register(client);headers={"Authorization":f"Bearer {token}"}
    cam=client.post("/api/cameras",headers=headers,json={"name":"Cam","source":"0"}).json()
    rule=client.post("/api/rules",headers=headers,json={"name":"Only humans","rule_type":"object_presence","camera_ids":[cam["id"]],"target_classes":["person"]})
    assert rule.status_code==201
    zone=client.post("/api/zones",headers=headers,json={"name":"Restricted","camera_id":cam["id"],"polygon":[[.1,.1],[.9,.1],[.9,.9]]})
    assert zone.status_code==201
    saved=client.put("/api/settings",headers=headers,json={"site":{"name":"Demo"}})
    assert saved.status_code==200 and saved.json()["site"]["name"]=="Demo"

def test_unauthorized_requests_are_rejected(client):
    assert client.get("/api/cameras").status_code==401

def test_system_health_returns_host_and_gpu_details(client):
    token=register(client)
    response=client.get(
        "/api/system/health",
        headers={"Authorization": "Bearer " + token},
    )
    assert response.status_code==200
    body=response.json()
    assert body["status"]=="ok"
    assert body["host"]["os"]
    assert body["host"]["architecture"]
    assert isinstance(body["gpu"]["detected"],bool)
    assert isinstance(body["gpu"]["devices"],list)

def test_annotated_video_accepts_query_access_token(client, monkeypatch, tmp_path):
    token=register(client)
    owner_id=read_access_token(token)
    assert owner_id is not None
    job=AnalysisJob(id="job-1",path=str(tmp_path/"source.mp4"),model_path="",owner_id=owner_id,source_filename="source.mp4",state="completed")
    video_path=tmp_path/"annotated.mp4"
    video_path.write_bytes(b"video-data")
    monkeypatch.setattr(
        analysis_manager,
        "get",
        lambda job_id, owner_id=None: job if job_id==job.id and owner_id==job.owner_id else None,
    )
    monkeypatch.setattr(analysis_manager,"output_video_path",lambda _:video_path)

    response=client.get(
        f"/api/analysis/{job.id}/annotated-video",
        headers={"Authorization":f"Bearer {token}","Range":"bytes=0-4"},
    )
    assert response.status_code==206
    assert response.headers["content-type"]=="video/mp4"
    assert response.content==b"video"

def test_registration_is_admin_only_after_initial_setup(client):
    admin_token=register(client)
    client.cookies.clear()
    blocked=client.post("/api/auth/register",json={"name":"Blocked User","email":"blocked@example.com","password":"correct-horse-battery"})
    assert blocked.status_code==403
    created=client.post(
        "/api/auth/register",
        headers={"Authorization":"Bearer "+admin_token},
        json={"name":"Admin Added","email":"added@example.com","password":"correct-horse-battery"},
    )
    assert created.status_code==201
    assert created.json()["user"]["role"]=="operator"
    assert "access_token" not in created.json()

def test_viewer_is_read_only_and_deactivated_users_cannot_authenticate(client, monkeypatch):
    admin_token=register(client)
    admin_headers={"Authorization":"Bearer "+admin_token}
    created=client.post(
        "/api/security/users",
        headers=admin_headers,
        json={"name":"Read Only","email":"viewer@example.com","password":"correct-horse-battery","role":"viewer"},
    )
    assert created.status_code==201
    viewer=created.json()
    viewer_token=client.post(
        "/api/auth/login",
        json={"email":"viewer@example.com","password":"correct-horse-battery"},
    ).json()["access_token"]
    viewer_headers={"Authorization":"Bearer "+viewer_token}

    assert client.get("/api/cameras",headers=viewer_headers).status_code==200
    assert client.post("/api/cameras",headers=viewer_headers,json={"name":"Denied","source":"0"}).status_code==403
    assert client.get("/api/security/users",headers=viewer_headers).status_code==403

    deactivated=client.patch(
        f"/api/security/users/{viewer['id']}",
        headers=admin_headers,
        json={"is_active":False},
    )
    assert deactivated.status_code==200
    assert client.get("/api/auth/me",headers=viewer_headers).status_code==401
    assert client.post(
        "/api/auth/login",
        json={"email":"viewer@example.com","password":"correct-horse-battery"},
    ).status_code==401

def test_admin_user_safety_guards_and_permanent_delete(client, monkeypatch):
    admin_token=register(client)
    headers={"Authorization":"Bearer "+admin_token}
    admin=client.get("/api/auth/me",headers=headers).json()
    assert client.delete(f"/api/security/users/{admin['id']}",headers=headers).status_code==409
    assert client.patch(
        f"/api/security/users/{admin['id']}",
        headers=headers,
        json={"role":"viewer"},
    ).status_code==409

    created=client.post(
        "/api/security/users",
        headers=headers,
        json={"name":"To Remove","email":"remove@example.com","password":"correct-horse-battery","role":"operator"},
    )
    assert created.status_code==201
    monkeypatch.setattr(analysis_manager,"delete_for_user",lambda owner_id: 0)
    deleted=client.delete(f"/api/security/users/{created.json()['id']}",headers=headers)
    assert deleted.status_code==200 and deleted.json()["deleted"] is True
    assert client.get("/api/security/users",headers=headers).json()[0]["id"]==admin["id"]

def test_security_logs_are_admin_only_and_separate_from_camera_events(client):
    token=register(client)
    headers={"Authorization":"Bearer "+token}
    admin_id=read_access_token(token)
    db_generator=client.app.dependency_overrides[get_db]()
    db=next(db_generator)
    try:
        db.add(AuditLog(user_id=admin_id,action="navigation.viewed",entity_type="screen",details={"screen":"users"}))
        db.add(SystemLog(level="error",source="api.request",message="Backend request failed",details={"path":"/api/test"}))
        db.commit()
    finally:
        db_generator.close()

    audit=client.get("/api/security/logs?type=audit&search=navigation",headers=headers)
    system=client.get("/api/security/logs?type=system&level=error",headers=headers)
    assert audit.status_code==200 and audit.json()["entries"][0]["type"]=="audit"
    assert system.status_code==200 and system.json()["entries"][0]["message"]=="Backend request failed"
    client.cookies.clear()
    assert client.get("/api/security/logs").status_code==401

def test_inline_rtsp_credentials_are_not_returned_in_camera_uri(client):
    token=register(client);headers={"Authorization":f"Bearer {token}"}
    response=client.post("/api/cameras",headers=headers,json={"name":"Private RTSP","source":"rtsp://operator:supersecret@192.168.1.20:8554/live"})
    assert response.status_code==201
    body=response.json()
    assert body["source_uri"]=="rtsp://192.168.1.20:8554/live"
    assert "supersecret" not in response.text and "operator:" not in response.text

def test_auth_check_availability_blocks_existing_name_or_email(client):
    admin_token = register(client)
    headers = {"Authorization": f"Bearer {admin_token}"}

    # SEC-009: Unauthenticated callers cannot probe account existence
    client.cookies.clear()
    unauth = client.post(
        "/api/auth/check-availability",
        json={"name": "New Person", "email": "new.person@example.com"},
    )
    assert unauth.status_code == 401

    # Fresh name & email are available (authenticated administrator)
    ok = client.post(
        "/api/auth/check-availability",
        headers=headers,
        json={"name": "New Person", "email": "new.person@example.com"},
    )
    assert ok.status_code == 200
    assert ok.json() == {
        "available": True,
        "name_available": True,
        "email_available": True,
        "name_error": None,
        "email_error": None,
    }

    # Existing name (case-insensitive & trimmed) is rejected
    dup_name = client.post(
        "/api/auth/check-availability",
        headers=headers,
        json={"name": "  test operator  ", "email": "fresh@example.com"},
    )
    assert dup_name.status_code == 200
    body = dup_name.json()
    assert body["available"] is False
    assert body["name_available"] is False
    assert body["email_available"] is True
    assert body["name_error"] == "This name is already registered."
    assert body["email_error"] is None

    # Existing email (case-insensitive) is rejected
    dup_email = client.post(
        "/api/auth/check-availability",
        headers=headers,
        json={"name": "Distinct Person", "email": "TEST@EXAMPLE.COM"},
    )
    assert dup_email.status_code == 200
    body = dup_email.json()
    assert body["available"] is False
    assert body["name_available"] is True
    assert body["email_available"] is False
    assert body["name_error"] is None
    assert body["email_error"] == "This email is already registered."

    # Both name and email existing flags both fields
    dup_both = client.post(
        "/api/auth/check-availability",
        headers=headers,
        json={"name": "Test Operator", "email": "test@example.com"},
    )
    assert dup_both.status_code == 200
    body = dup_both.json()
    assert body["available"] is False
    assert body["name_available"] is False
    assert body["email_available"] is False

    # Direct /api/auth/register also rejects duplicate name with 409 for admins
    reg_dup_name = client.post(
        "/api/auth/register",
        headers=headers,
        json={
            "name": "test operator",
            "email": "unique.email@example.com",
            "password": "StrongPassword123!",
        },
    )
    assert reg_dup_name.status_code == 409
    assert "name" in reg_dup_name.json()["detail"].lower()
