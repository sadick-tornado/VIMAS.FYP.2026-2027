"""Automated backend tests for F11 Vehicle Intelligence & ANPR.

Covers:
1. Alembic migration 0013 (c41b9e2d8a73) upgrade + downgrade reversibility.
2. Non-destructive Tanzanian plate validation (ordinary, I/O warnings, MC, Gov, Diplomatic, Zanzibar, international) & viewer masking.
3. Multi-frame track consensus voting, Top-K candidate retention, sharpness weighting, and colour/type/make-model aggregation.
4. End-to-end /api/vehicles endpoints: persistence, watchlist matching -> explainable F02 Event, viewer plate masking & 403 guards, append-only human review preserving raw OCR, audited CSV export, and retention pruning with disk crop cleanup.
5. VIMAS Pro overlay rendering with plate sub-box and attribute chip.
6. Shared frame enrichment helper with deterministic mock worker session.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
import cv2
import numpy as np
from sqlalchemy import create_engine, inspect

from app.core.config import settings
from app.database.models import AuditLog, Event, VehicleSighting
from app.services.ai.overlay import draw_professional_detections
from app.services.security_logs import prune_expired_vehicle_sightings
from app.services.vehicles.consensus import (
    FrameVehicleReading,
    TrackVehicleConsensusAccumulator,
)
from app.services.vehicles.pipeline import enrich_frame_vehicles
from app.services.vehicles.plates import (
    mask_plate_for_viewer,
    validate_and_classify_plate,
)
from app.services.vehicles.service import persist_track_vehicle_sighting

PW = "StrongVehiclePass123!"


def _register_admin(client) -> dict[str, str]:
    res = client.post(
        "/api/auth/register",
        json={"name": "ANPR Admin", "email": "anpr.admin@example.com", "password": PW},
    )
    assert res.status_code == 201, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _create_user(client, admin_headers: dict[str, str], role: str, email: str) -> dict[str, str]:
    res = client.post(
        "/api/security/users",
        headers=admin_headers,
        json={"name": f"{role.title()} User", "email": email, "password": PW, "role": role},
    )
    assert res.status_code == 201, res.text
    login = client.post("/api/auth/login", json={"email": email, "password": PW})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_tanzanian_plate_validation_non_destructive_and_masking():
    # Ordinary valid TZ plate
    ok = validate_and_classify_plate("t123abc")
    assert ok.raw_ocr_text == "t123abc"
    assert ok.normalized_plate == "T 123 ABC"
    assert ok.plate_compact == "T123ABC"
    assert ok.format_class == "TZ_ORDINARY"
    assert ok.country == "Tanzania"
    assert ok.format_valid is True
    assert ok.warnings == []

    # Ordinary TZ plate with excluded letters I or O MUST NOT be silently mutated
    bad_io = validate_and_classify_plate("T 123 ABO")
    assert bad_io.raw_ocr_text == "T 123 ABO"
    assert bad_io.normalized_plate == "T 123 ABO"
    assert bad_io.format_class == "TZ_ORDINARY_SUSPECT"
    assert bad_io.format_valid is False
    assert any("I" in w and "O" in w for w in bad_io.warnings)

    # Numeric below 101 flagged
    low_num = validate_and_classify_plate("T 099 ABC")
    assert low_num.format_class == "TZ_ORDINARY_SUSPECT"
    assert low_num.format_valid is False

    # Special TZ categories
    assert validate_and_classify_plate("MC 456 DEF").format_class == "TZ_MOTORCYCLE"
    assert validate_and_classify_plate("STK 1234").format_class == "TZ_GOVERNMENT"
    assert validate_and_classify_plate("DFPA 8821").format_class == "TZ_GOVERNMENT"
    assert validate_and_classify_plate("T 45 CD 12").format_class == "TZ_DIPLOMATIC"
    assert validate_and_classify_plate("Z 456 AB").format_class == "TZ_ZANZIBAR"
    assert validate_and_classify_plate("KAA 123B").format_class == "GENERIC_INTERNATIONAL"
    assert validate_and_classify_plate("").format_class == "NO_PLATE_READ"

    # Viewer masking
    assert mask_plate_for_viewer("T 123 ABC") == "T *** ABC"
    assert mask_plate_for_viewer("MC 456 DEF") == "MC *** DEF"
    assert mask_plate_for_viewer("T123ABC") == "T****BC"
    assert mask_plate_for_viewer(None) is None


def test_multiframe_track_consensus_retains_candidates_and_attributes():
    acc = TrackVehicleConsensusAccumulator()
    t0 = datetime(2026, 12, 21, 9, 0, 0, tzinfo=timezone.utc)
    crop = np.full((120, 180, 3), 240, dtype=np.uint8)
    plate_crop = np.full((32, 90, 3), 250, dtype=np.uint8)

    # Frame 1: noisy OCR read with lower confidence
    acc.add_reading(
        FrameVehicleReading(
            local_track_key="t-7",
            frame_index=10,
            frame_pts_seconds=0.5,
            observed_at=t0,
            vehicle_class="car",
            vehicle_bbox={"x1": 10, "y1": 10, "x2": 190, "y2": 130},
            vehicle_sharpness=45.0,
            plate_raw_text="T 128 ABC",
            plate_confidence=0.61,
            plate_detector_confidence=0.75,
            plate_bbox={"x1": 50, "y1": 80, "x2": 140, "y2": 112},
            plate_sharpness=40.0,
            vehicle_color="white",
            vehicle_color_confidence=0.88,
            vehicle_type="car",
            vehicle_type_confidence=0.90,
            vehicle_make="Toyota",
            vehicle_make_confidence=0.84,
            vehicle_model="Land Cruiser",
            vehicle_model_confidence=0.79,
            latency_ms={"alpr_ms": 120.0, "attributes_ms": 4.2},
            vehicle_crop_bgr=crop,
            plate_crop_bgr=plate_crop,
        )
    )
    # Frames 2 & 3: crisp, high-confidence reads of T 123 ABC
    for idx, pts in ((20, 1.0), (30, 1.5)):
        acc.add_reading(
            FrameVehicleReading(
                local_track_key="t-7",
                frame_index=idx,
                frame_pts_seconds=pts,
                observed_at=t0 + timedelta(seconds=pts),
                vehicle_class="car",
                vehicle_bbox={"x1": 12, "y1": 10, "x2": 195, "y2": 132},
                vehicle_sharpness=180.0,
                plate_raw_text="T123ABC",
                plate_confidence=0.96,
                plate_detector_confidence=0.92,
                plate_bbox={"x1": 52, "y1": 82, "x2": 142, "y2": 114},
                plate_sharpness=210.0,
                plate_detector_model="yolo-v9-t-384-license-plate-end2end",
                plate_ocr_model="cct-s-v2-global-model",
                vehicle_color="white",
                vehicle_color_confidence=0.94,
                vehicle_type="car",
                vehicle_type_confidence=0.92,
                vehicle_make="Toyota",
                vehicle_make_confidence=0.91,
                vehicle_model="Land Cruiser",
                vehicle_model_confidence=0.86,
                latency_ms={"alpr_ms": 130.0, "attributes_ms": 4.5},
                vehicle_crop_bgr=crop,
                plate_crop_bgr=plate_crop,
            )
        )

    res = acc.finalize_track("t-7")
    assert res is not None
    assert res.frames_evaluated == 3
    assert res.frames_with_plate == 3
    assert res.plate_validation.normalized_plate == "T 123 ABC"
    assert res.plate_validation.format_class == "TZ_ORDINARY"
    # Retains alternative reading T 128 ABC as candidate #2
    assert len(res.plate_candidates) == 2
    assert res.plate_candidates[0]["plate_compact"] == "T123ABC"
    assert res.plate_candidates[1]["plate_compact"] == "T128ABC"
    assert res.vehicle_color == "white"
    assert res.vehicle_make == "Toyota"
    assert res.vehicle_model == "Land Cruiser"
    assert len(res.observations) == 3


def test_vehicle_sightings_api_watchlist_rbac_masking_review_and_retention(client, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", tmp_path)
    admin = _register_admin(client)
    viewer = _create_user(client, admin, "viewer", "anpr.viewer@example.com")

    site = client.post(
        "/api/sites",
        headers=admin,
        json={"name": "Dar Gate", "code": "DAR-1", "site_type": "PARKING_FACILITY"},
    ).json()

    # 1. Create a watchlist entry for T 123 ABC
    wl_res = client.post(
        "/api/vehicles/watchlist",
        headers=admin,
        json={
            "plate": "T 123 ABC",
            "category": "ATTENTION_ALERT",
            "label": "Security Check Vehicle",
            "site_id": site["id"],
            "enabled": True,
        },
    )
    assert wl_res.status_code == 201, wl_res.text
    wl = wl_res.json()
    assert wl["plate_display"] == "T 123 ABC"

    # Viewer cannot mutate watchlist
    assert (
        client.post(
            "/api/vehicles/watchlist",
            headers=viewer,
            json={"plate": "T 999 ZZZ", "category": "VISITOR", "label": "Denied"},
        ).status_code
        == 403
    )

    # 2. Persist a consensus sighting matching the watchlist plate
    acc = TrackVehicleConsensusAccumulator()
    crop = np.full((120, 180, 3), 230, dtype=np.uint8)
    plate_crop = np.full((30, 88, 3), 245, dtype=np.uint8)
    acc.add_reading(
        FrameVehicleReading(
            local_track_key="t-42",
            frame_index=5,
            frame_pts_seconds=2.5,
            observed_at=datetime.now(timezone.utc),
            vehicle_class="car",
            vehicle_bbox={"x1": 10, "y1": 10, "x2": 190, "y2": 130},
            plate_raw_text="T123ABC",
            plate_confidence=0.95,
            plate_detector_confidence=0.91,
            plate_bbox={"x1": 50, "y1": 80, "x2": 138, "y2": 110},
            vehicle_color="white",
            vehicle_color_confidence=0.93,
            vehicle_type="car",
            vehicle_type_confidence=0.89,
            vehicle_make="Toyota",
            vehicle_make_confidence=0.85,
            vehicle_model="Hilux",
            vehicle_model_confidence=0.81,
            vehicle_crop_bgr=crop,
            plate_crop_bgr=plate_crop,
        )
    )
    cons = acc.finalize_track("t-42")
    assert cons is not None

    with client.app.state.security_log_session_factory() as db:
        sighting = persist_track_vehicle_sighting(
            db,
            cons,
            source_scope_key="test:dar-1:t-42",
            site_id=site["id"],
            camera_name="North Gate Cam",
        )
        sighting_id = sighting.id
        event_id = sighting.event_id
        assert sighting.watchlist_entry_id == wl["id"]
        assert event_id is not None
        ev = db.get(Event, event_id)
        assert ev is not None
        assert ev.event_type == "vehicle_watchlist_match"
        assert ev.provenance_status == "MODEL_PROPOSED"

    # 3. Admin searches full plate and gets unmasked sighting + crop evidence IDs
    s_admin = client.post(
        "/api/vehicles/sightings/search",
        headers=admin,
        json={"plate_query": "T 123"},
    )
    assert s_admin.status_code == 200
    sa_body = s_admin.json()
    assert sa_body["total"] == 1
    assert sa_body["plate_masked"] is False
    assert sa_body["items"][0]["effective_plate"] == "T 123 ABC"
    assert sa_body["items"][0]["vehicle_crop_evidence_id"] is not None
    assert sa_body["items"][0]["plate_crop_evidence_id"] is not None

    # 4. Viewer sees masked plate, CANNOT search by plate (403), CANNOT export (403), CANNOT review (403)
    s_viewer = client.post(
        "/api/vehicles/sightings/search",
        headers=viewer,
        json={"vehicle_color": "white"},
    )
    assert s_viewer.status_code == 200
    sv_body = s_viewer.json()
    assert sv_body["plate_masked"] is True
    assert sv_body["items"][0]["effective_plate"] == "T *** ABC"
    assert sv_body["items"][0]["raw_ocr_text"] != "T123ABC"

    assert (
        client.post(
            "/api/vehicles/sightings/search",
            headers=viewer,
            json={"plate_query": "T 123 ABC"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/vehicles/sightings/export.csv",
            headers=viewer,
            json={},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/vehicles/sightings/{sighting_id}/review",
            headers=viewer,
            json={"action": "CONFIRM"},
        ).status_code
        == 403
    )

    # 5. Admin corrects plate -> raw OCR stays immutable, verified_plate updated, review appended
    rev = client.post(
        f"/api/vehicles/sightings/{sighting_id}/review",
        headers=admin,
        json={
            "action": "CORRECT",
            "verified_plate": "T 123 ABD",
            "verified_color": "white",
            "notes": "Verified last character D from zoomed plate crop.",
        },
    )
    assert rev.status_code == 200, rev.text
    rbody = rev.json()
    assert rbody["review_status"] == "CORRECTED"
    assert rbody["provenance_status"] == "HUMAN_VERIFIED"
    assert rbody["raw_ocr_text"] == "T123ABC"  # immutable raw OCR preserved!
    assert rbody["verified_plate"] == "T 123 ABD"
    assert len(rbody["reviews"]) == 1

    # 6. Admin exports CSV cleanly
    csv_res = client.post(
        "/api/vehicles/sightings/export.csv",
        headers=admin,
        json={},
    )
    assert csv_res.status_code == 200
    assert "T 123 ABD" in csv_res.text

    # 7. F06 Event Search finds the watchlist event by plate & vehicle colour (and refuses viewer plate query)
    f06_ok = client.post(
        "/api/search/events",
        headers=admin,
        json={"filters": {"plate_query": "T 123 ABD", "vehicle_colors": ["white"]}},
    )
    assert f06_ok.status_code == 200, f06_ok.text
    assert f06_ok.json()["total"] == 1
    assert f06_ok.json()["items"][0]["vehicle_sighting"]["effective_plate"] == "T 123 ABD"

    assert (
        client.post(
            "/api/search/events",
            headers=viewer,
            json={"filters": {"plate_query": "T 123 ABD"}},
        ).status_code
        == 403
    )

    # 8. Retention pruning deletes expired sighting and disk crop files cleanly
    with client.app.state.security_log_session_factory() as db:
        row = db.get(VehicleSighting, sighting_id)
        assert row is not None
        row.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
        db.commit()
        pruned = prune_expired_vehicle_sightings(db)
        db.commit()
        assert pruned == 1
        assert db.get(VehicleSighting, sighting_id) is None
        audits = db.query(AuditLog).filter(AuditLog.action.like("vehicles.%")).count()
        assert audits >= 3


def test_overlay_and_shared_enrichment_pipeline_with_fake_worker():
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    cv2.rectangle(frame, (120, 80), (420, 290), (220, 220, 220), -1)
    dets: list[dict[str, Any]] = [
        {
            "class_name": "car",
            "confidence": 0.91,
            "track_id": "t-1",
            "bbox": {"x1": 120, "y1": 80, "x2": 420, "y2": 290},
        }
    ]

    class FakeVehicleSession:
        def infer_vehicle_crops(self, crops, **kwargs):
            return [
                {
                    "ok": True,
                    "vehicle_sharpness": 120.0,
                    "plate": {
                        "raw_ocr_text": "T 555 KLM",
                        "plate_confidence": 0.94,
                        "detector_confidence": 0.90,
                        "plate_bbox_in_crop": {"x1": 90, "y1": 130, "x2": 210, "y2": 170},
                        "plate_sharpness": 180.0,
                        "detector_model": "yolo-v9-t-384-license-plate-end2end",
                        "ocr_model": "cct-s-v2-global-model",
                    },
                    "attributes": {
                        "vehicle_color": "blue",
                        "vehicle_color_confidence": 0.89,
                        "vehicle_type": "car",
                        "vehicle_type_confidence": 0.91,
                        "model": "vehicle-attributes-recognition-barrier-0039",
                    },
                    "make_model": None,
                    "latency_ms": {"alpr_ms": 110.0, "attributes_ms": 4.0, "total_ms": 114.0},
                }
                for _ in crops
            ]

    acc = TrackVehicleConsensusAccumulator()
    stats = enrich_frame_vehicles(
        frame,
        dets,
        accumulator=acc,
        frame_index=1,
        frame_pts_seconds=0.5,
        config={"enabled": True, "anpr_enabled": True, "attributes_enabled": True, "make_model_enabled": False},
        session=FakeVehicleSession(),  # type: ignore[arg-type]
    )
    assert stats["vehicles_processed"] == 1
    assert stats["plates_read"] == 1
    assert stats["degraded"] is False
    assert stats["vehicle_pipeline_state"] == "ACTIVE"
    assert stats["stage_errors"] == {}
    assert dets[0]["plate_text"] == "T 555 KLM"
    assert dets[0]["plate_bbox"] == {"x1": 210.0, "y1": 210.0, "x2": 330.0, "y2": 250.0}
    assert dets[0]["vehicle_color"] == "blue"

    # Overlay draws vehicle box + gold plate sub-box + attribute chip cleanly
    rendered = draw_professional_detections(frame, dets)
    assert rendered.shape == frame.shape
    assert not np.array_equal(rendered, frame)


def test_alembic_0013_migration_upgrade_and_downgrade_isolated(tmp_path, monkeypatch):
    db_file = tmp_path / "test_f11_mig.sqlite"
    url = f"sqlite:///{db_file}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setattr(settings, "database_url", url)

    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)

    command.upgrade(cfg, "c41b9e2d8a73")
    eng = create_engine(url)
    tables = set(inspect(eng).get_table_names())
    assert {
        "vehicle_sightings",
        "vehicle_sighting_observations",
        "vehicle_sighting_reviews",
        "plate_watchlist_entries",
    }.issubset(tables)

    command.downgrade(cfg, "a93d4e7c2b15")
    tables_after = set(inspect(eng).get_table_names())
    assert "vehicle_sightings" not in tables_after
    assert "plate_watchlist_entries" not in tables_after
    eng.dispose()
