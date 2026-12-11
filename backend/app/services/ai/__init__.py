"""AI inference services."""

from .base import (
    BoundingBox,
    Detection,
    DetectionModel,
    DetectionModelError,
    InferenceError,
    ModelDependencyError,
    ModelLoadError,
    ModelNotLoadedError,
)
from .fire_smoke import FireSmokeDetector
from .yolo import YOLODetectionModel

__all__ = [
    "BoundingBox",
    "Detection",
    "DetectionModel",
    "DetectionModelError",
    "FireSmokeDetector",
    "InferenceError",
    "ModelDependencyError",
    "ModelLoadError",
    "ModelNotLoadedError",
    "YOLODetectionModel",
]
