"""Regression tests for VIMAS-AUD-DB-005: Timestamp Provenance Integrity.

Covers:
1. DTS-only fallback (B-frame / missing PTS) -> ``DECODE_DTS_FALLBACK`` (NEVER ``EXACT_PTS``).
2. Missing-PTS packets never dropped before ``enumerate()`` -> zero ``frame_index`` shift &
   explicit ``INTERPOLATED_FPS`` / ``MISSING_PTS`` classification.
3. Shared ``normalize_stream_pts_offset()`` parity between ``timestamps.py`` and ``analysis/media.py``.
4. Exact VFR PTS preservation (`< 50 ms` drift) across ``VfrMjpegMkvWriter`` + ``transcode_annotated_video``.
5. ``occurred_at_is_synthetic`` flagging on uploaded videos without ``recording_started_at`` vs
   real recording start / live events.
6. Monotonic live dwell & rule-cooldown immunity against backward NTP wall-clock jumps.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil

import numpy as np
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.security import hash_password
from app.database.models import Detection, Event, ModelConfig, User, VideoAnalysisJob
from app.main import app
from app.services.analysis.media import (
    VfrMjpegMkvWriter,
    extract_frame_pts_seconds,
    transcode_annotated_video,
)
from app.services.analytics.engine import SpatialAnalyticsEngine
from app.services.observations.service import (
    ingest_completed_video_analysis_job,
    serialize_detection,
    serialize_event_summary,
)
from app.services.observations.timestamps import (
    TimestampQuality,
    extract_stream_pts_timeline,
    is_timestamp_uncertain,
    normalize_stream_pts_offset,
    parse_ffprobe_pts_payload,
)
from app.services.rules.engine import RuleEngine


@pytest.fixture()
def db_session(client):
    SessionFactory = app.state.security_log_session_factory
    session = SessionFactory()
    try:
        yield session
    finally:
        session.close()


def test_dts_fallback_labeled_decode_dts_fallback_never_exact_pts():
    """Packets lacking pts/pts_time that fall back to dts/dts_time MUST be classified as DECODE_DTS_FALLBACK."""
    payload = {
        "streams": [{"time_base": "1/1000", "avg_frame_rate": "25/1", "nb_frames": "3"}],
        "packets": [
            {"pts": "0", "pts_time": "0.000000", "dts": "0", "dts_time": "0.000000"},
            {"pts": "N/A", "pts_time": "N/A", "dts": "40", "dts_time": "0.040000"},
            {"dts": "80", "dts_time": "0.080000"},
        ],
    }
    tl = parse_ffprobe_pts_payload(payload)
    assert tl["dts_fallback_packets"] == 2
    assert tl["quality"] == TimestampQuality.DECODE_DTS_FALLBACK.value
    assert is_timestamp_uncertain(tl["quality"]) is True

    entries = tl["entries"]
    assert len(entries) == 3
    assert entries[0]["quality"] == TimestampQuality.EXACT_PTS.value
    assert entries[1]["quality"] == TimestampQuality.DECODE_DTS_FALLBACK.value
    assert entries[2]["quality"] == TimestampQuality.DECODE_DTS_FALLBACK.value
    assert [e["frame_index"] for e in entries] == [0, 1, 2]
    assert [e["timestamp_s"] for e in entries] == [0.0, 0.04, 0.08]


def test_missing_pts_packet_preserves_frame_index_without_shifting():
    """Missing-PTS packets MUST NOT be dropped before enumerate(), avoiding frame_index drift."""
    payload = {
        "streams": [{"time_base": "1/1000", "avg_frame_rate": "20/1"}],
        "packets": [
            {"pts": "0", "pts_time": "0.000000"},
            {"pts": "N/A", "pts_time": "N/A", "dts": "N/A", "dts_time": "N/A"},
            {"pts": "100", "pts_time": "0.100000"},
            {"pts": "200", "pts_time": "0.200000"},
        ],
    }
    tl = parse_ffprobe_pts_payload(payload)
    assert tl["missing_pts_packets"] == 1
    assert tl["packet_count"] == 4
    entries = tl["entries"]
    assert [e["frame_index"] for e in entries] == [0, 1, 2, 3]
    # Packet 1 was interpolated cleanly to 0.05s; Packets 2 & 3 stayed at frame_index 2 & 3!
    assert entries[1]["pts"] is None
    assert entries[1]["timestamp_s"] == pytest.approx(0.05, abs=1e-6)
    assert entries[1]["quality"] == TimestampQuality.INTERPOLATED_FPS.value
    assert entries[2]["frame_index"] == 2 and entries[2]["timestamp_s"] == pytest.approx(0.1, abs=1e-6)
    assert entries[3]["frame_index"] == 3 and entries[3]["timestamp_s"] == pytest.approx(0.2, abs=1e-6)
    assert tl["quality"] == TimestampQuality.INTERPOLATED_FPS.value

    # Trailing missing-PTS packet with no nominal_fps stays aligned as MISSING_PTS (timestamp_s=None)
    tail_missing_tl = parse_ffprobe_pts_payload(
        {
            "streams": [{"time_base": "1/1000"}],
            "packets": [{"pts": "0", "pts_time": "0.0"}, {}],
        }
    )
    assert [e["frame_index"] for e in tail_missing_tl["entries"]] == [0, 1]
    assert tail_missing_tl["entries"][1]["timestamp_s"] is None
    assert tail_missing_tl["entries"][1]["quality"] == TimestampQuality.MISSING_PTS.value
    assert tail_missing_tl["quality"] == TimestampQuality.MISSING_PTS.value


def test_unified_start_offset_normalization_and_vfr_annotated_mp4_drift(tmp_path):
    """Shared normalize_stream_pts_offset + VfrMjpegMkvWriter -> transcode_annotated_video preserve VFR PTS (<50ms drift)."""
    # 1. Shared offset helper handles non-zero stream start cleanly
    off_pts, off_s = normalize_stream_pts_offset(
        first_raw_s=10.5,
        first_pts=10500,
        stream_start_pts=10000,
        tb_num=1,
        tb_den=1000,
    )
    assert off_pts == 10000
    assert off_s == pytest.approx(10.0, abs=1e-6)

    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("FFmpeg/FFprobe not installed on host")

    # 2. VFR clip with non-uniform timestamps (0.0, 0.05, 0.45, 0.50, 1.25s)
    target_ts = [0.0, 0.05, 0.45, 0.50, 1.25]
    working_mkv = tmp_path / "vfr_working.mkv"
    out_mp4 = tmp_path / "vfr_annotated.mp4"

    writer = VfrMjpegMkvWriter(working_mkv, 64, 64)
    for i, ts in enumerate(target_ts):
        frame = np.full((64, 64, 3), (i * 45) % 255, dtype=np.uint8)
        writer.write(frame, ts)
    writer.release()

    transcode_annotated_video(working_mkv, out_mp4, preserve_pts=True)
    assert out_mp4.is_file() and out_mp4.stat().st_size > 0

    # Both timestamps.py and media.py must return identical VFR timestamps with < 50 ms drift!
    tl = extract_stream_pts_timeline(out_mp4)
    pts_from_timestamps = [e["timestamp_s"] for e in tl["entries"]]
    pts_from_media = extract_frame_pts_seconds(out_mp4)

    assert len(pts_from_timestamps) == len(target_ts)
    assert pts_from_media == pytest.approx(pts_from_timestamps, abs=1e-5)
    max_drift_s = max(abs(a - b) for a, b in zip(target_ts, pts_from_timestamps))
    assert max_drift_s < 0.05, f"VFR drift exceeded 50ms: {max_drift_s:.4f}s ({pts_from_timestamps})"


def test_occurred_at_is_synthetic_flag_on_uploads_without_recording_clock(db_session, tmp_path, monkeypatch):
    """Uploaded video jobs without recording_started_at must set occurred_at_is_synthetic=True on events and detections."""
    storage_dir = tmp_path / "storage"
    (storage_dir / "uploads").mkdir(parents=True)
    monkeypatch.setattr(settings, "storage_dir", storage_dir)

    video_file = storage_dir / "uploads" / "no_clock.mp4"
    video_file.write_bytes(b"FAKE-MP4-CONTENT-NO-CLOCK")

    user = User(
        name="TS Op",
        email="ts.op@example.com",
        password_hash=hash_password("TsStrongPass!2026"),
        role="operator",
        is_active=True,
    )
    mcfg = ModelConfig(
        name="TS Fire Model",
        weights_path=str(tmp_path / "fake.onnx"),
        model_format="onnx",
        role="fire_smoke",
        sha256="a" * 64,
        class_names=["fire", "smoke"],
    )
    db_session.add_all([user, mcfg])
    db_session.flush()

    job = VideoAnalysisJob(
        id="job-synth-ts-1",
        user_id=user.id,
        source_type="upload",
        source_filename="no_clock.mp4",
        video_path=str(video_file),
        original_video_path=str(video_file),
        effective_processing_path=str(video_file),
        model_id=mcfg.id,
        model_name=mcfg.name,
        model_role="fire_smoke",
        model_format="onnx",
        model_sha256="a" * 64,
        model_path=mcfg.weights_path,
        confidence=0.35,
        state="COMPLETED",
        resolution_width=640,
        resolution_height=480,
        results=[
            {
                "frame": 0,
                "source_frame_index": 0,
                "timestamp_seconds": 0.0,
                "source_timestamp": 0.0,
                "detections": [
                    {
                        "class_id": 0,
                        "class_name": "fire",
                        "confidence": 0.9,
                        "source_model": "fire_smoke",
                        "model_id": mcfg.id,
                        "tracking_id": "T1",
                        "bbox": {"x1": 0.1, "y1": 0.1, "x2": 0.4, "y2": 0.4},
                    }
                ],
            }
        ],
        proposed_events={
            "fire_events": [
                {
                    "event_id": "ev-synth-1",
                    "class_name": "fire",
                    "start_seconds": 0.0,
                    "end_seconds": 0.5,
                    "start_frame": 0,
                    "end_frame": 10,
                    "max_confidence": 0.9,
                }
            ],
            "smoke_events": [],
            "general_events": [],
        },
    )
    db_session.add(job)
    db_session.flush()

    ingest_completed_video_analysis_job(db_session, job)
    db_session.commit()

    det = db_session.scalar(select(Detection).where(Detection.job_id == job.id))
    ev = db_session.scalar(select(Event).where(Event.job_id == job.id))
    assert det is not None and det.occurred_at_is_synthetic is True
    assert ev is not None and ev.occurred_at_is_synthetic is True
    assert serialize_detection(det)["occurred_at_is_synthetic"] is True
    assert serialize_event_summary(ev)["occurred_at_is_synthetic"] is True


def test_live_rule_cooldown_and_f05_dwell_immune_to_ntp_wallclock_jump():
    """Passing monotonic_s keeps BOTH RuleEngine cooldowns and F05 dwell immune to 1-hour backward NTP jumps."""
    # 1. RuleEngine cooldown immune to backward wall-clock jump
    re_engine = RuleEngine()
    rule = {
        "id": "r-mono-1",
        "name": "Person Alert",
        "rule_type": "object_presence",
        "target_classes": ["person"],
        "cooldown_seconds": 30,
        "enabled": True,
    }
    dets = [{"class_name": "person", "confidence": 0.9, "bbox": {"x1": 0.2, "y1": 0.2, "x2": 0.4, "y2": 0.4}, "tracking_id": "t1"}]
    t_wall = datetime(2026, 12, 30, 12, 0, 0, tzinfo=timezone.utc)

    first = re_engine.evaluate("cam-1", dets, [rule], [], at=t_wall, monotonic_s=1000.0)
    assert len(first) == 1

    # Wall clock jumps backwards by 1 hour, monotonic advances by only 5s (< 30s cooldown) -> MUST stay suppressed!
    second = re_engine.evaluate(
        "cam-1", dets, [rule], [], at=t_wall - timedelta(hours=1), monotonic_s=1005.0
    )
    assert len(second) == 0

    # Monotonic advances by 35s (> 30s cooldown) while wall clock is still jumped back -> MUST trigger!
    third = re_engine.evaluate(
        "cam-1", dets, [rule], [], at=t_wall - timedelta(minutes=59), monotonic_s=1035.0
    )
    assert len(third) == 1

    # 2. F05 SpatialAnalyticsEngine monotonic dwell immunity (2-hour backward NTP wall-clock jump)
    from app.services.analytics.engine import RegionRuleSpec, SpatialObservation
    from app.services.analytics.geometry import GeometryType

    spatial = SpatialAnalyticsEngine()
    rule_spec = RegionRuleSpec(
        region_id="reg-dwell-1",
        region_name="Dwell Bay",
        camera_inventory_id="cam-inv-1",
        site_id="site-1",
        area_id=None,
        site_zone_id=None,
        geometry_type=GeometryType.POLYGON,
        points=((0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9)),
        config_version=1,
        enabled_rules=frozenset({"occupancy", "dwell"}),
        eligible_classes=frozenset({"person"}),
        debounce_observations=1,
        dwell_threshold_seconds=5.0,
        stale_timeout_seconds=30.0,
    )
    obs1 = SpatialObservation(
        source_key="live:cam-inv-1",
        track_key="live:cam-inv-1:t-dwell",
        class_name="person",
        confidence=0.9,
        bbox_x1=0.3,
        bbox_y1=0.3,
        bbox_x2=0.5,
        bbox_y2=0.5,
        timestamp_s=2000.0,
        observed_at=t_wall,
        timestamp_quality=TimestampQuality.LIVE_WALLCLOCK.value,
    )
    spatial.process_batch([obs1], [rule_spec])
    # Wall clock jumps BACK 2 hours while monotonic advances +3.0s then +6.0s -> dwell MUST trigger cleanly!
    obs_mid = SpatialObservation(
        source_key="live:cam-inv-1",
        track_key="live:cam-inv-1:t-dwell",
        class_name="person",
        confidence=0.9,
        bbox_x1=0.3,
        bbox_y1=0.3,
        bbox_x2=0.5,
        bbox_y2=0.5,
        timestamp_s=2003.0,
        observed_at=t_wall - timedelta(hours=2),
        timestamp_quality=TimestampQuality.LIVE_WALLCLOCK.value,
    )
    spatial.process_batch([obs_mid], [rule_spec])
    obs2 = SpatialObservation(
        source_key="live:cam-inv-1",
        track_key="live:cam-inv-1:t-dwell",
        class_name="person",
        confidence=0.9,
        bbox_x1=0.3,
        bbox_y1=0.3,
        bbox_x2=0.5,
        bbox_y2=0.5,
        timestamp_s=2006.0,
        observed_at=t_wall - timedelta(hours=2),
        timestamp_quality=TimestampQuality.LIVE_WALLCLOCK.value,
    )
    derived = spatial.process_batch([obs2], [rule_spec])
    assert any(d.event_type.value == "DWELL_THRESHOLD" for d in derived)
