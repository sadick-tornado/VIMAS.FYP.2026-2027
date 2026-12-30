"""Regression tests for VIMAS-AUD-FNC-007 (F03 Camera & Recorder Connectivity Hardening).

Verifies:
1. ONVIF Profile G FindRecordings always sends <tse:Scope>, filters/clamps segments to
   [start_time_utc, end_time_utc], and always calls <tse:EndSearch> in finally (both on
   success and on error); FindEvents sends <tse:StartPoint>/<tse:EndPoint> + <tse:EndSearch>;
   WS-Security auto-compensates for drifted device RTC clocks.
2. ONVIF Profile G Replay proxy injects Require: onvif-replay, exact Range: clock=...,
   and Rate-Control: no on RTSP PLAY over real TCP loopback; FFmpeg downloader enforces
   -protocol_whitelist, -rw_timeout, -timeout, -fs, and wall-clock timeout; real FFmpeg
   clip populates MediaSource video_codec/nominal_fps/width/height via extract_stream_pts_timeline;
   managed ThreadPoolExecutor + startup recover_interrupted_tasks cleans stranded DB rows & .part files.
3. RTSP StreamSessionManager auto-reaps unattached /stream/start sessions (zero leaked slots),
   clears latest_jpeg on disconnect/error, restarts cleanly on credential/host/path change,
   and streams asynchronously via aiter_mjpeg() with instant revocation.
4. ManualPtzController serializes per-camera commands with a mutex, surfaces real auto-stop
   outcomes & logs errors (never silent), and executes stop_all_active_moves() on FastAPI
   lifespan shutdown.
5. Zero force=True state-machine bypasses remain in F03 connectivity routes/services.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import logging
from pathlib import Path
import shutil
import socket
import subprocess
import threading
import time
import xml.etree.ElementTree as ET

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.database.models import (
    CameraConnection,
    CameraInventory,
    DeviceCapabilitySnapshot,
    MediaSource,
    RecorderChannel,
    RecorderDevice,
    RecordingRetrievalTask,
    User,
)
from app.database.session import get_db
from app.services.connectivity.nvr import (
    RecordingRetrievalManager,
    RecorderAdapterError,
    format_onvif_replay_range,
)
from app.services.connectivity.onvif import (
    OnvifClient,
    OnvifError,
    build_wsse_header,
)
from app.services.connectivity.ptz import ManualPtzController, manual_ptz_controller
from app.services.connectivity.rtsp import StreamSessionManager
from app.services.connectivity.rtsp_proxy import LoopbackRtspAuthProxy
from app.services.connectivity.security import DeviceSecretPayload
from app.services.connectivity.state_machine import SanitizedErrorCode

ADMIN_PW = "Fnc007Admin!Pass#2026"
TEST_VAULT_KEY = "vimas-fnc007-test-vault-key-32-chars-minimum-0123456789"


def _login_admin(client) -> dict[str, str]:
    reg = client.post(
        "/api/auth/register",
        json={
            "name": "FNC007 Admin",
            "email": "fnc007-admin@example.com",
            "password": ADMIN_PW,
            "role": "admin",
        },
    )
    assert reg.status_code in (200, 201), reg.text
    return {"Authorization": f"Bearer {reg.json()['access_token']}"}


def test_onvif_profile_g_scope_time_filter_endsearch_find_events_and_clock_skew():
    calls: list[str] = []

    def search_transport(url: str, body: bytes, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
        txt = body.decode("utf-8", errors="replace")
        calls.append(txt)
        if "FindRecordings" in txt:
            return (
                200,
                b'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
                b'xmlns:tse="http://www.onvif.org/ver10/search/wsdl">'
                b"<s:Body><tse:FindRecordingsResponse><tse:SearchToken>TOK-42</tse:SearchToken>"
                b"</tse:FindRecordingsResponse></s:Body></s:Envelope>",
            )
        if "GetRecordingSearchResults" in txt:
            return (
                200,
                b'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
                b'xmlns:tse="http://www.onvif.org/ver10/search/wsdl" '
                b'xmlns:tt="http://www.onvif.org/ver10/schema">'
                b"<s:Body><tse:GetRecordingSearchResultsResponse><tse:ResultList>"
                b"<tt:SearchState>Completed</tt:SearchState>"
                b"<tt:RecordingInformation>"
                b"<tt:RecordingToken>REC_IN_WINDOW</tt:RecordingToken>"
                b"<tt:EarliestRecording>2026-12-14T08:00:00Z</tt:EarliestRecording>"
                b"<tt:LatestRecording>2026-12-14T08:10:00Z</tt:LatestRecording>"
                b"<tt:Content>Gate H264</tt:Content>"
                b"</tt:RecordingInformation>"
                b"<tt:RecordingInformation>"
                b"<tt:RecordingToken>REC_OUTSIDE</tt:RecordingToken>"
                b"<tt:EarliestRecording>2026-12-14T09:00:00Z</tt:EarliestRecording>"
                b"<tt:LatestRecording>2026-12-14T09:30:00Z</tt:LatestRecording>"
                b"<tt:Content>Later Segment</tt:Content>"
                b"</tt:RecordingInformation>"
                b"</tse:ResultList></tse:GetRecordingSearchResultsResponse></s:Body></s:Envelope>",
            )
        if "FindEvents" in txt:
            return (
                200,
                b'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
                b'xmlns:tse="http://www.onvif.org/ver10/search/wsdl">'
                b"<s:Body><tse:FindEventsResponse><tse:SearchToken>EVT-TOK-9</tse:SearchToken>"
                b"</tse:FindEventsResponse></s:Body></s:Envelope>",
            )
        if "GetEventSearchResults" in txt:
            return (
                200,
                b'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
                b'xmlns:tse="http://www.onvif.org/ver10/search/wsdl" '
                b'xmlns:tt="http://www.onvif.org/ver10/schema">'
                b"<s:Body><tse:GetEventSearchResultsResponse><tse:ResultList>"
                b"<tt:Result><tt:RecordingToken>REC_IN_WINDOW</tt:RecordingToken>"
                b"<tt:TrackToken>V0</tt:TrackToken><tt:Time>2026-12-14T08:03:00Z</tt:Time></tt:Result>"
                b"</tse:ResultList></tse:GetEventSearchResultsResponse></s:Body></s:Envelope>",
            )
        if "EndSearch" in txt:
            return (
                200,
                b'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
                b'xmlns:tse="http://www.onvif.org/ver10/search/wsdl">'
                b"<s:Body><tse:EndSearchResponse><tse:Endpoint>2026-12-14T08:05:00Z</tse:Endpoint>"
                b"</tse:EndSearchResponse></s:Body></s:Envelope>",
            )
        return 500, b""

    cli = OnvifClient(host="192.168.10.50", port=8080, transport_fn=search_transport)
    start_dt = datetime(2026, 12, 14, 8, 2, 0, tzinfo=timezone.utc)
    end_dt = datetime(2026, 12, 14, 8, 6, 0, tzinfo=timezone.utc)
    segs = cli.find_recordings(
        "http://192.168.10.50:8080/onvif/search_service",
        start_time_utc=start_dt,
        end_time_utc=end_dt,
        recording_token="REC_IN_WINDOW",
    )
    assert len(segs) == 1
    assert segs[0]["recording_token"] == "REC_IN_WINDOW"
    assert segs[0]["start_time_utc"] == start_dt.isoformat()
    assert segs[0]["end_time_utc"] == end_dt.isoformat()
    assert any("<tse:Scope>" in c and "<tt:IncludedRecordings>REC_IN_WINDOW</tt:IncludedRecordings>" in c for c in calls)
    assert any("<tse:EndSearch><tse:SearchToken>TOK-42</tse:SearchToken></tse:EndSearch>" in c for c in calls)

    # Verify EndSearch still runs in finally even if GetRecordingSearchResults fails
    end_on_err: list[str] = []

    def failing_results_transport(url: str, body: bytes, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
        txt = body.decode("utf-8", errors="replace")
        if "FindRecordings" in txt:
            return (
                200,
                b'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
                b'xmlns:tse="http://www.onvif.org/ver10/search/wsdl">'
                b"<s:Body><tse:FindRecordingsResponse><tse:SearchToken>TOK-ERR</tse:SearchToken>"
                b"</tse:FindRecordingsResponse></s:Body></s:Envelope>",
            )
        if "EndSearch" in txt:
            end_on_err.append(txt)
            return (
                200,
                b'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
                b"<s:Body><EndSearchResponse/></s:Body></s:Envelope>",
            )
        return 500, b'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body><s:Fault><s:Reason><s:Text>Boom</s:Text></s:Reason></s:Fault></s:Body></s:Envelope>'

    cli_err = OnvifClient(host="192.168.10.50", port=8080, transport_fn=failing_results_transport)
    with pytest.raises(OnvifError):
        cli_err.find_recordings(
            "http://192.168.10.50:8080/onvif/search_service",
            start_time_utc=start_dt,
            end_time_utc=end_dt,
        )
    assert any("TOK-ERR" in c for c in end_on_err)

    # Verify FindEvents emits StartPoint/EndPoint/Scope and invokes EndSearch
    evts = cli.find_events(
        "http://192.168.10.50:8080/onvif/search_service",
        start_time_utc=start_dt,
        end_time_utc=end_dt,
        recording_token="REC_IN_WINDOW",
    )
    assert len(evts) == 1 and evts[0]["time_utc"] == "2026-12-14T08:03:00Z"
    assert any("<tse:StartPoint>2026-12-14T08:02:00Z</tse:StartPoint>" in c and "<tse:EndPoint>2026-12-14T08:06:00Z</tse:EndPoint>" in c for c in calls)
    assert any("EVT-TOK-9" in c and "EndSearch" in c for c in calls)

    # Verify WS-Security clock-skew auto-compensation (+300s camera clock offset)
    skewed_now = datetime.now(timezone.utc) + timedelta(seconds=300)
    skew_attempts = {"auth": 0}

    def skewed_clock_transport(url: str, body: bytes, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
        txt = body.decode("utf-8", errors="replace")
        if "GetSystemDateAndTime" in txt:
            return (
                200,
                f'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
                f'xmlns:tds="http://www.onvif.org/ver10/device/wsdl" xmlns:tt="http://www.onvif.org/ver10/schema">'
                f"<s:Body><tds:GetSystemDateAndTimeResponse><tds:SystemDateAndTime><tt:UTCDateTime>"
                f"<tt:Time><tt:Hour>{skewed_now.hour}</tt:Hour><tt:Minute>{skewed_now.minute}</tt:Minute><tt:Second>{skewed_now.second}</tt:Second></tt:Time>"
                f"<tt:Date><tt:Year>{skewed_now.year}</tt:Year><tt:Month>{skewed_now.month}</tt:Month><tt:Day>{skewed_now.day}</tt:Day></tt:Date>"
                f"</tt:UTCDateTime></tds:SystemDateAndTime></tds:GetSystemDateAndTimeResponse></s:Body></s:Envelope>".encode("utf-8"),
            )
        if "GetDeviceInformation" in txt:
            skew_attempts["auth"] += 1
            root = ET.fromstring(body)
            created_txt = next((n.text for n in root.iter() if n.tag.endswith("Created")), None)
            assert created_txt is not None
            created_dt = datetime.fromisoformat(created_txt.replace("Z", "+00:00"))
            if abs((created_dt - skewed_now).total_seconds()) > 30:
                return 401, b"Unauthorized (clock skew)"
            return (
                200,
                b'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:tds="http://www.onvif.org/ver10/device/wsdl">'
                b"<s:Body><tds:GetDeviceInformationResponse><tds:Manufacturer>SkewCam</tds:Manufacturer>"
                b"<tds:Model>RTC-Drift</tds:Model><tds:FirmwareVersion>1.0</tds:FirmwareVersion>"
                b"<tds:SerialNumber>12345678</tds:SerialNumber></tds:GetDeviceInformationResponse></s:Body></s:Envelope>",
            )
        return 500, b""

    skew_cli = OnvifClient(
        host="192.168.10.55",
        port=80,
        credentials=DeviceSecretPayload("admin", "secret"),
        transport_fn=skewed_clock_transport,
    )
    info = skew_cli.get_device_information()
    assert info["manufacturer"] == "SkewCam"
    assert skew_attempts["auth"] == 2
    assert abs(skew_cli._clock_offset_seconds - 300.0) < 10.0
    wsse_shifted = build_wsse_header(DeviceSecretPayload("admin", "secret"), clock_offset_seconds=300.0)
    assert "<wsu:Created>" in wsse_shifted


def test_nvr_replay_clock_proxy_ffmpeg_bounds_pts_metadata_and_crash_recovery(client, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "device_credential_key", TEST_VAULT_KEY)
    monkeypatch.setattr(settings, "allow_loopback_test_sources", True)

    # 1. Real TCP loopback RTSP wire test verifying ONVIF Profile G Range: clock= & Require: onvif-replay injection
    captured_requests: list[str] = []
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(2)
    srv_port = srv.getsockname()[1]

    def _mock_rtsp_server() -> None:
        conn, _ = srv.accept()
        try:
            conn.settimeout(3.0)
            for _ in range(2):
                data = conn.recv(4096)
                if not data:
                    break
                txt = data.decode("iso-8859-1", errors="replace")
                captured_requests.append(txt)
                cseq = "1"
                for line in txt.split("\r\n"):
                    if line.lower().startswith("cseq:"):
                        cseq = line.split(":", 1)[1].strip()
                conn.sendall(f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\nSession: 998877\r\n\r\n".encode("ascii"))
        finally:
            conn.close()
            srv.close()

    t_srv = threading.Thread(target=_mock_rtsp_server, daemon=True)
    t_srv.start()

    start_utc = datetime(2026, 12, 14, 8, 0, 0, tzinfo=timezone.utc)
    end_utc = datetime(2026, 12, 14, 8, 2, 0, tzinfo=timezone.utc)
    clock_range = format_onvif_replay_range(start_utc, end_utc)
    assert clock_range == "clock=20261214T080000Z-20261214T080200Z"

    with LoopbackRtspAuthProxy(
        upstream_scheme="rtsp",
        dial_host="127.0.0.1",
        upstream_port=srv_port,
        upstream_path="/playback/REC_CH01",
        credentials=None,
        replay_range_clock=clock_range,
        onvif_replay=True,
    ) as proxy:
        cs = socket.create_connection(("127.0.0.1", proxy.port), timeout=3.0)
        try:
            cs.sendall(
                f"SETUP {proxy.local_uri} RTSP/1.0\r\nCSeq: 1\r\nTransport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n\r\n".encode("ascii")
            )
            assert b"200 OK" in cs.recv(4096)
            cs.sendall(
                f"PLAY {proxy.local_uri} RTSP/1.0\r\nCSeq: 2\r\nSession: 998877\r\nRange: npt=0.000-\r\n\r\n".encode("ascii")
            )
            assert b"200 OK" in cs.recv(4096)
        finally:
            cs.close()
    t_srv.join(timeout=3.0)

    assert len(captured_requests) == 2
    setup_req, play_req = captured_requests
    assert "Require: onvif-replay" in setup_req
    assert "Require: onvif-replay" in play_req
    assert f"Range: {clock_range}" in play_req
    assert "npt=0.000-" not in play_req
    assert "Rate-Control: no" in play_req

    # 2. Verify FFmpeg command carries -protocol_whitelist, -rw_timeout, -timeout, and -fs cap
    cmd = RecordingRetrievalManager._build_ffmpeg_download_cmd(
        "/usr/bin/ffmpeg",
        "rtsp://127.0.0.1:5540/tok/playback",
        tmp_path / "out.mp4.part",
        60.0,
        rw_timeout_seconds=10.0,
        max_bytes=10 * 1024 * 1024,
    )
    assert "-protocol_whitelist" in cmd and "rtsp,rtsps,rtp,tcp,udp,crypto,tls" in cmd
    assert "-rw_timeout" in cmd and "-timeout" in cmd
    assert "-fs" in cmd and str(10 * 1024 * 1024) in cmd

    # 3. Verify wall-clock timeout terminates hung subprocess cleanly (STREAM_TIMEOUT)
    fake_sleep_bin = shutil.which("sleep")
    if fake_sleep_bin:
        monkeypatch.setattr(shutil, "which", lambda name: fake_sleep_bin if name == "ffmpeg" else None)
        monkeypatch.setattr(
            RecordingRetrievalManager,
            "_build_ffmpeg_download_cmd",
            staticmethod(lambda *args, **kwargs: [fake_sleep_bin, "30"]),
        )
        with pytest.raises(RecorderAdapterError) as to_err:
            RecordingRetrievalManager._default_ffmpeg_downloader(
                "rtsp://127.0.0.1/hang",
                tmp_path / "hang.mp4.part",
                10.0,
                threading.Event(),
                wall_timeout_s=0.35,
            )
        assert to_err.value.code == SanitizedErrorCode.STREAM_TIMEOUT
        monkeypatch.undo()
        monkeypatch.setattr(settings, "device_credential_key", TEST_VAULT_KEY)
        monkeypatch.setattr(settings, "allow_loopback_test_sources", True)

    # 4. Real FFmpeg H.264 clip -> RecordingRetrievalManager populates MediaSource codec/fps/dims + crash recovery
    ffmpeg_bin = shutil.which("ffmpeg")
    assert ffmpeg_bin is not None
    real_clip = tmp_path / "sample_nvr_clip.mp4"
    subprocess.run(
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
            str(real_clip),
        ],
        check=True,
        capture_output=True,
        timeout=15,
    )

    h = _login_admin(client)
    site = client.post(
        "/api/sites",
        headers=h,
        json={"name": "FNC007 Site", "code": "FNC007-S1", "site_type": "WAREHOUSE", "timezone": "UTC"},
    ).json()
    rec = client.post(
        "/api/connectivity/recorders",
        headers=h,
        json={
            "site_id": site["id"],
            "code": "NVR-F07",
            "name": "Profile G NVR",
            "host": "192.168.10.90",
            "onvif_port": 8080,
            "protocol_mode": "ONVIF_PROFILE_G",
        },
    ).json()
    ch = client.post(
        f"/api/connectivity/recorders/{rec['id']}/channels",
        headers=h,
        json={"channel_number": 1, "channel_id": "CH1", "name": "Gate 1", "recording_token": "REC_1"},
    ).json()

    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        admin_u = db.scalar(select(User).limit(1))
        assert admin_u is not None
        task = RecordingRetrievalTask(
            recorder_id=rec["id"],
            recorder_channel_id=ch["id"],
            recording_token="REC_1",
            start_time_utc=start_utc,
            end_time_utc=end_utc,
            timezone_name="UTC",
            state="queued",
            created_by_id=admin_u.id,
        )
        # Also insert a stranded 'downloading' task + orphaned .mp4.part to test restart recovery
        stranded = RecordingRetrievalTask(
            recorder_id=rec["id"],
            recorder_channel_id=ch["id"],
            recording_token="REC_1",
            start_time_utc=start_utc,
            end_time_utc=end_utc,
            timezone_name="UTC",
            state="downloading",
            created_by_id=admin_u.id,
        )
        db.add_all([task, stranded])
        db.commit()

        orphan_dir = settings.storage_dir / "recordings" / rec["id"]
        orphan_dir.mkdir(parents=True, exist_ok=True)
        orphan_part = orphan_dir / f"{stranded.id}.mp4.part"
        orphan_part.write_bytes(b"orphaned-partial-bytes")

        mgr = RecordingRetrievalManager(max_workers=2)
        rec_stats = mgr.recover_interrupted_tasks(db)
        assert rec_stats["failed_tasks"] >= 1
        assert rec_stats["removed_part_files"] >= 1
        assert not orphan_part.exists()
        db.refresh(stranded)
        assert stranded.state == "failed"
        assert "restart" in (stranded.error_message or "").lower()

        # Re-queue task cleanly and run via execute_task with real FFmpeg clip
        task.state = "queued"
        task.error_code = None
        task.error_message = None
        db.commit()

        def mock_replay_transport(url: str, body: bytes, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
            txt = body.decode("utf-8", errors="replace")
            if "GetServices" in txt:
                return (
                    200,
                    b'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:tds="http://www.onvif.org/ver10/device/wsdl">'
                    b"<s:Body><tds:GetServicesResponse>"
                    b"<tds:Service><tds:Namespace>http://www.onvif.org/ver10/replay/wsdl</tds:Namespace>"
                    b"<tds:XAddr>http://192.168.10.90:8080/onvif/replay</tds:XAddr></tds:Service>"
                    b"</tds:GetServicesResponse></s:Body></s:Envelope>",
                )
            if "GetReplayUri" in txt:
                return (
                    200,
                    b'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
                    b"<s:Body><GetReplayUriResponse><Uri>rtsp://192.168.10.90:554/replay/REC_1</Uri></GetReplayUriResponse></s:Body></s:Envelope>",
                )
            return 200, b'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body><Ok/></s:Body></s:Envelope>'

        def copy_real_clip(uri: str, part_path: Path, dur: float, ev: threading.Event) -> None:
            assert uri.startswith("rtsp://127.0.0.1:")
            shutil.copyfile(real_clip, part_path)

        done = mgr.execute_task(db, task, transport_fn=mock_replay_transport, downloader_fn=copy_real_clip)
        assert done.state == "completed", (done.error_code, done.error_message)
        ms = db.get(MediaSource, done.media_source_id)
        assert ms is not None
        assert ms.video_codec == "h264"
        assert ms.nominal_fps == pytest.approx(5.0, abs=0.2)
        assert ms.width == 320 and ms.height == 240
        assert ms.timestamp_quality == "EXACT_PTS"
        assert (ms.metadata_json or {}).get("replay_range_clock") == clock_range
        mgr.shutdown(timeout=2.0)
    finally:
        db_gen.close()


def test_rtsp_unattached_idle_reap_stale_frame_clear_config_restart_and_async_mjpeg():
    starts: list[tuple[str, tuple[str | None, ...]]] = []
    fail_now = threading.Event()
    frame_idx = {"n": 0}

    def producer(session, auth_uri, extra_secrets):
        starts.append((session.sanitized_uri, extra_secrets))
        while not session.stop_event.is_set():
            if fail_now.is_set():
                raise RuntimeError("Connection reset by peer")
            frame_idx["n"] += 1
            yield b"\xff\xd8FRAME" + str(frame_idx["n"]).encode() + b"\xff\xd9"
            time.sleep(0.02)

    mgr = StreamSessionManager(max_active_streams=1, idle_timeout_seconds=0.18, producer_factory=producer)

    # 1. Start stream WITHOUT attaching any viewer -> MUST auto-reap cleanly (zero leaked preview slots!)
    mgr.start_or_attach(
        camera_inventory_id="cam-leak",
        profile_name="substream",
        scheme="rtsp",
        host="192.168.10.20",
        port=554,
        path="/sub1",
    )
    assert mgr.active_count() == 1
    deadline = time.monotonic() + 1.5
    while mgr.active_count() > 0 and time.monotonic() < deadline:
        time.sleep(0.03)
    assert mgr.active_count() == 0

    # 2. Config/credential change triggers clean session restart
    mgr.start_or_attach(
        camera_inventory_id="cam-rot",
        profile_name="substream",
        scheme="rtsp",
        host="192.168.10.20",
        port=554,
        path="/sub1",
        credentials=DeviceSecretPayload("u1", "p1"),
        monitoring_owned=True,
    )
    deadline = time.monotonic() + 1.5
    while len(starts) < 2 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert len(starts) == 2
    # Identical config reuses existing session
    mgr.start_or_attach(
        camera_inventory_id="cam-rot",
        profile_name="substream",
        scheme="rtsp",
        host="192.168.10.20",
        port=554,
        path="/sub1",
        credentials=DeviceSecretPayload("u1", "p1"),
        monitoring_owned=True,
    )
    time.sleep(0.05)
    assert len(starts) == 2
    # Rotated password restarts session cleanly!
    mgr.start_or_attach(
        camera_inventory_id="cam-rot",
        profile_name="substream",
        scheme="rtsp",
        host="192.168.10.20",
        port=554,
        path="/sub1",
        credentials=DeviceSecretPayload("u1", "p2-rotated"),
        monitoring_owned=True,
    )
    deadline = time.monotonic() + 1.5
    while len(starts) < 3 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert len(starts) == 3
    assert starts[-1][1] == ("u1", "p2-rotated")

    # 3. Async MJPEG generator receives live frames without blocking threadpool
    async def _consume_two() -> list[bytes]:
        out: list[bytes] = []
        async for chunk in mgr.aiter_mjpeg("cam-rot", "substream", max_frames=2, wait_timeout_seconds=1.0):
            out.append(chunk)
        return out

    chunks = asyncio.run(_consume_two())
    assert len(chunks) == 2
    assert b"Content-Type: image/jpeg" in chunks[0]

    # 4. Disconnect/error immediately clears latest_jpeg (no stale frame served!)
    sess = mgr._sessions[mgr.key_for("cam-rot", "substream")]
    assert sess.latest_jpeg is not None
    fail_now.set()
    deadline = time.monotonic() + 1.5
    while sess.latest_jpeg is not None and time.monotonic() < deadline:
        time.sleep(0.02)
    assert sess.latest_jpeg is None
    assert sess.measured_fps == 0.0
    mgr.stop_all()


def test_ptz_mutex_truthful_auto_stop_logging_and_lifespan_shutdown_stop(client, monkeypatch, caplog):
    monkeypatch.setattr(settings, "device_credential_key", TEST_VAULT_KEY)
    monkeypatch.setattr(settings, "ptz_min_command_interval_ms", 10)

    h = _login_admin(client)
    site = client.post(
        "/api/sites",
        headers=h,
        json={"name": "PTZ Site", "code": "PTZ-S1", "site_type": "OFFICE", "timezone": "UTC"},
    ).json()
    cam_res = client.post(
        "/api/camera-inventory",
        headers=h,
        json={"site_id": site["id"], "name": "Dome 1", "code": "PTZ-1", "camera_type": "PTZ"},
    )
    assert cam_res.status_code == 201, cam_res.text
    cam = cam_res.json()
    client.put(
        f"/api/connectivity/cameras/{cam['id']}",
        headers=h,
        json={"protocol_mode": "ONVIF", "host": "192.168.10.77", "onvif_port": 8080},
    )

    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        admin_u = db.scalar(select(User).limit(1))
        conn = db.scalar(select(CameraConnection).where(CameraConnection.camera_inventory_id == cam["id"]))
        assert admin_u is not None and conn is not None
        snap = DeviceCapabilitySnapshot(
            camera_inventory_id=cam["id"],
            certainty_level="service_responded",
            verification_method="onvif_soap",
            services_json={"ptz": "http://192.168.10.77:8080/onvif/ptz"},
            media_profiles_json=[{"token": "prof_main", "name": "Main"}],
            ptz_capabilities_json={"supported": True, "continuous_move": True, "relative_move": True, "zoom": True, "presets_supported": True},
        )
        db.add(snap)
        db.flush()
        conn.current_capability_snapshot_id = snap.id
        conn.selected_main_profile = "prof_main"
        db.commit()

        # 1. Failing auto-stop logs ERROR and records auto_stop_issued=False truthfully (never silent!)
        def failing_stop_transport(url: str, body: bytes, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
            txt = body.decode("utf-8", errors="replace")
            if ":Stop" in txt:
                return 500, b'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body><s:Fault><s:Reason><s:Text>MotorJam</s:Text></s:Reason></s:Fault></s:Body></s:Envelope>'
            return 200, b'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body><Ok/></s:Body></s:Envelope>'

        ctrl = ManualPtzController()
        with caplog.at_level(logging.ERROR, logger="app.services.connectivity.ptz"):
            res = ctrl.execute_command(
                db,
                camera_inventory_id=cam["id"],
                user=admin_u,
                action="continuous_move",
                pan=0.5,
                duration_seconds=0.1,
                transport_fn=failing_stop_transport,
            )
            assert res.auto_stop_scheduled is True
            assert res.auto_stop_issued is False
            deadline = time.monotonic() + 1.5
            while (ctrl.get_auto_stop_status(cam["id"]) or {}).get("status") == "scheduled" and time.monotonic() < deadline:
                time.sleep(0.02)

        st = ctrl.get_auto_stop_status(cam["id"])
        assert st is not None
        assert st["status"] == "failed:timeout"
        assert st["auto_stop_issued"] is False
        assert "MotorJam" in (st["error_message"] or "")
        assert any("PTZ auto-stop (timeout) FAILED" in rec.message for rec in caplog.records)

        # 1b. Per-camera mutex serializes concurrent PTZ stop/move calls (max_in_flight == 1)
        in_flight = {"cur": 0, "max": 0}
        in_flight_lock = threading.Lock()

        def slow_stop_transport(url: str, body: bytes, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
            with in_flight_lock:
                in_flight["cur"] += 1
                in_flight["max"] = max(in_flight["max"], in_flight["cur"])
            time.sleep(0.08)
            with in_flight_lock:
                in_flight["cur"] -= 1
            return 200, b'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body><Ok/></s:Body></s:Envelope>'

        def _call_stop():
            db_g = client.app.dependency_overrides[get_db]()
            s_db = next(db_g)
            try:
                u = s_db.scalar(select(User).limit(1))
                assert u is not None
                ctrl.execute_command(
                    s_db,
                    camera_inventory_id=cam["id"],
                    user=u,
                    action="stop",
                    transport_fn=slow_stop_transport,
                )
            finally:
                db_g.close()

        t1 = threading.Thread(target=_call_stop)
        t2 = threading.Thread(target=_call_stop)
        t1.start()
        t2.start()
        t1.join(timeout=3.0)
        t2.join(timeout=3.0)
        assert in_flight["max"] == 1

        # 2. Global manual_ptz_controller stops ALL active moves when FastAPI lifespan shuts down!
        shutdown_stops: list[str] = []

        def ok_transport(url: str, body: bytes, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
            txt = body.decode("utf-8", errors="replace")
            if ":Stop" in txt:
                shutdown_stops.append(txt)
            return 200, b'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body><Ok/></s:Body></s:Envelope>'

        manual_ptz_controller.execute_command(
            db,
            camera_inventory_id=cam["id"],
            user=admin_u,
            action="continuous_move",
            pan=0.4,
            duration_seconds=5.0,
            transport_fn=ok_transport,
        )
        assert manual_ptz_controller.active_move_count() == 1
        # Trigger real FastAPI lifespan shutdown via fresh TestClient exit
        with TestClient(client.app):
            pass
        assert len(shutdown_stops) >= 1
        assert manual_ptz_controller.active_move_count() == 0
        shut_st = manual_ptz_controller.get_auto_stop_status(cam["id"])
        assert shut_st is not None and shut_st["status"] == "succeeded:shutdown" and shut_st["auto_stop_issued"] is True
    finally:
        db_gen.close()

    # 3. Verify zero force=True bypasses remain in F03 routes/services
    root = Path(__file__).resolve().parents[1]
    for rel in ("app/api/routes/connectivity.py", "app/services/connectivity/service.py"):
        src = (root / rel).read_text(encoding="utf-8")
        assert "force=True" not in src, f"Unexpected state-machine bypass force=True in {rel}"
