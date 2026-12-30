"""Security & Privacy regression tests for VIMAS-AUD-PRV-001 (4 viewer license-plate masking bypasses)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import cv2
import numpy as np
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from app.core.config import settings
from app.database.models import (
    Event,
    EvidenceAsset,
    MediaSource,
    ModelSnapshot,
    ObjectTrack,
    PlateWatchlistEntry,
)
from app.database.session import get_db
from app.main import hub
from app.services.ai.overlay import draw_professional_detections
from app.services.monitoring.manager import CameraPipeline, monitoring_service
from app.services.vehicles.consensus import TrackConsensusResult
from app.services.vehicles.plates import validate_and_classify_plate
from app.services.vehicles.service import persist_track_vehicle_sighting

BACKEND_DIR = Path(__file__).resolve().parents[1]
PW = "Prv001Pass!2026"
RAW_PLATE = "T 123 ABC"
COMPACT_PLATE = "T123ABC"
MASKED_PLATE = "T *** ABC"


def _setup_users(client):
    reg = client.post(
        "/api/auth/register",
        json={"name": "Prv001 Admin", "email": "prv001.admin@example.com", "password": PW},
    )
    assert reg.status_code == 201, reg.text
    admin_tok = reg.json()["access_token"]
    admin_hdr = {"Authorization": f"Bearer {admin_tok}"}

    u_op = client.post(
        "/api/security/users",
        headers=admin_hdr,
        json={"name": "Prv001 Operator", "email": "prv001.op@example.com", "password": PW, "role": "operator"},
    )
    assert u_op.status_code == 201, u_op.text
    op_tok = client.post("/api/auth/login", json={"email": "prv001.op@example.com", "password": PW}).json()["access_token"]

    u_vw = client.post(
        "/api/security/users",
        headers=admin_hdr,
        json={"name": "Prv001 Viewer", "email": "prv001.viewer@example.com", "password": PW, "role": "viewer"},
    )
    assert u_vw.status_code == 201, u_vw.text
    vw_tok = client.post("/api/auth/login", json={"email": "prv001.viewer@example.com", "password": PW}).json()["access_token"]

    return {
        "admin": (reg.json()["user"]["id"], admin_tok, admin_hdr),
        "operator": (u_op.json()["id"], op_tok, {"Authorization": f"Bearer {op_tok}"}),
        "viewer": (u_vw.json()["id"], vw_tok, {"Authorization": f"Bearer {vw_tok}"}),
    }


def _seed_shared_watchlist_sighting(client, creator_id: str):
    """Create a SHARED_SITE (live camera) watchlist vehicle sighting with plate + vehicle crops & track."""
    now = datetime.now(timezone.utc)
    veh_img = np.full((120, 200, 3), 180, dtype=np.uint8)
    plt_img = np.full((40, 120, 3), 240, dtype=np.uint8)
    cv2.putText(plt_img, RAW_PLATE, (6, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (10, 10, 10), 2)

    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        snap = ModelSnapshot(
            id=str(uuid4()),
            snapshot_hash=uuid4().hex + uuid4().hex,
            model_name="Prv001Model",
            model_role="general",
            model_format="onnx",
            confidence_threshold=0.35,
            iou_threshold=0.45,
            input_size=640,
            class_map={"2": "car"},
        )
        src = MediaSource(
            id=str(uuid4()),
            source_fingerprint=f"live:cam:{uuid4()}",
            source_type="LIVE_CAMERA",
            display_name="Gate Camera 1",
            storage_domain="storage",
            original_key="live/gate-cam-1",
            created_by_id=creator_id,
        )
        tr = ObjectTrack(
            id=str(uuid4()),
            track_scope=f"live:{src.id}",
            tracker_track_id="V-101",
            tracker_type="iou",
            source_id=src.id,
            visibility_scope="SHARED_SITE",
            model_snapshot_id=snap.id,
            model_role="general",
            class_id=2,
            class_name="car",
            observation_count=3,
            first_observed_at=now,
            last_observed_at=now,
        )
        wl = PlateWatchlistEntry(
            id=str(uuid4()),
            plate_display=RAW_PLATE,
            plate_compact=COMPACT_PLATE,
            category="ATTENTION_ALERT",
            label="VIP Gate Alert",
            enabled=True,
            created_by_id=creator_id,
        )
        db.add_all([snap, src, tr, wl])
        db.flush()

        consensus = TrackConsensusResult(
            local_track_key="V-101",
            vehicle_detector_class="car",
            first_seen_at=now,
            last_seen_at=now,
            best_frame_pts_seconds=1.5,
            frames_evaluated=3,
            frames_with_plate=3,
            plate_validation=validate_and_classify_plate(RAW_PLATE),
            plate_confidence=0.94,
            plate_detector_confidence=0.91,
            plate_candidates=[
                {
                    "raw_ocr_text": RAW_PLATE,
                    "normalized_plate": RAW_PLATE,
                    "plate_compact": COMPACT_PLATE,
                    "count": 3,
                    "best_confidence": 0.94,
                }
            ],
            plate_bbox={"x1": 80.0, "y1": 70.0, "x2": 160.0, "y2": 95.0},
            vehicle_bbox={"x1": 20.0, "y1": 20.0, "x2": 220.0, "y2": 140.0},
            plate_detector_model="yolo-v9-t-384-license-plate-end2end",
            plate_ocr_model="cct-s-v2-global-model",
            vehicle_color="white",
            vehicle_color_confidence=0.88,
            vehicle_type="car",
            vehicle_type_confidence=0.92,
            vehicle_attributes_model="vehicle-attributes-recognition-barrier-0039",
            vehicle_make="Toyota",
            vehicle_make_confidence=0.72,
            vehicle_model="Land Cruiser",
            vehicle_model_confidence=0.68,
            vehicle_dino_type="suv",
            vehicle_make_model_name="vehicledino_dinov2_int8.onnx",
            latency_summary={"total_ms": 120.0},
            best_vehicle_crop_bgr=veh_img,
            best_plate_crop_bgr=plt_img,
            observations=[],
        )
        sighting = persist_track_vehicle_sighting(
            db,
            consensus,
            source_scope_key=f"live:cam1:V-101:{uuid4().hex[:6]}",
            source_id=src.id,
            track_id=tr.id,
            camera_name="Gate Camera 1",
            timestamp_quality="WALL_CLOCK_LIVE",
            created_by_id=creator_id,
            commit=True,
        )
        return {
            "sighting_id": sighting.id,
            "event_id": sighting.event_id,
            "track_id": tr.id,
            "veh_crop_id": sighting.vehicle_crop_evidence_id,
            "plt_crop_id": sighting.plate_crop_evidence_id,
        }
    finally:
        db_gen.close()


def test_prv001_bypass1_and_bypass4_crops_events_search_csv_cases_tracks(client):
    users = _setup_users(client)
    admin_id, _, admin_hdr = users["admin"]
    _, _, op_hdr = users["operator"]
    _, _, vw_hdr = users["viewer"]

    ids = _seed_shared_watchlist_sighting(client, admin_id)
    assert ids["event_id"] and ids["plt_crop_id"] and ids["veh_crop_id"]

    # Link the watchlist event to an F10 IncidentCase so viewer can see the case (shared site)
    case_res = client.post(
        "/api/cases",
        headers=op_hdr,
        json={
            "title": "Gate Watchlist Followup",
            "category": "SECURITY_REVIEW",
            "priority": "HIGH",
            "sources": [{"source_type": "F02_EVENT", "source_id": ids["event_id"]}],
        },
    )
    assert case_res.status_code == 201, case_res.text
    case_id = case_res.json()["id"]

    # --- BYPASS #1: Plate & vehicle crop JPEGs must be 403 for viewer and hidden from serialization ---
    vw_sight = client.get(f"/api/vehicles/sightings/{ids['sighting_id']}", headers=vw_hdr)
    assert vw_sight.status_code == 200, vw_sight.text
    vw_sbody = vw_sight.json()
    assert RAW_PLATE not in vw_sight.text and COMPACT_PLATE not in vw_sight.text
    assert vw_sbody["effective_plate"] == MASKED_PLATE
    assert vw_sbody["plate_crop_evidence_id"] is None
    assert vw_sbody["vehicle_crop_evidence_id"] is None
    assert vw_sbody["plate_crop_redacted"] is True
    assert vw_sbody["vehicle_crop_redacted"] is True

    # Direct evidence content requests as viewer MUST return 403 Forbidden
    assert client.get(f"/api/observations/evidence/{ids['plt_crop_id']}/content", headers=vw_hdr).status_code == 403
    assert client.get(f"/api/observations/evidence/{ids['veh_crop_id']}/content", headers=vw_hdr).status_code == 403

    # Viewer cannot enumerate plate-crop assets via GET /api/observations/evidence
    vw_evd_list = client.get("/api/observations/evidence", headers=vw_hdr)
    assert vw_evd_list.status_code == 200
    evd_ids = {a["id"] for a in vw_evd_list.json()["items"]}
    assert ids["plt_crop_id"] not in evd_ids and ids["veh_crop_id"] not in evd_ids

    # Operator/admin still retain full crop & unmasked plate access
    op_sight = client.get(f"/api/vehicles/sightings/{ids['sighting_id']}", headers=op_hdr)
    assert op_sight.status_code == 200
    assert op_sight.json()["effective_plate"] == RAW_PLATE
    assert op_sight.json()["plate_crop_evidence_id"] == ids["plt_crop_id"]
    assert client.get(f"/api/observations/evidence/{ids['plt_crop_id']}/content", headers=op_hdr).status_code == 200

    # --- BYPASS #4: Unmasked plate MUST NOT appear anywhere in F02, F04, F06, CSV, F08, or F10 for viewer ---
    viewer_responses = [
        ("GET /api/events", client.get("/api/events?paginated=true", headers=vw_hdr)),
        ("GET /api/events/{id}", client.get(f"/api/events/{ids['event_id']}", headers=vw_hdr)),
        ("GET /api/observations/events", client.get("/api/observations/events", headers=vw_hdr)),
        ("GET /api/observations/events/{id}", client.get(f"/api/observations/events/{ids['event_id']}", headers=vw_hdr)),
        ("GET /api/wall/priority-events", client.get("/api/wall/priority-events?include_closed=true&window_hours=8760", headers=vw_hdr)),
        ("POST /api/search/events", client.post("/api/search/events", headers=vw_hdr, json={})),
        ("GET /api/search/events/{id}", client.get(f"/api/search/events/{ids['event_id']}", headers=vw_hdr)),
        ("POST /api/search/export.csv", client.post("/api/search/export.csv", headers=vw_hdr, json={"filters": {}})),
        ("GET /api/tracks/{id}", client.get(f"/api/tracks/{ids['track_id']}", headers=vw_hdr)),
        ("GET /api/cases/{id}", client.get(f"/api/cases/{case_id}", headers=vw_hdr)),
    ]
    for label, resp in viewer_responses:
        assert resp.status_code == 200, f"{label} failed: {resp.status_code} {resp.text}"
        assert RAW_PLATE not in resp.text, f"Unmasked plate leaked in {label}: {resp.text[:300]}"
        assert COMPACT_PLATE not in resp.text, f"Compact plate leaked in {label}: {resp.text[:300]}"

    # Viewer explicitly requesting vehicle_watchlist_match CSV export is denied 403
    csv_wl = client.post(
        "/api/search/export.csv",
        headers=vw_hdr,
        json={"filters": {"event_types": ["vehicle_watchlist_match"]}},
    )
    assert csv_wl.status_code == 403, csv_wl.text

    # Also verify legacy unmasked Event rows already in DB are still dynamically redacted for viewer
    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        ev = db.get(Event, ids["event_id"])
        ev.title = f"Legacy Watchlist Plate Match: {RAW_PLATE}"
        ev.explanation = f"Detected plate {RAW_PLATE} ({COMPACT_PLATE})"
        ev.metadata_json = {"plate_compact": COMPACT_PLATE, "plate_text": RAW_PLATE}
        db.commit()
    finally:
        db_gen.close()

    for url in (
        f"/api/events/{ids['event_id']}",
        f"/api/observations/events/{ids['event_id']}",
        f"/api/search/events/{ids['event_id']}",
        f"/api/tracks/{ids['track_id']}",
        f"/api/cases/{case_id}",
    ):
        r = client.get(url, headers=vw_hdr)
        assert r.status_code == 200
        assert RAW_PLATE not in r.text and COMPACT_PLATE not in r.text
        assert MASKED_PLATE in r.text


def test_prv001_bypass2_websocket_broadcast_masks_plates_for_viewer_not_operator(client):
    users = _setup_users(client)
    _, _, op_hdr = users["operator"]
    _, _, vw_hdr = users["viewer"]

    op_ticket = client.post(
        "/api/auth/media-ticket",
        headers=op_hdr,
        json={"resource_type": "websocket", "resource_id": "live"},
    ).json()["ticket"]
    vw_ticket = client.post(
        "/api/auth/media-ticket",
        headers=vw_hdr,
        json={"resource_type": "websocket", "resource_id": "live"},
    ).json()["ticket"]

    client.cookies.clear()
    with client.websocket_connect(f"/api/ws?ticket={op_ticket}") as ws_op:
        with client.websocket_connect(f"/api/ws?ticket={vw_ticket}") as ws_vw:
            payload = {
                "type": "detection.update",
                "camera_id": "cam-1",
                "camera_name": "Main Gate",
                "detections": [
                    {
                        "class_name": "car",
                        "confidence": 0.91,
                        "plate_text": RAW_PLATE,
                        "plate_compact": COMPACT_PLATE,
                        "vehicle_color": "white",
                    }
                ],
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
            asyncio.run(hub.broadcast(payload))
            op_msg = ws_op.receive_json()
            vw_msg = ws_vw.receive_json()

            assert op_msg["detections"][0]["plate_text"] == RAW_PLATE
            assert vw_msg["detections"][0]["plate_text"] == MASKED_PLATE
            assert "*" in vw_msg["detections"][0]["plate_compact"]
            assert RAW_PLATE not in str(vw_msg) and COMPACT_PLATE not in str(vw_msg)

            wl_payload = {
                "type": "vehicle.watchlist_match",
                "matched_plate": RAW_PLATE,
                "plate_display": RAW_PLATE,
                "title": f"Watchlist alert {RAW_PLATE}",
            }
            asyncio.run(hub.broadcast(wl_payload))
            op_wl = ws_op.receive_json()
            vw_wl = ws_vw.receive_json()
            assert op_wl["matched_plate"] == RAW_PLATE
            assert vw_wl["matched_plate"] == MASKED_PLATE
            assert RAW_PLATE not in str(vw_wl)


def test_prv001_bypass3_overlay_plate_blur_and_mjpeg_stream_role_enforcement(client):
    users = _setup_users(client)
    _, op_tok, _ = users["operator"]
    _, vw_tok, _ = users["viewer"]

    # 1. Verify draw_professional_detections(mask_plates=True) physically blurs the plate pixel ROI
    frame = np.full((300, 500, 3), 240, dtype=np.uint8)
    # Paint sharp high-contrast text stripes inside the plate bounding box (150,150)-(300,190)
    cv2.rectangle(frame, (150, 150), (300, 190), (255, 255, 255), -1)
    cv2.putText(frame, RAW_PLATE, (158, 178), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 0), 2)
    orig_roi = frame[150:190, 150:300].copy()
    orig_lap = float(cv2.Laplacian(cv2.cvtColor(orig_roi, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var())
    assert orig_lap > 500.0

    dets = [
        {
            "class_name": "car",
            "confidence": 0.95,
            "bbox": {"x1": 0.1, "y1": 0.1, "x2": 0.8, "y2": 0.85},
            "plate_bbox": {"x1": 150.0, "y1": 150.0, "x2": 300.0, "y2": 190.0},
            "plate_text": RAW_PLATE,
            "plate_confidence": 0.95,
        }
    ]
    unmasked_canvas = draw_professional_detections(frame, dets, mask_plates=False)
    masked_canvas = draw_professional_detections(frame, dets, mask_plates=True)

    masked_roi = masked_canvas[150:190, 150:300]
    masked_lap = float(cv2.Laplacian(cv2.cvtColor(masked_roi, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var())
    # Strong pixelation + Gaussian blur collapses high-frequency plate character edges dramatically
    assert masked_lap < orig_lap * 0.15, f"Plate ROI not sufficiently blurred: {masked_lap} vs {orig_lap}"
    assert not np.array_equal(unmasked_canvas, masked_canvas)

    # 2. Verify /api/monitoring/stream/{id} routes viewer to masked stream even with ?raw=true
    import threading

    cam_id = "cam-prv001-live"

    def _make_pipe():
        p = CameraPipeline(
            camera_id=cam_id,
            camera_name="Live Gate",
            source=None,  # type: ignore[arg-type]
            worker=None,  # type: ignore[arg-type]
        )
        p.latest_jpeg = b"OP_UNMASKED_JPEG"
        p.frame_sequence = 1
        p.latest_raw_jpeg = b"OP_RAW_JPEG"
        p.raw_frame_sequence = 1
        p.latest_masked_jpeg = b"VIEWER_MASKED_BLURRED_JPEG"
        p.masked_frame_sequence = 1
        return p

    def _stop_soon(pipe: CameraPipeline):
        pipe.stop.set()
        with pipe.stream_condition:
            pipe.stream_condition.notify_all()

    try:
        # Viewer passing ?raw=true MUST STILL get masked stream & header X-VIMAS-Plate-Masked: true
        p1 = _make_pipe()
        monitoring_service._pipelines[cam_id] = p1
        t1 = threading.Timer(0.15, _stop_soon, args=(p1,))
        t1.start()
        r_vw = client.get(
            f"/api/monitoring/stream/{cam_id}?raw=true",
            headers={"Authorization": f"Bearer {vw_tok}"},
        )
        t1.join()
        assert r_vw.status_code == 200
        assert r_vw.headers.get("x-vimas-plate-masked") == "true"
        assert b"VIEWER_MASKED_BLURRED_JPEG" in r_vw.content
        assert b"OP_RAW_JPEG" not in r_vw.content and b"OP_UNMASKED_JPEG" not in r_vw.content

        # Operator receives unmasked/raw stream with X-VIMAS-Plate-Masked: false
        p2 = _make_pipe()
        monitoring_service._pipelines[cam_id] = p2
        t2 = threading.Timer(0.15, _stop_soon, args=(p2,))
        t2.start()
        r_op = client.get(
            f"/api/monitoring/stream/{cam_id}?raw=true",
            headers={"Authorization": f"Bearer {op_tok}"},
        )
        t2.join()
        assert r_op.status_code == 200
        assert r_op.headers.get("x-vimas-plate-masked") == "false"
        assert b"OP_RAW_JPEG" in r_op.content
    finally:
        monitoring_service._pipelines.pop(cam_id, None)


def test_prv001_alembic_0016_backfill_downgrade_reupgrade(monkeypatch, tmp_path):
    db_path = tmp_path / "prv001_mig0016.sqlite3"
    db_url = f"sqlite:///{db_path}"
    monkeypatch.setattr(settings, "database_url", db_url)

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "e94c7a12f50d")
    eng = create_engine(db_url)
    try:
        with eng.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO evidence_assets (id, asset_type, mime_type, display_name, storage_domain, storage_key, is_original, provenance, visibility_scope, metadata_json, created_at) "
                    "VALUES ('ea-plt', 'SNAPSHOT_IMAGE', 'image/jpeg', 'plt_1.jpg', 'storage', 'evidence/vehicles/plt_1.jpg', 0, 'vehicle_intelligence', 'SHARED_SITE', '{}', '2026-12-28T00:00:00+00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO events (id, severity, title, explanation, status, metadata_json, is_demo, updated_at, occurred_at, event_type, origin, provenance_status, effective_review_status, visibility_scope, original_proposal_json, timestamp_quality) "
                    "VALUES ('ev-wl', 'high', 'Watchlist Plate Match: T 123 ABC', 'Plate T 123 ABC matched', 'proposed', '{\"plate_compact\": \"T123ABC\"}', 0, '2026-12-28T00:00:00+00:00', '2026-12-28T00:00:00+00:00', 'vehicle_watchlist_match', 'model_proposed', 'MODEL_PROPOSED', 'UNREVIEWED', 'SHARED_SITE', '{}', 'UNKNOWN')"
                )
            )

        command.upgrade(cfg, "head")
        with eng.connect() as conn:
            pii_flag = conn.execute(
                text("SELECT contains_plate_pii FROM evidence_assets WHERE id = 'ea-plt'")
            ).scalar()
            assert bool(pii_flag) is True
            ev_row = conn.execute(
                text("SELECT title, explanation, metadata_json FROM events WHERE id = 'ev-wl'")
            ).one()
            assert RAW_PLATE not in ev_row[0] and MASKED_PLATE in ev_row[0]
            assert RAW_PLATE not in ev_row[1] and MASKED_PLATE in ev_row[1]
            assert COMPACT_PLATE not in str(ev_row[2])

        command.downgrade(cfg, "e94c7a12f50d")
        assert "contains_plate_pii" not in {c["name"] for c in inspect(eng).get_columns("evidence_assets")}

        command.upgrade(cfg, "head")
        assert "contains_plate_pii" in {c["name"] for c in inspect(eng).get_columns("evidence_assets")}
    finally:
        eng.dispose()
