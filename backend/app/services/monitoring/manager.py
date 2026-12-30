"""Camera monitoring, YOLO inference, detection broadcasting, and MJPEG streaming."""

from __future__ import annotations

from collections import deque
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from queue import Queue, Empty, Full
from threading import Condition, Event, Thread, RLock
from time import monotonic, monotonic_ns
from typing import Callable, Iterator
from uuid import uuid4
import logging
import math

from sqlalchemy import select

from app.services.cameras.source_policy import SourcePolicyError, runtime_address
from app.core.ai_containment import (
    build_ai_containment_summary,
    resolve_effective_make_model_enabled,
)
from app.core.config import settings
from app.services.connectivity.security import (
    redact_secrets,
    resolve_camera_credentials,
)
from app.database.models import (
    Camera,
    Event as Incident,
    ModelConfig,
    MonitoringRule,
    Zone,
)
from app.database.session import SessionLocal
from app.services.ai.detector_health import (
    CAMERA_STATUS_SAFETY_DEGRADED,
    FIRE_SMOKE_OFFLINE_BANNER,
    STATE_ACTIVE,
    STATE_DEGRADED,
    STATE_DISABLED,
    STATE_FAILED,
    CameraDetectorHealthTracker,
    build_model_card,
)
from app.services.ai.fire_smoke import FireSmokeDetector
from app.services.ai.yolo import YOLODetectionModel
from app.services.cameras.source import OpenCVCameraSource
from app.services.cameras.worker import CameraWorker, CameraWorkerPool
from app.services.monitoring.tracking import CentroidTracker
from app.services.observations.service import (
    EvidenceType,
    ingest_live_monitoring_trigger_observations,
    register_evidence_asset,
)
from app.services.rules.engine import RuleEngine


logger = logging.getLogger(__name__)

EventCallback = Callable[[dict], None]


@dataclass
class CameraPipeline:
    camera_id: str
    camera_name: str
    source: OpenCVCameraSource
    worker: CameraWorker
    camera_inventory_id: str | None = None

    frame_queue: Queue = field(
        default_factory=lambda: Queue(maxsize=1)
    )

    stop: Event = field(default_factory=Event)
    thread: Thread | None = None

    status: str = "connecting"
    last_error: str | None = None
    extra_secrets: tuple[str | None, str | None] = (None, None)
    detector_health: CameraDetectorHealthTracker = field(
        default_factory=CameraDetectorHealthTracker
    )

    # Preview state is bounded to one latest encoded frame per camera.
    stream_condition: Condition = field(
        default_factory=Condition
    )

    latest_jpeg: bytes | None = None
    frame_sequence: int = 0
    stream_subscribers: int = 0

    # Optional untouched original (raw) live preview buffer — encoded ONLY when raw subscribers exist
    latest_raw_jpeg: bytes | None = None
    raw_frame_sequence: int = 0
    raw_stream_subscribers: int = 0

    # Role-masked (plate-blurred & label-masked) live preview buffer for viewers lacking vehicles.read_full
    latest_masked_jpeg: bytes | None = None
    masked_frame_sequence: int = 0
    masked_stream_subscribers: int = 0

    # Bounded rolling history of recent live detection frames for Contextual Video Overlay warm-start
    recent_detection_frames: deque = field(
        default_factory=lambda: deque(maxlen=60)
    )


class MonitoringService:
    """Owns camera capture, inference, event evaluation, and live previews."""

    def __init__(
        self,
        max_cameras: int = 4,
        event_callback: EventCallback | None = None,
    ):
        self._lock = RLock()
        self._max_cameras = max_cameras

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
        self._general_model_cfg: dict | None = None
        self._fire_model_cfg: dict | None = None
        self._fire_load_error: str | None = None
        self._fire_expected: bool = False
        self._session_id: str = ""

        self._engine = RuleEngine()
        self._started_at: datetime | None = None
        self._event_callback = event_callback

        self._running = False
        self._rules: list[dict] = []
        self._zones: list[dict] = []
        self._vehicle_intelligence_cfg: dict = {
            "enabled": settings.vehicle_intelligence_enabled,
            "anpr_enabled": settings.vehicle_anpr_enabled,
            "ocr_model": settings.vehicle_ocr_model,
            "attributes_enabled": settings.vehicle_attributes_enabled,
            "make_model_enabled": resolve_effective_make_model_enabled(settings.vehicle_make_model_enabled),
        }
        # Runtime-configurable inference & recording settings (updated from AppSetting via PUT /api/settings)
        self._runtime_inference_cfg: dict = {
            "confidence_threshold": float(settings.confidence_threshold),
            "frame_interval": float(settings.frame_interval),
            "fire_smoke_enabled": bool(settings.fire_smoke_enabled),
            "fire_smoke_interval": float(settings.fire_smoke_interval),
        }
        self._runtime_recording_cfg: dict = {
            "pre_event_seconds": int(settings.pre_event_seconds),
            "post_event_seconds": int(settings.post_event_seconds),
        }

    def apply_runtime_settings(
        self,
        *,
        inference=None,
        recording=None,
    ) -> None:
        """Apply persisted AppSetting inference/recording settings into live monitoring."""
        with self._lock:
            if inference is not None:
                self._runtime_inference_cfg = {
                    "confidence_threshold": float(inference.confidence_threshold),
                    "frame_interval": max(0.1, float(inference.frame_interval)),
                    "fire_smoke_enabled": bool(inference.fire_smoke_enabled),
                    "fire_smoke_interval": max(0.2, float(inference.fire_smoke_interval)),
                }
            if recording is not None:
                self._runtime_recording_cfg = {
                    "pre_event_seconds": max(1, int(recording.pre_event_seconds)),
                    "post_event_seconds": max(1, int(recording.post_event_seconds)),
                }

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

            active_cam_rows = []
            any_fs_failed = bool(self._fire_load_error)
            any_gen_failed = False
            any_veh_degraded = False
            degraded_safety_cameras: list[str] = []
            for pipeline in self._pipelines.values():
                d_states = pipeline.detector_health.snapshot_states()
                fs_st = (d_states.get("fire_smoke") or {}).get("state")
                gen_st = (d_states.get("general") or {}).get("state")
                veh_st = (d_states.get("vehicle_pipeline") or {}).get("state")
                if fs_st in (STATE_FAILED, STATE_DEGRADED) or pipeline.status == CAMERA_STATUS_SAFETY_DEGRADED:
                    any_fs_failed = True
                    degraded_safety_cameras.append(pipeline.camera_name)
                if gen_st in (STATE_FAILED, STATE_DEGRADED):
                    any_gen_failed = True
                if veh_st in (STATE_FAILED, STATE_DEGRADED):
                    any_veh_degraded = True
                active_cam_rows.append(
                    {
                        "id": pipeline.camera_id,
                        "name": pipeline.camera_name,
                        "status": pipeline.status,
                        "last_error": pipeline.last_error,
                        "detector_states": d_states,
                        "telemetry": pipeline.detector_health.snapshot_telemetry(),
                    }
                )

            fs_service_state = (
                STATE_FAILED
                if any_fs_failed
                else (STATE_ACTIVE if fs_ready else STATE_DISABLED)
            )
            gen_service_state = (
                STATE_DEGRADED
                if any_gen_failed
                else (STATE_ACTIVE if gen_ready else STATE_DISABLED)
            )
            veh_service_state = (
                STATE_DEGRADED
                if any_veh_degraded
                else (
                    STATE_ACTIVE
                    if self._vehicle_intelligence_cfg.get("enabled")
                    else STATE_DISABLED
                )
            )
            model_cards: list[dict] = []
            if self._general_model_cfg is not None:
                model_cards.append(
                    build_model_card(
                        self._general_model_cfg,
                        role="general",
                        health_state=gen_service_state,
                    )
                )
            if self._fire_model_cfg is not None or self._fire_load_error:
                model_cards.append(
                    build_model_card(
                        self._fire_model_cfg,
                        role="fire_smoke",
                        health_state=fs_service_state,
                        load_error=self._fire_load_error,
                    )
                )

            degraded_banner = None
            if any_fs_failed:
                detail = f" ({self._fire_load_error})" if self._fire_load_error else ""
                degraded_banner = f"{FIRE_SMOKE_OFFLINE_BANNER}{detail}"

            return {
                "running": self._running,
                "model_ready": gen_ready,
                "fire_smoke_model_ready": fs_ready,
                "any_model_ready": gen_ready or fs_ready,
                "detection_mode": det_mode,
                "active_models": list(self._loaded_models_info),
                "selected_model_ids": list(self._selected_model_ids),
                "vehicle_intelligence": {
                    **self._vehicle_intelligence_cfg,
                    "make_model_enabled": resolve_effective_make_model_enabled(
                        self._vehicle_intelligence_cfg.get("make_model_enabled")
                    ),
                },
                "ai_provenance": build_ai_containment_summary(),
                "detector_health": {
                    "general": gen_service_state,
                    "fire_smoke": fs_service_state,
                    "vehicle_pipeline": veh_service_state,
                    "fire_smoke_load_error": self._fire_load_error,
                    "safety_detector_degraded": any_fs_failed,
                    "degraded_safety_cameras": degraded_safety_cameras,
                    "degraded_banner": degraded_banner,
                    "model_cards": model_cards,
                },
                "active_cameras": active_cam_rows,
                "started_at": (
                    self._started_at.isoformat()
                    if self._started_at
                    else None
                ),
            }

    def configure_vehicle_intelligence(
        self,
        *,
        enabled: bool | None = None,
        anpr_enabled: bool | None = None,
        ocr_model: str | None = None,
        attributes_enabled: bool | None = None,
        make_model_enabled: bool | None = None,
    ) -> dict:
        """Hot-toggle Vehicle Intelligence & ANPR stages for live camera streams."""
        with self._lock:
            if enabled is not None:
                self._vehicle_intelligence_cfg["enabled"] = bool(enabled)
            if anpr_enabled is not None:
                self._vehicle_intelligence_cfg["anpr_enabled"] = bool(anpr_enabled)
            if ocr_model in {"cct-s-v2-global-model", "cct-xs-v2-global-model"}:
                self._vehicle_intelligence_cfg["ocr_model"] = ocr_model
            if attributes_enabled is not None:
                self._vehicle_intelligence_cfg["attributes_enabled"] = bool(attributes_enabled)
            if make_model_enabled is not None:
                self._vehicle_intelligence_cfg["make_model_enabled"] = resolve_effective_make_model_enabled(
                    make_model_enabled
                )
            return self.status()

    def set_event_callback(self, callback: EventCallback | None) -> None:
        """Thread-safely register or clear the live WebSocket broadcast callback."""
        with self._lock:
            self._event_callback = callback

    def has_pipeline(self, camera_id: str) -> bool:
        """Return whether a camera currently has an active pipeline."""

        with self._lock:
            pipeline = self._pipelines.get(str(camera_id))

            return bool(
                pipeline and not pipeline.stop.is_set()
            )

    @staticmethod
    def _source(
        camera: Camera,
        db=None,
    ) -> tuple[OpenCVCameraSource, tuple[str | None, str | None]]:
        extra_secrets: tuple[str | None, str | None] = (None, None)
        if camera.source_type == "webcam":
            try:
                address: str | int = int(camera.source_uri)
            except ValueError as exc:
                raise ValueError(
                    "webcam source_uri must be a device index"
                ) from exc

        elif camera.source_type == "video":
            # SEC-004: confine to approved media roots at open time (also protects pre-existing rows).
            try:
                address = runtime_address("video", camera.source_uri)
            except SourcePolicyError as exc:
                raise ValueError(str(exc)) from exc

        else:
            address = camera.source_uri
            resolved_user, resolved_pwd = resolve_camera_credentials(db, camera)
            extra_secrets = (resolved_user, resolved_pwd)

            if resolved_user or resolved_pwd:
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
                    resolved_user or "",
                    safe="",
                )

                encoded_password = quote(
                    resolved_pwd or "",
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

            # SEC-004: validate (fail closed on unresolved names) and pin the dial address.
            try:
                address = runtime_address(camera.source_type, camera.source_uri, address)
            except SourcePolicyError as exc:
                raise ValueError(redact_secrets(str(exc), extra_secrets)) from exc

        return OpenCVCameraSource(address), extra_secrets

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
                if self._runtime_inference_cfg.get("fire_smoke_enabled", settings.fire_smoke_enabled)
                else None
            )
            general_cfg = {
                "id": str(model.id),
                "name": model.name,
                "role": "general",
                "weights_path": model.weights_path,

                "sha256": model.sha256,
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

                    "sha256": fire_model.sha256,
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

                        "sha256": row.sha256,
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

                        "sha256": row.sha256,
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
                expected_sha256=general_cfg.get("sha256"),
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

        fire_load_error: str | None = None
        if fire_model_cfg is not None:
            try:
                f_det = FireSmokeDetector(
                    fire_model_cfg["weights_path"],
                    device=settings.inference_device,
                    confidence_threshold=fire_model_cfg["confidence"],
                    iou_threshold=fire_model_cfg["iou"],
                    image_size=fire_model_cfg["image_size"],
                    expected_sha256=fire_model_cfg.get("sha256"),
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
                fire_load_error = redact_secrets(str(exc))
                logger.exception(
                    "Could not load Fire & Smoke model %s; marking safety detector FAILED (AI-006)",
                    fire_model_cfg["weights_path"],
                )
                fire_detector = None

        self._fire_load_error = fire_load_error
        self._fire_expected = bool(fire_model_cfg is not None)
        gen_enabled = detector is not None
        fs_override: bool | None = (fire_detector is not None or fire_load_error is not None) if explicit_selection else None
        return (
            detector,
            fire_detector,
            gen_enabled,
            fs_override,
            loaded_info,
            chosen_ids,
            general_cfg if detector is not None else None,
            fire_model_cfg if (fire_detector is not None or fire_load_error is not None) else None,
        )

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
                new_det, new_fire_det, gen_en, fs_ov, loaded_info, chosen_ids, gen_cfg, fire_cfg = (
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
                self._general_model_cfg = gen_cfg
                self._fire_model_cfg = fire_cfg

            # Synchronize active camera health trackers on model hot-swap (AI-006)
            for pipeline in list(self._pipelines.values()):
                if self._fire_load_error:
                    should_alert = pipeline.detector_health.record_failure(
                        "fire_smoke",
                        self._fire_load_error,
                    )
                    eff_st, eff_err = pipeline.detector_health.effective_camera_status()
                    pipeline.status = eff_st
                    pipeline.last_error = eff_err
                    if should_alert:
                        self._emit_detector_alert(
                            pipeline,
                            detector_name="fire_smoke",
                            state=STATE_FAILED,
                            error=self._fire_load_error,
                        )
                elif new_fire_det is None:
                    pipeline.detector_health.set_disabled("fire_smoke")
                else:
                    if pipeline.detector_health.record_success("fire_smoke"):
                        self._emit_detector_alert(
                            pipeline,
                            detector_name="fire_smoke",
                            state=STATE_ACTIVE,
                            error=None,
                            recovered=True,
                        )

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

                from app.services.system_settings import (
                    resolve_inference_settings,
                    resolve_recording_settings,
                    resolve_vehicle_intelligence_settings,
                )

                self.apply_runtime_settings(
                    inference=resolve_inference_settings(db),
                    recording=resolve_recording_settings(db),
                )
                vi_db = resolve_vehicle_intelligence_settings(db)
                self._vehicle_intelligence_cfg = {
                    "enabled": vi_db.enabled,
                    "anpr_enabled": vi_db.anpr_enabled,
                    "ocr_model": vi_db.ocr_model,
                    "attributes_enabled": vi_db.attributes_enabled,
                    "make_model_enabled": resolve_effective_make_model_enabled(vi_db.make_model_enabled),
                }

                detector, fire_detector, gen_enabled, fs_override, loaded_info, chosen_ids, gen_cfg, fire_cfg = (
                    self._resolve_and_load_detectors(db, model_ids=effective_model_ids)
                )

            with self._model_swap_lock:
                self._detector = detector
                self._fire_detector = fire_detector
                self._general_enabled = gen_enabled
                self._fire_smoke_enabled_override = fs_override
                self._loaded_models_info = loaded_info
                self._selected_model_ids = chosen_ids
                self._general_model_cfg = gen_cfg
                self._fire_model_cfg = fire_cfg
                self._session_id = str(uuid4())
            self._rules = [
                self._rule_dict(rule)
                for rule in rules
            ]
            self._zones = [
                self._zone_dict(zone)
                for zone in zones
            ]

            if getattr(self._pool, "_closed", False):
                self._pool = CameraWorkerPool(
                    max_workers=self._max_cameras,
                    thread_name_prefix="vimas-camera",
                )

            try:
                for camera in cameras:
                    with SessionLocal() as cred_db:
                        source, cam_secrets = self._source(camera, db=cred_db)
                    pipeline_ref: dict = {}

                    def on_frame(frame, ref=pipeline_ref):
                        pipeline = ref.get("pipe")

                        if pipeline is None:
                            return

                        # DB-005: Capture monotonic_ns and UTC clock at exact frame decode time
                        item = (frame, monotonic_ns(), datetime.now(timezone.utc))
                        try:
                            pipeline.frame_queue.put_nowait(item)

                        except Full:
                            try:
                                pipeline.frame_queue.get_nowait()
                            except Empty:
                                pass

                            try:
                                pipeline.frame_queue.put_nowait(item)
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
                        camera_inventory_id=camera.camera_inventory_id,
                        extra_secrets=cam_secrets,
                        detector_health=CameraDetectorHealthTracker(
                            general_enabled=gen_enabled,
                            fire_smoke_enabled=bool(fire_detector is not None),
                            vehicle_enabled=bool(self._vehicle_intelligence_cfg.get("enabled")),
                            fire_smoke_load_error=self._fire_load_error,
                        ),
                    )
                    if self._fire_load_error:
                        eff_st, eff_err = pipeline.detector_health.effective_camera_status()
                        pipeline.status = eff_st
                        pipeline.last_error = eff_err
                        self._emit_detector_alert(
                            pipeline,
                            detector_name="fire_smoke",
                            state=STATE_FAILED,
                            error=self._fire_load_error,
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
        from app.services.ai.overlay import resolve_detection_style

        style = resolve_detection_style(
            str(detection.get("class_name", "Object")),
            str(detection.get("source_model") or "") or None,
        )
        return style.accent_bgr, style.text_bgr, style.display_label

    @classmethod
    def _draw_detections(cls, frame, detections: list[dict], *, mask_plates: bool = False):
        """Draw professional VIMAS tactical bounding boxes and glass pills onto a frame."""
        from app.services.ai.overlay import draw_professional_detections

        return draw_professional_detections(frame, detections, mask_plates=mask_plates)

    def _publish_detection_update(
        self,
        pipeline: CameraPipeline,
        detections: list[dict],
        width: int,
        height: int,
        timestamp: datetime,
    ) -> None:
        """Send structured detection metadata to connected clients."""

        message = {
            "type": "detection.update",
            "camera_id": pipeline.camera_id,
            "camera_name": pipeline.camera_name,
            "detections": detections,
            "frame_width": width,
            "frame_height": height,
            "timestamp": timestamp.isoformat(),
        }
        pipeline.recent_detection_frames.append(message)

        callback = self._event_callback

        if callback is None:
            return

        try:
            callback(message)

        except Exception:
            logger.exception(
                "Could not broadcast detection update for camera %s",
                pipeline.camera_id,
            )

    def _emit_detector_alert(
        self,
        pipeline: CameraPipeline,
        *,
        detector_name: str,
        state: str,
        error: str | None,
        recovered: bool = False,
    ) -> None:
        """Broadcast high-priority detector failure or recovery alert over WebSocket (AI-006)."""
        callback = self._event_callback
        if callback is None:
            return
        safe_err = redact_secrets(error, pipeline.extra_secrets) if error else None
        is_safety = detector_name == "fire_smoke"
        payload = {
            "type": "system.detector_recovered" if recovered else "system.detector_failure",
            "severity": "info" if recovered else ("critical" if is_safety else "warning"),
            "detector": detector_name,
            "state": state,
            "camera_id": pipeline.camera_id,
            "camera_name": pipeline.camera_name,
            "camera_status": pipeline.status,
            "error": safe_err,
            "banner": (
                f"{FIRE_SMOKE_OFFLINE_BANNER}{f' ({safe_err})' if safe_err else ''}"
                if (is_safety and not recovered)
                else None
            ),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        try:
            callback(payload)
        except Exception:
            logger.exception(
                "Could not broadcast detector health alert (%s) for camera %s",
                detector_name,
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

    def _publish_raw_preview(
        self,
        pipeline: CameraPipeline,
        raw_frame,
    ) -> None:
        """Encode untouched raw camera frames ONLY while a browser is viewing Original/Dual live mode."""
        with pipeline.stream_condition:
            if pipeline.raw_stream_subscribers <= 0:
                return

        try:
            import cv2

            success, encoded = cv2.imencode(
                ".jpg",
                raw_frame,
                [cv2.IMWRITE_JPEG_QUALITY, 78],
            )
            if not success:
                return

            jpeg = encoded.tobytes()
            with pipeline.stream_condition:
                if pipeline.stop.is_set() or pipeline.raw_stream_subscribers <= 0:
                    return
                pipeline.latest_raw_jpeg = jpeg
                pipeline.raw_frame_sequence += 1
                pipeline.stream_condition.notify_all()
        except Exception:
            logger.exception(
                "Could not encode raw live frame for camera %s",
                pipeline.camera_id,
            )

    def _publish_masked_preview(
        self,
        pipeline: CameraPipeline,
        masked_frame,
    ) -> None:
        """Encode plate-blurred & text-masked frames ONLY while viewer subscribers exist (PRV-001)."""
        with pipeline.stream_condition:
            if pipeline.masked_stream_subscribers <= 0:
                return

        try:
            import cv2

            success, encoded = cv2.imencode(
                ".jpg",
                masked_frame,
                [cv2.IMWRITE_JPEG_QUALITY, 78],
            )
            if not success:
                return

            jpeg = encoded.tobytes()
            with pipeline.stream_condition:
                if pipeline.stop.is_set() or pipeline.masked_stream_subscribers <= 0:
                    return
                pipeline.latest_masked_jpeg = jpeg
                pipeline.masked_frame_sequence += 1
                pipeline.stream_condition.notify_all()
        except Exception:
            logger.exception(
                "Could not encode masked live frame for camera %s",
                pipeline.camera_id,
            )

    def get_recent_camera_frames(self, camera_id: str) -> tuple[str, list[dict]]:
        """Return camera name and recent live detection payloads from an active pipeline."""
        with self._lock:
            pipeline = self._pipelines.get(str(camera_id))
        if pipeline is None:
            return ("", [])
        return (pipeline.camera_name, list(pipeline.recent_detection_frames))

    def disconnect_user_streams(self, user_id: str, *, reason: str = "revoked") -> int:
        from app.services.live_revocation import live_connection_registry

        return live_connection_registry.disconnect_user_streams(user_id, reason=reason)

    def disconnect_session_streams(self, session_id: str, *, reason: str = "logout") -> int:
        from app.services.live_revocation import live_connection_registry

        return live_connection_registry.disconnect_session_streams(session_id, reason=reason)

    def mjpeg_stream(
        self,
        camera_id: str,
        *,
        raw: bool = False,
        mask_plates: bool = False,
        user_id: str | None = None,
        session_id: str | None = None,
        token_version: int | None = None,
        session_factory=None,
    ) -> Iterator[bytes]:
        """
        Yield multipart JPEG frames for one active camera (AI-annotated, plate-masked, or raw).

        When ``mask_plates=True`` (for users lacking ``vehicles.read_full``), ALWAYS serves the
        plate-blurred & label-masked stream even if ``raw=True`` was requested (VIMAS-AUD-PRV-001).
        Enforces immediate cancellation on user/session revocation plus periodic DB heartbeat
        revalidation (VIMAS-AUD-SEC-011).
        """
        from app.services.auth_sessions import is_live_principal_active
        from app.services.live_revocation import live_connection_registry

        with self._lock:
            pipeline = self._pipelines.get(str(camera_id))

        if pipeline is None or pipeline.stop.is_set():
            return

        stream_handle = live_connection_registry.register_stream(
            user_id=user_id,
            session_id=session_id,
            wake_condition=pipeline.stream_condition,
        )

        effective_raw = bool(raw) and not bool(mask_plates)
        with pipeline.stream_condition:
            if mask_plates:
                pipeline.masked_stream_subscribers += 1
            elif effective_raw:
                pipeline.raw_stream_subscribers += 1
            else:
                pipeline.stream_subscribers += 1

        last_sequence = 0
        last_check = monotonic()

        try:
            while not pipeline.stop.is_set() and not stream_handle.is_cancelled:
                heartbeat = max(0.05, float(settings.live_session_heartbeat_seconds))
                wait_slice = min(10.0, heartbeat)
                with pipeline.stream_condition:
                    pipeline.stream_condition.wait_for(
                        lambda: (
                            (
                                pipeline.masked_frame_sequence > last_sequence
                                if mask_plates
                                else (
                                    pipeline.raw_frame_sequence > last_sequence
                                    if effective_raw
                                    else pipeline.frame_sequence > last_sequence
                                )
                            )
                            or pipeline.stop.is_set()
                            or stream_handle.is_cancelled
                        ),
                        timeout=wait_slice,
                    )

                    if mask_plates:
                        sequence = pipeline.masked_frame_sequence
                        jpeg = pipeline.latest_masked_jpeg
                    elif effective_raw:
                        sequence = pipeline.raw_frame_sequence
                        jpeg = pipeline.latest_raw_jpeg
                    else:
                        sequence = pipeline.frame_sequence
                        jpeg = pipeline.latest_jpeg

                if pipeline.stop.is_set() or stream_handle.is_cancelled:
                    break

                if user_id and token_version is not None and session_factory is not None:
                    now_m = monotonic()
                    if (now_m - last_check) >= heartbeat:
                        last_check = now_m
                        with session_factory() as check_db:
                            if not is_live_principal_active(
                                check_db,
                                user_id=user_id,
                                session_id=session_id,
                                token_version=token_version,
                            ):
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
            live_connection_registry.unregister_stream(stream_handle)
            with pipeline.stream_condition:
                if mask_plates:
                    pipeline.masked_stream_subscribers = max(
                        0,
                        pipeline.masked_stream_subscribers - 1,
                    )
                elif effective_raw:
                    pipeline.raw_stream_subscribers = max(
                        0,
                        pipeline.raw_stream_subscribers - 1,
                    )
                else:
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
        pipeline: CameraPipeline | None = None,
    ) -> tuple[list[dict], float, bool, str | None]:
        """Run general and optional Fire & Smoke inference with explicit per-detector health (AI-006)."""
        height, width = frame.shape[:2]

        general_tracked: list[dict] = []
        fire_tracked: list[dict] = []
        general_ok = False
        fire_ok = False
        general_error: str | None = None
        general_ms: float | None = None
        fire_ms: float | None = None
        health = pipeline.detector_health if pipeline is not None else None

        with self._model_swap_lock:
            detector = self._detector
            fire_detector = self._fire_detector
            general_expected = self._general_enabled
            fs_override = self._fire_smoke_enabled_override
            fire_load_error = self._fire_load_error

        if detector is not None and detector.is_loaded:
            t0 = monotonic()
            try:
                predicted = detector.predict(frame)
                general_ms = (monotonic() - t0) * 1000.0
                general_normalized: list[dict] = []
                gen_confs: list[float] = []
                for detection in predicted:
                    box = detection.bbox.to_dict()
                    gen_confs.append(float(detection.confidence))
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
                if health is not None:
                    recovered = health.record_success(
                        "general",
                        latency_ms=general_ms,
                        confidences=gen_confs,
                    )
                    if recovered and pipeline is not None:
                        self._emit_detector_alert(
                            pipeline,
                            detector_name="general",
                            state=STATE_ACTIVE,
                            error=None,
                            recovered=True,
                        )
            except Exception as exc:
                general_ms = (monotonic() - t0) * 1000.0
                general_error = f"Inference failed: {redact_secrets(str(exc))}"
                logger.exception(
                    "General YOLO inference failed for camera %s",
                    camera_id,
                )
                if health is not None:
                    should_alert = health.record_failure(
                        "general",
                        general_error,
                        latency_ms=general_ms,
                    )
                    if should_alert and pipeline is not None:
                        self._emit_detector_alert(
                            pipeline,
                            detector_name="general",
                            state=STATE_FAILED,
                            error=general_error,
                        )
        elif general_expected:
            general_error = "YOLO model was unloaded"
            if health is not None:
                health.record_failure("general", general_error)
        elif health is not None:
            health.set_disabled("general")

        fs_allowed = (
            bool(self._runtime_inference_cfg.get("fire_smoke_enabled", settings.fire_smoke_enabled))
            if fs_override is None
            else fs_override
        )
        # In Fire & Smoke-only mode (no general detector), run at frame_interval so every tick executes
        eff_frame_interval = max(
            0.1,
            float(self._runtime_inference_cfg.get("frame_interval", settings.frame_interval)),
        )
        eff_fire_interval = max(
            0.2,
            float(self._runtime_inference_cfg.get("fire_smoke_interval", settings.fire_smoke_interval)),
        )
        fire_interval = (
            eff_frame_interval
            if (detector is None and fire_detector is not None)
            else eff_fire_interval
        )
        if fs_allowed and fire_detector is not None and fire_detector.is_loaded:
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
                    if health is not None:
                        fs_confs = [float(d.get("confidence", 0.0)) for d in fire_normalized]
                        recovered = health.record_success(
                            "fire_smoke",
                            latency_ms=fire_ms,
                            confidences=fs_confs,
                        )
                        if recovered and pipeline is not None:
                            self._emit_detector_alert(
                                pipeline,
                                detector_name="fire_smoke",
                                state=STATE_ACTIVE,
                                error=None,
                                recovered=True,
                            )
                except Exception as exc:
                    fire_ms = (monotonic() - t1) * 1000.0
                    last_fire_inference = now
                    fire_tracked = []
                    fire_err = redact_secrets(str(exc))
                    logger.exception(
                        "Fire & Smoke inference failed for camera %s (AI-006: degrading safety status)",
                        camera_id,
                    )
                    if health is not None:
                        should_alert = health.record_failure(
                            "fire_smoke",
                            fire_err,
                            latency_ms=fire_ms,
                        )
                        if pipeline is not None:
                            eff_st, eff_err = health.effective_camera_status()
                            pipeline.status = eff_st
                            pipeline.last_error = eff_err
                            if should_alert:
                                self._emit_detector_alert(
                                    pipeline,
                                    detector_name="fire_smoke",
                                    state=STATE_FAILED,
                                    error=fire_err,
                                )
            elif cached_fire_tracked is not None:
                # Hold latest tracked hazard boxes ONLY when fire/smoke detector is currently healthy
                fs_slot = health.slots["fire_smoke"] if health is not None else None
                if fs_slot is None or fs_slot.state not in (STATE_FAILED, STATE_DEGRADED):
                    fire_tracked = list(cached_fire_tracked)
                    fire_ok = True
        elif fs_allowed and fire_load_error:
            if health is not None:
                should_alert = health.record_failure("fire_smoke", fire_load_error)
                if pipeline is not None:
                    eff_st, eff_err = health.effective_camera_status()
                    pipeline.status = eff_st
                    pipeline.last_error = eff_err
                    if should_alert:
                        self._emit_detector_alert(
                            pipeline,
                            detector_name="fire_smoke",
                            state=STATE_FAILED,
                            error=fire_load_error,
                        )
        elif health is not None and not fs_allowed:
            health.set_disabled("fire_smoke")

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
        from app.services.vehicles.consensus import TrackVehicleConsensusAccumulator
        from app.services.vehicles.pipeline import enrich_frame_vehicles
        from app.services.vehicles.service import persist_track_vehicle_sighting

        vehicle_acc = TrackVehicleConsensusAccumulator()
        last_vehicle_flush = monotonic()
        interval = max(
            0.1,
            float(self._runtime_inference_cfg.get("frame_interval", settings.frame_interval)),
        )

        pre_count = max(
            1,
            math.ceil(
                int(self._runtime_recording_cfg.get("pre_event_seconds", settings.pre_event_seconds))
                / interval
            ),
        )

        frame_buffer = deque(maxlen=pre_count)

        pending = []
        pending_event_ids: list[str] = []
        pending_deadline = 0.0
        infer_sequence = 0

        while not pipeline.stop.is_set():
            try:
                queued_item = pipeline.frame_queue.get(
                    timeout=0.25
                )

            except Empty:
                if not pipeline.worker.is_running:
                    pipeline.status = "offline"
                    pipeline.last_error = redact_secrets(
                        str(pipeline.worker.last_error or "Capture worker stopped"),
                        pipeline.extra_secrets,
                    )

                    self._update_camera_status(
                        pipeline,
                        "offline",
                        pipeline.last_error,
                    )

                    break

                continue

            if isinstance(queued_item, tuple) and len(queued_item) == 3:
                frame, frame_captured_monotonic_ns, frame_captured_utc = queued_item
                now = frame_captured_monotonic_ns / 1_000_000_000.0
            else:
                frame = queued_item
                frame_captured_monotonic_ns = monotonic_ns()
                frame_captured_utc = datetime.now(timezone.utc)
                now = frame_captured_monotonic_ns / 1_000_000_000.0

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

                prev_status = pipeline.status
                normalized, last_fire_inference, any_ok, general_error = (
                    self._infer_frame(
                        frame,
                        now=now,
                        last_fire_inference=last_fire_inference,
                        general_tracker=general_tracker,
                        fire_tracker=fire_tracker,
                        camera_id=pipeline.camera_id,
                        cached_fire_tracked=latest_fire_tracked,
                        pipeline=pipeline,
                    )
                )
                latest_fire_tracked = [
                    d for d in normalized if d.get("source_model") == "fire_smoke"
                ]

                if not any_ok:
                    eff_st, eff_err = pipeline.detector_health.effective_camera_status()
                    pipeline.status = (
                        CAMERA_STATUS_SAFETY_DEGRADED
                        if eff_st == CAMERA_STATUS_SAFETY_DEGRADED
                        else "error"
                    )
                    pipeline.last_error = eff_err or general_error or "Inference failed"
                    self._update_camera_status(
                        pipeline,
                        pipeline.status,
                        pipeline.last_error,
                    )
                    last_inference = now
                    continue

                frame_buffer.append(frame.copy())
                infer_sequence += 1

                timestamp = frame_captured_utc

                # F11: Run Vehicle Intelligence & ANPR on every sampled live frame with detected vehicles
                with self._lock:
                    vi_cfg_live = dict(self._vehicle_intelligence_cfg)
                if vi_cfg_live.get("enabled") and normalized:
                    t_vi = monotonic()
                    try:
                        vi_res = enrich_frame_vehicles(
                            frame,
                            normalized,
                            accumulator=vehicle_acc,
                            frame_index=infer_sequence,
                            frame_pts_seconds=None,
                            observed_at=timestamp,
                            config=vi_cfg_live,
                        )
                        vi_ms = (monotonic() - t_vi) * 1000.0
                        pipeline.detector_health.record_vehicle_telemetry(
                            abstained_count=int(vi_res.get("abstained_count") or 0),
                            invalid_plate_format_count=int(vi_res.get("invalid_plate_format_count") or 0),
                        )
                        vi_state = str(vi_res.get("vehicle_pipeline_state") or STATE_ACTIVE)
                        if vi_res.get("degraded") or vi_state in (STATE_DEGRADED, STATE_FAILED):
                            err_map = vi_res.get("stage_errors") or {}
                            err_text = "; ".join(f"{k}: {v}" for k, v in err_map.items()) or "Vehicle stage failed"
                            should_alert = pipeline.detector_health.record_failure(
                                "vehicle_pipeline",
                                err_text,
                                degraded_only=(vi_state == STATE_DEGRADED),
                                latency_ms=vi_ms,
                                substage_statuses=vi_res.get("stage_statuses"),
                            )
                            if should_alert:
                                self._emit_detector_alert(
                                    pipeline,
                                    detector_name="vehicle_pipeline",
                                    state=vi_state,
                                    error=err_text,
                                )
                        elif int(vi_res.get("vehicles_processed") or 0) > 0:
                            recovered = pipeline.detector_health.record_success(
                                "vehicle_pipeline",
                                latency_ms=vi_ms,
                                substage_statuses=vi_res.get("stage_statuses"),
                            )
                            if recovered:
                                self._emit_detector_alert(
                                    pipeline,
                                    detector_name="vehicle_pipeline",
                                    state=STATE_ACTIVE,
                                    error=None,
                                    recovered=True,
                                )
                    except Exception as exc:
                        vi_ms = (monotonic() - t_vi) * 1000.0
                        logger.exception(
                            "Live Vehicle Intelligence enrichment failed for camera %s",
                            pipeline.camera_id,
                        )
                        should_alert = pipeline.detector_health.record_failure(
                            "vehicle_pipeline",
                            str(exc),
                            latency_ms=vi_ms,
                        )
                        if should_alert:
                            self._emit_detector_alert(
                                pipeline,
                                detector_name="vehicle_pipeline",
                                state=STATE_FAILED,
                                error=str(exc),
                            )
                elif not vi_cfg_live.get("enabled"):
                    pipeline.detector_health.set_disabled("vehicle_pipeline")

                # AI-006: Compute truthful effective camera status (never mask safety-detector failure as 'online')
                eff_status, eff_error = pipeline.detector_health.effective_camera_status()
                pipeline.status = eff_status
                pipeline.last_error = eff_error or general_error

                if eff_status != prev_status or (now - last_db_update > 5):
                    self._update_camera_status(
                        pipeline,
                        pipeline.status,
                        pipeline.last_error,
                    )
                    last_db_update = now

                # Flush aged vehicle tracks cleanly to VehicleSighting + watchlist F02 events
                if vi_cfg_live.get("enabled") and (now - last_vehicle_flush >= 5.0):
                    last_vehicle_flush = now
                    stale_tracks = vehicle_acc.pop_stale_tracks(now=timestamp, idle_seconds=10.0)
                    if stale_tracks:
                        try:
                            with SessionLocal() as db:
                                cam_row = db.get(Camera, pipeline.camera_id)
                                sess_tag = self._session_id or "live"
                                for cons in stale_tracks:
                                    sighting = persist_track_vehicle_sighting(
                                        db,
                                        cons,
                                        source_scope_key=f"live:{pipeline.camera_id}:{sess_tag}:{cons.local_track_key}:{int(cons.first_seen_at.timestamp())}",
                                        site_id=cam_row.site_id if cam_row else None,
                                        area_id=cam_row.area_id if cam_row else None,
                                        site_zone_id=cam_row.site_zone_id if cam_row else None,
                                        camera_inventory_id=pipeline.camera_inventory_id,
                                        camera_id=pipeline.camera_id,
                                        camera_name=pipeline.camera_name,
                                        timestamp_quality="WALL_CLOCK_LIVE",
                                        commit=False,
                                    )
                                    if sighting.watchlist_entry_id and self._event_callback:
                                        try:
                                            self._event_callback(
                                                {
                                                    "type": "vehicle.watchlist_match",
                                                    "sighting_id": sighting.id,
                                                    "event_id": sighting.event_id,
                                                    "camera_id": pipeline.camera_id,
                                                    "camera_name": pipeline.camera_name,
                                                    "watchlist_category": sighting.watchlist_category,
                                                    "watchlist_label": sighting.watchlist_label,
                                                    "occurred_at": timestamp.isoformat(),
                                                }
                                            )
                                        except Exception:
                                            logger.exception("Could not broadcast watchlist event")
                                db.commit()
                        except Exception:
                            logger.exception(
                                "Could not flush live vehicle sightings for camera %s",
                                pipeline.camera_id,
                            )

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
                    raw_preview_requested = (
                        pipeline.raw_stream_subscribers > 0
                    )
                    masked_preview_requested = (
                        pipeline.masked_stream_subscribers > 0
                    )

                if raw_preview_requested:
                    self._publish_raw_preview(pipeline, frame)

                annotated = None

                if preview_requested and normalized:
                    annotated = self._draw_detections(
                        frame,
                        normalized,
                        mask_plates=False,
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

                # PRV-001: Publish plate-blurred & text-masked stream for viewers lacking vehicles.read_full
                if masked_preview_requested:
                    masked_frame = (
                        self._draw_detections(frame, normalized, mask_plates=True)
                        if normalized
                        else frame.copy()
                    )
                    self._publish_masked_preview(pipeline, masked_frame)

                triggers = self._engine.evaluate(
                    pipeline.camera_id,
                    normalized,
                    self._rules,
                    [
                        zone
                        for zone in self._zones
                        if zone.get("camera_id") == pipeline.camera_id
                    ],
                    at=timestamp,
                    monotonic_s=now,
                )

                f05_derived_events = []
                if pipeline.camera_inventory_id:
                    try:
                        from app.services.analytics.service import (
                            live_spatial_analytics,
                        )

                        with self._model_swap_lock:
                            f05_sess_id = self._session_id or "default"
                            f05_model_id = (
                                self._general_model_cfg.get("id")
                                if self._general_model_cfg
                                else (
                                    self._fire_model_cfg.get("id")
                                    if self._fire_model_cfg
                                    else None
                                )
                            )
                        f05_derived_events = live_spatial_analytics.process_live_frame(
                            None,
                            camera_inventory_id=pipeline.camera_inventory_id,
                            session_id=f05_sess_id,
                            observed_at=timestamp,
                            frame_sequence=infer_sequence,
                            normalized_detections=normalized,
                            model_id=f05_model_id,
                            session_factory=SessionLocal,
                            monotonic_s=now,
                        )
                    except Exception:
                        logger.exception(
                            "F05 spatial analytics evaluation failed for camera %s",
                            pipeline.camera_id,
                        )

                if triggers or f05_derived_events:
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
                            f"{timestamp.microsecond // 1000:03d}_"
                            f"{pipeline.camera_id[:8]}_{uuid4().hex[:8]}.jpg"
                        )
                    )

                    cv2.imwrite(
                        str(snapshot),
                        annotated,
                    )

                    created_ids: list[str] = []
                    with self._model_swap_lock:
                        gen_cfg_snap = dict(self._general_model_cfg) if self._general_model_cfg else None
                        fire_cfg_snap = dict(self._fire_model_cfg) if self._fire_model_cfg else None
                        sess_id = self._session_id or "default"

                    with SessionLocal() as db:
                        cam_row = db.get(Camera, pipeline.camera_id)
                        created_incidents: list[Incident] = []
                        if triggers:
                            if cam_row is not None:
                                created_incidents.extend(
                                    ingest_live_monitoring_trigger_observations(
                                        db,
                                        camera=cam_row,
                                        session_id=sess_id,
                                        frame_sequence=infer_sequence,
                                        frame_width=width,
                                        frame_height=height,
                                        observed_at=timestamp,
                                        normalized_detections=normalized,
                                        general_model_cfg=gen_cfg_snap,
                                        fire_model_cfg=fire_cfg_snap,
                                        triggers=triggers,
                                        snapshot_file=snapshot,
                                    )
                                )
                            else:
                                for trigger in triggers:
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
                                            "detections": normalized,
                                        },
                                    )
                                    db.add(incident)
                                    created_incidents.append(incident)

                        if f05_derived_events:
                            try:
                                from app.services.analytics.service import (
                                    persist_live_analytics_events,
                                )

                                f05_persisted = persist_live_analytics_events(
                                    db,
                                    camera=cam_row,
                                    session_id=sess_id,
                                    frame_sequence=infer_sequence,
                                    frame_width=width,
                                    frame_height=height,
                                    observed_at=timestamp,
                                    normalized_detections=normalized,
                                    general_model_cfg=gen_cfg_snap,
                                    fire_model_cfg=fire_cfg_snap,
                                    derived_events=f05_derived_events,
                                    snapshot_file=snapshot,
                                )
                                created_incidents.extend(f05_persisted)
                            except Exception:
                                logger.exception(
                                    "Could not persist F05 spatial analytics events for camera %s",
                                    pipeline.camera_id,
                                )

                        db.commit()
                        for incident in created_incidents:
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
                                            "occurred_at": incident.occurred_at.isoformat(),
                                        }
                                    )
                                except Exception:
                                    logger.exception("Could not broadcast monitoring event")

                    if not pending:
                        pending = list(frame_buffer)
                    pending_event_ids.extend(created_ids)
                    pending_deadline = (
                        now
                        + int(
                            self._runtime_recording_cfg.get(
                                "post_event_seconds", settings.post_event_seconds
                            )
                        )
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
                pipeline.last_error = redact_secrets(
                    f"Inference failed: {exc}",
                    pipeline.extra_secrets,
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
                    f"{timestamp.microsecond // 1000:03d}_"
                    f"{pipeline.camera_id[:8]}_{uuid4().hex[:8]}.mp4"
                )
            )

            writer = cv2.VideoWriter(
                str(path),
                cv2.VideoWriter_fourcc(*"mp4v"),
                max(
                    1.0,
                    1
                    / max(
                        0.1,
                        float(
                            self._runtime_inference_cfg.get(
                                "frame_interval", settings.frame_interval
                            )
                        ),
                    ),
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
                        if path.is_file():
                            register_evidence_asset(
                                db,
                                asset_type=EvidenceType.EVENT_CLIP.value,
                                file_path=path,
                                display_name=path.name,
                                mime_type="video/mp4",
                                is_original=False,
                                source_id=item.source_id,
                                event_id=item.id,
                                provenance="monitoring_service",
                                idempotency_key=f"evidence:event:{item.id}:clip",
                            )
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
                        if path.is_file():
                            register_evidence_asset(
                                db,
                                asset_type=EvidenceType.EVENT_CLIP.value,
                                file_path=path,
                                display_name=path.name,
                                mime_type="video/mp4",
                                is_original=False,
                                source_id=latest.source_id,
                                event_id=latest.id,
                                provenance="monitoring_service",
                                idempotency_key=f"evidence:event:{latest.id}:clip",
                            )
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
                    camera.last_error = (
                        redact_secrets(error, pipeline.extra_secrets) if error else None
                    )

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
            self._general_model_cfg = None
            self._fire_model_cfg = None
            self._session_id = ""
            self._general_enabled = True
            self._fire_smoke_enabled_override = None

            if self._detector:
                self._detector.unload()
                self._detector = None

            if self._fire_detector:
                self._fire_detector.unload()
                self._fire_detector = None

            try:
                from app.services.analytics.service import live_spatial_analytics

                live_spatial_analytics.clear_all()
            except Exception:
                logger.exception("Could not clear F05 live spatial analytics state")

            return self.status()

    def shutdown(self) -> None:
        self.set_event_callback(None)
        self.stop()

        self._pool.shutdown(
            wait=False,
            timeout=1,
        )


monitoring_service = MonitoringService()