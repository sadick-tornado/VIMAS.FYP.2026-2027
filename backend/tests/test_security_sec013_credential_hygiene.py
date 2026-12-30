"""Security regression tests for VIMAS-AUD-SEC-013.

Verifies:
1. Plaintext RTSP/NVR credentials NEVER appear in ffmpeg/ffprobe argv or /proc/<pid>/cmdline
   (injected exclusively in backend memory via LoopbackRtspAuthProxy supporting Digest & Basic auth).
2. Unsalted SHA256(APP_SECRET) Fernet encryption is completely retired across the entire codebase;
   standalone legacy cameras encrypt under AES-256-GCM + random HKDF salt keyed exclusively by
   DEVICE_CREDENTIAL_KEY, and F03 sync_runtime_camera never downgrades or duplicates credentials.
3. Global secret redaction covers OpenCVCameraSource, routes/cameras.py (cameras.last_error),
   MonitoringService, bulk_import.py, state_machine.py, redact_secrets(), and log filters.
"""

from __future__ import annotations

import base64
import hashlib
import logging
from pathlib import Path
import re
import secrets
import socket
import subprocess
import threading
import time
from urllib.parse import quote

import pytest

from app.core.config import settings
from app.core.log_redaction import SensitiveQueryRedactionFilter
from app.core.security import decrypt_secret, encrypt_secret
from app.database.models import (
    Camera,
    CameraConnection,
    CameraInventory,
    DeviceCredential,
    RecorderDevice,
    RecordingRetrievalTask,
    Site,
)
from app.database.session import get_db
from app.services.cameras.source import CameraError, OpenCVCameraSource
from app.services.connectivity.bulk_import import apply_bulk_camera_import, validate_bulk_camera_import
from app.services.connectivity.nvr import recording_retrieval_manager
from app.services.connectivity.rtsp import StreamSessionManager, probe_rtsp_stream
from app.services.connectivity.rtsp_proxy import LoopbackRtspAuthProxy
from app.services.connectivity.security import (
    CredentialVaultUnconfiguredError,
    DeviceSecretPayload,
    redact_secrets,
    resolve_camera_credentials,
    rotate_device_credentials_in_db,
)
from app.services.connectivity.service import upsert_camera_connection
from app.services.connectivity.state_machine import (
    DeviceConnectionState,
    SanitizedErrorCode,
    apply_connection_state_transition,
    utcnow,
)
from app.services.monitoring.manager import CameraPipeline, MonitoringService

ADMIN_PW = "Sec013Admin!Pass#2026"
SENTINEL_USER = "cam_audit_op"
SENTINEL_PASS = "S3cr3t!CamPass#2026"


class _MockAuthRtspServer:
    """Minimal real TCP RTSP server requiring RFC 2617 Digest or Basic auth."""

    def __init__(self, *, mode: str = "digest", username: str = SENTINEL_USER, password: str = SENTINEL_PASS) -> None:
        self.mode = mode
        self.username = username
        self.password = password
        self.realm = "vimas-rtsp-test"
        self.nonce = secrets.token_hex(12)
        self.stop_event = threading.Event()
        self.received_methods: list[str] = []
        self.received_auth_headers: list[str] = []
        self.auth_succeeded = threading.Event()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(8)
        self._sock.settimeout(0.2)
        self.port = int(self._sock.getsockname()[1])
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def start(self) -> "_MockAuthRtspServer":
        self._thread.start()
        return self

    def close(self) -> None:
        self.stop_event.set()
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(timeout=1.5)

    def __enter__(self) -> "_MockAuthRtspServer":
        return self.start()

    def __exit__(self, *args) -> None:
        self.close()

    def _verify_auth(self, method: str, auth_header: str | None) -> bool:
        if not auth_header:
            return False
        if self.mode == "basic":
            expected = "Basic " + base64.b64encode(f"{self.username}:{self.password}".encode()).decode("ascii")
            return auth_header.strip() == expected
        if not auth_header.lower().startswith("digest "):
            return False
        params = {}
        for m in re.finditer(r'([A-Za-z0-9_-]+)\s*=\s*(?:"([^"]*)"|([^,\s]+))', auth_header[7:]):
            params[m.group(1).lower()] = m.group(2) if m.group(2) is not None else (m.group(3) or "")
        if params.get("username") != self.username or params.get("nonce") != self.nonce:
            return False
        uri = params.get("uri", "")
        ha1 = hashlib.md5(f"{self.username}:{self.realm}:{self.password}".encode()).hexdigest()
        ha2 = hashlib.md5(f"{method}:{uri}".encode()).hexdigest()
        if params.get("qop"):
            expected = hashlib.md5(
                f"{ha1}:{self.nonce}:{params.get('nc', '')}:{params.get('cnonce', '')}:{params.get('qop', '')}:{ha2}".encode()
            ).hexdigest()
        else:
            expected = hashlib.md5(f"{ha1}:{self.nonce}:{ha2}".encode()).hexdigest()
        return params.get("response") == expected

    def _serve(self) -> None:
        while not self.stop_event.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        conn.settimeout(2.0)
        buf = bytearray()
        try:
            while not self.stop_event.is_set():
                while b"\r\n\r\n" not in buf:
                    chunk = conn.recv(4096)
                    if not chunk:
                        return
                    buf.extend(chunk)
                idx = buf.index(b"\r\n\r\n")
                raw = bytes(buf[:idx]).decode("iso-8859-1", errors="replace")
                del buf[: idx + 4]
                lines = raw.split("\r\n")
                if not lines:
                    return
                parts = lines[0].split(" ", 2)
                if len(parts) < 2:
                    return
                method, req_uri = parts[0], parts[1]
                self.received_methods.append(method)
                cseq = "1"
                auth_hdr = None
                for ln in lines[1:]:
                    if ":" not in ln:
                        continue
                    k, v = ln.split(":", 1)
                    if k.strip().lower() == "cseq":
                        cseq = v.strip()
                    elif k.strip().lower() == "authorization":
                        auth_hdr = v.strip()
                if auth_hdr:
                    self.received_auth_headers.append(auth_hdr)

                if not self._verify_auth(method, auth_hdr):
                    if self.mode == "basic":
                        challenge = f'Basic realm="{self.realm}"'
                    else:
                        challenge = f'Digest realm="{self.realm}", nonce="{self.nonce}", qop="auth", algorithm=MD5'
                    resp = (
                        f"RTSP/1.0 401 Unauthorized\r\n"
                        f"CSeq: {cseq}\r\n"
                        f"WWW-Authenticate: {challenge}\r\n\r\n"
                    ).encode("ascii")
                    conn.sendall(resp)
                    continue

                self.auth_succeeded.set()
                if method == "OPTIONS":
                    resp = (
                        f"RTSP/1.0 200 OK\r\n"
                        f"CSeq: {cseq}\r\n"
                        f"Public: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN\r\n\r\n"
                    ).encode("ascii")
                    conn.sendall(resp)
                elif method == "DESCRIBE":
                    sdp = (
                        "v=0\r\n"
                        "o=- 0 0 IN IP4 127.0.0.1\r\n"
                        "s=VIMAS Test\r\n"
                        "t=0 0\r\n"
                        "m=video 0 RTP/AVP 96\r\n"
                        "a=rtpmap:96 H264/90000\r\n"
                        f"a=control:rtsp://127.0.0.1:{self.port}/stream1/track1\r\n"
                    ).encode("ascii")
                    resp = (
                        f"RTSP/1.0 200 OK\r\n"
                        f"CSeq: {cseq}\r\n"
                        f"Content-Base: rtsp://127.0.0.1:{self.port}/stream1/\r\n"
                        f"Content-Type: application/sdp\r\n"
                        f"Content-Length: {len(sdp)}\r\n\r\n"
                    ).encode("ascii") + sdp
                    conn.sendall(resp)
                elif method == "SETUP":
                    resp = (
                        f"RTSP/1.0 200 OK\r\n"
                        f"CSeq: {cseq}\r\n"
                        f"Session: VIMAS1234\r\n"
                        f"Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n\r\n"
                    ).encode("ascii")
                    conn.sendall(resp)
                elif method == "PLAY":
                    resp = (
                        f"RTSP/1.0 200 OK\r\n"
                        f"CSeq: {cseq}\r\n"
                        f"Session: VIMAS1234\r\n\r\n"
                    ).encode("ascii")
                    conn.sendall(resp)
                    # Emit one interleaved RTP packet and hold briefly so ffmpeg /proc/pid/cmdline can be sampled
                    conn.sendall(b"$\x00\x00\x0c\x80\x60\x00\x01\x00\x00\x00\x00\x11\x22\x33\x44")
                    time.sleep(0.35)
                    return
                else:
                    resp = f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\n\r\n".encode("ascii")
                    conn.sendall(resp)
                    if method == "TEARDOWN":
                        return
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass


def _read_proc_cmdline(pid: int) -> str:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        return raw.replace(b"\x00", b" ").decode("utf-8", errors="replace")
    except OSError:
        return ""


def _setup_admin(client):
    reg = client.post(
        "/api/auth/register",
        json={"name": "Sec013 Admin", "email": "sec013-admin@example.com", "password": ADMIN_PW},
    )
    assert reg.status_code == 201, reg.text
    return reg.json()["user"], {"Authorization": f"Bearer {reg.json()['access_token']}"}


def _db_session(client):
    override = client.app.dependency_overrides[get_db]
    gen = override()
    return gen, next(gen)


def test_rtsp_proxy_digest_basic_and_real_proc_cmdline_zero_credentials(client, monkeypatch):
    """Spawn real ffprobe & ffmpeg against Digest/Basic RTSP servers and verify /proc/<pid>/cmdline is credential-free."""
    encoded_pw = quote(SENTINEL_PASS, safe="")
    creds = DeviceSecretPayload(SENTINEL_USER, SENTINEL_PASS)

    # 1. Direct protocol check for Digest + Basic + invalid token rejection + wrong password 401
    for mode in ("digest", "basic"):
        with _MockAuthRtspServer(mode=mode) as srv:
            with LoopbackRtspAuthProxy(
                upstream_scheme="rtsp",
                dial_host="127.0.0.1",
                upstream_port=srv.port,
                upstream_path="/stream1",
                credentials=creds,
            ) as proxy:
                assert SENTINEL_PASS not in proxy.local_uri
                assert SENTINEL_USER not in proxy.local_uri
                assert encoded_pw not in proxy.local_uri

                # Wrong ephemeral token must return 403 Forbidden
                with socket.create_connection(("127.0.0.1", proxy.port), timeout=2.0) as bad_s:
                    bad_s.sendall(
                        f"OPTIONS rtsp://127.0.0.1:{proxy.port}/forged-token/stream1 RTSP/1.0\r\nCSeq: 1\r\n\r\n".encode()
                    )
                    reply = bad_s.recv(4096).decode("iso-8859-1", errors="replace")
                    assert "403 Forbidden" in reply

                # Valid token transparently completes 401 challenge and returns 200 OK with rewritten SDP control URL
                with socket.create_connection(("127.0.0.1", proxy.port), timeout=2.0) as s:
                    s.sendall(
                        f"DESCRIBE {proxy.local_uri} RTSP/1.0\r\nCSeq: 7\r\nAccept: application/sdp\r\n\r\n".encode()
                    )
                    reply = s.recv(8192).decode("iso-8859-1", errors="replace")
                    assert "RTSP/1.0 200 OK" in reply, reply
                    assert "CSeq: 7" in reply
                    assert f"127.0.0.1:{proxy.port}" in reply  # Content-Base & a=control rewritten to proxy
                    assert SENTINEL_PASS not in reply
                assert srv.auth_succeeded.is_set()

    # Wrong password returns truthful 401 Unauthorized without infinite retry loop
    with _MockAuthRtspServer(mode="digest") as srv:
        with LoopbackRtspAuthProxy(
            upstream_scheme="rtsp",
            dial_host="127.0.0.1",
            upstream_port=srv.port,
            upstream_path="/stream1",
            credentials=DeviceSecretPayload(SENTINEL_USER, "WrongPassword#999"),
        ) as proxy:
            with socket.create_connection(("127.0.0.1", proxy.port), timeout=2.0) as s:
                s.sendall(f"DESCRIBE {proxy.local_uri} RTSP/1.0\r\nCSeq: 1\r\n\r\n".encode())
                reply = s.recv(4096).decode("iso-8859-1", errors="replace")
                assert "401 Unauthorized" in reply
                assert "WrongPassword#999" not in reply

    # 2. Real ffprobe subprocess invoked via probe_rtsp_stream -> inspect /proc/<pid>/cmdline
    monkeypatch.setattr(settings, "allow_loopback_test_sources", True)
    observed_ffprobe_cmdlines: list[str] = []

    def real_ffprobe_spy_runner(cmd, **kwargs):
        joined = " ".join(str(x) for x in cmd)
        assert SENTINEL_PASS not in joined
        assert SENTINEL_USER not in joined
        assert encoded_pw not in joined
        proc = subprocess.Popen(
            cmd,
            stdin=kwargs.get("stdin", subprocess.DEVNULL),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        observed_ffprobe_cmdlines.append(_read_proc_cmdline(proc.pid))
        try:
            out, err = proc.communicate(timeout=kwargs.get("timeout", 5.0))
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate()
        return subprocess.CompletedProcess(cmd, proc.returncode, stdout=out, stderr=err)

    with _MockAuthRtspServer(mode="digest") as srv:
        probe_rtsp_stream(
            scheme="rtsp",
            host="127.0.0.1",
            port=srv.port,
            path="/stream1",
            credentials=creds,
            transport="tcp",
            timeout_seconds=2.5,
            allow_loopback=True,
            runner=real_ffprobe_spy_runner,
        )
        assert srv.auth_succeeded.is_set(), "ffprobe did not complete Digest auth through loopback proxy"
        assert observed_ffprobe_cmdlines, "failed to observe ffprobe /proc/<pid>/cmdline"
        for cmdline in observed_ffprobe_cmdlines:
            assert SENTINEL_PASS not in cmdline
            assert SENTINEL_USER not in cmdline
            assert encoded_pw not in cmdline

    # 3. Real ffmpeg subprocess via StreamSessionManager -> inspect /proc/<pid>/cmdline
    observed_ffmpeg_cmdlines: list[str] = []
    real_popen = subprocess.Popen

    def spy_popen(cmd, *args, **kwargs):
        proc = real_popen(cmd, *args, **kwargs)
        observed_ffmpeg_cmdlines.append(_read_proc_cmdline(proc.pid))
        return proc

    monkeypatch.setattr(subprocess, "Popen", spy_popen)
    with _MockAuthRtspServer(mode="digest") as srv:
        mgr = StreamSessionManager(max_active_streams=2, idle_timeout_seconds=1.0)
        try:
            mgr.start_or_attach(
                camera_inventory_id="cam-sec013-live",
                profile_name="substream",
                scheme="rtsp",
                host="127.0.0.1",
                port=srv.port,
                path="/stream1",
                credentials=creds,
                transport="tcp",
                allow_loopback=True,
            )
            assert srv.auth_succeeded.wait(timeout=4.0), "ffmpeg did not complete Digest auth via loopback proxy"
        finally:
            mgr.stop_all()

    assert observed_ffmpeg_cmdlines, "failed to observe ffmpeg /proc/<pid>/cmdline"
    for cmdline in observed_ffmpeg_cmdlines:
        assert SENTINEL_PASS not in cmdline
        assert SENTINEL_USER not in cmdline
        assert encoded_pw not in cmdline

    # 4. Real NVR RecordingRetrievalManager.execute_task -> ffmpeg /proc/<pid>/cmdline credential-free
    observed_nvr_cmdlines: list[str] = []
    monkeypatch.setattr(settings, "allow_loopback_test_sources", True)

    def nvr_spy_popen(cmd, *args, **kwargs):
        proc = real_popen(cmd, *args, **kwargs)
        observed_nvr_cmdlines.append(_read_proc_cmdline(proc.pid))
        return proc

    monkeypatch.setattr(subprocess, "Popen", nvr_spy_popen)
    admin_user, _ = _setup_admin(client)

    with _MockAuthRtspServer(mode="digest") as srv:
        gen, db = _db_session(client)
        try:
            site = Site(id="s-sec13-nvr", name="NVR Site", code="NVR13", facility_type="OFFICE", timezone="UTC", status="ACTIVE")
            db.add(site)
            from app.services.connectivity.security import encrypt_device_secret

            blob = encrypt_device_secret(SENTINEL_USER, SENTINEL_PASS)
            cred_row = DeviceCredential(
                id="cred-sec13-nvr",
                label="NVR Cred",
                scheme=blob.scheme,
                key_fingerprint=blob.key_fingerprint,
                salt_b64=blob.salt_b64,
                nonce_b64=blob.nonce_b64,
                ciphertext_b64=blob.ciphertext_b64,
                has_username=True,
                has_password=True,
                created_by_id=admin_user["id"],
            )
            db.add(cred_row)
            db.flush()
            rec = RecorderDevice(
                id="rec-sec13",
                site_id=site.id,
                code="NVR-13",
                name="NVR 13",
                host="127.0.0.1",
                onvif_port=80,
                credential_id=cred_row.id,
                status="ACTIVE",
            )
            db.add(rec)
            db.flush()
            now = utcnow()
            task = RecordingRetrievalTask(
                id="task-sec13",
                recorder_id=rec.id,
                recording_token="REC1",
                start_time_utc=now,
                end_time_utc=now.replace(second=(now.second + 2) % 60) if now.second < 57 else now,
                timezone_name="UTC",
                state="queued",
                created_by_id=admin_user["id"],
            )
            db.add(task)
            db.commit()

            class _FakeAdapter:
                def resolve_retrieval_source(self, *a, **kw):
                    return {
                        "sanitized_uri": f"rtsp://127.0.0.1:{srv.port}/stream1",
                        "scheme": "rtsp",
                        "host": "127.0.0.1",
                        "port": srv.port,
                        "path": "/stream1",
                        "recording_token": "REC1",
                    }

            monkeypatch.setattr("app.services.connectivity.nvr.get_recorder_adapter", lambda _r: _FakeAdapter())
            done = recording_retrieval_manager.execute_task(db, task)
            assert srv.auth_succeeded.wait(timeout=4.0), "NVR ffmpeg did not authenticate via loopback proxy"
            assert SENTINEL_PASS not in (done.error_message or "")
            assert SENTINEL_USER not in (done.error_message or "")
        finally:
            gen.close()

    assert observed_nvr_cmdlines
    for cmdline in observed_nvr_cmdlines:
        assert SENTINEL_PASS not in cmdline
        assert SENTINEL_USER not in cmdline
        assert encoded_pw not in cmdline


def test_fernet_retired_vault_v2_enforced_and_f03_sync_never_downgrades(client, monkeypatch):
    """Verify zero Fernet code in backend/app/, AES-256-GCM random-salt rotation, and zero F03 downgrade."""
    app_dir = Path(__file__).resolve().parents[1] / "app"
    for py_file in app_dir.rglob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        assert "Fernet" not in text, f"Legacy Fernet reference still exists in {py_file}"
        assert "cryptography.fernet" not in text, f"Legacy Fernet import still exists in {py_file}"

    # Standalone encrypt_secret uses v2gcm$ AES-256-GCM with unique per-record salt/nonce
    ct1 = encrypt_secret(SENTINEL_PASS)
    ct2 = encrypt_secret(SENTINEL_PASS)
    assert ct1 and ct2
    assert ct1.startswith("v2gcm$") and ct2.startswith("v2gcm$")
    assert ct1 != ct2  # unique random salt & nonce
    assert decrypt_secret(ct1) == SENTINEL_PASS
    assert decrypt_secret(ct2) == SENTINEL_PASS

    # Fails closed when DEVICE_CREDENTIAL_KEY is missing or equals APP_SECRET (zero APP_SECRET fallback)
    orig_key = settings.device_credential_key
    monkeypatch.setattr(settings, "device_credential_key", "")
    with pytest.raises(CredentialVaultUnconfiguredError):
        encrypt_secret(SENTINEL_PASS)
    monkeypatch.setattr(settings, "device_credential_key", settings.app_secret)
    with pytest.raises(CredentialVaultUnconfiguredError):
        encrypt_secret(SENTINEL_PASS)
    monkeypatch.setattr(settings, "device_credential_key", orig_key)

    # Zero-downtime rotation re-encrypts standalone Camera.password_encrypted too
    admin_user, _ = _setup_admin(client)
    gen, db = _db_session(client)
    try:
        cam = Camera(
            name="Standalone Vault Cam",
            source_type="rtsp",
            source_uri="rtsp://192.168.50.10:554/live",
            username=SENTINEL_USER,
            password_encrypted=ct1,
        )
        db.add(cam)
        db.commit()

        new_key = secrets.token_urlsafe(48)
        monkeypatch.setattr(settings, "device_credential_key_previous", orig_key)
        monkeypatch.setattr(settings, "device_credential_key", new_key)
        summary = rotate_device_credentials_in_db(db)
        assert summary["cameras_rotated"] == 1
        db.refresh(cam)
        assert cam.password_encrypted != ct1
        assert cam.password_encrypted.startswith("v2gcm$")

        # After removing previous key, rotated secret still decrypts with new_key
        monkeypatch.setattr(settings, "device_credential_key_previous", "")
        assert decrypt_secret(cam.password_encrypted) == SENTINEL_PASS

        # F03 sync_runtime_camera=True NEVER downgrades or duplicates password into cameras.password_encrypted
        site = Site(id="s-sec13-sync", name="Sync Site", code="SYNC13", facility_type="OFFICE", timezone="UTC", status="ACTIVE")
        inv = CameraInventory(
            id="cinv-sec13-sync",
            site_id=site.id,
            code="CAM-SYNC13",
            name="Sync Cam",
            purpose="GENERAL_MONITORING",
            camera_type="FIXED",
            status="ACTIVE",
        )
        db.add(site)
        db.flush()
        db.add(inv)
        db.commit()

        from app.database.models import User

        admin_orm = db.get(User, admin_user["id"])
        conn = upsert_camera_connection(
            db,
            camera_inventory_id=inv.id,
            payload={
                "host": "192.168.50.25",
                "rtsp_port": 554,
                "rtsp_path": "/stream1",
                "username": SENTINEL_USER,
                "password": SENTINEL_PASS,
                "sync_runtime_camera": True,
            },
            user=admin_orm,
        )
        assert conn.credential_id is not None
        assert conn.runtime_camera_id is not None
        runtime_cam = db.get(Camera, conn.runtime_camera_id)
        assert runtime_cam is not None
        assert runtime_cam.password_encrypted is None
        assert runtime_cam.username is None
        # Runtime credential resolver transparently pulls from F03 DeviceCredential vault
        resolved_u, resolved_p = resolve_camera_credentials(db, runtime_cam)
        assert resolved_u == SENTINEL_USER
        assert resolved_p == SENTINEL_PASS
    finally:
        gen.close()


def test_global_secret_redaction_across_opencv_cameras_monitoring_bulk_import_and_logs(client, monkeypatch):
    """Force auth errors containing sentinel password and verify zero leakage across DB, API, and logs."""
    pw = "TopSecret!99Pass"
    enc_pw = quote(pw, safe="")

    # 1. redact_secrets handles full Digest header (with spaces), KV, WSSE, URI, and URL-encoded password
    sample = (
        f"Authorization: Digest username=\"op\", realm=\"cam\", response=\"deadbeef\", secret={pw}\n"
        f"rtsp://op:{pw}@192.168.1.5:554/s?password={enc_pw}\n"
        f"<wsse:Password>{pw}</wsse:Password>"
    )
    scrubbed = redact_secrets(sample, ("op", pw))
    assert pw not in scrubbed
    assert enc_pw not in scrubbed
    assert "deadbeef" not in scrubbed

    # 2. OpenCVCameraSource never embeds raw RTSP credentials in CameraError or test_connection()
    src = OpenCVCameraSource(f"rtsp://camop:{pw}@192.168.1.55:554/live")

    class _FakeCv2:
        @staticmethod
        def VideoCapture(addr):
            raise RuntimeError(f"auth failed on {addr}")

    monkeypatch.setattr(OpenCVCameraSource, "_opencv", staticmethod(lambda: _FakeCv2))
    with pytest.raises(CameraError) as exc_info:
        src.open()
    assert pw not in str(exc_info.value)
    assert "camop:" not in str(exc_info.value)

    conn_res = src.test_connection()
    assert conn_res.connected is False
    assert pw not in conn_res.message

    # 3. POST /api/cameras/{id}/test persists redacted cameras.last_error
    admin_user, admin_hdr = _setup_admin(client)
    created = client.post(
        "/api/cameras",
        headers=admin_hdr,
        json={
            "name": "Leak Test Cam",
            "source": f"rtsp://camop:{pw}@192.168.1.60:554/live",
        },
    )
    assert created.status_code == 201, created.text
    cam_id = created.json()["id"]

    monkeypatch.setattr(
        "app.api.routes.cameras.test_source",
        lambda _cam, db=None: (False, f"Connection failed: rtsp://camop:{pw}@192.168.1.60:554/live password={pw}"),
    )
    test_res = client.post(f"/api/cameras/{cam_id}/test", headers=admin_hdr)
    assert test_res.status_code == 200
    assert pw not in test_res.text
    status_res = client.get(f"/api/cameras/{cam_id}/status", headers=admin_hdr)
    assert status_res.status_code == 200
    assert pw not in status_res.text
    assert "***" in (status_res.json().get("last_error") or "")

    # 4. MonitoringService._update_camera_status redacts secrets before writing Camera.last_error
    gen, db = _db_session(client)
    try:
        from app.services.cameras.worker import CameraWorker

        dummy_pipe = CameraPipeline(
            camera_id=cam_id,
            camera_name="Leak Test Cam",
            source=src,
            worker=CameraWorker(src),
            extra_secrets=("camop", pw),
        )
        # Patch SessionLocal inside monitoring/manager to our isolated test DB session
        from contextlib import contextmanager

        @contextmanager
        def _fake_session_local():
            yield db

        monkeypatch.setattr("app.services.monitoring.manager.SessionLocal", _fake_session_local)
        MonitoringService._update_camera_status(
            dummy_pipe,
            "error",
            f"Capture error on rtsp://camop:{pw}@192.168.1.60:554/live ({pw})",
        )
        cam_row = db.get(Camera, cam_id)
        assert cam_row is not None
        assert pw not in (cam_row.last_error or "")

        # 5. state_machine.apply_connection_state_transition redacts last_error_message
        fake_conn = CameraConnection(
            camera_inventory_id="fake",
            host="192.168.1.60",
            connection_state="CONFIGURED",
        )
        apply_connection_state_transition(
            fake_conn,
            DeviceConnectionState.AUTH_FAILED,
            error_code=SanitizedErrorCode.AUTHENTICATION_FAILED,
            error_message=f"401 on rtsp://camop:{pw}@192.168.1.60/live",
            force=True,
        )
        assert pw not in (fake_conn.last_error_message or "")

        # 6. bulk_import.py redacts secrets from apply exceptions and invalid script errors
        from app.database.models import User

        admin_orm = db.get(User, admin_user["id"])
        script = (
            "cameras:\n"
            f"  - code: BK13\n"
            f"    name: Bulk Secret Cam\n"
            f"    stream_url: rtsp://camop:{pw}@192.168.50.90:554/ch1\n"
            f"    site_code: BK13SITE\n"
        )
        prev = validate_bulk_camera_import(db, script)
        assert pw not in str(prev)

        def _boom(*a, **kw):
            raise RuntimeError(f"vault failed while applying rtsp://camop:{pw}@192.168.50.90:554/ch1 ({pw})")

        monkeypatch.setattr("app.services.connectivity.bulk_import.upsert_camera_connection", _boom)
        applied = apply_bulk_camera_import(db, admin_orm, script)
        assert applied["summary"]["failed"] == 1
        assert pw not in str(applied)
    finally:
        gen.close()

    # 7. SensitiveQueryRedactionFilter scrubs RTSP credentials & Authorization headers from logs
    rec = logging.LogRecord(
        name="vimas.test",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg="Failed dialing %s with %s",
        args=(f"rtsp://camop:{pw}@192.168.1.60/live", f"Authorization: Digest username=\"camop\", response=\"{pw}\""),
        exc_info=None,
    )
    filt = SensitiveQueryRedactionFilter()
    assert filt.filter(rec) is True
    formatted = rec.getMessage()
    assert pw not in formatted
    assert "camop:" not in formatted
