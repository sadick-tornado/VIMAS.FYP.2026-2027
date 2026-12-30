"""Security regression tests for VIMAS-AUD-SEC-004 (SSRF / DNS rebinding / is_test_source / legacy local file access)."""
from __future__ import annotations

import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from app.core.config import settings
from app.database.models import Camera
from app.database.session import get_db
from app.services.cameras.source_policy import (
    SourcePolicyError,
    confine_video_path,
    runtime_address,
    validate_network_source,
)
from app.services.connectivity.onvif import OnvifClient, OnvifError
from app.services.connectivity.security import (
    ConnectivitySecurityError,
    PinnedHTTPConnection,
    resolve_device_target,
    validate_device_host,
)

BLOCKED_LITERALS = [
    "127.0.0.1",
    "::1",
    "169.254.169.254",
    "::ffff:127.0.0.1",
    "::ffff:169.254.169.254",
    "[::ffff:7f00:1]",
    "fd00:ec2::254",
    "fc00::1",
    "fe80::1",
    "100.100.100.200",
    "0.0.0.0",
    "0.1.2.3",
    "2002:a9fe:a9fe::1",  # 6to4 embedding 169.254.169.254
    "64:ff9b::a9fe:a9fe",  # NAT64 embedding 169.254.169.254
]


def _fake_dns(monkeypatch, mapping):
    def fake(host, *a, **k):
        if host not in mapping:
            raise socket.gaierror("nx")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0)) for ip in mapping[host]]

    monkeypatch.setattr(socket, "getaddrinfo", fake)


@pytest.mark.parametrize("literal", BLOCKED_LITERALS)
def test_blocked_ip_literals_rejected_even_with_requested_loopback(literal):
    with pytest.raises(ConnectivitySecurityError):
        validate_device_host(literal)
    with pytest.raises(ConnectivitySecurityError):
        validate_device_host(literal, allow_loopback=True)  # is_test_source-style override must not widen


@pytest.mark.parametrize("answer", ["127.0.0.1", "169.254.169.254", "::ffff:127.0.0.1", "fd00:ec2::254", "100.64.0.9"])
def test_hostnames_resolving_to_blocked_addresses_rejected(monkeypatch, answer):
    mapping = {"rebind.example": [answer]}

    def fake(host, *a, **k):
        fam = socket.AF_INET6 if ":" in answer else socket.AF_INET
        return [(fam, socket.SOCK_STREAM, 6, "", (answer, 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake)
    with pytest.raises(ConnectivitySecurityError):
        validate_device_host("rebind.example")
    with pytest.raises(ConnectivitySecurityError):
        resolve_device_target("rebind.example", allow_unresolved=True)
    assert mapping  # silence unused


def test_mixed_dns_answers_fail_if_any_address_blocked(monkeypatch):
    _fake_dns(monkeypatch, {"mixed.example": ["203.0.113.10", "169.254.169.254"]})
    with pytest.raises(ConnectivitySecurityError):
        resolve_device_target("mixed.example")


def test_public_and_lan_targets_are_resolved_and_pinned(monkeypatch):
    _fake_dns(monkeypatch, {"cam.example": ["203.0.113.10"], "lan.example": ["192.168.1.50"]})
    t = resolve_device_target("cam.example")
    assert (t.host, t.pinned_ip, t.resolved) == ("cam.example", "203.0.113.10", True)
    assert resolve_device_target("lan.example").pinned_ip == "192.168.1.50"
    assert resolve_device_target("192.168.1.20").pinned_ip == "192.168.1.20"


def test_unresolvable_host_fails_closed_unless_offline_save(monkeypatch):
    _fake_dns(monkeypatch, {})
    with pytest.raises(ConnectivitySecurityError):
        validate_device_host("nx.example")
    assert validate_device_host("nx.example", allow_unresolved=True) == ("nx.example", False)


def test_dns_is_resolved_by_default():
    import inspect

    assert inspect.signature(validate_device_host).parameters["resolve_dns"].default is True


def test_allowed_cidrs_restrict_targets(monkeypatch):
    monkeypatch.setattr(settings, "camera_allowed_cidrs", "192.168.50.0/24")
    assert resolve_device_target("192.168.50.9").pinned_ip == "192.168.50.9"
    with pytest.raises(ConnectivitySecurityError):
        resolve_device_target("192.168.1.9")
    with pytest.raises(ConnectivitySecurityError):
        resolve_device_target("203.0.113.5")
    monkeypatch.setattr(settings, "camera_allowed_cidrs", "not-a-cidr")
    with pytest.raises(ConnectivitySecurityError):
        resolve_device_target("192.168.50.9")


def test_loopback_requires_global_flag_and_never_in_production(monkeypatch):
    with pytest.raises(ConnectivitySecurityError):
        validate_device_host("127.0.0.1", allow_loopback=True)
    with pytest.raises(ConnectivitySecurityError):
        validate_device_host("localhost", allow_loopback=True)
    monkeypatch.setattr(settings, "allow_loopback_test_sources", True)
    assert validate_device_host("127.0.0.1")[1] is True
    # an is_test_source=False style narrowing request still blocks
    with pytest.raises(ConnectivitySecurityError):
        validate_device_host("127.0.0.1", allow_loopback=False)
    monkeypatch.setattr(settings, "environment", "production")
    with pytest.raises(ConnectivitySecurityError):
        validate_device_host("127.0.0.1")
    with pytest.raises(ConnectivitySecurityError):
        validate_device_host("localhost", allow_loopback=True)


class _Recorder(BaseHTTPRequestHandler):
    seen_hosts: list[str] = []
    mode = "ok"

    def do_POST(self):  # noqa: N802
        type(self).seen_hosts.append(self.headers.get("Host", ""))
        self.rfile.read(int(self.headers.get("Content-Length", "0") or 0))
        if type(self).mode == "redirect":
            self.send_response(302)
            self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    do_GET = do_POST  # noqa: N815

    def log_message(self, *a):  # noqa: D401
        pass


def _serve():
    _Recorder.seen_hosts = []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Recorder)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def test_pinned_connection_dials_pinned_ip_but_keeps_original_host_header():
    httpd = _serve()
    try:
        port = httpd.server_address[1]
        conn = PinnedHTTPConnection("camera.rebind.example", port, pinned_ip="127.0.0.1", timeout=3)
        conn.connect()  # name never resolved: would raise gaierror if it dialled the hostname
        conn.request("GET", "/")
        assert conn.getresponse().status == 200
        assert _Recorder.seen_hosts[-1].startswith("camera.rebind.example")
        conn.close()
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_onvif_transport_revalidates_dns_at_dial_time(monkeypatch):
    _fake_dns(monkeypatch, {"onvif.example": ["203.0.113.20"]})
    client = OnvifClient(host="onvif.example", port=80)
    # DNS "rebinds" to cloud metadata after construction/validation
    _fake_dns(monkeypatch, {"onvif.example": ["169.254.169.254"]})
    with pytest.raises(ConnectivitySecurityError):
        client._default_transport("http://onvif.example:80/onvif/device_service", b"<x/>", {}, 2.0)


def test_onvif_redirect_is_never_followed(monkeypatch):
    monkeypatch.setattr(settings, "allow_loopback_test_sources", True)
    httpd = _serve()
    _Recorder.mode = "redirect"
    try:
        client = OnvifClient(host="127.0.0.1", port=httpd.server_address[1], allow_loopback=True)
        with pytest.raises(OnvifError):
            client._default_transport(client.device_service_url, b"<x/>", {}, 3.0)
    finally:
        _Recorder.mode = "ok"
        httpd.shutdown()
        httpd.server_close()


def test_rtsp_probe_dials_pinned_ip_not_hostname(monkeypatch):
    import subprocess

    from app.services.connectivity.rtsp import probe_rtsp_stream

    _fake_dns(monkeypatch, {"rtsp.cam.example": ["203.0.113.77"]})
    seen: list[list[str]] = []

    def runner(cmd, **kw):
        seen.append([str(c) for c in cmd])
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")

    probe_rtsp_stream(scheme="rtsp", host="rtsp.cam.example", port=554, path="/s", runner=runner)
    assert seen, "runner was not invoked"
    joined = " ".join(seen[0])
    assert "203.0.113.77" in joined and "rtsp.cam.example" not in joined
    _fake_dns(monkeypatch, {"rtsp.cam.example": ["169.254.169.254"]})
    with pytest.raises(ConnectivitySecurityError):
        probe_rtsp_stream(scheme="rtsp", host="rtsp.cam.example", port=554, path="/s", runner=runner)


# ---------------------------------------------------------------- legacy /api/cameras + MonitoringService

def _admin(client):
    r = client.post(
        "/api/auth/register",
        json={"name": "Sec004 Admin", "email": "sec004@example.com", "password": "Sec004Pass!2026"},
    )
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.mark.parametrize(
    "uri",
    [
        "rtsp://127.0.0.1:554/stream",
        "rtsp://[::ffff:169.254.169.254]/x",
        "http://169.254.169.254/latest/meta-data/",
        "http://[fd00:ec2::254]/latest",
        "rtsp://metadata.google.internal/x",
        "http://localhost:5432/",
    ],
)
def test_legacy_cameras_reject_ssrf_targets(client, uri):
    hdr = _admin(client)
    for kind in ("rtsp", "ip"):
        if kind == "rtsp" and not uri.startswith("rtsp"):
            continue
        if kind == "ip" and not uri.startswith("http"):
            continue
        res = client.post("/api/cameras", headers=hdr, json={"name": "x", "source_type": kind, "source": uri})
        assert res.status_code == 422, (uri, res.text)


def test_legacy_cameras_reject_hostname_resolving_to_loopback(client, monkeypatch):
    hdr = _admin(client)
    _fake_dns(monkeypatch, {"evil.example": ["127.0.0.1"]})
    res = client.post("/api/cameras", headers=hdr, json={"name": "x", "source_type": "rtsp", "source": "rtsp://evil.example/x"})
    assert res.status_code == 422, res.text


def test_legacy_cameras_accept_lan_rtsp_and_confined_video(client):
    hdr = _admin(client)
    ok = client.post("/api/cameras", headers=hdr, json={"name": "lan", "source_type": "rtsp", "source": "rtsp://192.168.1.60:554/s"})
    assert ok.status_code == 201, ok.text
    vid = Path(settings.storage_dir) / "uploads" / "sources" / "sec004_ok.mp4"
    vid.parent.mkdir(parents=True, exist_ok=True)
    vid.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    res = client.post("/api/cameras", headers=hdr, json={"name": "vid", "source_type": "video", "source": str(vid)})
    assert res.status_code == 201, res.text


def test_legacy_video_source_cannot_open_arbitrary_host_files(client, tmp_path):
    hdr = _admin(client)
    outside = tmp_path / "outside_secret.mp4"
    outside.write_bytes(b"secret")
    for target in ("/etc/passwd", "/etc/hostname", str(outside), "../../etc/passwd"):
        res = client.post("/api/cameras", headers=hdr, json={"name": "x", "source_type": "video", "source": target})
        assert res.status_code == 422, (target, res.text)
    # inferred (no source_type) path form is confined too
    res = client.post("/api/cameras", headers=hdr, json={"name": "x", "source": str(outside)})
    assert res.status_code in (422,), res.text
    # symlink inside storage pointing outside is rejected after resolve()
    link = Path(settings.storage_dir) / "uploads" / "link_out.mp4"
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(outside)
    res = client.post("/api/cameras", headers=hdr, json={"name": "x", "source_type": "video", "source": str(link)})
    assert res.status_code == 422, res.text


def test_preexisting_unsafe_rows_are_blocked_at_open_time(client, tmp_path):
    hdr = _admin(client)
    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        bad_video = Camera(name="legacy-bad-video", source_type="video", source_uri="/etc/hostname")
        bad_net = Camera(name="legacy-bad-net", source_type="rtsp", source_uri="rtsp://169.254.169.254/x")
        db.add_all([bad_video, bad_net])
        db.commit()
        ids = (bad_video.id, bad_net.id)
        from app.services.monitoring.manager import MonitoringService

        for cam in (bad_video, bad_net):
            with pytest.raises(ValueError):
                MonitoringService._source(cam)
    finally:
        db_gen.close()
    for cid in ids:
        res = client.post(f"/api/cameras/{cid}/test", headers=hdr)
        # the open is refused before OpenCV is invoked; the route reports a failed (never successful) test
        assert res.status_code in (200, 422), res.text
        if res.status_code == 200:
            assert res.json()["success"] is False
            assert "Connected" not in res.json()["message"]


def test_policy_helpers_directly(monkeypatch, tmp_path):
    with pytest.raises(SourcePolicyError):
        confine_video_path("/etc/passwd")
    with pytest.raises(SourcePolicyError):
        validate_network_source("file:///etc/passwd", allow_unresolved=True)
    with pytest.raises(SourcePolicyError):
        runtime_address("rtsp", "rtsp://127.0.0.1/x")
    _fake_dns(monkeypatch, {"pin.example": ["203.0.113.44"]})
    pinned = runtime_address("rtsp", "rtsp://pin.example:8554/s", "rtsp://u:p@pin.example:8554/s")
    assert pinned == "rtsp://u:p@203.0.113.44:8554/s"
