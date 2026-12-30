"""Automated tests for video opening-frame thumbnail extraction, caching, auth, and priority URL fallback."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import cv2
import numpy as np

from app.core.config import settings
from app.database.models import Event, VideoAnalysisJob
from app.services.analysis.jobs import analysis_manager
from app.services.analysis.thumbnails import (
    extract_video_opening_thumbnail,
    pick_job_video_for_thumbnail,
)

PW = "ThumbTestPass123!"


def _write_synthetic_video(path: Path, frames: list[np.ndarray], fps: float = 10.0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    h, w = frames[0].shape[:2]
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), fps, (w, h))
    assert writer.isOpened(), f"Failed to open VideoWriter for {path}"
    try:
        for frame in frames:
            writer.write(frame)
    finally:
        writer.release()


def test_extract_video_opening_thumbnail_uses_opening_frame_skips_black_fade_and_caches(tmp_path: Path):
    # 1. Bright opening frame (portrait 360x640 -> should preserve portrait aspect ratio!)
    bright_portrait = np.full((640, 360, 3), (40, 120, 220), dtype=np.uint8)
    portrait_video = tmp_path / "portrait.avi"
    _write_synthetic_video(portrait_video, [bright_portrait] * 6)

    cache_portrait = tmp_path / "cache" / "portrait.jpg"
    out = extract_video_opening_thumbnail(portrait_video, cache_portrait, max_width=480)
    assert out == cache_portrait
    assert cache_portrait.is_file() and cache_portrait.stat().st_size > 0

    decoded = cv2.imread(str(cache_portrait))
    assert decoded is not None
    assert decoded.shape[1] == 360 and decoded.shape[0] == 640

    # 2. Pure black fade-in frames 0..9 followed by visible frame 10..15 (landscape 960x540 -> resized to 480x270)
    black = np.zeros((540, 960, 3), dtype=np.uint8)
    visible = np.full((540, 960, 3), (80, 180, 90), dtype=np.uint8)
    fade_video = tmp_path / "fade_in.avi"
    _write_synthetic_video(fade_video, [black] * 10 + [visible] * 6)

    cache_fade = tmp_path / "cache" / "fade.jpg"
    out_fade = extract_video_opening_thumbnail(fade_video, cache_fade, max_width=480)
    dec_fade = cv2.imread(str(out_fade))
    assert dec_fade is not None
    assert dec_fade.shape[1] == 480 and dec_fade.shape[0] == 270
    assert float(dec_fade.mean()) > 40.0

    # 3. Second call must hit cache without rewriting
    mtime_before = cache_fade.stat().st_mtime_ns
    out_cached = extract_video_opening_thumbnail(fade_video, cache_fade, max_width=480)
    assert out_cached == cache_fade
    assert cache_fade.stat().st_mtime_ns == mtime_before


def test_pick_job_video_for_thumbnail_prefers_requested_variant_with_fallback(tmp_path: Path):
    orig = tmp_path / "orig.mp4"
    ann = tmp_path / "ann.mp4"
    orig.write_bytes(b"1234")
    ann.write_bytes(b"5678")

    assert pick_job_video_for_thumbnail(original_path=orig, output_path=ann, variant="source") == orig
    assert pick_job_video_for_thumbnail(original_path=orig, output_path=ann, variant="annotated") == ann
    assert pick_job_video_for_thumbnail(original_path=None, output_path=ann, variant="source") == ann
    assert pick_job_video_for_thumbnail(original_path=orig, output_path=None, variant="annotated") == orig


def test_analysis_thumbnail_endpoint_enforces_ownership_and_priority_wall_provides_thumbnail_url(client):
    reg = client.post(
        "/api/auth/register",
        json={"name": "Thumb Admin", "email": "thumb.admin@example.com", "password": PW},
    )
    assert reg.status_code == 201, reg.text
    admin_token = reg.json()["access_token"]
    admin_headers = {"Authorization": f"Bearer {admin_token}"}

    # Create two separate non-admin operators
    res_op1 = client.post(
        "/api/security/users",
        headers=admin_headers,
        json={"name": "Owner Op", "email": "thumb.owner@example.com", "password": PW, "role": "operator"},
    )
    assert res_op1.status_code == 201, res_op1.text
    login_op1 = client.post("/api/auth/login", json={"email": "thumb.owner@example.com", "password": PW})
    assert login_op1.status_code == 200
    owner_token = login_op1.json()["access_token"]
    owner_id = login_op1.json()["user"]["id"]

    res_op2 = client.post(
        "/api/security/users",
        headers=admin_headers,
        json={"name": "Other Op", "email": "thumb.other@example.com", "password": PW, "role": "operator"},
    )
    assert res_op2.status_code == 201, res_op2.text
    login_op2 = client.post("/api/auth/login", json={"email": "thumb.other@example.com", "password": PW})
    assert login_op2.status_code == 200
    other_token = login_op2.json()["access_token"]

    storage_root = settings.storage_dir.expanduser().resolve()
    job_id = str(uuid4())
    video_file = storage_root / "analysis" / f"test_thumb_{job_id[:8]}.avi"
    thumb_cache = storage_root / "analysis" / "thumbnails" / f"{job_id}_source.jpg"

    try:
        frame = np.full((360, 640, 3), (30, 90, 210), dtype=np.uint8)
        _write_synthetic_video(video_file, [frame] * 5)

        db = analysis_manager._session_factory()
        try:
            job = VideoAnalysisJob(
                id=job_id,
                user_id=owner_id,
                source_filename="duplicate_clip.avi",
                video_path=str(video_file),
                original_video_path=str(video_file),
                output_video_path=str(video_file),
                model_name="Fire/Smoke YOLO26n ONNX",
                model_role="fire_smoke",
                model_format="onnx",
                model_path="models/weights/fire_smoke_yolo26n_fp32_640.onnx",
                confidence=0.25,
                sampling_fps=2.0,
                inference_config={},
                state="COMPLETED",
                progress=100.0,
                video_duration_s=10.0,
                resolution_width=640,
                resolution_height=360,
                detection_summary={"total_detections": 2, "class_counts": {"fire": 2}},
                proposed_events={},
                human_review={"review_status": "UNREVIEWED"},
                results=[],
                created_at=datetime.now(timezone.utc),
                finished_at=datetime.now(timezone.utc),
            )
            db.add(job)
            db.commit()

            ev = Event(
                title="Proposed fire activity (duplicate_clip.avi)",
                event_type="fire",
                object_class="fire",
                severity="critical",
                status="new",
                origin="VIDEO_ANALYSIS",
                provenance_status="MODEL_PROPOSED",
                job_id=job_id,
                start_timestamp_s=3.5,
                occurred_at=datetime.now(timezone.utc),
            )
            db.add(ev)
            db.commit()
            ev_id = ev.id
        finally:
            db.close()

        # Priority alerts API should provide fallback thumbnail_url pointing to /api/analysis/{job_id}/thumbnail
        wall_resp = client.get(
            "/api/wall/priority-events",
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert wall_resp.status_code == 200, wall_resp.text
        matching = [it for it in wall_resp.json()["items"] if it["event_id"] == ev_id]
        assert len(matching) == 1
        assert matching[0]["job_id"] == job_id
        assert matching[0]["thumbnail_url"] == f"/api/analysis/{job_id}/thumbnail"

        # Owner gets valid JPEG thumbnail
        resp_ok = client.get(
            f"/api/analysis/{job_id}/thumbnail",
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert resp_ok.status_code == 200, resp_ok.text
        assert resp_ok.headers["content-type"].startswith("image/jpeg")
        assert resp_ok.content[:2] == b"\xff\xd8"  # JPEG SOI magic bytes

        # Unauthenticated fails 401
        client.cookies.clear()
        resp_unauth = client.get(f"/api/analysis/{job_id}/thumbnail")
        assert resp_unauth.status_code == 401

        # Different non-admin operator cannot access or enumerate another user's job (404)
        resp_other = client.get(
            f"/api/analysis/{job_id}/thumbnail",
            headers={"Authorization": f"Bearer {other_token}"},
        )
        assert resp_other.status_code == 404

        assert thumb_cache.is_file()
    finally:
        for p in (video_file, thumb_cache):
            if p.exists():
                try:
                    p.unlink()
                except OSError:
                    pass
