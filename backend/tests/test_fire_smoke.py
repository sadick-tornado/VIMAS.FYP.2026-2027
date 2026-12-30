"""Unit tests for the dedicated FireSmokeDetector module."""

from pathlib import Path
import sys
import types
import numpy as np
import pytest

from app.core.config import settings
from app.services.ai import (
    Detection,
    DetectionModel,
    FireSmokeDetector,
    InferenceError,
    ModelLoadError,
    ModelNotLoadedError,
)


class _FakeBox:
    def __init__(self, cls_id: int, conf: float, xyxy: list[float]) -> None:
        self.cls = cls_id
        self.conf = conf
        self.xyxy = xyxy


class _FakeResult:
    def __init__(self, boxes: list[_FakeBox]) -> None:
        self.boxes = boxes


class _FakeYOLO:
    def __init__(
        self,
        names,
        boxes: list[_FakeBox] | None = None,
        *,
        fail_predict: bool = False,
    ) -> None:
        self.names = names
        self._boxes = boxes or []
        self._fail_predict = fail_predict
        self.last_predict_kwargs: dict | None = None

    def predict(self, **kwargs):
        self.last_predict_kwargs = kwargs
        if self._fail_predict:
            raise RuntimeError("mocked inference failure")
        return [_FakeResult(self._boxes)]


def _install_fake_ultralytics(monkeypatch, factory):
    # Unit-test stub .pt files contain plain bytes with a mocked Ultralytics loader (SEC-005).
    monkeypatch.setattr(settings, "allow_unsafe_pytorch_pickle", True)
    fake_module = types.ModuleType("ultralytics")
    fake_module.YOLO = factory
    monkeypatch.setitem(sys.modules, "ultralytics", fake_module)


def _create_weights_file(tmp_path: Path, name: str = "fire_smoke.pt") -> Path:
    weights = tmp_path / name
    weights.write_bytes(b"fake-yolo-weights")
    return weights


def test_fire_smoke_detector_implements_detection_model_contract():
    detector = FireSmokeDetector(confidence_threshold=0.4, image_size=512)
    assert isinstance(detector, DetectionModel)
    assert detector.device == "cpu"
    assert detector.confidence_threshold == 0.4
    assert detector.image_size == 512
    assert detector.is_loaded is False

    with pytest.raises(ModelNotLoadedError):
        _ = detector.classes
    with pytest.raises(ModelNotLoadedError):
        detector.predict(np.zeros((100, 100, 3), dtype=np.uint8))


def test_load_and_detect_fire_and_smoke_with_dict_names(monkeypatch, tmp_path):
    weights = _create_weights_file(tmp_path)
    fake_yolo = _FakeYOLO(
        names={0: "  Fire ", 1: "SMOKE\t"},
        boxes=[
            _FakeBox(0, 0.92, [100.0, 50.0, 300.0, 250.0]),
            _FakeBox(1, 0.81, [400.0, 100.0, 600.0, 300.0]),
        ],
    )
    _install_fake_ultralytics(monkeypatch, lambda path: fake_yolo)

    detector = FireSmokeDetector(weights)
    detector.load()

    assert detector.is_loaded is True
    assert dict(detector.classes) == {0: "fire", 1: "smoke"}

    frame = np.zeros((400, 800, 3), dtype=np.uint8)
    detections = detector.predict(frame)
    assert len(detections) == 2
    assert all(isinstance(d, Detection) for d in detections)
    assert detections[0].class_name == "fire"
    assert detections[0].confidence == pytest.approx(0.92)
    assert detections[1].class_name == "smoke"
    assert detections[1].confidence == pytest.approx(0.81)

    normalized = detector.predict_frame(frame)
    assert len(normalized) == 2
    assert normalized[0]["class_name"] == "fire"
    assert normalized[0]["source_model"] == "fire_smoke"
    assert normalized[0]["bbox"] == {
        "x1": pytest.approx(100.0 / 800.0),
        "y1": pytest.approx(50.0 / 400.0),
        "x2": pytest.approx(300.0 / 800.0),
        "y2": pytest.approx(250.0 / 400.0),
    }
    assert normalized[1]["class_name"] == "smoke"
    assert normalized[1]["source_model"] == "fire_smoke"
    assert normalized[1]["bbox"] == {
        "x1": pytest.approx(400.0 / 800.0),
        "y1": pytest.approx(100.0 / 400.0),
        "x2": pytest.approx(600.0 / 800.0),
        "y2": pytest.approx(300.0 / 400.0),
    }

    detector.unload()
    assert detector.is_loaded is False


def test_load_supports_list_based_names_and_ignores_unrelated_classes(monkeypatch, tmp_path):
    weights = _create_weights_file(tmp_path)
    fake_yolo = _FakeYOLO(
        names=["person", "Smoke", "Fire"],
        boxes=[_FakeBox(2, 0.87, [10.0, 20.0, 50.0, 60.0])],
    )
    _install_fake_ultralytics(monkeypatch, lambda path: fake_yolo)

    detector = FireSmokeDetector(weights)
    detector.load()

    assert dict(detector.classes) == {1: "smoke", 2: "fire"}
    detections = detector.predict(np.zeros((100, 100, 3), dtype=np.uint8))
    assert len(detections) == 1
    assert detections[0].class_name == "fire"
    assert fake_yolo.last_predict_kwargs["classes"] == [1, 2]
    assert fake_yolo.last_predict_kwargs["device"] == "cpu"


@pytest.mark.parametrize(
    "bad_names",
    [
        {0: "fire"},
        {0: "smoke"},
        ["person", "car", "flame"],
        {0: "fire", 1: "steam"},
    ],
)
def test_rejects_models_missing_required_fire_or_smoke_class(monkeypatch, tmp_path, bad_names):
    weights = _create_weights_file(tmp_path)
    _install_fake_ultralytics(monkeypatch, lambda path: _FakeYOLO(names=bad_names))

    detector = FireSmokeDetector(weights)
    with pytest.raises(ModelLoadError, match="missing required class"):
        detector.load()
    assert detector.is_loaded is False


def test_missing_weights_and_corrupt_model_loading_errors(monkeypatch, tmp_path):
    missing = tmp_path / "does_not_exist.pt"
    detector = FireSmokeDetector(missing)
    with pytest.raises(ModelLoadError, match="does not exist"):
        detector.load()
    assert detector.is_loaded is False

    corrupt = _create_weights_file(tmp_path, "corrupt.pt")

    def broken_yolo(path):
        raise OSError("invalid checkpoint format")

    _install_fake_ultralytics(monkeypatch, broken_yolo)
    detector_corrupt = FireSmokeDetector(corrupt)
    with pytest.raises(ModelLoadError, match="Could not load YOLO weights"):
        detector_corrupt.load()
    assert detector_corrupt.is_loaded is False


def test_invalid_frame_and_inference_error_handling(monkeypatch, tmp_path):
    weights = _create_weights_file(tmp_path)
    fake_yolo = _FakeYOLO(names={0: "fire", 1: "smoke"}, fail_predict=True)
    _install_fake_ultralytics(monkeypatch, lambda path: fake_yolo)

    detector = FireSmokeDetector(weights)
    detector.load()

    with pytest.raises(ValueError, match="cannot be None"):
        detector.predict(None)

    for bad_frame in (
        "not-an-image",
        np.zeros((10,), dtype=np.uint8),
        np.zeros((0, 100, 3), dtype=np.uint8),
        np.zeros((100, 0, 3), dtype=np.uint8),
    ):
        with pytest.raises(InferenceError, match="Invalid input frame"):
            detector.predict_frame(bad_frame)

    valid_frame = np.zeros((120, 160, 3), dtype=np.uint8)
    with pytest.raises(InferenceError, match="YOLO inference failed"):
        detector.predict_frame(valid_frame)
