"""Regression tests for VIMAS-AUD-FNC-005 (Legacy RuleEngine Hardening).

Verifies:
1. Fail-closed zone handling:
   - ``restricted_zone`` with ``zone_id=None``, missing/deleted zone, disabled zone, or a zone
     belonging to a different camera produces **0 triggers** (never fails open to whole-frame).
   - ``object_presence`` explicitly linked to a disabled/missing/cross-camera ``zone_id`` also
     fails closed with **0 triggers**.
2. Proximity rule fixes:
   - Single detection with ``class_a == class_b`` produces **0 triggers** (no self-match).
   - Two distinct detections of ``class_a == class_b`` within threshold produce **1 trigger**
     (no duplicate symmetric pair).
   - Deterministic ``class_a`` fallback uses the ordered ``target_classes[0]``.
3. Line-crossing finite-segment & multi-rule isolation:
   - Two distinct ``line_crossing`` rules on the same camera both fire independently for the
     same tracked object (no ``_previous_centers`` clobbering).
   - Moving across the infinite extension *outside* segment endpoints ``[a, b]`` produces **0 triggers**.
   - Trajectory pausing directly on the line (``side == 0``) and exiting to the opposite side
     still fires cleanly.
4. ``time_schedule`` fails closed when ``schedule`` is missing/empty and triggers only inside
   the active schedule window.
5. Malformed JSON payloads (non-dict ``conditions``, invalid ``bbox``/``polygon``/``line``,
   ``NaN`` confidence) never crash ``evaluate()``.
6. Bounded memory & thread safety: 100,000 synthetic track updates keep internal state caches
   strictly ``<= max_entries`` and concurrent multi-thread evaluation runs cleanly.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from app.services.rules.engine import RuleEngine


def _det(cls: str, x: float, y: float, track: str = "t1", conf: float = 0.9) -> dict:
    return {
        "class_name": cls,
        "confidence": conf,
        "tracking_id": track,
        "bbox": {"x1": x - 0.05, "y1": y - 0.05, "x2": x + 0.05, "y2": y + 0.05},
    }


def test_restricted_zone_and_zone_linked_rules_fail_closed():
    engine = RuleEngine()
    now = datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc)
    det = [_det("person", 0.5, 0.5, track="t1")]

    zone_disabled = {
        "id": "z-disabled",
        "name": "Disabled Vault",
        "camera_id": "cam-1",
        "polygon": [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]],
        "enabled": False,
    }
    zone_other_cam = {
        "id": "z-other-cam",
        "name": "Other Camera Zone",
        "camera_id": "cam-2",
        "polygon": [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]],
        "enabled": True,
    }
    zone_valid = {
        "id": "z-valid",
        "name": "Active Vault",
        "camera_id": "cam-1",
        "polygon": [[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]],
        "enabled": True,
    }
    zones = [zone_disabled, zone_other_cam, zone_valid]

    failing_closed_rules = [
        {"id": "r-none", "name": "No zone", "rule_type": "restricted_zone", "zone_id": None, "enabled": True},
        {"id": "r-missing", "name": "Deleted zone", "rule_type": "restricted_zone", "zone_id": "z-deleted", "enabled": True},
        {"id": "r-disabled", "name": "Disabled zone", "rule_type": "restricted_zone", "zone_id": "z-disabled", "enabled": True},
        {"id": "r-other", "name": "Cross-cam zone", "rule_type": "restricted_zone", "zone_id": "z-other-cam", "enabled": True},
        {"id": "r-pres-dis", "name": "Presence disabled zone", "rule_type": "object_presence", "zone_id": "z-disabled", "enabled": True},
    ]
    assert engine.evaluate("cam-1", det, failing_closed_rules, zones, at=now) == []

    # Valid same-camera enabled zone DOES fire when inside, and does NOT fire when outside
    valid_rule = [{"id": "r-ok", "name": "Valid zone", "rule_type": "restricted_zone", "zone_id": "z-valid", "enabled": True}]
    assert len(engine.evaluate("cam-1", det, valid_rule, zones, at=now)) == 1
    outside_det = [_det("person", 0.05, 0.05, track="t2")]
    assert engine.evaluate("cam-1", outside_det, valid_rule, zones, at=now) == []


def test_proximity_excludes_self_match_and_duplicate_pairs():
    engine = RuleEngine()
    now = datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc)
    rule = [
        {
            "id": "r-prox",
            "name": "Person crowding",
            "rule_type": "proximity",
            "target_classes": ["person", "car"],
            "conditions": {"class_b": "person", "distance_threshold": 0.15},
            "cooldown_seconds": 30,
            "enabled": True,
        }
    ]
    # Single person alone must NEVER self-match (old bug: hypot(0, 0) <= 0.15)
    assert engine.evaluate("cam-1", [_det("person", 0.5, 0.5, track="p1")], rule, [], at=now) == []

    # Two distinct people within threshold trigger exactly once (no symmetric duplicate)
    pair = [_det("person", 0.50, 0.50, track="p1"), _det("person", 0.55, 0.50, track="p2")]
    triggers = engine.evaluate("cam-1", pair, rule, [], at=now + timedelta(seconds=1))
    assert len(triggers) == 1
    assert triggers[0].rule_id == "r-prox"


def test_line_crossing_finite_segment_multi_rule_and_on_line_touch():
    engine = RuleEngine()
    t0 = datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc)

    # Two distinct horizontal segments on the same camera: y=0.3 (x in [0.2, 0.8]) and y=0.7 (x in [0.2, 0.8])
    rules = [
        {
            "id": "line-top",
            "name": "Top Gate",
            "rule_type": "line_crossing",
            "conditions": {"line": [[0.2, 0.3], [0.8, 0.3]]},
            "cooldown_seconds": 5,
            "enabled": True,
        },
        {
            "id": "line-bottom",
            "name": "Bottom Gate",
            "rule_type": "line_crossing",
            "conditions": {"line": [[0.2, 0.7], [0.8, 0.7]]},
            "cooldown_seconds": 5,
            "enabled": True,
        },
    ]

    # 1. Cross infinite extension at x=0.95 (OUTSIDE [0.2, 0.8]) -> MUST NOT FIRE!
    assert engine.evaluate("cam-1", [_det("person", 0.95, 0.20, track="ext")], rules, [], at=t0) == []
    assert engine.evaluate("cam-1", [_det("person", 0.95, 0.40, track="ext")], rules, [], at=t0 + timedelta(seconds=1)) == []

    # 2. Same track crosses BOTH segments sequentially -> BOTH rules fire independently!
    assert engine.evaluate("cam-1", [_det("person", 0.50, 0.15, track="walk")], rules, [], at=t0 + timedelta(seconds=2)) == []
    # Pause directly ON line-top (y=0.30, side==0) -> must preserve prior anchor and fire on exit!
    assert engine.evaluate("cam-1", [_det("person", 0.50, 0.30, track="walk")], rules, [], at=t0 + timedelta(seconds=3)) == []
    tr_top = engine.evaluate("cam-1", [_det("person", 0.50, 0.45, track="walk")], rules, [], at=t0 + timedelta(seconds=4))
    assert [t.rule_id for t in tr_top] == ["line-top"]

    tr_bottom = engine.evaluate("cam-1", [_det("person", 0.50, 0.85, track="walk")], rules, [], at=t0 + timedelta(seconds=5))
    assert [t.rule_id for t in tr_bottom] == ["line-bottom"]


def test_time_schedule_and_malformed_json_resilience():
    engine = RuleEngine()
    in_window = datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc)  # Tuesday (weekday=1)
    out_window = datetime(2026, 12, 29, 22, 0, tzinfo=timezone.utc)
    det = [_det("person", 0.5, 0.5, track="ts1")]

    # Missing schedule fails closed
    empty_sched = [{"id": "ts-empty", "name": "Empty", "rule_type": "time_schedule", "schedule": {}, "enabled": True}]
    assert engine.evaluate("cam-1", det, empty_sched, [], at=in_window) == []

    # Valid schedule fires inside window, silent outside window
    valid_sched = [
        {
            "id": "ts-ok",
            "name": "Office Hours",
            "rule_type": "time_schedule",
            "schedule": {"timezone": "UTC", "days": [1], "start_time": "08:00", "end_time": "17:00"},
            "enabled": True,
        }
    ]
    assert len(engine.evaluate("cam-1", det, valid_sched, [], at=in_window)) == 1
    assert engine.evaluate("cam-1", det, valid_sched, [], at=out_window) == []

    # Malformed payloads must never raise
    malformed_rules = [
        {"id": "bad-1", "rule_type": "object_presence", "conditions": "not-a-dict", "enabled": True},
        {"id": "bad-2", "rule_type": "line_crossing", "conditions": {"line": "corrupt"}, "enabled": True},
        {"id": "bad-3", "rule_type": "object_presence", "conditions": {"min_confidence": "NaN"}, "enabled": True},
        {"id": "bad-4", "rule_type": "restricted_zone", "zone_id": "z-bad", "enabled": True},
    ]
    malformed_zones = [{"id": "z-bad", "camera_id": "cam-1", "polygon": [["bad"]], "enabled": True}]
    malformed_dets = [{"class_name": "person", "confidence": float("nan"), "bbox": None}, {"bbox": {"x1": "x"}}]
    assert engine.evaluate("cam-1", malformed_dets + det, malformed_rules, malformed_zones, at=in_window) == []


def test_bounded_memory_under_100k_tracks_and_thread_safety():
    engine = RuleEngine(max_entries=2_000, state_ttl_seconds=300.0)
    base = datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc)
    rules = [
        {
            "id": "r-line",
            "name": "Bounded Line",
            "rule_type": "line_crossing",
            "conditions": {"line": [[0.0, 0.5], [1.0, 0.5]]},
            "cooldown_seconds": 10,
            "enabled": True,
        }
    ]

    # 100,000 synthetic unique track updates in batches of 500
    for batch_idx in range(200):
        t = base + timedelta(seconds=batch_idx * 2)
        dets = [
            _det("person", 0.5, 0.4 if (i % 2 == 0) else 0.6, track=f"tr-{batch_idx}-{i}")
            for i in range(500)
        ]
        engine.evaluate("cam-stress", dets, rules, [], at=t)

    counts = engine.state_counts()
    assert counts["previous_center_entries"] <= 2_000
    assert counts["last_trigger_entries"] <= 2_000

    # Concurrent multi-camera thread safety check
    def _worker(cam_idx: int) -> int:
        total = 0
        for step in range(40):
            y = 0.2 if step % 2 == 0 else 0.8
            trigs = engine.evaluate(
                f"cam-{cam_idx}",
                [_det("person", 0.5, y, track=f"t-{cam_idx}")],
                rules,
                [],
                at=base + timedelta(minutes=10, seconds=step * 15),
            )
            total += len(trigs)
        return total

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_worker, range(4)))
    assert all(r > 0 for r in results)
    counts_after = engine.state_counts()
    assert counts_after["previous_center_entries"] <= 2_000
    assert counts_after["last_trigger_entries"] <= 2_000
