"""Camera monitoring, YOLO inference, detection broadcasting, and MJPEG streaming."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from queue import Queue, Empty, Full
from threading import Condition, Event, Thread, RLock
from time import monotonic
from typing import Callable, Iterator
import logging
import math

from sqlalchemy import select

from app.core.config import settings
from app.core.security import decrypt_secret
from app.database.models import (
    Camera,
    Event as Incident,
    ModelConfig,
    MonitoringRule,
    Zone,
)
from app.database.session import SessionLocal
from app.services.ai.fire_smoke import FireSmokeDetector
from app.services.ai.yolo import YOLODetectionModel
from app.services.cameras.source import OpenCVCameraSource
from app.services.cameras.worker import CameraWorker, CameraWorkerPool
from app.services.monitoring.tracking import CentroidTracker
from app.services.rules.engine import RuleEngine


logger = logging.getLogger(__name__)

EventCallback = Callable[[dict], None]


@dataclass
class CameraPipeline:
    camera_id: str
    camera_name: str
    source: OpenCVCameraSource
    worker: CameraWorker

    frame_queue: Queue = field(
        default_factory=lambda: Queue(maxsize=1)
    )

    stop: Event = field(default_factory=Event)
    thread: Thread | None = None

    status: str = "connecting"
    last_error: str | None = None

    # Preview state is bounded to one latest encoded frame per camera.
    stream_condition: Condition = field(
        default_factory=Condition
    )

    latest_jpeg: bytes | None = None
    frame_sequence: int = 0
    stream_subscribers: int = 0


class MonitoringService:
    """Owns camera capture, inference, event evaluation, and live previews."""

    def __init__(
        self,
        max_cameras: int = 4,
        event_callback: EventCallback | None = None,
    ):
        self._lock = RLock()

        self._pool = CameraWorkerPool(
            max_workers=max_cameras,
            thread_name_prefix="vimas-camera",
        )

        self._pipelines: dict[str, CameraPipeline] = {}
        self._detector: YOLODetectionModel | None = None
        self._fire_detector: FireSmokeDetector | None = None
        self._model_swap_lock = RLock()
        self._general_enabled: bool = True
        self._fire_smoke_enabled_override: bool | None = None
        self._loaded_models_info: list[dict] = []
        self._selected_model_ids: list[str] = []

        self._engine = RuleEngine()
        self._started_at: datetime | None = None
        self._event_callback = event_callback

        self._running = False
        self._rules: list[dict] = []
        self._zones: list[dict] = []

    @property
    def running(self) -> bool:
        with self._lock:
            return self._running

    def status(self) -> dict:
        with self._lock:
            gen_ready = bool(self._detector and self._detector.is_loaded)
            fs_ready = bool(self._fire_detector and self._fire_detector.is_loaded)
            if not self._running:
                det_mode = "stopped"
            elif gen_ready and fs_ready:
                det_mode = "simultaneous"
            elif fs_ready:
                det_mode = "fire_smoke_only"
            elif gen_ready:
                det_mode = "general_only"
            else:
                det_mode = "none"

            return {
                "running": self._running,
                "model_ready": gen_ready,
                "fire_smoke_model_ready": fs_ready,
                "any_model_ready": gen_ready or fs_ready,
                "detection_mode": det_mode,
                "active_models": list(self._loaded_models_info),
                "selected_model_ids": list(self._selected_model_ids),
                "active_cameras": [
                    {
                        "id": pipeline.camera_id,
                        "name": pipeline.camera_name,
                        "status": pipeline.status,
                        "last_error": pipeline.last_error,
                    }
                    for pipeline in self._pipelines.values()
                ],
                "started_at": (
                    self._started_at.isoformat()
                    if self._started_at
                    else None
                ),
            }

    def has_pipeline(self, camera_id: str) -> bool:
        """Return whether a camera currently has an active pipeline."""

        with self._lock:
            pipeline = self._pipelines.get(str(camera_id))

            return bool(
                pipeline and not pipeline.stop.is_set()
            )

    @staticmethod
    def _source(camera: Camera) -> OpenCVCameraSource:
        if camera.source_type == "webcam":
            try:
                address = int(camera.source_uri)
            except ValueError as exc:
                raise ValueError(
                    "webcam source_uri must be a device index"
                ) from exc

        elif camera.source_type == "video":
            address = camera.source_uri

        else:
            address = camera.source_uri
            password = decrypt_secret(
                camera.password_encrypted
            )

            if camera.username or password:
                from urllib.parse import (
                    quote,
                    urlsplit,
                    urlunsplit,
                )

                parsed = urlsplit(address)
                host = parsed.hostname or ""

                if parsed.port:
                    host += f":{parsed.port}"

                username = quote(
                    camera.username or "",
                    safe="",
                )

                encoded_password = quote(
                    password or "",
                    safe="",
                )

                credentials = f"{username}:{encoded_password}@{host}"

                address = urlunsplit(
                    (
                        parsed.scheme,
                        credentials,
                        parsed.path,
                        parsed.query,
                        parsed.fragment,
                    )
                )

        return OpenCVCameraSource(address)

    def _resolve_and_load_detectors(
        self,
        db,
        model_ids: list[str] | None = None,
    ) -> tuple[
        YOLODetectionModel | None,
        FireSmokeDetector | None,
        bool,
        bool | None,
        list[dict],
        list[str],
    ]:
        """Resolve and load general and/or fire_smoke detectors for live monitoring.

        - When ``model_ids is None``: uses default active-per-role DB configuration
          (active ``general`` required, active ``fire_smoke`` optional if ``settings.fire_smoke_enabled``).
        - When ``model_ids`` is provided (including ``["all"]``): loads the explicitly
          selected model(s) — general only, fire_smoke only, or both simultaneously.
        """
        explicit_selection = model_ids is not None
        general_cfg: dict | None = None
        fire_model_cfg: dict | None = None
        chosen_ids: list[str] = []

        if not explicit_selection:
            model = db.scalar(
                select(ModelConfig).where(
                    ModelConfig.is_active.is_(True),
                    ModelConfig.role == "general",
                )
            )
            if model is None:
                raise ValueError(
                    "Load and activate a validated YOLO model before monitoring"
                )
            fire_model = (
                db.scalar(
                    select(ModelConfig).where(
                        ModelConfig.is_active.is_(True),
                        ModelConfig.role == "fire_smoke",
                    )
                )
                if settings.fire_smoke_enabled
                else None
            )
            general_cfg = {
                "id": str(model.id),
                "name": model.name,
                "role": "general",
                "weights_path": model.weights_path,
                "confidence": model.confidence,
                "iou": model.iou,
                "image_size": model.image_size,
            }
            chosen_ids.append(str(model.id))
            if fire_model is not None:
                fire_model_cfg = {
                    "id": str(fire_model.id),
                    "name": fire_model.name,
                    "role": "fire_smoke",
                    "weights_path": fire_model.weights_path,
                    "confidence": (
                        settings.fire_smoke_confidence
                        if settings.fire_smoke_confidence is not None
                        else fire_model.confidence
                    ),
                    "iou": fire_model.iou,
                    "image_size": (
                        settings.fire_smoke_image_size
                        if settings.fire_smoke_image_size is not None
                        else fire_model.image_size
                    ),
                }
                chosen_ids.append(str(fire_model.id))
        else:
            cleaned = [str(item).strip() for item in (model_ids or []) if str(item).strip()]
            if not cleaned:
                raise ValueError("Select at least one detection model for live monitoring.")

            all_rows = list(
                db.scalars(select(ModelConfig).order_by(ModelConfig.created_at.asc())).all()
            )
            if not all_rows:
                raise ValueError("No registered detection models found.")

            select_all = any(item.lower() in {"all", "*"} for item in cleaned)
            selected_rows: list[ModelConfig] = []
            if select_all:
                # Pick active (or latest available) model for each available role so both work simultaneously
                for role_name in ("general", "fire_smoke"):
                    role_models = [m for m in all_rows if m.role == role_name and Path(m.weights_path).is_file()]
                    if not role_models:
                        continue
                    picked = next((m for m in role_models if m.is_active), role_models[-1])
                    selected_rows.append(picked)
            else:
                by_id = {str(m.id): m for m in all_rows}
                seen_ids: set[str] = set()
                for mid in cleaned:
                    if mid in seen_ids:
                        continue
                    seen_ids.add(mid)
                    row = by_id.get(mid)
                    if row is None:
                        raise ValueError(f"Selected model '{mid}' is not registered.")
                    selected_rows.append(row)

            if not selected_rows:
                raise ValueError("None of the selected models have weights available on disk.")

            for row in selected_rows:
                if row.role == "fire_smoke" and fire_model_cfg is None:
                    fire_model_cfg = {
                        "id": str(row.id),
                        "name": row.name,
                        "role": "fire_smoke",
                        "weights_path": row.weights_path,
                        "confidence": (
                            settings.fire_smoke_confidence
                            if settings.fire_smoke_confidence is not None
                            else row.confidence
                        ),
                        "iou": row.iou,
                        "image_size": (
                            settings.fire_smoke_image_size
                            if settings.fire_smoke_image_size is not None
                            else row.image_size
                        ),
                    }
                    chosen_ids.append(str(row.id))
                elif row.role != "fire_smoke" and general_cfg is None:
                    general_cfg = {
                        "id": str(row.id),
                        "name": row.name,
                        "role": "general",
                        "weights_path": row.weights_path,
                        "confidence": row.confidence,
                        "iou": row.iou,
                        "image_size": row.image_size,
                    }
                    chosen_ids.append(str(row.id))

        detector: YOLODetectionModel | None = None
        fire_detector: FireSmokeDetector | None = None
        loaded_info: list[dict] = []

        if general_cfg is not None:
            det = YOLODetectionModel(
                general_cfg["weights_path"],
                device=settings.inference_device,
                confidence_threshold=general_cfg["confidence"],
                iou_threshold=general_cfg["iou"],
                image_size=general_cfg["image_size"],
            )
            det.load()
            detector = det
            loaded_info.append(
                {
                    "id": general_cfg["id"],
                    "name": general_cfg["name"],
                    "role": "general",
                    "weights_path": general_cfg["weights_path"],
                }
            )

        if fire_model_cfg is not None:
            try:
                f_det = FireSmokeDetector(
                    fire_model_cfg["weights_path"],
                    device=settings.inference_device,
                    confidence_threshold=fire_model_cfg["confidence"],
                    iou_threshold=fire_model_cfg["iou"],
                    image_size=fire_model_cfg["image_size"],
                )
                f_det.load()
                fire_detector = f_det
                loaded_info.append(
                    {
                        "id": fire_model_cfg["id"],
                        "name": fire_model_cfg["name"],
                        "role": "fire_smoke",
                        "weights_path": fire_model_cfg["weights_path"],
                    }
                )
            except Exception as exc:
                if detector is None:
                    raise ValueError(
                        f"Could not load selected Fire & Smoke model '{fire_model_cfg['name']}': {exc}"
                    ) from exc
                logger.exception(
                    "Could not load Fire & Smoke model %s; continuing with general monitoring only",
                    fire_model_cfg["weights_path"],
                )
                fire_detector = None

        gen_enabled = detector is not None
        fs_override: bool | None = (fire_detector is not None) if explicit_selection else None
        return detector, fire_detector, gen_enabled, fs_override, loaded_info, chosen_ids

    def configure_models(self, model_ids: list[str]) -> dict:
        """Select or hot-swap active monitoring models (General, Fire/Smoke, or Both simultaneously)."""
        with self._lock:
            cleaned = [str(item).strip() for item in (model_ids or []) if str(item).strip()]
            if not cleaned:
                raise ValueError("Select at least one detection model.")

            if not self._running:
                self._selected_model_ids = cleaned
                return self.status()

            with SessionLocal() as db:
                new_det, new_fire_det, gen_en, fs_ov, loaded_info, chosen_ids = (
                    self._resolve_and_load_detectors(db, model_ids=cleaned)
                )

            with self._model_swap_lock:
                old_det = self._detector
                old_fire = self._fire_detector
                self._detector = new_det
                self._fire_detector = new_fire_det
                self._general_enabled = gen_en
                self._fire_smoke_enabled_override = fs_ov
                self._loaded_models_info = loaded_info
                self._selected_model_ids = chosen_ids

            if old_det is not None:
                try:
                    old_det.unload()
                except Exception:
                    logger.exception("Error unloading previous general detector")
            if old_fire is not None:
                try:
                    old_fire.unload()
                except Exception:
                    logger.exception("Error unloading previous fire/smoke detector")

            return self.status()

    def start(
        self,
        camera_ids: list[str] | None = None,
        *,
        model_ids: list[str] | None = None,
    ) -> dict:
        with self._lock:
            if self._running:
                if model_ids is not None:
                    return self.configure_models(model_ids)
                return self.status()

            effective_model_ids = (
                model_ids
                if model_ids is not None
                else (self._selected_model_ids if self._selected_model_ids else None)
            )

            with SessionLocal() as db:
                cameras = list(
                    db.scalars(
                        select(Camera).where(
                            Camera.enabled.is_(True)
                        )
                    )
                )

                if camera_ids:
                    selected = {str(item) for item in camera_ids}

                    cameras = [
                        camera
                        for camera in cameras
                        if str(camera.id) in selected
                    ]

                if not cameras:
                    raise ValueError(
                        "No enabled cameras selected for monitoring"
                    )

                rules = list(
                    db.scalars(
                        select(MonitoringRule).where(
                            MonitoringRule.enabled.is_(True)
                        )
                    )
                )

                zones = list(
                    db.scalars(
                        select(Zone).where(
                            Zone.enabled.is_(True)
                        )
                    )
                )

                detector, fire_detector, gen_enabled, fs_override, loaded_info, chosen_ids = (
                    self._resolve_and_load_detectors(db, model_ids=effective_model_ids)
                )

            with self._model_swap_lock:
                self._detector = detector
                self._fire_detector = fire_detector
                self._general_enabled = gen_enabled
                self._fire_smoke_enabled_override = fs_override
                self._loaded_models_info = loaded_info
                self._selected_model_ids = chosen_ids
            self._rules = [
                self._rule_dict(rule)
                for rule in rules
            ]
            self._zones = [
                self._zone_dict(zone)
                for zone in zones
            ]

            try:
                for camera in cameras:
                    source = self._source(camera)
                    pipeline_ref: dict = {}

                    def on_frame(frame, ref=pipeline_ref):
                        pipeline = ref.get("pipe")

                        if pipeline is None:
                            return

                        try:
                            pipeline.frame_queue.put_nowait(frame)

                        except Full:
                            try:
                                pipeline.frame_queue.get_nowait()
                            except Empty:
                                pass

                            try:
                                pipeline.frame_queue.put_nowait(frame)
                            except Full:
                                pass

                    worker = self._pool.start(
                        source,
                        on_frame,
                        read_failure_limit=10,
                        retry_delay=0.1,
                    )

                    pipeline = CameraPipeline(
                        camera.id,
                        camera.name,
                        source,
                        worker,
                    )

                    pipeline_ref["pipe"] = pipeline

                    thread = Thread(
                        target=self._consume,
                        args=(pipeline,),
                        daemon=True,
                        name=f"vimas-infer-{str(camera.id)[:8]}",
                    )

                    pipeline.thread = thread
                    self._pipelines[str(camera.id)] = pipeline

                    thread.start()

                    with SessionLocal() as db:
                        row = db.get(Camera, camera.id)

                        if row:
                            row.status = "connecting"
                            row.last_error = None
                            db.commit()

                self._running = True
                self._started_at = datetime.now(timezone.utc)

                return self.status()

            except Exception:
                self.stop()
                raise

    @staticmethod
    def _rule_dict(rule) -> dict:
        return {
            "id": rule.id,
            "name": rule.name,
            "rule_type": rule.rule_type,
            "camera_ids": rule.camera_ids,
            "zone_id": rule.zone_id,
            "target_classes": rule.target_classes,
            "conditions": rule.conditions,
            "schedule": rule.schedule,
            "severity": rule.severity,
            "cooldown_seconds": rule.cooldown_seconds,
            "enabled": rule.enabled,
        }

    @staticmethod
    def _zone_dict(zone) -> dict:
        return {
            "id": zone.id,
            "name": zone.name,
            "camera_id": zone.camera_id,
            "polygon": zone.polygon,
            "enabled": zone.enabled,
        }

    @staticmethod
    def _detection_style(
        detection: dict,
    ) -> tuple[tuple[int, int, int], tuple[int, int, int], str]:
        """Return (box_bgr, text_bgr, display_label) for a detection."""
        class_name = str(detection.get("class_name", "Object"))
        if detection.get("source_model") == "fire_smoke":
            normalized = class_name.strip().lower()
            if normalized == "fire":
                return (30, 69, 255), (255, 255, 255), "FIRE"
            if normalized == "smoke":
                return (35, 165, 245), (15, 25, 20), "SMOKE"
            return (30, 69, 255), (255, 255, 255), class_name.upper()
        return (70, 220, 135), (15, 25, 20), class_name

    @classmethod
    def _draw_detections(cls, frame, detections: list[dict]):
        """Draw actual normalized model detections onto a frame."""

        import cv2

        annotated = frame.copy()
        height, width = annotated.shape[:2]

        for detection in detections:
            box = detection["bbox"]

            x1 = int(box["x1"] * width)
            y1 = int(box["y1"] * height)
            x2 = int(box["x2"] * width)
            y2 = int(box["y2"] * height)

            x1 = max(0, min(width - 1, x1))
            y1 = max(0, min(height - 1, y1))
            x2 = max(0, min(width - 1, x2))
            y2 = max(0, min(height - 1, y2))

            if x2 <= x1 or y2 <= y1:
                continue

            confidence = float(
                detection.get("confidence", 0.0)
            )

            tracking_id = detection.get(
                "tracking_id",
                detection.get("track_id"),
            )

            color, text_color, display_name = cls._detection_style(detection)

            label = (
                f"{display_name} {confidence * 100:.1f}%"
            )

            if tracking_id is not None:
                label += f" #{tracking_id}"

            cv2.rectangle(
                annotated,
                (x1, y1),
                (x2, y2),
                color,
                2,
            )

            font = cv2.FONT_HERSHEY_SIMPLEX
            font_scale = 0.48
            thickness = 1

            (text_width, text_height), baseline = (
                cv2.getTextSize(
                    label,
                    font,
                    font_scale,
                    thickness,
                )
            )

            label_top = max(
                0,
                y1 - text_height - baseline - 8,
            )

            cv2.rectangle(
                annotated,
                (x1, label_top),
                (
                    min(width - 1, x1 + text_width + 10),
                    min(
                        height - 1,
                        label_top + text_height + baseline + 8,
                    ),
                ),
                color,
                -1,
            )

            cv2.putText(
                annotated,
                label,
                (x1 + 5, label_top + text_height + 2),
                font,
                font_scale,
                text_color,
                thickness,
                cv2.LINE_AA,
            )

        return annotated

    def _publish_detection_update(
        self,
        pipeline: CameraPipeline,
        detections: list[dict],
        width: int,
        height: int,
        timestamp: datetime,
    ) -> None:
        """Send structured detection metadata to connected clients."""

        callback = self._event_callback

        if callback is None:
            return

        message = {
            "type": "detection.update",
            "camera_id": pipeline.camera_id,
            "camera_name": pipeline.camera_name,
            "detections": detections,
            "frame_width": width,
            "frame_height": height,
            "timestamp": timestamp.isoformat(),
        }

        try:
            callback(message)

        except Exception:
            logger.exception(
                "Could not broadcast detection update for camera %s",
                pipeline.camera_id,
            )

    def _publish_preview(
        self,
        pipeline: CameraPipeline,
        annotated_frame,
    ) -> None:
        """
        Encode only when at least one browser is viewing this camera.

        The frame buffer is deliberately latest-only. Slow browser clients
        cannot create an unbounded queue of old frames.
        """

        with pipeline.stream_condition:
            if pipeline.stream_subscribers <= 0:
                return

        try:
            import cv2

            success, encoded = cv2.imencode(
                ".jpg",
                annotated_frame,
                [
                    cv2.IMWRITE_JPEG_QUALITY,
                    78,
                ],
            )

            if not success:
                return

            jpeg = encoded.tobytes()

            with pipeline.stream_condition:
                if pipeline.stop.is_set():
                    return

                if pipeline.stream_subscribers <= 0:
                    return

                pipeline.latest_jpeg = jpeg
                pipeline.frame_sequence += 1

                pipeline.stream_condition.notify_all()

        except Exception:
            logger.exception(
                "Could not encode live frame for camera %s",
                pipeline.camera_id,
            )

    def mjpeg_stream(
        self,
        camera_id: str,
    ) -> Iterator[bytes]:
        """
        Yield multipart JPEG frames for one active camera.

        This generator subscribes to the existing inference pipeline.
        It never opens a second camera capture.
        """

        with self._lock:
            pipeline = self._pipelines.get(str(camera_id))

        if pipeline is None or pipeline.stop.is_set():
            return

        with pipeline.stream_condition:
            pipeline.stream_subscribers += 1

        last_sequence = 0

        try:
            while not pipeline.stop.is_set():
                with pipeline.stream_condition:
                    pipeline.stream_condition.wait_for(
                        lambda: (
                            pipeline.frame_sequence > last_sequence
                            or pipeline.stop.is_set()
                        ),
                        timeout=10.0,
                    )

                    sequence = pipeline.frame_sequence
                    jpeg = pipeline.latest_jpeg

                if pipeline.stop.is_set():
                    break

                if jpeg is None or sequence <= last_sequence:
                    continue

                last_sequence = sequence

                yield (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n"
                    b"Cache-Control: no-cache\r\n"
                    b"Content-Length: "
                    + str(len(jpeg)).encode("ascii")
                    + b"\r\n\r\n"
                    + jpeg
                    + b"\r\n"
                )

        finally:
            with pipeline.stream_condition:
                pipeline.stream_subscribers = max(
                    0,
                    pipeline.stream_subscribers - 1,
                )

                pipeline.stream_condition.notify_all()

    def _infer_frame(
        self,
        frame,
        *,
        now: float,
        last_fire_inference: float,
        general_tracker: CentroidTracker,
        fire_tracker: CentroidTracker,
        camera_id: str = "",
        cached_fire_tracked: list[dict] | None = None,
    ) -> tuple[list[dict], float, bool, str | None]:
        """Run general and optional Fire & Smoke inference independently."""
        height, width = frame.shape[:2]

        general_tracked: list[dict] = []
        fire_tracked: list[dict] = []
        general_ok = False
        fire_ok = False
        general_error: str | None = None
        general_ms: float | None = None
        fire_ms: float | None = None

        with self._model_swap_lock:
            detector = self._detector
            fire_detector = self._fire_detector
            general_expected = self._general_enabled
            fs_override = self._fire_smoke_enabled_override

        if detector is not None and detector.is_loaded:
            t0 = monotonic()
            try:
                predicted = detector.predict(frame)
                general_ms = (monotonic() - t0) * 1000.0
                general_normalized: list[dict] = []
                for detection in predicted:
                    box = detection.bbox.to_dict()
                    general_normalized.append(
                        {
                            "class_id": detection.class_id,
                            "class_name": detection.class_name,
                            "confidence": detection.confidence,
                            "source_model": "general",
                            "bbox": {
                                "x1": box["x1"] / max(1, width),
                                "y1": box["y1"] / max(1, height),
                                "x2": box["x2"] / max(1, width),
                                "y2": box["y2"] / max(1, height),
                            },
                        }
                    )
                general_tracked = general_tracker.update(
                    general_normalized,
                    now=now,
                )
                general_ok = True
            except Exception as exc:
                general_ms = (monotonic() - t0) * 1000.0
                general_error = f"Inference failed: {exc}"
                logger.exception(
                    "General YOLO inference failed for camera %s",
                    camera_id,
                )
        elif general_expected:
            general_error = "YOLO model was unloaded"

        fs_allowed = settings.fire_smoke_enabled if fs_override is None else fs_override
        # In Fire & Smoke-only mode (no general detector), run at frame_interval so every tick executes
        fire_interval = (
            max(0.1, settings.frame_interval)
            if (detector is None and fire_detector is not None)
            else max(0.1, settings.fire_smoke_interval)
        )
        if (
            fs_allowed
            and fire_detector is not None
            and fire_detector.is_loaded
        ):
            if last_fire_inference == 0.0 or now - last_fire_inference >= fire_interval:
                t1 = monotonic()
                try:
                    fire_normalized = fire_detector.predict_frame(frame)
                    fire_ms = (monotonic() - t1) * 1000.0
                    fire_tracked = fire_tracker.update(
                        fire_normalized,
                        now=now,
                    )
                    last_fire_inference = now
                    fire_ok = True
                except Exception:
                    fire_ms = (monotonic() - t1) * 1000.0
                    last_fire_inference = now
                    logger.exception(
                        "Fire & Smoke inference failed for camera %s",
                        camera_id,
                    )
            elif cached_fire_tracked is not None:
                # Hold latest tracked hazard boxes between 2.0s fire/smoke intervals so live overlays never blink
                fire_tracked = list(cached_fire_tracked)
                fire_ok = True

        if general_ms is not None or fire_ms is not None:
            logger.debug(
                "Inference timings camera=%s general_ms=%s fire_smoke_ms=%s",
                camera_id,
                f"{general_ms:.1f}" if general_ms is not None else "skipped",
                f"{fire_ms:.1f}" if fire_ms is not None else "skipped",
            )

        merged = general_tracked + fire_tracked
        return merged, last_fire_inference, (general_ok or fire_ok), general_error

    def _consume(self, pipeline: CameraPipeline) -> None:
        """Consume captured frames and run YOLO inference."""

        last_inference = 0.0
        last_fire_inference = 0.0
        latest_fire_tracked: list[dict] = []
        last_db_update = 0.0

        general_tracker = CentroidTracker(id_prefix="t")
        fire_tracker = CentroidTracker(id_prefix="fs")
        interval = max(0.1, settings.frame_interval)

        pre_count = max(
            1,
            math.ceil(settings.pre_event_seconds / interval),
        )

        frame_buffer = deque(maxlen=pre_count)

        pending = []
        pending_event_ids: list[str] = []
        pending_deadline = 0.0

        while not pipeline.stop.is_set():
            try:
                frame = pipeline.frame_queue.get(
                    timeout=0.25
                )

            except Empty:
                if not pipeline.worker.is_running:
                    pipeline.status = "offline"
                    pipeline.last_error = str(
                        pipeline.worker.last_error
                        or "Capture worker stopped"
                    )

                    self._update_camera_status(
                        pipeline,
                        "offline",
                        pipeline.last_error,
                    )

                    break

                continue

            now = monotonic()

            if now - last_inference < interval:
                continue

            detector = self._detector
            fire_detector = self._fire_detector

            if (detector is None or not detector.is_loaded) and (
                fire_detector is None or not fire_detector.is_loaded
            ):
                pipeline.status = "error"
                pipeline.last_error = "YOLO model was unloaded"
                continue

            try:
                height, width = frame.shape[:2]

                normalized, last_fire_inference, any_ok, general_error = (
                    self._infer_frame(
                        frame,
                        now=now,
                        last_fire_inference=last_fire_inference,
                        general_tracker=general_tracker,
                        fire_tracker=fire_tracker,
                        camera_id=pipeline.camera_id,
                        cached_fire_tracked=latest_fire_tracked,
                    )
                )
                latest_fire_tracked = [
                    d for d in normalized if d.get("source_model") == "fire_smoke"
                ]

                if not any_ok:
                    pipeline.status = "error"
                    pipeline.last_error = general_error or "Inference failed"
                    self._update_camera_status(
                        pipeline,
                        "error",
                        pipeline.last_error,
                    )
                    last_inference = now
                    continue

                pipeline.status = "online"
                pipeline.last_error = general_error

                if now - last_db_update > 5:
                    self._update_camera_status(
                        pipeline,
                        "online",
                        None,
                    )

                    last_db_update = now

                frame_buffer.append(frame.copy())

                timestamp = datetime.now(timezone.utc)

                # Publish actual inference results, including empty detection
                # lists. An empty list means YOLO processed the frame and
                # found no objects above the configured confidence threshold.
                self._publish_detection_update(
                    pipeline,
                    normalized,
                    width,
                    height,
                    timestamp,
                )

                with pipeline.stream_condition:
                    preview_requested = (
                        pipeline.stream_subscribers > 0
                    )

                annotated = None

                if preview_requested and normalized:
                    annotated = self._draw_detections(
                        frame,
                        normalized,
                    )

                elif preview_requested:
                    annotated = frame.copy()

                # Publish the most recent annotated frame if a browser
                # currently has this camera's preview open.
                if preview_requested and annotated is not None:
                    self._publish_preview(
                        pipeline,
                        annotated,
                    )

                triggers = self._engine.evaluate(
                    pipeline.camera_id,
                    normalized,
                    self._rules,
                    [
                        zone
                        for zone in self._zones
                        if zone.get("camera_id") == pipeline.camera_id
                    ],
                )

                if triggers:
                    import cv2

                    if annotated is None:
                        annotated = self._draw_detections(
                            frame,
                            normalized,
                        )

                    snapshot_dir = settings.storage_dir / "snapshots"
                    snapshot_dir.mkdir(
                        parents=True,
                        exist_ok=True,
                    )

                    snapshot = (
                        snapshot_dir
                        / (
                            f"{timestamp.strftime('%Y%m%dT%H%M%S')}_"
                            f"{pipeline.camera_id[:8]}.jpg"
                        )
                    )

                    cv2.imwrite(
                        str(snapshot),
                        annotated,
                    )

                    created_ids: list[str] = []
                    for trigger in triggers:
                        matched_det = next(
                            (
                                d
                                for d in normalized
                                if (
                                    trigger.tracking_id is not None
                                    and d.get("tracking_id") == trigger.tracking_id
                                )
                                or str(d.get("class_name", "")).lower()
                                == trigger.object_class.lower()
                            ),
                            None,
                        )
                        source_model = (
                            matched_det.get("source_model", "general")
                            if matched_det
                            else "general"
                        )
                        active_model_path = (
                            fire_detector.model_path
                            if source_model == "fire_smoke" and fire_detector is not None
                            else detector.model_path
                            if detector is not None
                            else None
                        )

                        with SessionLocal() as db:
                            incident = Incident(
                                camera_id=pipeline.camera_id,
                                rule_id=trigger.rule_id,
                                object_class=trigger.object_class,
                                confidence=trigger.confidence,
                                severity=trigger.severity,
                                title=trigger.rule_name,
                                explanation=trigger.explanation,
                                snapshot_path=str(snapshot),
                                metadata_json={
                                    "tracking_id": trigger.tracking_id,
                                    "source_model": source_model,
                                    "model_path": active_model_path,
                                    "detections": normalized,
                                },
                            )

                            db.add(incident)
                            db.commit()
                            db.refresh(incident)
                            created_ids.append(incident.id)

                            if self._event_callback:
                                try:
                                    self._event_callback(
                                        {
                                            "type": "event.created",
                                            "event_id": incident.id,
                                            "camera_id": pipeline.camera_id,
                                            "title": incident.title,
                                            "severity": incident.severity,
                                            "occurred_at": (
                                                incident.occurred_at.isoformat()
                                            ),
                                        }
                                    )

                                except Exception:
                                    logger.exception(
                                        "Could not broadcast monitoring event"
                                    )

                    if not pending:
                        pending = list(frame_buffer)
                    pending_event_ids.extend(created_ids)
                    pending_deadline = (
                        now + settings.post_event_seconds
                    )

                if pending:
                    pending.append(frame.copy())

                    if now >= pending_deadline:
                        self._save_clip(
                            pipeline,
                            pending,
                            timestamp,
                            event_ids=pending_event_ids,
                        )

                        pending = []
                        pending_event_ids = []

                last_inference = now

            except Exception as exc:
                pipeline.status = "error"
                pipeline.last_error = (
                    f"Inference failed: {exc}"
                )

                logger.exception(
                    "Inference failed for camera %s",
                    pipeline.camera_id,
                )

                self._update_camera_status(
                    pipeline,
                    "error",
                    pipeline.last_error,
                )

        pipeline.stop.set()

        with pipeline.stream_condition:
            pipeline.stream_condition.notify_all()

    def _save_clip(
        self,
        pipeline: CameraPipeline,
        frames,
        timestamp: datetime,
        *,
        event_ids: list[str] | None = None,
    ) -> None:
        try:
            import cv2

            if not frames:
                return

            height, width = frames[0].shape[:2]

            recordings_dir = (
                settings.storage_dir / "recordings"
            )

            recordings_dir.mkdir(
                parents=True,
                exist_ok=True,
            )

            path = (
                recordings_dir
                / (
                    f"{timestamp.strftime('%Y%m%dT%H%M%S')}_"
                    f"{pipeline.camera_id[:8]}.mp4"
                )
            )

            writer = cv2.VideoWriter(
                str(path),
                cv2.VideoWriter_fourcc(*"mp4v"),
                max(
                    1.0,
                    1 / max(0.1, settings.frame_interval),
                ),
                (width, height),
            )

            if not writer.isOpened():
                return

            try:
                for frame in frames:
                    writer.write(frame)

            finally:
                writer.release()

            with SessionLocal() as db:
                if event_ids:
                    incidents = list(
                        db.scalars(
                            select(Incident).where(
                                Incident.id.in_(event_ids)
                            )
                        )
                    )
                    for item in incidents:
                        item.clip_path = str(path)
                    if incidents:
                        db.commit()
                else:
                    latest = db.scalar(
                        select(Incident)
                        .where(
                            Incident.camera_id == pipeline.camera_id
                        )
                        .order_by(
                            Incident.occurred_at.desc()
                        )
                        .limit(1)
                    )

                    if latest:
                        latest.clip_path = str(path)
                        db.commit()

        except Exception:
            logger.exception(
                "Failed saving event clip for %s",
                pipeline.camera_id,
            )

    @staticmethod
    def _update_camera_status(
        pipeline: CameraPipeline,
        status: str,
        error: str | None,
    ) -> None:
        try:
            with SessionLocal() as db:
                camera = db.get(
                    Camera,
                    pipeline.camera_id,
                )

                if camera:
                    camera.status = status
                    camera.last_error = error

                    if status == "online":
                        camera.last_connected_at = (
                            datetime.now(timezone.utc)
                        )

                    db.commit()

        except Exception:
            logger.exception(
                "Could not update camera status"
            )

    def stop(self) -> dict:
        with self._lock:
            if not self._running and not self._pipelines:
                return {
                    "running": False,
                    "active_cameras": [],
                }

            pipelines = list(
                self._pipelines.values()
            )

            for pipeline in pipelines:
                pipeline.stop.set()

                with pipeline.stream_condition:
                    pipeline.stream_condition.notify_all()

            self._pool.stop_all(wait=False)

            for pipeline in pipelines:
                if pipeline.thread:
                    pipeline.thread.join(timeout=1)

            self._pipelines.clear()
            self._running = False
            self._loaded_models_info = []
            self._selected_model_ids = []
            self._general_enabled = True
            self._fire_smoke_enabled_override = None

            if self._detector:
                self._detector.unload()
                self._detector = None

            if self._fire_detector:
                self._fire_detector.unload()
                self._fire_detector = None

            return self.status()

    def shutdown(self) -> None:
        self.stop()

        self._pool.shutdown(
            wait=False,
            timeout=1,
        )


monitoring_service = MonitoringService()