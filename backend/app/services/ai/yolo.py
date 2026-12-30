"""Optional Ultralytics YOLO object detection implementation.

Ultralytics and its tensor/runtime dependencies are imported only by ``load``;
importing this module alone does not require any of them.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import sys
import threading
from typing import Any

from app.core.config import settings

from .guard import guard_model_file
from .offline_env import apply_offline_telemetry_env
from .base import (
    BoundingBox,
    Detection,
    DetectionModel,
    Image,
    InferenceError,
    ModelDependencyError,
    ModelLoadError,
    ModelNotLoadedError,
)
from .onnx_runtime import ONNXDetectionSession
from .pt_runtime import PTDetectionSession


class YOLODetectionModel(DetectionModel):
    """Ultralytics YOLO detector, configured for CPU inference by default.

    Construction does not load weights. Call ``load`` explicitly before
    requesting class names or inference. No empty or fabricated prediction is
    returned for an absent model; inference instead raises
    ``ModelNotLoadedError``.
    """

    def __init__(self, model_path: str | None = None, *, device: str = "cpu",
                 confidence_threshold: float = 0.25,
                 iou_threshold: float = 0.45,
                 image_size: int | None = None,
                 expected_sha256: str | None = None) -> None:
        self._validate_threshold("confidence_threshold", confidence_threshold)
        self._validate_threshold("iou_threshold", iou_threshold)
        if image_size is not None and (isinstance(image_size, bool) or not isinstance(image_size, int) or not 128 <= image_size <= 2048):
            raise ValueError("image_size must be an integer between 128 and 2048")
        if not isinstance(device, str) or not device.strip():
            raise ValueError("device must be a non-empty string (defaults to 'cpu')")
        if model_path is not None and (not isinstance(model_path, str) or not model_path.strip()):
            raise ValueError("model_path must be a non-empty string when provided")
        self.model_path = model_path
        self.expected_sha256 = expected_sha256
        self.device = device.strip()
        self.confidence_threshold = float(confidence_threshold)
        self.iou_threshold = float(iou_threshold)
        self.image_size = image_size
        self._model: Any | None = None
        self._onnx_session: ONNXDetectionSession | None = None
        self._pt_session: PTDetectionSession | None = None
        self._classes: dict[int, str] = {}
        self._static_image_size: int | None = None
        self._lock = threading.RLock()

    @staticmethod
    def _validate_threshold(name: str, value: float) -> None:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0.0 <= value <= 1.0:
            raise ValueError(f"{name} must be between 0 and 1")

    @property
    def is_loaded(self) -> bool:
        """Whether an actual Ultralytics or ONNX Runtime model instance is ready."""
        with self._lock:
            return (
                self._model is not None
                or (self._onnx_session is not None and self._onnx_session.is_loaded)
                or (self._pt_session is not None and self._pt_session.is_loaded)
            )

    @property
    def classes(self) -> Mapping[int, str]:
        """Return a defensive copy of the loaded class mapping."""
        with self._lock:
            if not self.is_loaded:
                raise ModelNotLoadedError("YOLO model is not loaded; call load() first")
            return dict(self._classes)

    @property
    def static_image_size(self) -> int | None:
        """Return static square input dimension if loaded from a static ONNX model."""
        with self._lock:
            return self._static_image_size

    @staticmethod
    def _normalize_names(names: Any) -> dict[int, str]:
        """Validate Ultralytics' supported mapping/list class-name formats."""
        if isinstance(names, Mapping):
            pairs = names.items()
        elif isinstance(names, (list, tuple)):
            pairs = enumerate(names)
        else:
            raise ModelLoadError("Loaded model did not expose a class-name mapping")
        result: dict[int, str] = {}
        try:
            for raw_id, raw_name in pairs:
                class_id = int(raw_id)
                name = str(raw_name).strip()
                if class_id < 0 or not name:
                    raise ValueError("class IDs must be non-negative and names non-empty")
                result[class_id] = name
        except (TypeError, ValueError) as exc:
            raise ModelLoadError(f"Invalid YOLO class metadata: {exc}") from exc
        if not result:
            raise ModelLoadError("Loaded model reported no classes")
        return result

    def load(self, model_path: str | None = None, *, device: str | None = None) -> None:
        """Load YOLO weights and verify that class metadata is available.

        ``device`` defaults to CPU for deployment safety. A caller can explicitly
        provide an Ultralytics device string when accelerator use is desired.
        """
        selected_path = model_path if model_path is not None else self.model_path
        if not isinstance(selected_path, str) or not selected_path.strip():
            raise ModelLoadError("A non-empty YOLO model_path is required")
        selected_path = selected_path.strip()
        selected_device = self.device if device is None else device.strip() if isinstance(device, str) else ""
        if not selected_device:
            raise ValueError("device must be a non-empty string")

        # Paths that look explicitly local should fail early rather than allowing
        # a runtime to reinterpret a typo as a downloadable model identifier.
        path_candidate = Path(selected_path).expanduser()
        looks_like_explicit_path = path_candidate.is_absolute() or "/" in selected_path or "\\" in selected_path
        if looks_like_explicit_path and not path_candidate.is_file():
            raise ModelLoadError(f"YOLO weights file does not exist: {path_candidate}")

        # SEC-005: never let Ultralytics resolve a bare identifier to a network download unless explicitly enabled.
        if not path_candidate.is_file() and not settings.allow_runtime_model_downloads:
            raise ModelLoadError(
                f"Model {selected_path!r} is not an existing local file; runtime model downloads are disabled "
                "(ALLOW_RUNTIME_MODEL_DOWNLOADS=false)."
            )
        # SEC-005: pinned SHA-256 + (for pickle artefacts) static opcode scan BEFORE any ML library opens the file.
        if path_candidate.is_file():
            guard_model_file(path_candidate, self.expected_sha256)

        # PRV-004: disable Ultralytics/OpenVINO/HF telemetry & runtime downloads before importing ML runtimes.
        apply_offline_telemetry_env(allow_downloads=settings.allow_runtime_model_downloads)

        is_onnx = selected_path.lower().endswith(".onnx")
        static_imgsz: int | None = None
        if is_onnx:
            if "onnxruntime" in sys.modules and sys.modules["onnxruntime"] is None:
                raise ModelDependencyError(
                    "ONNX Runtime is required to load .onnx models; install the 'onnxruntime' package"
                )
            if "ultralytics" in sys.modules and sys.modules["ultralytics"] is None:
                raise ModelDependencyError(
                    "Ultralytics is required to load YOLO models; install the 'ultralytics' package"
                )
            inproc_ort: Any | None = None
            try:
                import onnxruntime as ort  # type: ignore[import-not-found]
                inproc_ort = ort
            except ImportError:
                inproc_ort = None

            inproc_ultra: Any | None = None
            try:
                from ultralytics import YOLO as _UltraYOLO  # type: ignore[import-not-found]
                inproc_ultra = _UltraYOLO
            except ImportError:
                inproc_ultra = None

            if inproc_ort is not None and inproc_ultra is not None:
                try:
                    sess = inproc_ort.InferenceSession(str(path_candidate), providers=["CPUExecutionProvider"])
                    inputs = sess.get_inputs()
                    if inputs and len(inputs[0].shape) == 4:
                        h_dim, w_dim = inputs[0].shape[2], inputs[0].shape[3]
                        if isinstance(h_dim, int) and isinstance(w_dim, int) and h_dim == w_dim and 128 <= h_dim <= 2048:
                            static_imgsz = h_dim
                except Exception as exc:
                    raise ModelLoadError(f"Could not inspect ONNX model {selected_path!r}: {exc}") from exc

                with self._lock:
                    self.unload()
                    try:
                        model = inproc_ultra(selected_path, task="detect")
                        names = self._normalize_names(getattr(model, "names", None))
                    except (ModelLoadError, ModelDependencyError):
                        raise
                    except Exception as exc:
                        raise ModelLoadError(f"Could not load YOLO weights {selected_path!r}: {exc}") from exc
                    self._model = model
                    self._classes = names
                    self._static_image_size = static_imgsz
                    self.model_path = selected_path
                    self.device = selected_device
                    return

            # Native VIMAS ONNX Runtime CPU session (in-process OR isolated Python 3.12 worker)
            with self._lock:
                self.unload()
                onnx_session = ONNXDetectionSession(
                    str(path_candidate),
                    confidence_threshold=self.confidence_threshold,
                    iou_threshold=self.iou_threshold,
                    expected_sha256=self.expected_sha256,
                )
                meta = onnx_session.load(str(path_candidate))
                names = self._normalize_names(meta.get("classes"))
                self._onnx_session = onnx_session
                self._classes = names
                self._static_image_size = onnx_session.static_image_size
                self.model_path = selected_path
                self.device = selected_device
                return

        if "ultralytics" in sys.modules and sys.modules["ultralytics"] is None:
            raise ModelDependencyError(
                "Ultralytics is required to load YOLO models; install the 'ultralytics' package"
            )

        inproc_yolo_cls: Any | None = None
        try:
            from ultralytics import YOLO as _InprocYOLO  # type: ignore[import-not-found]
            inproc_yolo_cls = _InprocYOLO
        except ImportError:
            inproc_yolo_cls = None

        if inproc_yolo_cls is not None:
            with self._lock:
                self.unload()
                try:
                    model = inproc_yolo_cls(selected_path)
                    names = self._normalize_names(getattr(model, "names", None))
                except (ModelLoadError, ModelDependencyError):
                    raise
                except Exception as exc:
                    raise ModelLoadError(f"Could not load YOLO weights {selected_path!r}: {exc}") from exc
                self._model = model
                self._classes = names
                self._static_image_size = static_imgsz
                self.model_path = selected_path
                self.device = selected_device
                return

        # Isolated Python 3.12 CPU Ultralytics worker fallback when main .venv lacks torch/ultralytics
        with self._lock:
            self.unload()
            pt_session = PTDetectionSession(
                str(path_candidate),
                confidence_threshold=self.confidence_threshold,
                iou_threshold=self.iou_threshold,
                image_size=self.image_size or 640,
                expected_sha256=self.expected_sha256,
            )
            meta = pt_session.load(str(path_candidate))
            names = self._normalize_names(meta.get("classes"))
            self._pt_session = pt_session
            self._classes = names
            self._static_image_size = None
            self.model_path = selected_path
            self.device = selected_device

    @staticmethod
    def _scalar(value: Any) -> float:
        """Convert scalar-like Python/tensor values to float without importing torch."""
        if hasattr(value, "item"):
            value = value.item()
        return float(value)

    @staticmethod
    def _coordinates(value: Any) -> list[float]:
        """Convert a tensor-like xyxy value into four Python floats."""
        if hasattr(value, "tolist"):
            value = value.tolist()
        while isinstance(value, (list, tuple)) and len(value) == 1 and isinstance(value[0], (list, tuple)):
            value = value[0]
        if not isinstance(value, (list, tuple)) or len(value) != 4:
            raise ValueError("expected four xyxy coordinates")
        return [float(item) for item in value]

    def predict(self, image: Image, *, confidence_threshold: float | None = None,
                iou_threshold: float | None = None,
                classes: list[int] | None = None,
                image_size: int | None = None) -> list[Detection]:
        """Run inference on an image and return model-produced detections only."""
        confidence = self.confidence_threshold if confidence_threshold is None else confidence_threshold
        iou = self.iou_threshold if iou_threshold is None else iou_threshold
        imgsz = self.image_size if image_size is None else image_size
        self._validate_threshold("confidence_threshold", confidence)
        self._validate_threshold("iou_threshold", iou)
        if imgsz is not None and (isinstance(imgsz, bool) or not isinstance(imgsz, int) or not 128 <= imgsz <= 2048):
            raise ValueError("image_size must be an integer between 128 and 2048")
        if image is None:
            raise ValueError("image cannot be None")
        if classes is not None:
            if not isinstance(classes, list) or any(isinstance(item, bool) or not isinstance(item, int) or item < 0 for item in classes):
                raise ValueError("classes must be a list of non-negative integer class IDs")

        with self._lock:
            model = self._model
            onnx_session = self._onnx_session
            pt_session = self._pt_session
            names = dict(self._classes)
            device = self.device
            static_imgsz = self._static_image_size
            if (
                model is None
                and (onnx_session is None or not onnx_session.is_loaded)
                and (pt_session is None or not pt_session.is_loaded)
            ):
                raise ModelNotLoadedError("YOLO model is not loaded; call load() before predict()")
            if static_imgsz is not None:
                if image_size is not None and image_size != static_imgsz:
                    raise ValueError(
                        f"Static ONNX model requires image_size={static_imgsz}, got {image_size}"
                    )
                imgsz = static_imgsz
            if classes is not None:
                unknown = sorted(set(classes) - names.keys())
                if unknown:
                    raise ValueError(f"Unknown class ID(s) for this model: {unknown}")
            if onnx_session is not None and onnx_session.is_loaded:
                return onnx_session.predict(
                    image,
                    confidence_threshold=float(confidence),
                    iou_threshold=float(iou),
                    classes=classes,
                )
            if pt_session is not None and pt_session.is_loaded:
                return pt_session.predict(
                    image,
                    confidence_threshold=float(confidence),
                    iou_threshold=float(iou),
                    image_size=int(imgsz) if imgsz is not None else 640,
                    classes=classes,
                )
            try:
                predict_kwargs: dict[str, Any] = {
                    "source": image,
                    "conf": float(confidence),
                    "iou": float(iou),
                    "device": device,
                    "classes": classes,
                    "verbose": False,
                }
                if imgsz is not None:
                    predict_kwargs["imgsz"] = int(imgsz)
                results = model.predict(**predict_kwargs)
                detections: list[Detection] = []
                for result in results or []:
                    boxes = getattr(result, "boxes", None)
                    if boxes is None:
                        continue
                    for box in boxes:
                        class_id = int(self._scalar(box.cls))
                        if class_id not in names:
                            raise ValueError(f"model returned unknown class ID {class_id}")
                        coords = self._coordinates(box.xyxy)
                        score = self._scalar(box.conf)
                        detections.append(Detection(
                            class_id=class_id,
                            class_name=names[class_id],
                            confidence=score,
                            bbox=BoundingBox(*coords),
                        ))
                return detections
            except (ModelNotLoadedError, ValueError):
                raise
            except Exception as exc:
                raise InferenceError(f"YOLO inference failed: {exc}") from exc

    def unload(self) -> None:
        """Drop model and metadata references; safe if already unloaded."""
        with self._lock:
            self._model = None
            if self._onnx_session is not None:
                self._onnx_session.unload()
                self._onnx_session = None
            if self._pt_session is not None:
                self._pt_session.unload()
                self._pt_session = None
            self._classes.clear()
            self._static_image_size = None

    def __enter__(self) -> "YOLODetectionModel":
        """Return this detector; call ``load`` separately to control weights."""
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        """Release the model reference at context exit."""
        self.unload()
