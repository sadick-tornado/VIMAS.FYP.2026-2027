"""Phase 3 tests for dual-model MonitoringService integration."""

from datetime import datetime, timezone
from pathlib import Path
import sys
import types
import numpy as np
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.database.base import Base
from app.database.models import Camera, Event as Incident, ModelConfig
from app.services.ai.base import BoundingBox, Detection
from app.services.ai.fire_smoke import FireSmokeDetector
from app.services.monitoring import manager as manager_module
from app.services.monitoring.manager import CameraPipeline, MonitoringService
from app.services.monitoring.tracking import CentroidTracker
from app.services.rules.engine import RuleEngine


class _FakeBox:
    def __init__(self, cls_id: int, conf: float, xyxy: list[float]) -> None:
        self.cls = cls_id
        self.conf = conf
        self.xyxy = xyxy


class _FakeResult:
    def __init__(self, boxes: list[_FakeBox]) -> None:
        self.boxes = boxes


class _FakeYOLO:
    def __init__(self, names, boxes=None) -> None:
        self.names = names
        self._boxes = boxes or []
        self.last_predict_kwargs: dict | None = None

    def predict(self, **kwargs):
        self.last_predict_kwargs = kwargs
        return [_FakeResult(self._boxes)]


class _FakeSource:
    def __init__(self, address) -> None:
        self.address = address

    def open(self) -> bool:
        return True

    def read(self):
        return False, None

    def release(self) -> None:
        pass


class _FakeWorker:
    def __init__(self) -> None:
        self.is_running = True
        self.last_error = None

    def stop(self) -> None:
        self.is_running = False


class _FakePool:
    def start(self, source, callback=None, **kwargs):
        return _FakeWorker()

    def stop_all(self, **kwargs):
        pass

    def shutdown(self, **kwargs):
        pass


@pytest.fixture(autouse=True)
def _allow_mock_pt_stubs(monkeypatch):
    """Dual-monitoring unit tests use plain-byte stub .pt files with a mocked Ultralytics module."""
    monkeypatch.setattr(settings, "allow_unsafe_pytorch_pickle", True)


def _setup_test_db(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(engine)
    monkeypatch.setattr(manager_module, "SessionLocal", TestingSession)
    return engine, TestingSession


def _make_service(monkeypatch) -> MonitoringService:
    svc = MonitoringService(max_cameras=2)
    monkeypatch.setattr(svc, "_pool", _FakePool())
    monkeypatch.setattr(manager_module, "OpenCVCameraSource", _FakeSource)
    monkeypatch.setattr(svc, "_consume", lambda pipeline: None)
    return svc


def test_fire_smoke_detector_passes_image_size_to_ultralytics(monkeypatch, tmp_path):
    weights = tmp_path / "fire_smoke.pt"
    weights.write_bytes(b"weights")
    fake_yolo = _FakeYOLO(names={0: "fire", 1: "smoke"})
    fake_mod = types.ModuleType("ultralytics")
    fake_mod.YOLO = lambda path: fake_yolo
    monkeypatch.setitem(sys.modules, "ultralytics", fake_mod)

    detector = FireSmokeDetector(weights, image_size=416)
    detector.load()
    detector.predict_frame(np.zeros((200, 200, 3), dtype=np.uint8))

    assert fake_yolo.last_predict_kwargs["imgsz"] == 416


def test_general_only_monitoring_without_fire_smoke_model(monkeypatch, tmp_path):
    engine, TestingSession = _setup_test_db(monkeypatch)
    try:
        gen_weights = tmp_path / "yolo26n.pt"
        gen_weights.write_bytes(b"gen")
        fake_mod = types.ModuleType("ultralytics")
        fake_mod.YOLO = lambda path: _FakeYOLO(names={0: "person"})
        monkeypatch.setitem(sys.modules, "ultralytics", fake_mod)

        with TestingSession() as db:
            db.add(ModelConfig(name="General", weights_path=str(gen_weights), role="general", is_active=True))
            db.add(Camera(name="Cam 1", source_type="webcam", source_uri="0", enabled=True))
            db.commit()

        svc = _make_service(monkeypatch)
        status = svc.start()
        assert status["running"] is True
        assert status["model_ready"] is True
        assert status["fire_smoke_model_ready"] is False
        assert svc._detector is not None
        assert svc._fire_detector is None

        stopped = svc.stop()
        assert stopped["running"] is False
        assert stopped["model_ready"] is False
        assert stopped["fire_smoke_model_ready"] is False
    finally:
        engine.dispose()


def test_dual_model_startup_shutdown_and_restart(monkeypatch, tmp_path):
    engine, TestingSession = _setup_test_db(monkeypatch)
    try:
        gen_weights = tmp_path / "yolo26n.pt"
        fs_weights = tmp_path / "fire_smoke.pt"
        gen_weights.write_bytes(b"gen")
        fs_weights.write_bytes(b"fs")

        def fake_yolo_factory(path):
            if Path(path).name == "fire_smoke.pt":
                return _FakeYOLO(names={0: "fire", 1: "smoke"})
            return _FakeYOLO(names={0: "person", 1: "car"})

        fake_mod = types.ModuleType("ultralytics")
        fake_mod.YOLO = fake_yolo_factory
        monkeypatch.setitem(sys.modules, "ultralytics", fake_mod)

        with TestingSession() as db:
            db.add(ModelConfig(name="General", weights_path=str(gen_weights), role="general", is_active=True))
            db.add(ModelConfig(name="FireSmoke", weights_path=str(fs_weights), role="fire_smoke", is_active=True))
            db.add(Camera(name="Cam 1", source_type="webcam", source_uri="0", enabled=True))
            db.commit()

        svc = _make_service(monkeypatch)
        status = svc.start()
        assert status["model_ready"] is True
        assert status["fire_smoke_model_ready"] is True
        assert svc._detector is not None and svc._detector.is_loaded
        assert svc._fire_detector is not None and svc._fire_detector.is_loaded

        stopped = svc.stop()
        assert stopped["model_ready"] is False
        assert stopped["fire_smoke_model_ready"] is False
        assert svc._detector is None
        assert svc._fire_detector is None

        restarted = svc.start()
        assert restarted["model_ready"] is True
        assert restarted["fire_smoke_model_ready"] is True
        svc.stop()
    finally:
        engine.dispose()


def test_fire_smoke_load_failure_does_not_stop_general_monitoring(monkeypatch, tmp_path):
    engine, TestingSession = _setup_test_db(monkeypatch)
    try:
        gen_weights = tmp_path / "yolo26n.pt"
        fs_weights = tmp_path / "broken_fire_smoke.pt"
        gen_weights.write_bytes(b"gen")
        fs_weights.write_bytes(b"bad")

        def fake_yolo_factory(path):
            if Path(path).name == "broken_fire_smoke.pt":
                return _FakeYOLO(names={0: "person"})  # missing fire & smoke!
            return _FakeYOLO(names={0: "person"})

        fake_mod = types.ModuleType("ultralytics")
        fake_mod.YOLO = fake_yolo_factory
        monkeypatch.setitem(sys.modules, "ultralytics", fake_mod)

        with TestingSession() as db:
            db.add(ModelConfig(name="General", weights_path=str(gen_weights), role="general", is_active=True))
            db.add(ModelConfig(name="FireSmoke", weights_path=str(fs_weights), role="fire_smoke", is_active=True))
            db.add(Camera(name="Cam 1", source_type="webcam", source_uri="0", enabled=True))
            db.commit()

        svc = _make_service(monkeypatch)
        status = svc.start()
        assert status["running"] is True
        assert status["model_ready"] is True
        assert status["fire_smoke_model_ready"] is False
        assert svc._fire_detector is None
        svc.stop()
    finally:
        engine.dispose()


class _StubGeneralDetector:
    def __init__(self, detections=None, *, fail=False):
        self.is_loaded = True
        self.model_path = "/models/yolo26n.pt"
        self._detections = detections or []
        self._fail = fail

    def predict(self, frame):
        if self._fail:
            raise RuntimeError("general model boom")
        return self._detections


class _StubFireDetector:
    def __init__(self, detections=None, *, fail=False):
        self.is_loaded = True
        self.model_path = "/models/fire_smoke.pt"
        self._detections = detections or []
        self._fail = fail
        self.calls = 0

    def predict_frame(self, frame):
        self.calls += 1
        if self._fail:
            raise RuntimeError("fire model boom")
        return self._detections


def test_dual_inference_merge_no_double_norm_separate_tracks_and_scheduling(monkeypatch):
    monkeypatch.setattr(settings, "fire_smoke_enabled", True)
    monkeypatch.setattr(settings, "fire_smoke_interval", 2.0)

    svc = MonitoringService(max_cameras=1)
    svc._detector = _StubGeneralDetector(
        detections=[
            Detection(
                class_id=0,
                class_name="person",
                confidence=0.91,
                bbox=BoundingBox(100.0, 50.0, 300.0, 250.0),
            )
        ]
    )
    fire_stub = _StubFireDetector(
        detections=[
            {
                "class_id": 0,
                "class_name": "fire",
                "confidence": 0.88,
                "source_model": "fire_smoke",
                "bbox": {"x1": 0.5, "y1": 0.25, "x2": 0.75, "y2": 0.75},
            }
        ]
    )
    svc._fire_detector = fire_stub

    gen_tracker = CentroidTracker(id_prefix="t")
    fs_tracker = CentroidTracker(id_prefix="fs")
    frame = np.zeros((400, 800, 3), dtype=np.uint8)

    # First tick (now=10.0, last_fire_inference=0.0): both models run
    merged, last_fire, ok, err = svc._infer_frame(
        frame,
        now=10.0,
        last_fire_inference=0.0,
        general_tracker=gen_tracker,
        fire_tracker=fs_tracker,
        camera_id="cam-1",
    )
    assert ok is True and err is None
    assert last_fire == 10.0
    assert fire_stub.calls == 1
    assert len(merged) == 2

    person_det, fire_det = merged[0], merged[1]
    assert person_det["source_model"] == "general"
    assert person_det["tracking_id"] == "t1"
    assert person_det["bbox"] == {
        "x1": pytest.approx(100.0 / 800.0),
        "y1": pytest.approx(50.0 / 400.0),
        "x2": pytest.approx(300.0 / 800.0),
        "y2": pytest.approx(250.0 / 400.0),
    }

    # Fire & smoke coordinates must NOT be normalized a second time
    assert fire_det["source_model"] == "fire_smoke"
    assert fire_det["class_name"] == "fire"
    assert fire_det["tracking_id"] == "fs1"
    assert fire_det["bbox"] == {"x1": 0.5, "y1": 0.25, "x2": 0.75, "y2": 0.75}

    # Second tick 1s later (< 2.0s interval): fire_smoke skipped, general runs
    merged2, last_fire2, ok2, _ = svc._infer_frame(
        frame,
        now=11.0,
        last_fire_inference=last_fire,
        general_tracker=gen_tracker,
        fire_tracker=fs_tracker,
        camera_id="cam-1",
    )
    assert ok2 is True
    assert fire_stub.calls == 1
    assert last_fire2 == 10.0
    assert len(merged2) == 1
    assert merged2[0]["source_model"] == "general"

    # Third tick 2s after first (>= 2.0s interval): fire_smoke runs again
    merged3, last_fire3, ok3, _ = svc._infer_frame(
        frame,
        now=12.0,
        last_fire_inference=last_fire2,
        general_tracker=gen_tracker,
        fire_tracker=fs_tracker,
        camera_id="cam-1",
    )
    assert ok3 is True
    assert fire_stub.calls == 2
    assert last_fire3 == 12.0
    assert len(merged3) == 2


def test_independent_inference_error_isolation(monkeypatch):
    monkeypatch.setattr(settings, "fire_smoke_enabled", True)
    monkeypatch.setattr(settings, "fire_smoke_interval", 1.0)

    svc = MonitoringService(max_cameras=1)
    frame = np.zeros((200, 200, 3), dtype=np.uint8)

    # Fire & smoke fails -> general still succeeds
    svc._detector = _StubGeneralDetector(
        detections=[Detection(0, "person", 0.9, BoundingBox(10.0, 10.0, 50.0, 50.0))]
    )
    svc._fire_detector = _StubFireDetector(fail=True)
    merged, _, ok, err = svc._infer_frame(
        frame,
        now=1.0,
        last_fire_inference=0.0,
        general_tracker=CentroidTracker(id_prefix="t"),
        fire_tracker=CentroidTracker(id_prefix="fs"),
    )
    assert ok is True and err is None
    assert len(merged) == 1 and merged[0]["source_model"] == "general"

    # General fails -> fire & smoke still succeeds
    svc._detector = _StubGeneralDetector(fail=True)
    svc._fire_detector = _StubFireDetector(
        detections=[
            {
                "class_id": 1,
                "class_name": "smoke",
                "confidence": 0.85,
                "source_model": "fire_smoke",
                "bbox": {"x1": 0.1, "y1": 0.1, "x2": 0.4, "y2": 0.4},
            }
        ]
    )
    merged2, _, ok2, err2 = svc._infer_frame(
        frame,
        now=2.0,
        last_fire_inference=0.0,
        general_tracker=CentroidTracker(id_prefix="t"),
        fire_tracker=CentroidTracker(id_prefix="fs"),
    )
    assert ok2 is True
    assert err2 is not None and "general model boom" in err2
    assert len(merged2) == 1 and merged2[0]["class_name"] == "smoke"


def test_fire_and_smoke_trigger_rules_and_render_distinct_hazard_colors():
    engine = RuleEngine()
    detections = [
        {
            "class_id": 0,
            "class_name": "person",
            "confidence": 0.9,
            "source_model": "general",
            "tracking_id": "t1",
            "bbox": {"x1": 0.1, "y1": 0.1, "x2": 0.2, "y2": 0.2},
        },
        {
            "class_id": 0,
            "class_name": "fire",
            "confidence": 0.93,
            "source_model": "fire_smoke",
            "tracking_id": "fs1",
            "bbox": {"x1": 0.3, "y1": 0.3, "x2": 0.5, "y2": 0.5},
        },
        {
            "class_id": 1,
            "class_name": "smoke",
            "confidence": 0.78,
            "source_model": "fire_smoke",
            "tracking_id": "fs2",
            "bbox": {"x1": 0.6, "y1": 0.2, "x2": 0.8, "y2": 0.4},
        },
    ]

    rules = [
        {
            "id": "rule-fire",
            "name": "Fire alert",
            "rule_type": "object_presence",
            "camera_ids": ["cam-1"],
            "target_classes": ["fire"],
            "severity": "critical",
            "cooldown_seconds": 60,
            "enabled": True,
        },
        {
            "id": "rule-smoke-zone",
            "name": "Smoke in zone",
            "rule_type": "restricted_zone",
            "camera_ids": ["cam-1"],
            "zone_id": "zone-1",
            "target_classes": ["smoke"],
            "severity": "high",
            "cooldown_seconds": 60,
            "enabled": True,
        },
    ]
    zones = [
        {
            "id": "zone-1",
            "name": "Storage bay",
            "camera_id": "cam-1",
            "polygon": [[0.5, 0.1], [0.9, 0.1], [0.9, 0.5], [0.5, 0.5]],
            "enabled": True,
        }
    ]

    triggers = engine.evaluate("cam-1", detections, rules, zones)
    assert {t.object_class for t in triggers} == {"fire", "smoke"}

    general_color, _, general_label = MonitoringService._detection_style(detections[0])
    fire_color, _, fire_label = MonitoringService._detection_style(detections[1])
    smoke_color, _, smoke_label = MonitoringService._detection_style(detections[2])

    assert fire_label == "FIRE"
    assert smoke_label == "SMOKE"
    assert general_label == "person"
    assert len({general_color, fire_color, smoke_color}) == 3

    frame = np.zeros((200, 200, 3), dtype=np.uint8)
    annotated = MonitoringService._draw_detections(frame, detections)
    assert annotated.shape == frame.shape
    assert annotated.sum() > 0


def test_save_clip_associates_all_events_in_cycle(monkeypatch, tmp_path):
    engine, TestingSession = _setup_test_db(monkeypatch)
    monkeypatch.setattr(settings, "storage_dir", tmp_path)
    try:
        with TestingSession() as db:
            cam = Camera(id="cam-clip-1", name="Lab", source_type="webcam", source_uri="0", enabled=True)
            db.add(cam)
            e1 = Incident(id="ev-1", camera_id="cam-clip-1", object_class="person", title="Person", severity="attention")
            e2 = Incident(id="ev-2", camera_id="cam-clip-1", object_class="fire", title="Fire", severity="critical")
            db.add_all([e1, e2])
            db.commit()

        svc = MonitoringService(max_cameras=1)
        pipeline = CameraPipeline(
            camera_id="cam-clip-1",
            camera_name="Lab",
            source=_FakeSource(0),
            worker=_FakeWorker(),
        )
        frames = [np.zeros((64, 64, 3), dtype=np.uint8) for _ in range(3)]
        svc._save_clip(
            pipeline,
            frames,
            datetime(2026, 11, 26, 12, 0, 0, tzinfo=timezone.utc),
            event_ids=["ev-1", "ev-2"],
        )

        with TestingSession() as db:
            ev1 = db.get(Incident, "ev-1")
            ev2 = db.get(Incident, "ev-2")
            assert ev1.clip_path is not None
            assert ev1.clip_path == ev2.clip_path
            assert Path(ev1.clip_path).is_file()
    finally:
        engine.dispose()


def test_explicit_model_selection_select_all_fire_only_and_live_hot_swap(monkeypatch, tmp_path):
    engine, TestingSession = _setup_test_db(monkeypatch)
    try:
        gen_weights = tmp_path / "yolo26n.pt"
        fs_weights = tmp_path / "fire_smoke.pt"
        gen_weights.write_bytes(b"gen")
        fs_weights.write_bytes(b"fs")

        def fake_yolo_factory(path):
            if Path(path).name == "fire_smoke.pt":
                return _FakeYOLO(names={0: "fire", 1: "smoke"})
            return _FakeYOLO(names={0: "person", 1: "car"})

        fake_mod = types.ModuleType("ultralytics")
        fake_mod.YOLO = fake_yolo_factory
        monkeypatch.setitem(sys.modules, "ultralytics", fake_mod)

        with TestingSession() as db:
            m_gen = ModelConfig(name="General", weights_path=str(gen_weights), role="general", is_active=True)
            m_fs = ModelConfig(name="FireSmoke", weights_path=str(fs_weights), role="fire_smoke", is_active=False)
            db.add_all([m_gen, m_fs])
            db.add(Camera(name="Cam 1", source_type="webcam", source_uri="0", enabled=True))
            db.commit()
            gen_id, fs_id = str(m_gen.id), str(m_fs.id)

        svc = _make_service(monkeypatch)

        # 1. Fire & Smoke-only start (even when fire_smoke is_active=False in DB) works without requiring general
        st_fs = svc.start(model_ids=[fs_id])
        assert st_fs["running"] is True
        assert st_fs["model_ready"] is False
        assert st_fs["fire_smoke_model_ready"] is True
        assert st_fs["detection_mode"] == "fire_smoke_only"
        assert st_fs["selected_model_ids"] == [fs_id]

        # 2. Live hot-swap to Select All ("all") activates BOTH General + Fire & Smoke simultaneously
        st_all = svc.configure_models(["all"])
        assert st_all["running"] is True
        assert st_all["model_ready"] is True
        assert st_all["fire_smoke_model_ready"] is True
        assert st_all["detection_mode"] == "simultaneous"
        assert set(st_all["selected_model_ids"]) == {gen_id, fs_id}
        svc.stop()

        # 3. Cached fire detections hold cleanly on intermediate general tick so live overlays never blink
        svc._detector = _StubGeneralDetector(
            detections=[Detection(0, "person", 0.9, BoundingBox(10.0, 10.0, 50.0, 50.0))]
        )
        svc._fire_detector = _StubFireDetector(
            detections=[
                {
                    "class_id": 1,
                    "class_name": "smoke",
                    "confidence": 0.85,
                    "source_model": "fire_smoke",
                    "bbox": {"x1": 0.2, "y1": 0.2, "x2": 0.6, "y2": 0.6},
                }
            ]
        )
        gt = CentroidTracker(id_prefix="t")
        ft = CentroidTracker(id_prefix="fs")
        frame = np.zeros((200, 200, 3), dtype=np.uint8)
        m1, lf1, ok1, _ = svc._infer_frame(
            frame, now=10.0, last_fire_inference=0.0, general_tracker=gt, fire_tracker=ft, cached_fire_tracked=[]
        )
        assert ok1 is True and len(m1) == 2
        held_fs = [d for d in m1 if d["source_model"] == "fire_smoke"]
        m2, lf2, ok2, _ = svc._infer_frame(
            frame, now=11.0, last_fire_inference=lf1, general_tracker=gt, fire_tracker=ft, cached_fire_tracked=held_fs
        )
        assert ok2 is True and lf2 == lf1
        assert {d["class_name"] for d in m2} == {"person", "smoke"}
    finally:
        engine.dispose()
