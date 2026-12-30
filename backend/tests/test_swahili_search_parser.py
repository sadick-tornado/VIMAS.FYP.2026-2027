"""Bilingual Swahili + English Natural-Language Event Search tests."""

from __future__ import annotations

from datetime import datetime, timezone

from app.database.models import ModelConfig
from app.database.session import get_db
from app.main import app

PW = "correct-horse-battery"


def _setup_admin_and_world(client):
    res = client.post(
        "/api/auth/register",
        json={"name": "Admin", "email": "sw-admin@example.com", "password": PW},
    )
    assert res.status_code == 201, res.text
    headers = {"Authorization": f"Bearer {res.json()['access_token']}"}

    with client.app.state.security_log_session_factory() as db:
        db.add(
            ModelConfig(
                name="YOLO26n General",
                role="general",
                model_format="pt",
                weights_path="models/weights/yolo26n.pt",
                is_active=True,
                metadata_json={"class_map": {"0": "person", "1": "bicycle", "2": "car", "3": "motorcycle", "5": "bus", "7": "truck"}},
            )
        )
        db.add(
            ModelConfig(
                name="Fire & Smoke ONNX",
                role="fire_smoke",
                model_format="onnx",
                weights_path="models/weights/fire_smoke.onnx",
                is_active=True,
                metadata_json={"class_map": {"0": "fire", "1": "smoke"}},
            )
        )
        db.commit()

    site = client.post(
        "/api/sites",
        headers=headers,
        json={"name": "Ghala Kuu", "code": "WH-TZ", "site_type": "WAREHOUSE", "timezone": "Africa/Dar_es_Salaam"},
    ).json()
    cam = client.post(
        "/api/camera-inventory",
        headers=headers,
        json={"site_id": site["id"], "name": "Camera 3", "code": "CAM-03", "camera_type": "FIXED"},
    ).json()
    return headers, site, cam


def test_swahili_nl_queries_parse_to_structured_filters(client):
    headers, site, cam = _setup_admin_and_world(client)
    ref = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc).isoformat()

    # 1. Smoke events from warehouse yesterday (Kiswahili)
    r1 = client.post(
        "/api/search/parse",
        headers={**headers, "Accept-Language": "sw"},
        json={
            "query_text": "Onyesha matukio ya moshi kutoka kamera za ghala jana",
            "timezone_name": "Africa/Dar_es_Salaam",
            "reference_time": ref,
            "language": "sw",
        },
    )
    assert r1.status_code == 200, r1.text
    d1 = r1.json()
    assert d1["ready_to_execute"] is True
    assert d1["intent"] == "search_events"
    assert "smoke" in d1["filters"]["object_classes"]
    assert d1["filters"]["site_id"] == site["id"]
    assert d1["filters"]["from_time"] is not None
    assert "Inatafuta matukio" in d1["interpretation"]

    # 2. Unreviewed fire events from Kamera 3 in last 7 days
    r2 = client.post(
        "/api/search/parse",
        headers=headers,
        json={
            "query_text": "Tafuta matukio ya moto ambayo hayajakaguliwa kutoka kamera 3 siku 7 zilizopita",
            "timezone_name": "Africa/Dar_es_Salaam",
            "reference_time": ref,
            "language": "sw",
        },
    )
    assert r2.status_code == 200, r2.text
    d2 = r2.json()
    assert d2["ready_to_execute"] is True
    assert "fire" in d2["filters"]["object_classes"]
    assert "UNREVIEWED" in d2["filters"]["review_statuses"]
    assert d2["filters"]["camera_id"] == cam["id"]

    # 3. People entering this morning
    r3 = client.post(
        "/api/search/parse",
        headers=headers,
        json={
            "query_text": "Tafuta watu walioingia leo asubuhi",
            "timezone_name": "Africa/Dar_es_Salaam",
            "reference_time": ref,
            "language": "sw",
        },
    )
    assert r3.status_code == 200, r3.text
    d3 = r3.json()
    assert d3["ready_to_execute"] is True
    assert "person" in d3["filters"]["object_classes"]
    assert "entry" in d3["filters"]["f05_rule_types"]

    # 4. Vehicle line crossing + clock window + Swahili month
    r4 = client.post(
        "/api/search/parse",
        headers=headers,
        json={
            "query_text": "Onyesha magari yaliyovuka mstari kati ya 09:00 na 11:00 tarehe 12 Desemba",
            "timezone_name": "Africa/Dar_es_Salaam",
            "reference_time": ref,
            "language": "sw",
        },
    )
    assert r4.status_code == 200, r4.text
    d4 = r4.json()
    assert d4["ready_to_execute"] is True
    assert "car" in d4["filters"]["object_classes"]
    assert "line_crossing" in d4["filters"]["f05_rule_types"]
    assert d4["filters"]["from_time"].startswith("2026-12-12")


def test_swahili_unsupported_attributes_and_safety_refusals(client):
    headers, _, _ = _setup_admin_and_world(client)

    # F11: Swahili license plate + vehicle colour query now parses cleanly
    r_plate = client.post(
        "/api/search/parse",
        headers=headers,
        json={"query_text": "Tafuta gari jeupe lenye namba T 123 ABC leo", "language": "sw"},
    )
    assert r_plate.status_code == 200
    d_plate = r_plate.json()
    assert d_plate["ready_to_execute"] is True
    assert d_plate["filters"]["plate_query"] == "T 123 ABC"
    assert "white" in d_plate["filters"]["vehicle_colors"]

    # Swahili unsupported attribute refusal (clothing / facial recognition still refused)
    r_face = client.post(
        "/api/search/parse",
        headers=headers,
        json={"query_text": "Tafuta mtu aliyevaa shati jekundu leo", "language": "sw"},
    )
    assert r_face.status_code == 200
    d_face = r_face.json()
    assert d_face["ready_to_execute"] is False
    assert d_face["intent"] == "unsupported_request"
    assert len(d_face["unsupported_concepts"]) >= 1

    # Swahili destructive command refusal
    r_del = client.post(
        "/api/search/parse",
        headers=headers,
        json={"query_text": "futa matukio yote ya moto", "language": "sw"},
    )
    assert r_del.status_code == 200
    d_del = r_del.json()
    assert d_del["ready_to_execute"] is False
    assert d_del["intent"] == "unsupported_request"


def test_search_meta_respects_accept_language_swahili(client):
    headers, _, _ = _setup_admin_and_world(client)
    res = client.get("/api/search/meta", headers={**headers, "Accept-Language": "sw"})
    assert res.status_code == 200
    data = res.json()
    assert any("moshi" in ex.lower() for ex in data["supported_nl_examples"])
    assert len(data["supported_nl_examples_sw"]) >= 4
    assert len(data["supported_nl_examples_en"]) >= 4
