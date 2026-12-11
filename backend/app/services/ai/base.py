"""Framework-independent contracts for object detection services."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Mapping, TypeAlias

Image: TypeAlias = Any


class DetectionModelError(RuntimeError):
    """Base exception for model setup and inference failures."""


class ModelDependencyError(DetectionModelError):
    """Raised when an optional model runtime is unavailable."""


class ModelNotLoadedError(DetectionModelError):
    """Raised when inference is requested before a model has been loaded."""


class ModelLoadError(DetectionModelError):
    """Raised when model weights or class metadata cannot be loaded."""


class InferenceError(DetectionModelError):
    """Raised when a loaded model cannot process an input image."""


@dataclass(frozen=True, slots=True)
class BoundingBox:
    """Pixel-space box coordinates, measured from the top-left of the image."""

    x1: float
    y1: float
    x2: float
    y2: float

    def __post_init__(self) -> None:
        if self.x2 < self.x1 or self.y2 < self.y1:
            raise ValueError("bounding box maximum coordinates must not precede minimum coordinates")

    def to_dict(self) -> dict[str, float]:
        """Return JSON-friendly box coordinates."""
        return {"x1": self.x1, "y1": self.y1, "x2": self.x2, "y2": self.y2}


@dataclass(frozen=True, slots=True)
class Detection:
    """One actual model prediction and its confidence score."""

    class_id: int
    class_name: str
    confidence: float
    bbox: BoundingBox

    def __post_init__(self) -> None:
        if self.class_id < 0:
            raise ValueError("class_id cannot be negative")
        if not self.class_name:
            raise ValueError("class_name cannot be empty")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be between 0 and 1")

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly representation of this prediction."""
        return {
            "class_id": self.class_id,
            "class_name": self.class_name,
            "confidence": self.confidence,
            "bbox": self.bbox.to_dict(),
        }


class DetectionModel(ABC):
    """Typed abstract API for loading a detection model and running inference."""

    @property
    @abstractmethod
    def is_loaded(self) -> bool:
        """Whether an inference-ready model is loaded."""

    @property
    @abstractmethod
    def classes(self) -> Mapping[int, str]:
        """Class ID to display-name mapping for the loaded model."""

    @abstractmethod
    def load(self, model_path: str | None = None, *, device: str | None = None) -> None:
        """Load and validate model weights; raise a clear error on failure."""

    @abstractmethod
    def predict(self, image: Image, *, confidence_threshold: float | None = None,
                iou_threshold: float | None = None,
                classes: list[int] | None = None) -> list[Detection]:
        """Run inference and return actual detections; never synthesize results."""

    @abstractmethod
    def unload(self) -> None:
        """Release the model reference and clear loaded class metadata."""
