"""Dedicated Fire & Smoke YOLO detection module.

Composes ``YOLODetectionModel`` to load a specialized 2-class (``fire``,
``smoke``) Ultralytics YOLO model on CPU by default and produce normalized
detections compatible with VIMAS monitoring and rule evaluation.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import threading
from typing import Any

from app.core.config import settings

from .base import (
    Detection,
    DetectionModel,
    Image,
    InferenceError,
    ModelLoadError,
    ModelNotLoadedError,
)
from .yolo import YOLODetectionModel

REQUIRED_FIRE_SMOKE_CLASSES: frozenset[str] = frozenset({"fire", "smoke"})
SOURCE_MODEL_ROLE = "fire_smoke"


class FireSmokeDetector(DetectionModel):
    """Specialized detector for ``fire`` and ``smoke`` hazard classes.

    Construction does not load weights. Call ``load()`` with a valid weights
    path containing both ``fire`` and ``smoke`` class labels before calling
    ``predict()`` or ``predict_frame()``.
    """

    def __init__(
        self,
        model_path: str | Path | None = None,
        *,
        device: str | None = None,
        confidence_threshold: float | None = None,
        iou_threshold: float = 0.45,
        image_size: int = 640,
        expected_sha256: str | None = None,
    ) -> None:
        selected_device = settings.inference_device if device is None else device
        selected_confidence = (
            settings.confidence_threshold
            if confidence_threshold is None
            else confidence_threshold
        )
        if isinstance(image_size, bool) or not isinstance(image_size, int) or not 128 <= image_size <= 2048:
            raise ValueError("image_size must be an integer between 128 and 2048")

        normalized_path: str | None
        if model_path is None:
            normalized_path = None
        else:
            normalized_path = str(model_path).strip()
            if not normalized_path:
                raise ValueError("model_path must be a non-empty string or Path when provided")

        self.image_size = image_size
        self._yolo = YOLODetectionModel(
            normalized_path,
            device=selected_device,
            confidence_threshold=selected_confidence,
            iou_threshold=iou_threshold,
            image_size=image_size,
            expected_sha256=expected_sha256,
        )
        self._canonical_classes: dict[int, str] = {}
        self._lock = threading.RLock()

    @property
    def model_path(self) -> str | None:
        return self._yolo.model_path

    @property
    def device(self) -> str:
        return self._yolo.device

    @property
    def confidence_threshold(self) -> float:
        return self._yolo.confidence_threshold

    @property
    def iou_threshold(self) -> float:
        return self._yolo.iou_threshold

    @property
    def static_image_size(self) -> int | None:
        return self._yolo.static_image_size

    @property
    def is_loaded(self) -> bool:
        """Whether validated fire/smoke weights are loaded and ready."""
        with self._lock:
            return self._yolo.is_loaded and bool(self._canonical_classes)

    @property
    def classes(self) -> Mapping[int, str]:
        """Return canonical ``{class_id: 'fire'|'smoke'}`` mapping."""
        with self._lock:
            if not self.is_loaded:
                raise ModelNotLoadedError("Fire & Smoke model is not loaded; call load() first")
            return dict(self._canonical_classes)

    @staticmethod
    def _validate_fire_smoke_classes(raw_classes: Mapping[int, str]) -> dict[int, str]:
        """Validate that both ``fire`` and ``smoke`` classes exist and map them canonically."""
        canonical: dict[int, str] = {}
        for class_id, raw_name in raw_classes.items():
            normalized = str(raw_name).strip().lower()
            if normalized in REQUIRED_FIRE_SMOKE_CLASSES:
                canonical[int(class_id)] = normalized

        missing = sorted(REQUIRED_FIRE_SMOKE_CLASSES - set(canonical.values()))
        if missing:
            found = [str(name) for name in raw_classes.values()]
            raise ModelLoadError(
                f"Incompatible Fire & Smoke model: missing required class(es) {missing}; "
                f"found classes: {found}"
            )
        return canonical

    @staticmethod
    def _validate_frame(image: Image) -> tuple[int, int]:
        """Validate frame dimensions and return ``(height, width)``."""
        if image is None:
            raise ValueError("image cannot be None")
        shape = getattr(image, "shape", None)
        if shape is None or len(shape) < 2:
            raise InferenceError("Invalid input frame: expected an image array with shape (H, W, ...)")
        try:
            height = int(shape[0])
            width = int(shape[1])
        except (TypeError, ValueError) as exc:
            raise InferenceError("Invalid input frame dimensions") from exc
        if height <= 0 or width <= 0:
            raise InferenceError("Invalid input frame: width and height must be positive")
        size = getattr(image, "size", None)
        if size is not None and int(size) <= 0:
            raise InferenceError("Invalid input frame: image data is empty")
        return height, width

    def load(self, model_path: str | Path | None = None, *, device: str | None = None) -> None:
        """Load YOLO weights from disk and verify ``fire`` and ``smoke`` classes."""
        selected_path = self._yolo.model_path if model_path is None else str(model_path).strip()
        if not selected_path:
            raise ModelLoadError("A non-empty Fire & Smoke model_path is required")

        path_candidate = Path(selected_path).expanduser()
        if not path_candidate.is_file():
            raise ModelLoadError(f"Fire & Smoke weights file does not exist: {path_candidate}")

        with self._lock:
            self._yolo.load(str(path_candidate), device=device)
            try:
                canonical = self._validate_fire_smoke_classes(self._yolo.classes)
            except Exception:
                self._yolo.unload()
                self._canonical_classes.clear()
                raise
            self._canonical_classes = canonical
            if self._yolo.static_image_size is not None:
                self.image_size = self._yolo.static_image_size

    def predict(
        self,
        image: Image,
        *,
        confidence_threshold: float | None = None,
        iou_threshold: float | None = None,
        classes: list[int] | None = None,
    ) -> list[Detection]:
        """Run inference on one frame and return canonical ``Detection`` objects."""
        self._validate_frame(image)
        with self._lock:
            if not self.is_loaded:
                raise ModelNotLoadedError("Fire & Smoke model is not loaded; call load() before predict()")
            canonical_classes = dict(self._canonical_classes)

        target_classes = list(canonical_classes.keys()) if classes is None else classes
        raw_detections = self._yolo.predict(
            image,
            confidence_threshold=confidence_threshold,
            iou_threshold=iou_threshold,
            classes=target_classes,
            image_size=self.image_size,
        )

        results: list[Detection] = []
        for det in raw_detections:
            canonical_name = canonical_classes.get(det.class_id)
            if canonical_name is None:
                continue
            results.append(
                Detection(
                    class_id=det.class_id,
                    class_name=canonical_name,
                    confidence=det.confidence,
                    bbox=det.bbox,
                )
            )
        return results

    def predict_frame(
        self,
        frame: Image,
        *,
        confidence_threshold: float | None = None,
        iou_threshold: float | None = None,
    ) -> list[dict[str, Any]]:
        """Run inference and return VIMAS-normalized detection dictionaries."""
        height, width = self._validate_frame(frame)
        detections = self.predict(
            frame,
            confidence_threshold=confidence_threshold,
            iou_threshold=iou_threshold,
        )

        normalized: list[dict[str, Any]] = []
        for det in detections:
            box = det.bbox.to_dict()
            x1 = max(0.0, min(1.0, box["x1"] / width))
            y1 = max(0.0, min(1.0, box["y1"] / height))
            x2 = max(x1, min(1.0, box["x2"] / width))
            y2 = max(y1, min(1.0, box["y2"] / height))
            normalized.append(
                {
                    "class_id": det.class_id,
                    "class_name": det.class_name,
                    "confidence": det.confidence,
                    "source_model": SOURCE_MODEL_ROLE,
                    "bbox": {
                        "x1": x1,
                        "y1": y1,
                        "x2": x2,
                        "y2": y2,
                    },
                }
            )
        return normalized

    def unload(self) -> None:
        """Release the underlying YOLO model and clear class metadata."""
        with self._lock:
            self._canonical_classes.clear()
            self._yolo.unload()

    def __enter__(self) -> "FireSmokeDetector":
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.unload()
