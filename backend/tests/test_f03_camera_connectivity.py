"""F03 automated tests: credentials, SSRF, RTSP probe & stream lifecycle, ONVIF fixtures, NVR/Profile-G, PTZ & migration."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import threading
import time

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, inspect, select

from app.core.config import settings
from app.database.models import (
    AuditLog,
    CameraConnection,
    CameraInventory,
    DeviceCapabilitySnapshot,
    DeviceCredential,
    EvidenceAsset,
    MediaSource,
    RecorderChannel,
    RecorderDevice,
    RecordingRetrievalTask,
    User,
)
from app.services.connectivity.nvr import (
    RecorderAdapterError,
    recording_retrieval_manager,
    validate_recording_time_range,
)
from app.services.connectivity.onvif import (
    OnvifClient,
    OnvifError,
    discover_onvif_devices,
    parse_ws_discovery_response,
    parse_xml_safe,
)
from app.services.connectivity.ptz import ManualPtzController, PtzControlError
from app.services.connectivity.rtsp import (
    StreamSessionManager,
    compute_backoff_seconds,
    probe_rtsp_stream,
)
from app.services.connectivity.security import (
    ConnectivitySecurityError,
    CredentialVaultUnconfiguredError,
    DeviceSecretPayload,
    build_authenticated_rtsp_uri,
    build_tls_context,
    decrypt_device_secret,
    encrypt_device_secret,
    parse_and_sanitize_rtsp_uri,
    redact_secrets,
    validate_device_host,
    validate_discovery_scope,
    validate_onvif_service_url,
    verify_peer_cert_fingerprint,
)
from app.services.connectivity.state_machine import (
    DeviceConnectionState,
    SanitizedErrorCode,
    apply_connection_state_transition,
    can_transition,
)
from app.services.connectivity.service import (
    fetch_onvif_profile_stream_uri,
    run_camera_onvif_inspection,
    run_camera_rtsp_test,
    run_explicit_onvif_discovery,
)

PW = "correct-horse-battery"
TEST_VAULT_KEY = "vimas-f03-test-vault-key-32-chars-minimum-0123456789"


# ---------------------------------------------------------------------------
# Recorded / Synthetic ONVIF SOAP & WS-Discovery Fixtures
# ---------------------------------------------------------------------------

WS_DISCOVERY_MATCH_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope"
            xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing"
            xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery"
            xmlns:dn="http://www.onvif.org/ver10/network/wsdl">
  <e:Body>
    <d:ProbeMatches>
      <d:ProbeMatch>
        <w:EndpointReference><w:Address>urn:uuid:11111111-2222-3333-4444-555555555555</w:Address></w:EndpointReference>
        <d:Types>dn:NetworkVideoTransmitter</d:Types>
        <d:Scopes>onvif://www.onvif.org/name/TestVendor onvif://www.onvif.org/hardware/IPC-200T onvif://www.onvif.org/Profile/T</d:Scopes>
        <d:XAddrs>http://192.168.10.50:8080/onvif/device_service http://169.254.169.254/latest/meta-data</d:XAddrs>
      </d:ProbeMatch>
    </d:ProbeMatches>
  </e:Body>
</e:Envelope>"""

ONVIF_DEVICE_INFO_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:tds="http://www.onvif.org/ver10/device/wsdl">
  <s:Body><tds:GetDeviceInformationResponse>
    <tds:Manufacturer>TestVendor</tds:Manufacturer>
    <tds:Model>IPC-200T</tds:Model>
    <tds:FirmwareVersion>V5.7.12</tds:FirmwareVersion>
    <tds:SerialNumber>SN-998877665544</tds:SerialNumber>
    <tds:HardwareId>HW-01</tds:HardwareId>
  </tds:GetDeviceInformationResponse></s:Body>
</s:Envelope>"""

ONVIF_SYSTEM_TIME_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:tds="http://www.onvif.org/ver10/device/wsdl" xmlns:tt="http://www.onvif.org/ver10/schema">
  <s:Body><tds:GetSystemDateAndTimeResponse><tds:SystemDateAndTime>
    <tt:UTCDateTime>
      <tt:Time><tt:Hour>10</tt:Hour><tt:Minute>15</tt:Minute><tt:Second>30</tt:Second></tt:Time>
      <tt:Date><tt:Year>2026</tt:Year><tt:Month>12</tt:Month><tt:Day>14</tt:Day></tt:Date>
    </tt:UTCDateTime>
  </tds:SystemDateAndTime></tds:GetSystemDateAndTimeResponse></s:Body>
</s:Envelope>"""


def _onvif_services_xml(host: str, port: int = 8080, *, include_ptz: bool = True, include_profile_g: bool = True) -> bytes:
    ptz_block = (
        f"<tds:Service><tds:Namespace>http://www.onvif.org/ver20/ptz/wsdl</tds:Namespace>"
        f"<tds:XAddr>http://{host}:{port}/onvif/ptz_service</tds:XAddr></tds:Service>"
        if include_ptz
        else ""
    )
    rec_block = (
        f"<tds:Service><tds:Namespace>http://www.onvif.org/ver10/recording/wsdl</tds:Namespace>"
        f"<tds:XAddr>http://{host}:{port}/onvif/recording_service</tds:XAddr></tds:Service>"
        f"<tds:Service><tds:Namespace>http://www.onvif.org/ver10/search/wsdl</tds:Namespace>"
        f"<tds:XAddr>http://{host}:{port}/onvif/search_service</tds:XAddr></tds:Service>"
        f"<tds:Service><tds:Namespace>http://www.onvif.org/ver10/replay/wsdl</tds:Namespace>"
        f"<tds:XAddr>http://{host}:{port}/onvif/replay_service</tds:XAddr></tds:Service>"
        if include_profile_g
        else ""
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:tds="http://www.onvif.org/ver10/device/wsdl">'
        "<s:Body><tds:GetServicesResponse>"
        f"<tds:Service><tds:Namespace>http://www.onvif.org/ver20/media/wsdl</tds:Namespace>"
        f"<tds:XAddr>http://{host}:{port}/onvif/media2_service</tds:XAddr></tds:Service>"
        f"{ptz_block}{rec_block}"
        f"<tds:Service><tds:Namespace>http://www.onvif.org/ver10/events/wsdl</tds:Namespace>"
        f"<tds:XAddr>http://{host}:{port}/onvif/events_service</tds:XAddr></tds:Service>"
        f"<tds:Service><tds:Namespace>http://www.onvif.org/ver20/analytics/wsdl</tds:Namespace>"
        f"<tds:XAddr>http://{host}:{port}/onvif/analytics_service</tds:XAddr></tds:Service>"
        "</tds:GetServicesResponse></s:Body></s:Envelope>"
    ).encode("utf-8")


ONVIF_PROFILES_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:tr2="http://www.onvif.org/ver20/media/wsdl" xmlns:tt="http://www.onvif.org/ver10/schema">
  <s:Body><tr2:GetProfilesResponse>
    <tr2:Profiles token="prof_main">
      <tr2:Name>MainStream_1080p</tr2:Name>
      <tr2:Configurations>
        <tr2:VideoEncoder><tt:Encoding>H264</tt:Encoding><tt:Resolution><tt:Width>1920</tt:Width><tt:Height>1080</tt:Height></tt:Resolution><tt:RateControl><tt:FrameRateLimit>25</tt:FrameRateLimit><tt:BitrateLimit>4096</tt:BitrateLimit></tt:RateControl></tr2:VideoEncoder>
        <tr2:PTZConfiguration token="ptz_cfg_1"/>
      </tr2:Configurations>
    </tr2:Profiles>
    <tr2:Profiles token="prof_sub">
      <tr2:Name>SubStream_360p</tr2:Name>
      <tr2:Configurations>
        <tr2:VideoEncoder><tt:Encoding>H264</tt:Encoding><tt:Resolution><tt:Width>640</tt:Width><tt:Height>360</tt:Height></tt:Resolution><tt:RateControl><tt:FrameRateLimit>15</tt:FrameRateLimit><tt:BitrateLimit>512</tt:BitrateLimit></tt:RateControl></tr2:VideoEncoder>
      </tr2:Configurations>
    </tr2:Profiles>
  </tr2:GetProfilesResponse></s:Body>
</s:Envelope>"""

ONVIF_PTZ_NODES_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:tptz="http://www.onvif.org/ver20/ptz/wsdl" xmlns:tt="http://www.onvif.org/ver10/schema">
  <s:Body><tptz:GetNodesResponse>
    <tptz:PTZNode token="ptz_node_1">
      <tt:Name>DomePTZ</tt:Name>
      <tt:SupportedPTZSpaces>
        <tt:ContinuousPanTiltVelocitySpace/>
        <tt:ContinuousZoomVelocitySpace/>
        <tt:RelativePanTiltTranslationSpace/>
      </tt:SupportedPTZSpaces>
      <tt:MaximumNumberOfPresets>8</tt:MaximumNumberOfPresets>
    </tptz:PTZNode>
  </tptz:GetNodesResponse></s:Body>
</s:Envelope>"""

ONVIF_PTZ_PRESETS_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:tptz="http://www.onvif.org/ver20/ptz/wsdl" xmlns:tt="http://www.onvif.org/ver10/schema">
  <s:Body><tptz:GetPresetsResponse>
    <tptz:Preset token="preset_gate"><tt:Name>Main Gate</tt:Name></tptz:Preset>
  </tptz:GetPresetsResponse></s:Body>
</s:Envelope>"""

ONVIF_RECORDINGS_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:trc="http://www.onvif.org/ver10/recording/wsdl" xmlns:tt="http://www.onvif.org/ver10/schema">
  <s:Body><trc:GetRecordingsResponse>
    <trc:RecordingItem>
      <tt:RecordingToken>REC_CH01</tt:RecordingToken>
      <tt:Configuration><tt:Source><tt:SourceId>CH01</tt:SourceId><tt:Name>Gate Channel 1</tt:Name></tt:Source></tt:Configuration>
    </trc:RecordingItem>
  </trc:GetRecordingsResponse></s:Body>
</s:Envelope>"""

ONVIF_FIND_REC_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:tse="http://www.onvif.org/ver10/search/wsdl">
  <s:Body><tse:FindRecordingsResponse><tse:SearchToken>SRCH_01</tse:SearchToken></tse:FindRecordingsResponse></s:Body>
</s:Envelope>"""

ONVIF_SEARCH_RES_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:tse="http://www.onvif.org/ver10/search/wsdl" xmlns:tt="http://www.onvif.org/ver10/schema">
  <s:Body><tse:GetRecordingSearchResultsResponse>
    <tse:ResultList>
      <tt:RecordingInformation>
        <tt:RecordingToken>REC_CH01</tt:RecordingToken>
        <tt:EarliestRecording>2026-12-14T08:00:00Z</tt:EarliestRecording>
        <tt:LatestRecording>2026-12-14T08:05:00Z</tt:LatestRecording>
        <tt:Content>Gate Channel 1 H264</tt:Content>
      </tt:RecordingInformation>
    </tse:ResultList>
  </tse:GetRecordingSearchResultsResponse></s:Body>
</s:Envelope>"""


def _mock_onvif_transport(host: str = "192.168.10.50", port: int = 8080, *, include_ptz: bool = True, include_profile_g: bool = True, recorded_calls: list | None = None):
    def transport(url: str, body: bytes, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
        txt = body.decode("utf-8", errors="replace")
        if recorded_calls is not None:
            recorded_calls.append({"url": url, "body": txt})
        if "GetDeviceInformation" in txt:
            return 200, ONVIF_DEVICE_INFO_XML
        if "GetSystemDateAndTime" in txt:
            return 200, ONVIF_SYSTEM_TIME_XML
        if "GetServices" in txt:
            return 200, _onvif_services_xml(host, port, include_ptz=include_ptz, include_profile_g=include_profile_g)
        if "GetCapabilities" in txt:
            return 200, b'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body><GetCapabilitiesResponse/></s:Body></s:Envelope>'
        if "GetProfiles" in txt:
            return 200, ONVIF_PROFILES_XML
        if "GetStreamUri" in txt:
            # Intentionally include embedded credentials in device response to test stripping!
            return (
                200,
                f'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body>'
                f'<GetStreamUriResponse><Uri>rtsp://camadmin:supersecret@{host}:554/Streaming/Channels/101</Uri></GetStreamUriResponse>'
                f'</s:Body></s:Envelope>'.encode("utf-8"),
            )
        if "GetNodes" in txt:
            return 200, ONVIF_PTZ_NODES_XML
        if "GetPresets" in txt:
            return 200, ONVIF_PTZ_PRESETS_XML
        if "ContinuousMove" in txt or "RelativeMove" in txt or "GotoPreset" in txt or ":Stop" in txt:
            return 200, b'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body><Ok/></s:Body></s:Envelope>'
        if "GetRecordings" in txt:
            return 200, ONVIF_RECORDINGS_XML
        if "FindRecordings" in txt:
            return 200, ONVIF_FIND_REC_XML
        if "GetRecordingSearchResults" in txt:
            return 200, ONVIF_SEARCH_RES_XML
        if "GetReplayUri" in txt:
            return (
                200,
                f'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body>'
                f'<GetReplayUriResponse><Uri>rtsp://nvruser:nvrpass@{host}:554/playback/REC_CH01</Uri></GetReplayUriResponse>'
                f'</s:Body></s:Envelope>'.encode("utf-8"),
            )
        return 500, b'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body><s:Fault><s:Reason><s:Text>ActionNotSupported</s:Text></s:Reason></s:Fault></s:Body></s:Envelope>'

    return transport


def _admin(client) -> dict[str, str]:
    res = client.post("/api/auth/register", json={"name": "Admin", "email": "f03-admin@example.com", "password": PW})
    assert res.status_code == 201, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _user(client, admin: dict, role: str, email: str) -> dict[str, str]:
    created = client.post(
        "/api/security/users",
        headers=admin,
        json={"name": role, "email": email, "password": PW, "role": role},
    )
    assert created.status_code == 201, created.text
    tok = client.post("/api/auth/login", json={"email": email, "password": PW}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


def _seed_site_and_camera(client, headers, site_code="F03-HQ", cam_code="CAM-01"):
    s = client.post(
        "/api/sites",
        headers=headers,
        json={"name": f"Site {site_code}", "code": site_code, "site_type": "WAREHOUSE", "timezone": "UTC"},
    )
    assert s.status_code == 201, s.text
    site = s.json()
    c = client.post(
        "/api/camera-inventory",
        headers=headers,
        json={"site_id": site["id"], "code": cam_code, "name": f"Camera {cam_code}", "camera_type": "PTZ"},
    )
    assert c.status_code == 201, c.text
    return site, c.json()


# ---------------------------------------------------------------------------
# 1. Credential Security, Redaction, SSRF, TLS Pinning & State Machine
# ---------------------------------------------------------------------------


def test_f03_credential_vault_redaction_ssrf_and_state_machine(monkeypatch):
    # Unconfigured default placeholder key MUST fail safely (no insecure fallback!)
    monkeypatch.setattr(settings, "device_credential_key", None)
    monkeypatch.setattr(settings, "app_secret", "change-me-before-deployment")
    with pytest.raises(CredentialVaultUnconfiguredError) as exc_info:
        encrypt_device_secret("camuser", "s3cr3tPass!")
    assert exc_info.value.code == SanitizedErrorCode.CREDENTIAL_ENCRYPTION_UNCONFIGURED

    # Strong configured key encrypts & decrypts with AES-256-GCM + per-record random HKDF salt (v2)
    monkeypatch.setattr(settings, "device_credential_key", TEST_VAULT_KEY)
    blob = encrypt_device_secret("camuser", "s3cr3tPass!")
    assert blob.scheme == "aes256gcm-hkdf-v2"
    assert blob.salt_b64
    assert "s3cr3tPass!" not in blob.ciphertext_b64
    decrypted = decrypt_device_secret(
        blob.nonce_b64,
        blob.ciphertext_b64,
        salt_b64=blob.salt_b64,
        scheme=blob.scheme,
    )
    assert decrypted == DeviceSecretPayload(username="camuser", password="s3cr3tPass!")

    # Secret redaction across RTSP URLs, query params, Authorization headers, and WS-Security XML
    raw_msg = (
        "Failed rtsp://camuser:s3cr3tPass!@192.168.1.20:554/stream?token=abcd1234 "
        "<wsse:Password>s3cr3tPass!</wsse:Password> Authorization: Bearer myjwt999"
    )
    redacted = redact_secrets(raw_msg, ("s3cr3tPass!",))
    assert "s3cr3tPass!" not in redacted
    assert "abcd1234" not in redacted
    assert "myjwt999" not in redacted

    # RTSP URI parser rejects embedded credentials & SSRF targets
    with pytest.raises(ConnectivitySecurityError):
        parse_and_sanitize_rtsp_uri("rtsp://admin:pass@192.168.1.20:554/ch1")
    with pytest.raises(ConnectivitySecurityError):
        validate_device_host("169.254.169.254")  # cloud metadata SSRF
    with pytest.raises(ConnectivitySecurityError):
        validate_device_host("127.0.0.1", allow_loopback=False)
    # SEC-004: a caller-supplied allow_loopback=True can no longer override the global setting.
    with pytest.raises(ConnectivitySecurityError):
        validate_device_host("127.0.0.1", allow_loopback=True)
    from unittest import mock
    with mock.patch.object(settings, "allow_loopback_test_sources", True):
        assert validate_device_host("127.0.0.1", allow_loopback=True) == ("127.0.0.1", True)
    with pytest.raises(ConnectivitySecurityError):
        validate_onvif_service_url("http://192.168.1.99/onvif/media", expected_host="192.168.1.20")

    # Discovery scope rejects broad LAN / public CIDRs
    assert validate_discovery_scope("multicast") == ("multicast", None)
    assert validate_discovery_scope("192.168.10.0/24") == ("subnet", "192.168.10.0/24")
    with pytest.raises(ConnectivitySecurityError):
        validate_discovery_scope("10.0.0.0/8")
    with pytest.raises(ConnectivitySecurityError):
        validate_discovery_scope("8.8.8.0/24")

    # TLS pinning: disabling verify without explicit fingerprint is rejected
    with pytest.raises(ConnectivitySecurityError):
        build_tls_context(tls_verify=False, trusted_cert_sha256=None)
    fp = "a" * 64
    ctx = build_tls_context(tls_verify=False, trusted_cert_sha256=fp)
    assert ctx is not None
    with pytest.raises(ConnectivitySecurityError):
        verify_peer_cert_fingerprint(b"fake-cert-der", fp)

    # State machine transitions & monotonic guard against stale health checks
    assert can_transition(DeviceConnectionState.CONFIGURED, DeviceConnectionState.ONLINE)
    assert not can_transition(DeviceConnectionState.DISABLED, DeviceConnectionState.ONLINE)

    class _DummyConn:
        connection_state = DeviceConnectionState.ONLINE.value
        state_updated_at = datetime(2026, 12, 14, 10, 0, 10, tzinfo=timezone.utc)
        last_attempt_at = None
        last_success_at = None
        last_seen_at = None
        last_error_code = None
        last_error_message = None
        last_latency_ms = None

    rec = _DummyConn()
    stale = apply_connection_state_transition(
        rec,
        DeviceConnectionState.OFFLINE,
        observed_at=datetime(2026, 12, 14, 10, 0, 5, tzinfo=timezone.utc),
    )
    assert stale is False
    assert rec.connection_state == DeviceConnectionState.ONLINE.value


# ---------------------------------------------------------------------------
# 2. RTSP Probing, Backoff, StreamSessionManager Ref-Counting & Idle Cleanup
# ---------------------------------------------------------------------------


def test_f03_rtsp_probe_and_stream_session_lifecycle(monkeypatch):
    monkeypatch.setattr(settings, "allow_loopback_test_sources", True)

    # Mock FFprobe returning H.264 1920x1080 rational time_base
    ffprobe_json = json.dumps(
        {
            "streams": [
                {
                    "codec_type": "video",
                    "codec_name": "h264",
                    "width": 1920,
                    "height": 1080,
                    "r_frame_rate": "25/1",
                    "avg_frame_rate": "25/1",
                    "time_base": "1/90000",
                    "start_pts": 9000,
                    "pix_fmt": "yuv420p",
                },
                {"codec_type": "audio", "codec_name": "aac"},
            ]
        }
    )

    def ok_runner(cmd, **kwargs):
        joined = " ".join(str(part) for part in cmd)
        assert "topsecret" not in joined
        assert "camuser" not in joined
        assert cmd[-1].startswith("rtsp://127.0.0.1:")
        return subprocess.CompletedProcess(cmd, 0, stdout=ffprobe_json, stderr="")

    res = probe_rtsp_stream(
        scheme="rtsp",
        host="192.168.10.20",
        port=554,
        path="/stream1",
        credentials=DeviceSecretPayload("camuser", "topsecret"),
        transport="tcp",
        runner=ok_runner,
    )
    assert res.success is True
    assert res.connection_state == DeviceConnectionState.ONLINE
    assert res.video_codec == "h264"
    assert res.width == 1920 and res.height == 1080
    assert res.time_base_num == 1 and res.time_base_den == 90000
    assert res.start_pts == 9000
    assert "topsecret" not in res.sanitized_uri

    # Auth failure classified truthfully with secrets redacted
    def auth_fail_runner(cmd, **kwargs):
        return subprocess.CompletedProcess(
            cmd,
            1,
            stdout="",
            stderr="rtsp://camuser:topsecret@192.168.10.20:554/stream1: Server returned 401 Unauthorized",
        )

    fail = probe_rtsp_stream(
        scheme="rtsp",
        host="192.168.10.20",
        port=554,
        path="/stream1",
        credentials=DeviceSecretPayload("camuser", "topsecret"),
        transport="auto",
        runner=auth_fail_runner,
    )
    assert fail.success is False
    assert fail.connection_state == DeviceConnectionState.AUTH_FAILED
    assert fail.error_code == SanitizedErrorCode.AUTHENTICATION_FAILED
    assert "topsecret" not in (fail.error_message or "")

    # Capped exponential backoff
    assert 0.8 <= compute_backoff_seconds(1, rng=lambda: 0.5) <= 1.2
    assert compute_backoff_seconds(10, max_seconds=15.0, rng=lambda: 0.5) == 15.0

    # Managed StreamSessionManager: shared session, ref-counting, stream cap, and cleanup
    created_producers = 0

    def fake_producer(session, auth_uri, extra_secrets):
        nonlocal created_producers
        created_producers += 1
        fake_jpeg = b"\xff\xd8FAKEJPEG\xff\xd9"
        while not session.stop_event.is_set():
            yield fake_jpeg
            time.sleep(0.02)

    mgr = StreamSessionManager(max_active_streams=1, idle_timeout_seconds=0.1, producer_factory=fake_producer)
    s1 = mgr.start_or_attach(
        camera_inventory_id="cam-1",
        profile_name="substream",
        scheme="rtsp",
        host="192.168.10.20",
        port=554,
        path="/sub",
    )
    # Second attach reuses same session (no duplicate connection!)
    s2 = mgr.start_or_attach(
        camera_inventory_id="cam-1",
        profile_name="substream",
        scheme="rtsp",
        host="192.168.10.20",
        port=554,
        path="/sub",
    )
    assert s1["session_key"] == s2["session_key"]
    assert mgr.active_count() == 1

    # Stream cap enforced on second camera
    with pytest.raises(RuntimeError, match="STREAM_LIMIT_REACHED"):
        mgr.start_or_attach(
            camera_inventory_id="cam-2",
            profile_name="substream",
            scheme="rtsp",
            host="192.168.10.21",
            port=554,
            path="/sub",
        )

    # Consume MJPEG frames and verify ref-counting + clean stop
    chunks = list(mgr.iter_mjpeg("cam-1", "substream", max_frames=2, wait_timeout_seconds=1.0))
    assert len(chunks) == 2
    assert b"Content-Type: image/jpeg" in chunks[0]
    assert mgr.get_status("cam-1", "substream")["consumer_count"] == 0
    assert mgr.stop_all() == 1
    assert mgr.active_count() == 0
    assert created_producers == 1


# ---------------------------------------------------------------------------
# 3. ONVIF Discovery, Positive/Negative SOAP Fixtures, PTZ & NVR/F02 End-to-End
# ---------------------------------------------------------------------------


def test_f03_onvif_discovery_inspection_ptz_and_nvr_f02_end_to_end(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "device_credential_key", TEST_VAULT_KEY)
    monkeypatch.setattr(settings, "storage_dir", tmp_path / "storage")
    monkeypatch.setattr(settings, "onvif_discovery_min_interval_seconds", 0.0)
    monkeypatch.setattr(settings, "ptz_min_command_interval_ms", 10)

    admin_h = _admin(client)
    viewer_h = _user(client, admin_h, "viewer", "f03-viewer@example.com")
    site_a, cam_a = _seed_site_and_camera(client, admin_h, "SITE-A", "CAM-A1")
    site_b, cam_b = _seed_site_and_camera(client, admin_h, "SITE-B", "CAM-B1")

    # XXE rejection test
    with pytest.raises(OnvifError) as xxe_err:
        parse_xml_safe(b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><a/>')
    assert xxe_err.value.code == SanitizedErrorCode.MALFORMED_DEVICE_RESPONSE

    # WS-Discovery filters out SSRF 169.254.169.254 XAddr and deduplicates repeated responses
    obs = parse_ws_discovery_response(WS_DISCOVERY_MATCH_XML)
    assert len(obs) == 1
    assert obs[0].host == "192.168.10.50"
    assert all("169.254" not in x for x in obs[0].xaddrs)

    # Access session through override for service-level fixture injection
    from app.database.session import get_db
    from app.main import app

    db_gen = app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        admin_user = db.scalar(select(User).where(User.email == "f03-admin@example.com"))
        assert admin_user is not None

        # Explicit user-triggered discovery (persists DISCOVERED, never auto-creates active cameras)
        disc_res = run_explicit_onvif_discovery(
            db,
            interface_or_subnet="multicast",
            timeout_seconds=1.0,
            user=admin_user,
            enforce_rate_limit=False,
            datagram_exchange=lambda probe, kind, val, t: [WS_DISCOVERY_MATCH_XML, WS_DISCOVERY_MATCH_XML],
        )
        assert disc_res["discovered_count"] == 1
        disc_id = disc_res["devices"][0]["id"]
        assert disc_res["devices"][0]["status"] == "DISCOVERED"

        # Map discovered device explicitly to cam_a via API
        map_res = client.post(
            f"/api/connectivity/discovery/devices/{disc_id}/map",
            headers=admin_h,
            json={"camera_inventory_id": cam_a["id"]},
        )
        assert map_res.status_code == 200, map_res.text
        assert map_res.json()["connection"]["host"] == "192.168.10.50"

        # Configure credentials + sync runtime camera; verify secrets NEVER leak in response
        cfg_res = client.put(
            f"/api/connectivity/cameras/{cam_a['id']}",
            headers=admin_h,
            json={
                "protocol_mode": "ONVIF",
                "host": "192.168.10.50",
                "rtsp_port": 554,
                "rtsp_path": "/Streaming/Channels/101",
                "substream_path": "/Streaming/Channels/102",
                "onvif_port": 8080,
                "username": "camadmin",
                "password": "UltraSecretCamPassword!",
                "sync_runtime_camera": True,
            },
        )
        assert cfg_res.status_code == 200, cfg_res.text
        body_text = cfg_res.text
        assert "UltraSecretCamPassword!" not in body_text
        assert cfg_res.json()["credentials"]["configured"] is True
        assert cfg_res.json()["credentials"]["has_password"] is True
        assert cfg_res.json()["runtime_camera"]["id"] is not None

        # Viewer is read-only (403 on mutations and PTZ)
        assert (
            client.put(
                f"/api/connectivity/cameras/{cam_a['id']}",
                headers=viewer_h,
                json={"host": "192.168.10.50"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/connectivity/cameras/{cam_a['id']}/ptz",
                headers=viewer_h,
                json={"action": "stop"},
            ).status_code
            == 403
        )

        # ONVIF Inspection with recorded SOAP fixtures
        soap_calls: list[dict] = []
        transport = _mock_onvif_transport("192.168.10.50", 8080, include_ptz=True, recorded_calls=soap_calls)
        snap = run_camera_onvif_inspection(db, camera_inventory_id=cam_a["id"], user=admin_user, transport_fn=transport)
        assert snap["manufacturer"] == "TestVendor"
        assert snap["device_model"] == "IPC-200T"
        assert snap["serial_masked"].endswith("5544")
        assert "99887766" not in snap["serial_masked"]
        assert snap["conformance_verified_profiles"] == []  # Never fabricated from self-reported strings!
        assert any("Profile T" in p for p in snap["advertised_profiles"])
        assert len(snap["media_profiles"]) == 2
        assert snap["ptz_capabilities"]["supported"] is True
        assert snap["ptz_capabilities"]["presets"][0]["token"] == "preset_gate"

        # Fetch ONVIF RTSP URI internally: strips embedded creds from device response!
        uri_info = fetch_onvif_profile_stream_uri(
            db,
            camera_inventory_id=cam_a["id"],
            profile_token="prof_main",
            slot="main",
            user=admin_user,
            transport_fn=transport,
        )
        assert "supersecret" not in uri_info["sanitized_uri"]
        assert uri_info["sanitized_uri"] == "rtsp://192.168.10.50:554/Streaming/Channels/101"

        # Capability-gated manual PTZ: allowed on PTZ-capable cam_a, blocked on non-PTZ cam_b
        ptz_ctrl = ManualPtzController()
        ptz_res = ptz_ctrl.execute_command(
            db,
            camera_inventory_id=cam_a["id"],
            user=admin_user,
            action="continuous_move",
            pan=0.5,
            tilt=-0.25,
            zoom=0.2,
            duration_seconds=0.2,
            transport_fn=transport,
        )
        assert ptz_res.ok is True and ptz_res.auto_stop_scheduled is True and ptz_res.auto_stop_issued is False
        stop_res = ptz_ctrl.execute_command(
            db,
            camera_inventory_id=cam_a["id"],
            user=admin_user,
            action="stop",
            transport_fn=transport,
        )
        assert stop_res.ok is True
        # Preset requires explicit confirm_preset=True
        with pytest.raises(PtzControlError):
            ptz_ctrl.execute_command(
                db,
                camera_inventory_id=cam_a["id"],
                user=admin_user,
                action="goto_preset",
                preset_token="preset_gate",
                confirm_preset=False,
                transport_fn=transport,
            )
        # Immediate follow-up movement is rate-limited (429), whereas Stop is NEVER throttled
        with pytest.raises(PtzControlError) as throttle_err:
            ptz_ctrl.execute_command(
                db,
                camera_inventory_id=cam_a["id"],
                user=admin_user,
                action="goto_preset",
                preset_token="preset_gate",
                confirm_preset=True,
                transport_fn=transport,
            )
        assert throttle_err.value.code == SanitizedErrorCode.RATE_LIMITED
        time.sleep(0.06)
        preset_ok = ptz_ctrl.execute_command(
            db,
            camera_inventory_id=cam_a["id"],
            user=admin_user,
            action="goto_preset",
            preset_token="preset_gate",
            confirm_preset=True,
            transport_fn=transport,
        )
        assert preset_ok.ok is True

        # Non-PTZ camera (cam_b) must be blocked with PTZ_UNSUPPORTED
        client.put(
            f"/api/connectivity/cameras/{cam_b['id']}",
            headers=admin_h,
            json={"protocol_mode": "ONVIF", "host": "192.168.10.51", "onvif_port": 8080},
        )
        run_camera_onvif_inspection(
            db,
            camera_inventory_id=cam_b["id"],
            user=admin_user,
            transport_fn=_mock_onvif_transport("192.168.10.51", 8080, include_ptz=False),
        )
        with pytest.raises(PtzControlError) as ptz_err:
            ptz_ctrl.execute_command(
                db,
                camera_inventory_id=cam_b["id"],
                user=admin_user,
                action="continuous_move",
                pan=0.5,
                transport_fn=_mock_onvif_transport("192.168.10.51", 8080, include_ptz=False),
            )
        assert ptz_err.value.code == SanitizedErrorCode.PTZ_UNSUPPORTED

        # Negative ONVIF fixture: 401 auth failure
        def auth_401(url, body, headers, timeout):
            return 401, b"Unauthorized"

        with pytest.raises(OnvifError) as auth_err:
            OnvifClient(host="192.168.10.52", port=80, transport_fn=auth_401).get_device_information()
        assert auth_err.value.code == SanitizedErrorCode.AUTHENTICATION_FAILED

        # NVR/DVR Recorder registration, cross-site channel guard, Profile G retrieval & F02 registration
        rec_res = client.post(
            "/api/connectivity/recorders",
            headers=admin_h,
            json={
                "site_id": site_a["id"],
                "code": "NVR-01",
                "name": "Warehouse NVR 1",
                "host": "192.168.10.50",
                "onvif_port": 8080,
                "protocol_mode": "ONVIF_PROFILE_G",
                "username": "nvradmin",
                "password": "NvrSecretPassword!",
            },
        )
        assert rec_res.status_code == 201, rec_res.text
        assert "NvrSecretPassword!" not in rec_res.text
        rec_id = rec_res.json()["id"]

        ch_res = client.post(
            f"/api/connectivity/recorders/{rec_id}/channels",
            headers=admin_h,
            json={
                "channel_number": 1,
                "channel_id": "CH01",
                "name": "Gate Channel 1",
                "recording_token": "REC_CH01",
                "recording_support": "SUPPORTED",
            },
        )
        assert ch_res.status_code == 201, ch_res.text
        ch_id = ch_res.json()["id"]

        # Cross-site mapping (cam_b in SITE-B -> recorder in SITE-A) MUST fail with 400
        cross_res = client.post(
            f"/api/connectivity/recorders/{rec_id}/channels/{ch_id}/map",
            headers=admin_h,
            json={"camera_inventory_id": cam_b["id"]},
        )
        assert cross_res.status_code == 400

        # Same-site mapping (cam_a in SITE-A) succeeds
        same_res = client.post(
            f"/api/connectivity/recorders/{rec_id}/channels/{ch_id}/map",
            headers=admin_h,
            json={"camera_inventory_id": cam_a["id"]},
        )
        assert same_res.status_code == 200
        assert same_res.json()["camera_inventory_id"] == cam_a["id"]

        # Time-range timezone validation
        start_utc, end_utc, tz_name, dur_s = validate_recording_time_range(
            datetime(2026, 12, 14, 11, 0, 0),
            datetime(2026, 12, 14, 11, 2, 0),
            "Africa/Nairobi",
        )
        assert start_utc.hour == 8 and dur_s == 120.0 and tz_name == "Africa/Nairobi"
        with pytest.raises(RecorderAdapterError):
            validate_recording_time_range(
                datetime(2026, 12, 14, 11, 0, 0),
                datetime(2026, 12, 14, 11, 2, 0),
                "Mars/Phobos",
            )

        # Execute bounded retrieval task and verify F02 MediaSource(NVR_RECORDING) + EvidenceAsset(ORIGINAL_VIDEO)
        task = RecordingRetrievalTask(
            recorder_id=rec_id,
            recorder_channel_id=ch_id,
            camera_inventory_id=cam_a["id"],
            recording_token="REC_CH01",
            start_time_utc=start_utc,
            end_time_utc=end_utc,
            timezone_name="Africa/Nairobi",
            state="queued",
            created_by_id=admin_user.id,
        )
        db.add(task)
        db.commit()

        def fake_downloader(stream_uri: str, part_path: Path, duration_s: float, cancel_ev: threading.Event):
            # SEC-013: credentials must NEVER appear in the URI passed to ffmpeg/downloader; injected via loopback proxy.
            assert "NvrSecretPassword" not in stream_uri
            assert "NvrSecretPassword%21" not in stream_uri
            assert stream_uri.startswith("rtsp://127.0.0.1:")
            part_path.write_bytes(b"FAKE-MP4-NVR-RECORDING-CONTENT-1234567890")

        done_task = recording_retrieval_manager.execute_task(
            db,
            task,
            transport_fn=transport,
            downloader_fn=fake_downloader,
        )
        assert done_task.state == "completed", (done_task.error_code, done_task.error_message)
        assert done_task.sha256 is not None and len(done_task.sha256) == 64
        assert done_task.media_source_id is not None
        assert done_task.evidence_asset_id is not None

        ms = db.get(MediaSource, done_task.media_source_id)
        ea = db.get(EvidenceAsset, done_task.evidence_asset_id)
        assert ms is not None and ms.source_type == "NVR_RECORDING"
        assert ms.site_id == site_a["id"] and ms.camera_inventory_id == cam_a["id"]
        assert ea is not None and ea.asset_type == "ORIGINAL_VIDEO" and ea.sha256 == done_task.sha256

        # Cancellation cleans up partial temp file
        cancel_task = RecordingRetrievalTask(
            recorder_id=rec_id,
            recorder_channel_id=ch_id,
            camera_inventory_id=cam_a["id"],
            recording_token="REC_CH01",
            start_time_utc=start_utc,
            end_time_utc=end_utc,
            timezone_name="UTC",
            state="queued",
            created_by_id=admin_user.id,
        )
        db.add(cancel_task)
        db.commit()
        pre_cancel = threading.Event()
        pre_cancel.set()
        cancelled = recording_retrieval_manager.execute_task(
            db, cancel_task, transport_fn=transport, downloader_fn=fake_downloader, cancel_event=pre_cancel
        )
        assert cancelled.state == "cancelled"
        assert not (settings.storage_dir / "recordings" / rec_id / f"{cancel_task.id}.mp4.part").exists()

        # RTSP-only recorder reports RECORDING_RETRIEVAL_UNSUPPORTED honestly
        rtsp_rec = client.post(
            "/api/connectivity/recorders",
            headers=admin_h,
            json={
                "site_id": site_a["id"],
                "code": "NVR-RTSP",
                "name": "RTSP Only Recorder",
                "host": "192.168.10.60",
                "protocol_mode": "RTSP_CHANNELS_ONLY",
                "vendor_adapter": "rtsp_channels_only",
            },
        )
        assert rtsp_rec.status_code == 201
        search_fail = client.post(
            f"/api/connectivity/recorders/{rtsp_rec.json()['id']}/recordings/search",
            headers=admin_h,
            json={"start_time": "2026-12-14T08:00:00Z", "end_time": "2026-12-14T08:05:00Z"},
        )
        assert search_fail.status_code == 501
        assert search_fail.json()["detail"]["error_code"] == "RECORDING_RETRIEVAL_UNSUPPORTED"

        # Audit logs recorded metadata only — never plaintext passwords
        audits = db.scalars(select(AuditLog)).all()
        assert any(a.action == "connectivity.ptz.continuous_move" for a in audits)
        assert any(a.action == "connectivity.camera.configure" for a in audits)
        all_audit_text = json.dumps([a.details for a in audits])
        assert "UltraSecretCamPassword!" not in all_audit_text
        assert "NvrSecretPassword!" not in all_audit_text
    finally:
        try:
            next(db_gen)
        except StopIteration:
            pass


# ---------------------------------------------------------------------------
# 4. Reversible Alembic Migration 0008 Check (Isolated SQLite DB)
# ---------------------------------------------------------------------------


def test_f03_migration_upgrade_downgrade_isolated_db(tmp_path, monkeypatch):
    db_file = tmp_path / "alembic_f03.sqlite3"
    db_url = f"sqlite:///{db_file}"
    monkeypatch.setattr(settings, "database_url", db_url)

    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "head")
    eng = create_engine(db_url)
    tables_up = set(inspect(eng).get_table_names())
    expected_f03 = {
        "device_credentials",
        "camera_connections",
        "recorder_devices",
        "recorder_channels",
        "device_capability_snapshots",
        "discovered_devices",
        "recording_retrieval_tasks",
    }
    assert expected_f03.issubset(tables_up)
    eng.dispose()

    # Reversible downgrade back to F02 head b72e4d918c3a
    command.downgrade(cfg, "b72e4d918c3a")
    eng = create_engine(db_url)
    tables_down = set(inspect(eng).get_table_names())
    assert expected_f03.isdisjoint(tables_down)
    assert {"sites", "camera_inventory", "media_sources", "detections", "events"}.issubset(tables_down)
    eng.dispose()

    # Re-upgrade cleanly to head
    command.upgrade(cfg, "head")
    eng = create_engine(db_url)
    assert expected_f03.issubset(set(inspect(eng).get_table_names()))
    eng.dispose()


# ---------------------------------------------------------------------------
# 5. Live Loopback HTTP ONVIF Wire Test + Real FFmpeg/FFprobe Pipeline Test
# ---------------------------------------------------------------------------


def test_f03_loopback_http_onvif_and_real_ffmpeg_jpeg_extraction(tmp_path, monkeypatch):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import shutil
    from app.services.connectivity.rtsp import extract_jpeg_frames_from_stream
    from app.services.observations.timestamps import extract_stream_pts_timeline

    monkeypatch.setattr(settings, "allow_loopback_test_sources", True)

    # 1. Real TCP/HTTP loopback ONVIF SOAP server on ephemeral port
    seen_auth_headers: list[bool] = []
    server_port_holder: list[int] = []

    class _MockOnvifHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            if b"UsernameToken" in body and b"PasswordDigest" in body:
                seen_auth_headers.append(True)
            handler_fn = _mock_onvif_transport("127.0.0.1", server_port_holder[0], include_ptz=True)
            status, resp_bytes = handler_fn(self.path, body, {}, 5.0)
            self.send_response(status)
            self.send_header("Content-Type", "application/soap+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(resp_bytes)))
            self.end_headers()
            self.wfile.write(resp_bytes)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _MockOnvifHandler)
    server_port_holder.append(httpd.server_address[1])
    srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    srv_thread.start()
    try:
        client = OnvifClient(
            host="127.0.0.1",
            port=server_port_holder[0],
            credentials=DeviceSecretPayload("wireuser", "wirepass"),
            allow_loopback=True,
        )
        info = client.inspect_device()
        assert info["manufacturer"] == "TestVendor"
        assert info["device_model"] == "IPC-200T"
        assert info["ptz_capabilities"]["supported"] is True
        assert len(info["media_profiles"]) == 2
        assert any(seen_auth_headers)
    finally:
        httpd.shutdown()
        httpd.server_close()

    # 2. Real FFmpeg 9.0.3 H.264 generation -> real FFprobe PTS -> real JPEG pipe extraction
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        pytest.skip("ffmpeg not available")

    sample_mp4 = tmp_path / "loopback_test_source.mp4"
    gen = subprocess.run(
        [
            ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=1:size=320x240:rate=5",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-y",
            str(sample_mp4),
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    assert gen.returncode == 0 and sample_mp4.is_file()

    pts = extract_stream_pts_timeline(sample_mp4)
    assert pts is not None
    assert pts["quality"] == "EXACT_PTS"
    assert pts["time_base_den"] and pts["time_base_den"] > 0

    proc = subprocess.Popen(
        [
            ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(sample_mp4),
            "-f",
            "image2pipe",
            "-vcodec",
            "mjpeg",
            "-q:v",
            "6",
            "pipe:1",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    stop_ev = threading.Event()
    try:
        assert proc.stdout is not None
        frames = list(extract_jpeg_frames_from_stream(proc.stdout, stop_ev))
        assert len(frames) >= 3
        assert frames[0].startswith(b"\xff\xd8") and frames[0].endswith(b"\xff\xd9")
    finally:
        stop_ev.set()
        proc.wait(timeout=5)
        assert proc.poll() is not None

