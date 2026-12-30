"""Security regression tests for VIMAS-AUD-SEC-016 (Input, XML/XXE, SQL LIKE, FFmpeg, TLS & path scrubbing).

Covers:
1. ONVIF ``parse_xml_safe()`` uses ``defusedxml`` + 2 MiB size cap + 32-depth cap to reject
   UTF-8 DTD/ENTITY, UTF-16LE/BE XXE (encoding bypass of ASCII byte regex), billion-laughs
   entity expansion, oversized payloads, and deeply nested XML while accepting valid SOAP.
2. Shared ``escape_like()`` / ``like_contains()`` treats ``%``, ``_``, and ``\\`` as literal
   characters across ``/api/security/logs``, ``/api/observations/sources``,
   ``/api/observations/events``, ``/api/wall/cameras``, ``/api/vehicles/sightings/search``,
   and ``/api/analysis/wall/query``.
3. Local FFmpeg/FFprobe subprocess invocations enforce ``-protocol_whitelist file,pipe``,
   and real ``ffprobe`` rejects crafted ``.m3u8`` files referencing remote ``http://`` URLs.
4. ``PATCH /api/connectivity/recorders/{id}`` enforces the same TLS fingerprint-pinning
   invariant as ``POST /api/connectivity/recorders``.
5. ``job_dict()``, ``engine.py`` ``results.json`` serialization, and ``/api/analysis/dataset``
   scrub raw absolute host filesystem paths from API responses and artifacts.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import shutil
import subprocess
from unittest.mock import patch
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.api.routes.analysis import job_dict
from app.core.config import settings
from app.core.sql_safety import LIKE_ESCAPE_CHAR, escape_like, like_contains
from app.database.models import (
    AuditLog,
    CameraInventory,
    Event,
    MediaSource,
    Site,
    VehicleSighting,
    VideoAnalysisJob,
)
from app.main import app
from app.services.analysis.jobs import AnalysisJob
from app.services.analysis.media import probe_video_metadata
from app.services.connectivity.onvif import (
    MAX_ONVIF_XML_BYTES,
    MAX_ONVIF_XML_DEPTH,
    OnvifError,
    parse_xml_safe,
)

PW = "StrongParserSec123!"


def _register_admin(client) -> dict[str, str]:
    res = client.post(
        "/api/auth/register",
        json={"name": "Sec16 Admin", "email": "sec16.admin@example.com", "password": PW},
    )
    assert res.status_code == 201, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _create_user(client, admin_headers: dict[str, str], role: str, email: str) -> dict[str, str]:
    res = client.post(
        "/api/security/users",
        headers=admin_headers,
        json={"name": f"{role.title()} Sec16", "email": email, "password": PW, "role": role},
    )
    assert res.status_code == 201, res.text
    login = client.post("/api/auth/login", json={"email": email, "password": PW})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_onvif_parse_xml_safe_blocks_xxe_utf16_billion_laughs_oversize_and_deep_nesting():
    # 1. Valid ONVIF SOAP Envelope succeeds
    valid_soap = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
        b"<s:Body><GetSystemDateAndTimeResponse/></s:Body></s:Envelope>"
    )
    root = parse_xml_safe(valid_soap)
    assert root.tag.endswith("Envelope")

    # 2. Classic UTF-8 DTD / XXE blocked
    utf8_xxe = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        b"<root>&xxe;</root>"
    )
    with pytest.raises(OnvifError):
        parse_xml_safe(utf8_xxe)

    # 3. UTF-16LE & UTF-16BE XXE (bypasses naive ASCII byte regex if parser isn't hardened)
    xxe_text = (
        '<?xml version="1.0" encoding="UTF-16"?>'
        '<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        "<root>&xxe;</root>"
    )
    for enc in ("utf-16-le", "utf-16-be"):
        bom = b"\xff\xfe" if enc == "utf-16-le" else b"\xfe\xff"
        payload = bom + xxe_text.encode(enc)
        with pytest.raises(OnvifError):
            parse_xml_safe(payload)

    # 4. Billion laughs entity expansion blocked
    billion_laughs = (
        b'<?xml version="1.0"?>'
        b'<!DOCTYPE lolz [<!ENTITY lol "lol">'
        b'<!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">]>'
        b"<lolz>&lol2;</lolz>"
    )
    with pytest.raises(OnvifError):
        parse_xml_safe(billion_laughs)

    # 5. Oversized XML payload (> 2 MiB) blocked before parsing
    oversized = b"<a>" + (b"x" * (MAX_ONVIF_XML_BYTES + 32)) + b"</a>"
    with pytest.raises(OnvifError):
        parse_xml_safe(oversized)

    # 6. Excessive XML nesting depth (> MAX_ONVIF_XML_DEPTH) blocked
    depth = MAX_ONVIF_XML_DEPTH + 6
    deep_xml = ("<a>" * depth + "leaf" + "</a>" * depth).encode("utf-8")
    with pytest.raises(OnvifError):
        parse_xml_safe(deep_xml)


def test_sql_like_escape_helper_and_endpoints_treat_wildcards_as_literals(client):
    assert escape_like(r"100% of a_b\c") == r"100\% of a\_b\\c"
    assert like_contains("%_\\") == r"%\%\_\\%"
    assert LIKE_ESCAPE_CHAR == "\\"

    admin_h = _register_admin(client)

    # Create site + cameras (one literal '%', one ordinary)
    site_res = client.post(
        "/api/sites",
        headers=admin_h,
        json={"name": "Wildcard Site", "code": "WILD-01", "site_type": "OFFICE"},
    )
    assert site_res.status_code == 201, site_res.text
    site_id = site_res.json()["id"]

    SessionFactory = app.state.security_log_session_factory
    now = datetime.now(timezone.utc)
    with SessionFactory() as db:
        cam_normal = CameraInventory(
            site_id=site_id,
            code="CAM-NORM-1",
            name="Main Gate Alpha",
            status="ACTIVE",
        )
        cam_percent = CameraInventory(
            site_id=site_id,
            code="CAM-PCT-1",
            name="Loading 100% Bay",
            status="ACTIVE",
        )
        db.add_all([cam_normal, cam_percent])

        src_normal = MediaSource(
            source_fingerprint="fp:cam:norm-1",
            source_type="CAMERA",
            display_name="Normal Gate Source",
            storage_domain="storage",
            original_key="recordings/norm.mp4",
            site_id=site_id,
        )
        src_percent = MediaSource(
            source_fingerprint="fp:cam:pct-1",
            source_type="CAMERA",
            display_name="Special 50% Gate",
            storage_domain="storage",
            original_key="recordings/pct.mp4",
            site_id=site_id,
        )
        db.add_all([src_normal, src_percent])
        db.flush()

        ev_normal = Event(
            source_id=src_normal.id,
            site_id=site_id,
            event_type="PERSON_DETECTED",
            object_class="person",
            severity="INFO",
            title="Routine entry at gate",
            occurred_at=now,
        )
        ev_percent = Event(
            source_id=src_percent.id,
            site_id=site_id,
            event_type="PERSON_DETECTED",
            object_class="person",
            severity="INFO",
            title="Threshold 99% spike",
            occurred_at=now,
        )
        db.add_all([ev_normal, ev_percent])

        sighting = VehicleSighting(
            source_scope_key=f"source:{src_normal.id}",
            source_id=src_normal.id,
            site_id=site_id,
            local_track_label="t-like-1",
            vehicle_detector_class="car",
            vehicle_color="white",
            vehicle_make="Toyota",
            vehicle_model="Hilux",
            raw_ocr_text="T 123 ABC",
            normalized_plate="T 123 ABC",
            plate_compact="T123ABC",
            first_seen_at=now,
            last_seen_at=now,
        )
        db.add(sighting)

        db.add(
            AuditLog(
                action="custom.percent_100%_marker",
                entity_type="test",
                details={"marker": True},
            )
        )
        db.commit()

    # 1. GET /api/security/logs?type=audit&search=% matches ONLY literal '%'
    r_logs = client.get("/api/security/logs", params={"type": "audit", "search": "%"}, headers=admin_h)
    assert r_logs.status_code == 200, r_logs.text
    entries = r_logs.json()["entries"]
    assert len(entries) == 1
    assert entries[0]["action"] == "custom.percent_100%_marker"

    # 2. GET /api/observations/sources?search=% matches ONLY literal '%'
    r_src = client.get("/api/observations/sources", params={"search": "%"}, headers=admin_h)
    assert r_src.status_code == 200, r_src.text
    sources = r_src.json()["items"]
    assert [s["display_name"] for s in sources] == ["Special 50% Gate"]

    # 3. GET /api/observations/events?search=% matches ONLY literal '%'
    r_ev = client.get("/api/observations/events", params={"search": "%"}, headers=admin_h)
    assert r_ev.status_code == 200, r_ev.text
    events = r_ev.json()["items"]
    assert [e["title"] for e in events] == ["Threshold 99% spike"]

    # 4. GET /api/wall/cameras?q=% matches ONLY literal '%'
    r_wall = client.get("/api/wall/cameras", params={"q": "%"}, headers=admin_h)
    assert r_wall.status_code == 200, r_wall.text
    wall_items = r_wall.json().get("items") or r_wall.json().get("cameras") or []
    assert [c["name"] for c in wall_items] == ["Loading 100% Bay"]

    # 5. POST /api/vehicles/sightings/search with '%' / '_' must NOT wildcard-match Toyota/white
    r_veh = client.post(
        "/api/vehicles/sightings/search",
        headers=admin_h,
        json={"vehicle_color": "%", "vehicle_make": "_"},
    )
    assert r_veh.status_code == 200, r_veh.text
    assert r_veh.json()["total"] == 0

    # 6. POST /api/analysis/wall/query with vehicle_color='%' must NOT wildcard-match
    r_awall = client.post(
        "/api/analysis/wall/query",
        headers=admin_h,
        json={"vehicle_color": "%"},
    )
    assert r_awall.status_code == 200, r_awall.text
    assert r_awall.json()["items"] == []


def test_ffmpeg_ffprobe_commands_enforce_protocol_whitelist_and_reject_m3u8_ssrf(tmp_path: Path):
    # Static check across all three media/thumbnail/timestamp modules that invoke local ffmpeg/ffprobe
    repo_root = Path(__file__).resolve().parents[1]
    for rel in (
        "app/services/analysis/media.py",
        "app/services/analysis/thumbnails.py",
        "app/services/observations/timestamps.py",
    ):
        src = (repo_root / rel).read_text(encoding="utf-8")
        assert '"-protocol_whitelist"' in src and '"file,pipe"' in src, f"Missing protocol_whitelist in {rel}"

    # Runtime verification: probe_video_metadata passes -protocol_whitelist file,pipe
    captured_cmds: list[list[str]] = []

    def fake_run(cmd, *args, **kwargs):
        captured_cmds.append(list(cmd))
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout='{"streams":[{"codec_type":"video","codec_name":"h264","width":640,"height":360,"r_frame_rate":"25/1"}],"format":{"format_name":"mov,mp4","duration":"2.0"}}',
            stderr="",
        )

    dummy_mp4 = tmp_path / "dummy.mp4"
    dummy_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom")
    with patch("app.services.analysis.media.subprocess.run", side_effect=fake_run):
        try:
            probe_video_metadata(dummy_mp4)
        except Exception:
            # OpenCV check after ffprobe is expected to reject synthetic bytes; we assert the ffprobe CLI flags below.
            pass
    assert captured_cmds, "Expected ffprobe subprocess.run to be invoked"
    cmd = captured_cmds[0]
    idx = cmd.index("-protocol_whitelist")
    assert cmd[idx + 1] == "file,pipe"

    # Real ffprobe test if binary is present: crafted .m3u8 referencing http://127.0.0.1:1/x.ts
    ffprobe_bin = shutil.which("ffprobe")
    if ffprobe_bin:
        malicious_m3u8 = tmp_path / "ssrf_probe.m3u8"
        malicious_m3u8.write_text(
            "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:4\n"
            "#EXTINF:4.0,\nhttp://127.0.0.1:1/never_fetch.ts\n#EXT-X-ENDLIST\n",
            encoding="utf-8",
        )
        proc = subprocess.run(
            [
                ffprobe_bin,
                "-v",
                "error",
                "-protocol_whitelist",
                "file,pipe",
                "-show_format",
                "-show_streams",
                str(malicious_m3u8),
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        assert proc.returncode != 0
        assert "not on whitelist" in proc.stderr.lower() or "protocol" in proc.stderr.lower()


def test_recorder_patch_enforces_tls_fingerprint_pinning_parity(client):
    admin_h = _register_admin(client)
    site_res = client.post(
        "/api/sites",
        headers=admin_h,
        json={"name": "TLS Pin Site", "code": "TLSP-01", "site_type": "OFFICE"},
    )
    assert site_res.status_code == 201, site_res.text
    site_id = site_res.json()["id"]

    # Create recorder with TLS verified (valid)
    create_res = client.post(
        "/api/connectivity/recorders",
        headers=admin_h,
        json={
            "site_id": site_id,
            "code": "NVR-TLS-1",
            "name": "TLS Recorder",
            "host": "192.168.10.20",
            "rtsp_port": 554,
            "onvif_port": 443,
            "use_tls": True,
            "tls_verify": True,
            "protocol_mode": "ONVIF_PROFILE_G",
        },
    )
    assert create_res.status_code == 201, create_res.text
    rec_id = create_res.json()["id"]

    # PATCH disabling tls_verify WITHOUT trusted_cert_sha256 MUST fail (SEC-016)
    bad_patch = client.patch(
        f"/api/connectivity/recorders/{rec_id}",
        headers=admin_h,
        json={"tls_verify": False},
    )
    assert bad_patch.status_code in (400, 422), bad_patch.text

    # PATCH disabling tls_verify WITH explicit 64-hex SHA-256 fingerprint succeeds
    valid_fp = "a1b2c3d4" * 8
    ok_patch = client.patch(
        f"/api/connectivity/recorders/{rec_id}",
        headers=admin_h,
        json={"tls_verify": False, "trusted_cert_sha256": valid_fp},
    )
    assert ok_patch.status_code == 200, ok_patch.text
    assert ok_patch.json()["tls_verify"] is False
    assert ok_patch.json()["trusted_cert_sha256"] == valid_fp

    # PATCH clearing fingerprint while tls_verify stays False MUST fail
    clear_patch = client.patch(
        f"/api/connectivity/recorders/{rec_id}",
        headers=admin_h,
        json={"trusted_cert_sha256": ""},
    )
    assert clear_patch.status_code in (400, 422), clear_patch.text


def test_analysis_api_and_dataset_scrub_raw_host_filesystem_paths(client, tmp_path: Path):
    admin_h = _register_admin(client)
    op_h = _create_user(client, admin_h, "operator", "sec16.op@example.com")

    # 1. Verify job_dict scrubs absolute paths outside and inside storage_dir
    inside_video = settings.storage_dir / "uploads" / "clip_in.mp4"
    inside_video.parent.mkdir(parents=True, exist_ok=True)
    inside_video.write_bytes(b"mp4")

    job = AnalysisJob(
        id=str(uuid4()),
        owner_id=str(uuid4()),
        source_filename="clip_in.mp4",
        path=str(inside_video),
        original_video_path=str(inside_video),
        effective_processing_path="/home/secret_user/internal_norm/clip_norm.mp4",
        model_id="m-1",
        model_name="Fire Smoke ONNX",
        model_path="/opt/vimas/weights/fire_smoke.onnx",
        model_role="fire_smoke",
        model_format="onnx",
        inference_config={
            "weights_path": "/opt/vimas/weights/fire_smoke.onnx",
            "python_executable": "/home/secret_user/VIMAS/.venv/bin/python",
            "selected_models": [
                {
                    "model_id": "m-1",
                    "weights_path": "/opt/vimas/weights/fire_smoke.onnx",
                    "model_name": "Fire Smoke ONNX",
                }
            ],
        },
    )
    payload = job_dict(job)
    assert payload["original_video_path"] == "uploads/clip_in.mp4"
    assert payload["effective_processing_path"] == "clip_norm.mp4"
    serialized = str(payload)
    assert "/home/secret_user" not in serialized
    assert "/opt/vimas/weights" not in serialized
    assert str(settings.storage_dir) not in serialized
    assert payload["inference_config"].get("weights_path_name") == "fire_smoke.onnx"
    assert payload["inference_config"].get("python_executable_name") == "python"
    assert payload["selected_models"][0].get("weights_path_name") == "fire_smoke.onnx"
    assert "weights_path" not in payload["selected_models"][0]

    # 2. Verify engine.py results.json serialization uses scrubbed keys (static check)
    engine_src = (
        Path(__file__).resolve().parents[1] / "app" / "services" / "analysis" / "engine.py"
    ).read_text(encoding="utf-8")
    assert '"original_video_key"' in engine_src
    assert '"effective_processing_key"' in engine_src
    assert '"weights_filename"' in engine_src

    # 3. Verify GET /api/analysis/dataset hides dataset_root from non-admins
    fake_cat = {
        "dataset_root": "/srv/private/vimas_dataset",
        "total_videos": 1,
        "normalized_videos_count": 0,
        "dataset_sources": ["test"],
        "categories": {"fire": 1},
        "sources": {"test": 1},
        "videos": [],
    }
    with patch("app.api.routes.analysis.load_phase5f_catalogue", return_value=fake_cat):
        r_op = client.get("/api/analysis/dataset", headers=op_h)
        assert r_op.status_code == 200, r_op.text
        assert r_op.json()["dataset_root"] is None

        r_adm = client.get("/api/analysis/dataset", headers=admin_h)
        assert r_adm.status_code == 200, r_adm.text
        assert r_adm.json()["dataset_root"] == "/srv/private/vimas_dataset"
