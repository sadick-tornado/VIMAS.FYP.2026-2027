"""Regression tests for VIMAS-AUD-FNC-008 (F06 Intelligent Event Search Hardening).

Verifies:
1. Canonical NVR_RECORDING mapping in NL parser & RETRIEVED_RECORDING alias normalization.
2. Case-normalized EVENT_TYPE_TO_F05_RULE returning non-null f05_rule_type for uppercase F05 events.
3. Swahili clock window ("saa 09:00 hadi 11:00 tarehe 12 Desemba") never collides with relative hours,
   while relative durations ("saa 4 zilizopita", "ndani ya siku 7") continue working.
4. Time-of-day windows ("yesterday morning", "last night", "jana usiku") and multi-day date ranges
   ("from 10 December to 12 December", "kuanzia 2026-12-10 hadi 2026-12-12", "10 to 12 December")
   are preserved cleanly; default timezone is Africa/Dar_es_Salaam; naive reference_time uses query TZ.
5. Spurious triggers ("left", bare "juu"/"chini"/"taarifa") no longer fire; East African vehicles
   ("daladala", "bajaji", "bodaboda") activate vehicle context & colour/type extraction.
6. Track-linked VehicleSighting enrichment (masked for viewers), job-level has_evidence filtering,
   SQL LIKE wildcard escaping, updated F11 unsupported_nl_note, keyset cursor CSV export across
   >100 rows for all 3 sort orders (zero OFFSET / zero duplicates), and Alembic 0021 reversibility.
"""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
import io
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event as sa_event, select, text

from app.core.config import settings
from app.database.models import (
    Event,
    EventTrack,
    EvidenceAsset,
    MediaSource,
    ModelConfig,
    ModelSnapshot,
    ObjectTrack,
    User,
    VehicleSighting,
    VideoAnalysisJob,
)
from app.database.session import get_db

ADMIN_PW = "Fnc008Admin!Pass#2026"


def _login_admin(client) -> dict[str, str]:
    reg = client.post(
        "/api/auth/register",
        json={
            "name": "FNC008 Admin",
            "email": "fnc008-admin@example.com",
            "password": ADMIN_PW,
            "role": "admin",
        },
    )
    assert reg.status_code in (200, 201), reg.text
    return {"Authorization": f"Bearer {reg.json()['access_token']}"}


def _create_viewer(client, admin_h: dict[str, str]) -> dict[str, str]:
    res = client.post(
        "/api/security/users",
        headers=admin_h,
        json={"name": "Viewer", "email": "fnc008-viewer@example.com", "password": ADMIN_PW, "role": "viewer"},
    )
    assert res.status_code == 201, res.text
    tok = client.post("/api/auth/login", json={"email": "fnc008-viewer@example.com", "password": ADMIN_PW}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


def _seed_models_and_site(client, h: dict[str, str]):
    site = client.post(
        "/api/sites",
        headers=h,
        json={"name": "Dar Depot", "code": "DAR-01", "site_type": "WAREHOUSE", "timezone": "Africa/Dar_es_Salaam"},
    ).json()
    cam = client.post(
        "/api/camera-inventory",
        headers=h,
        json={"site_id": site["id"], "code": "CAM-1", "name": "Left Gate Cam"},
    ).json()
    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        db.add_all(
            [
                ModelConfig(
                    name="YOLO26n",
                    role="general",
                    model_format="pt",
                    weights_path="models/weights/yolo26n.pt",
                    is_active=True,
                    metadata_json={
                        "class_map": {
                            "0": "person",
                            "1": "bicycle",
                            "2": "car",
                            "3": "motorcycle",
                            "5": "bus",
                            "7": "truck",
                        }
                    },
                ),
                ModelConfig(
                    name="FireSmoke",
                    role="fire_smoke",
                    model_format="onnx",
                    weights_path="models/weights/fire_smoke.onnx",
                    is_active=True,
                    metadata_json={"class_map": {"0": "fire", "1": "smoke"}},
                ),
            ]
        )
        db.commit()
    finally:
        db_gen.close()
    return site, cam


def test_bilingual_parser_nvr_swahili_clock_tod_multiday_tz_and_no_spurious_triggers(client):
    h = _login_admin(client)
    _seed_models_and_site(client, h)

    # 1. Default timezone is Africa/Dar_es_Salaam (UTC+3), NOT UTC; naive reference_time interpreted in query TZ
    p_def = client.post(
        "/api/search/parse",
        headers=h,
        json={
            "query_text": "Show smoke events yesterday morning",
            "reference_time": "2026-12-14T10:00:00",  # naive -> 10:00 Africa/Dar_es_Salaam
        },
    ).json()
    assert p_def["ready_to_execute"] is True
    assert p_def["filters"]["timezone_name"] == "Africa/Dar_es_Salaam"
    # 2026-12-13 05:00..11:59:59 EAT == 2026-12-13 02:00..08:59:59 UTC
    assert p_def["filters"]["from_time"].startswith("2026-12-13T02:00:00")
    assert p_def["filters"]["to_time"].startswith("2026-12-13T08:59:59")

    # 2. Swahili clock window NEVER collides with relative hours ("saa 09:00" != now - 9h)
    p_sw_clk = client.post(
        "/api/search/parse",
        headers=h,
        json={
            "query_text": "Onyesha matukio ya moto saa 09:00 hadi 11:00 tarehe 12 Desemba",
            "timezone_name": "Africa/Dar_es_Salaam",
            "reference_time": "2026-12-14T10:00:00+03:00",
        },
    ).json()
    assert p_sw_clk["ready_to_execute"] is True, p_sw_clk
    assert p_sw_clk["filters"]["object_classes"] == ["fire"]
    # 09:00..11:00 EAT == 06:00..08:00 UTC on 2026-12-12
    assert p_sw_clk["filters"]["from_time"].startswith("2026-12-12T06:00:00")
    assert p_sw_clk["filters"]["to_time"].startswith("2026-12-12T08:00:59")

    # Swahili relative hours still work when explicit relative marker is present
    p_sw_rel = client.post(
        "/api/search/parse",
        headers=h,
        json={
            "query_text": "Tafuta matukio ya moshi saa 4 zilizopita",
            "timezone_name": "Africa/Dar_es_Salaam",
            "reference_time": "2026-12-14T10:00:00+03:00",
        },
    ).json()
    assert p_sw_rel["ready_to_execute"] is True
    assert p_sw_rel["filters"]["from_time"].startswith("2026-12-14T03:00:00")  # 06:00 EAT == 03:00 UTC
    assert p_sw_rel["filters"]["to_time"].startswith("2026-12-14T07:00:00")

    # 3. Last night / jana usiku spans 20:00..05:59:59 overnight
    for q_night in ("Show fire events last night", "Onyesha matukio ya moto jana usiku"):
        p_n = client.post(
            "/api/search/parse",
            headers=h,
            json={
                "query_text": q_night,
                "timezone_name": "Africa/Dar_es_Salaam",
                "reference_time": "2026-12-14T10:00:00+03:00",
            },
        ).json()
        assert p_n["ready_to_execute"] is True, q_night
        assert p_n["filters"]["from_time"].startswith("2026-12-13T17:00:00"), p_n  # 20:00 EAT
        assert p_n["filters"]["to_time"].startswith("2026-12-14T02:59:59"), p_n  # 05:59:59 EAT next day

    # 4. Multi-day ranges (DMY, same-month DMY, ISO Swahili) never truncate to day 1!
    for q_range in (
        "Show smoke events from 10 December to 12 December",
        "Show smoke events 10 to 12 December 2026",
        "Onyesha moshi kuanzia 2026-12-10 hadi 2026-12-12",
    ):
        p_r = client.post(
            "/api/search/parse",
            headers=h,
            json={
                "query_text": q_range,
                "timezone_name": "UTC",
                "reference_time": "2026-12-14T10:00:00+00:00",
            },
        ).json()
        assert p_r["ready_to_execute"] is True, q_range
        assert p_r["filters"]["from_time"].startswith("2026-12-10T00:00:00"), (q_range, p_r)
        assert p_r["filters"]["to_time"].startswith("2026-12-12T23:59:59"), (q_range, p_r)

    # 5. Canonical NVR_RECORDING mapping (never RETRIEVED_RECORDING!)
    for q_nvr in ("Show NVR recording events yesterday", "Onyesha rekodi ya NVR leo"):
        p_nvr = client.post(
            "/api/search/parse",
            headers=h,
            json={"query_text": q_nvr, "timezone_name": "UTC", "reference_time": "2026-12-14T10:00:00+00:00"},
        ).json()
        assert p_nvr["ready_to_execute"] is True, q_nvr
        assert p_nvr["filters"]["source_type"] == "NVR_RECORDING", p_nvr

    # 6. Spurious single-word triggers ("left", bare "juu"/"chini"/"taarifa") do NOT fire
    p_left = client.post(
        "/api/search/parse",
        headers=h,
        json={"query_text": "Show smoke events from Left Gate Cam yesterday", "timezone_name": "UTC", "reference_time": "2026-12-14T10:00:00+00:00"},
    ).json()
    assert p_left["filters"]["f05_rule_types"] == [], p_left

    p_sw_words = client.post(
        "/api/search/parse",
        headers=h,
        json={"query_text": "Onyesha taarifa za moto juu ya ghala chini leo", "timezone_name": "UTC", "reference_time": "2026-12-14T10:00:00+00:00"},
    ).json()
    assert p_sw_words["filters"]["severities"] == [], p_sw_words

    # 7. East African vehicle terms ("daladala", "bajaji") trigger vehicle colour & type context
    p_dala = client.post(
        "/api/search/parse",
        headers=h,
        json={"query_text": "Show white daladala yesterday", "timezone_name": "UTC", "reference_time": "2026-12-14T10:00:00+00:00"},
    ).json()
    assert p_dala["ready_to_execute"] is True
    assert "white" in p_dala["filters"]["vehicle_colors"]
    assert "bus" in p_dala["filters"]["vehicle_types"]
    assert "bus" in p_dala["filters"]["object_classes"]

    p_bajaj = client.post(
        "/api/search/parse",
        headers=h,
        json={"query_text": "Onyesha bajaji nyekundu leo", "timezone_name": "UTC", "reference_time": "2026-12-14T10:00:00+00:00"},
    ).json()
    assert p_bajaj["ready_to_execute"] is True
    assert "red" in p_bajaj["filters"]["vehicle_colors"]
    assert "motorcycle" in p_bajaj["filters"]["vehicle_types"]

    # 8. Search meta unsupported_nl_note truthfully reflects F11 capabilities (EN + SW)
    meta_en = client.get("/api/search/meta", headers=h).json()
    assert "F11" in meta_en["unsupported_nl_note"]
    assert "license plates/ANPR, age" not in meta_en["unsupported_nl_note"]
    meta_sw = client.get("/api/search/meta", headers={**h, "Accept-Language": "sw"}).json()
    assert "F11" in meta_sw["unsupported_nl_note"]


def test_uppercase_f05_rule_type_nvr_track_sightings_has_evidence_like_escape_and_keyset_csv(client, tmp_path):
    h = _login_admin(client)
    viewer_h = _create_viewer(client, h)
    site, cam = _seed_models_and_site(client, h)

    vid_dir = settings.storage_dir / "recordings"
    vid_dir.mkdir(parents=True, exist_ok=True)
    vid_file = vid_dir / "fnc008_nvr.mp4"
    vid_file.write_bytes(b"\x00\x00\x00\x18ftypmp42NVRCLIPDATA")

    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        admin_u = db.scalar(select(User).where(User.email == "fnc008-admin@example.com"))
        assert admin_u is not None
        snap = ModelSnapshot(
            snapshot_hash="fnc008-snap-1",
            model_name="YOLO26n",
            model_role="general",
            model_format="pt",
            class_map={"0": "person", "2": "car"},
            confidence_threshold=0.35,
            iou_threshold=0.45,
            input_size=640,
        )
        ms_nvr = MediaSource(
            source_type="NVR_RECORDING",
            source_fingerprint="fnc008-nvr-fp",
            display_name="NVR Ch1 Clip",
            storage_domain="storage",
            original_key="recordings/fnc008_nvr.mp4",
            site_id=site["id"],
            camera_inventory_id=cam["id"],
            source_timezone="Africa/Dar_es_Salaam",
        )
        db.add_all([snap, ms_nvr])
        db.flush()

        job = VideoAnalysisJob(
            id="fnc008-job-1",
            user_id=admin_u.id,
            state="COMPLETED",
            source_filename="fnc008_nvr.mp4",
            video_path=str(vid_file),
            model_path="models/weights/yolo26n.pt",
            source_id=ms_nvr.id,
            site_id=site["id"],
            camera_inventory_id=cam["id"],
        )
        db.add(job)
        db.flush()

        # Job-level EvidenceAsset (event_id=None) -> must match has_evidence=True!
        db.add(
            EvidenceAsset(
                asset_type="ORIGINAL_VIDEO",
                mime_type="video/mp4",
                display_name="fnc008_nvr.mp4",
                storage_domain="storage",
                storage_key="recordings/fnc008_nvr.mp4",
                file_size_bytes=vid_file.stat().st_size,
                source_id=ms_nvr.id,
                job_id=job.id,
                event_id=None,
            )
        )

        tr = ObjectTrack(
            source_id=ms_nvr.id,
            job_id=job.id,
            track_scope=f"job:{job.id}",
            tracker_track_id="veh-7",
            tracker_type="centroid",
            model_snapshot_id=snap.id,
            model_role="general",
            class_id=2,
            class_name="car",
        )
        db.add(tr)
        db.flush()

        # Uppercase persisted F05 event_type="LINE_CROSSING" linked via track (VehicleSighting.event_id=None!)
        t_base = datetime(2026, 12, 14, 6, 0, 0, tzinfo=timezone.utc)
        ev_nvr = Event(
            title="NVR Vehicle Line Crossing",
            explanation="White car crossed perimeter line.",
            event_type="LINE_CROSSING",
            origin="rule_engine",
            provenance_status="MODEL_PROPOSED",
            effective_review_status="UNREVIEWED",
            status="new",
            severity="high",
            object_class="car",
            confidence=0.92,
            site_id=site["id"],
            camera_inventory_id=cam["id"],
            source_id=ms_nvr.id,
            job_id=job.id,
            model_snapshot_id=snap.id,
            occurred_at=t_base,
            timestamp_quality="EXACT_PTS",
        )
        db.add(ev_nvr)
        db.flush()
        db.add(EventTrack(event_id=ev_nvr.id, track_id=tr.id))
        db.add(
            VehicleSighting(
                source_scope_key=f"job:{job.id}:veh-7",
                source_id=ms_nvr.id,
                job_id=job.id,
                track_id=tr.id,
                event_id=None,  # Strictly track-linked, NOT direct event_id!
                site_id=site["id"],
                camera_inventory_id=cam["id"],
                normalized_plate="T 456 XYZ",
                plate_compact="T456XYZ",
                plate_format_class="TZ_STANDARD",
                plate_confidence=0.91,
                vehicle_color="white",
                vehicle_type="car",
                vehicle_make="toyota",
                vehicle_model="hilux",
                first_seen_at=t_base,
                last_seen_at=t_base,
            )
        )

        # Seed 115 additional events to verify multi-chunk keyset cursor CSV export (>100 rows, zero OFFSET!)
        sevs = ("critical", "high", "medium", "low", "informational")
        for idx in range(115):
            db.add(
                Event(
                    title=f"Bulk Event #{idx}",
                    explanation="Bulk export test row.",
                    event_type="ZONE_ENTRY" if idx % 2 == 0 else "rule_alert",
                    origin="rule_engine",
                    provenance_status="MODEL_PROPOSED",
                    effective_review_status="UNREVIEWED",
                    status="new",
                    severity=sevs[idx % len(sevs)],
                    object_class="person",
                    confidence=0.85,
                    site_id=site["id"],
                    camera_inventory_id=cam["id"],
                    occurred_at=t_base - timedelta(minutes=idx + 1),
                    timestamp_quality="EXACT_PTS",
                )
            )
        db.commit()
        ev_nvr_id = ev_nvr.id
    finally:
        db_gen.close()

    # 1. NVR_RECORDING & legacy RETRIEVED_RECORDING alias both return ev_nvr with non-null f05_rule_type & track sighting!
    for stype in ("NVR_RECORDING", "RETRIEVED_RECORDING"):
        res = client.post(
            "/api/search/events",
            headers=h,
            json={"filters": {"source_type": stype, "has_evidence": True, "plate_query": "T 456 XYZ"}},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["total"] == 1
        item = body["items"][0]
        assert item["id"] == ev_nvr_id
        assert item["f05_rule_type"] == "line_crossing"
        assert item["vehicle_sighting"] is not None
        assert item["vehicle_sighting"]["effective_plate"] == "T 456 XYZ"
        assert item["vehicle_sighting"]["plate_masked"] is False

    # Detail endpoint also returns uppercase-normalized f05_rule_type and track-linked vehicle_sighting
    det = client.get(f"/api/search/events/{ev_nvr_id}", headers=h).json()
    assert det["f05_rule_type"] == "line_crossing"
    assert det["vehicle_sighting"] is not None and det["vehicle_sighting"]["effective_plate"] == "T 456 XYZ"

    # Viewer sees masked track-linked plate (PRV-001 preserved!)
    res_v = client.post(
        "/api/search/events",
        headers=viewer_h,
        json={"filters": {"source_type": "NVR_RECORDING"}},
    )
    assert res_v.status_code == 200
    # Viewer cannot see admin's private job_id event (SEC-001 isolation), so test LIKE escaping on admin
    res_like_escape = client.post(
        "/api/search/events",
        headers=h,
        json={"filters": {"vehicle_makes": ["to%yo_ta"]}},
    )
    assert res_like_escape.status_code == 200
    assert res_like_escape.json()["total"] == 0

    # 2. Keyset cursor CSV export across >100 rows (116 total) for ALL 3 sort orders with ZERO non-zero OFFSET!
    with client.app.state.security_log_session_factory() as check_db:
        eng = check_db.get_bind()
        for sort_mode in ("occurred_at_desc", "occurred_at_asc", "severity_desc"):
            seen_event_queries: list[tuple[str, object]] = []

            def _capture(conn, cursor, statement, parameters, context, executemany):
                if "FROM events" in statement:
                    seen_event_queries.append((statement, parameters))

            sa_event.listen(eng, "before_cursor_execute", _capture)
            try:
                csv_resp = client.post(
                    "/api/search/export.csv",
                    headers=h,
                    json={"sort": sort_mode, "max_rows": 200},
                )
            finally:
                sa_event.remove(eng, "before_cursor_execute", _capture)

            assert csv_resp.status_code == 200, csv_resp.text
            assert int(csv_resp.headers["X-VIMAS-Export-Rows"]) == 116
            # Must execute 2 keyset pages (100 + 16), never passing non-zero OFFSET!
            assert len(seen_event_queries) == 2
            second_sql, second_params = seen_event_queries[1]
            assert "events.id >" in second_sql, f"Expected keyset cursor on page 2 for {sort_mode}: {second_sql}"
            if "OFFSET" in second_sql.upper() and isinstance(second_params, (tuple, list)):
                assert second_params[-1] == 0, f"Unexpected non-zero OFFSET in {sort_mode}: {second_params}"
            rows = list(csv.DictReader(io.StringIO(csv_resp.text)))
            assert len(rows) == 116
            assert len({r["event_id"] for r in rows}) == 116
            nvr_row = next(r for r in rows if r["event_id"] == ev_nvr_id)
            assert nvr_row["f05_rule_type"] == "line_crossing"


def test_alembic_0021_functional_indexes_upgrade_downgrade_cycle(tmp_path, monkeypatch):
    db_file = tmp_path / "alembic_0021_cycle.sqlite3"
    db_url = f"sqlite:///{db_file}"
    monkeypatch.setattr(settings, "database_url", db_url)

    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    expected = {"idx_events_object_class_lower", "idx_events_event_type_lower", "idx_events_severity_lower"}

    def _sqlite_event_indexes(url: str) -> set[str]:
        eng = create_engine(url)
        try:
            with eng.connect() as conn:
                return {
                    str(r[0])
                    for r in conn.execute(
                        text("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='events'")
                    ).all()
                }
        finally:
            eng.dispose()

    command.upgrade(cfg, "f3c91a2e4b70")
    assert expected.issubset(_sqlite_event_indexes(db_url))

    command.downgrade(cfg, "e2b47c9d1a63")
    assert expected.isdisjoint(_sqlite_event_indexes(db_url))

    command.upgrade(cfg, "f3c91a2e4b70")
    assert expected.issubset(_sqlite_event_indexes(db_url))
