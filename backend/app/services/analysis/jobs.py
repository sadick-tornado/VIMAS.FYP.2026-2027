"""Persistent FIFO Video Analysis Queue, Batch Manager, and Live Preview Coordinator.

Extends the existing VIMAS ``video_analysis_jobs`` persistence architecture with:
  - Canonical job state machine: ``PENDING``, ``VALIDATING``, ``QUEUED``, ``PROCESSING``,
    ``COMPLETED``, ``FAILED``, ``CANCELLED`` (plus backward-compatible legacy lowercase normalization)
  - Batch persistence (``video_analysis_batches``) with live progress aggregation
  - Single-worker sequential FIFO execution (``concurrency = 1`` by default)
  - Queue controls: Start, Pause, Resume, Cancel active/pending, Retry failed/cancelled,
    Remove pending, Clear completed queue items (without deleting source videos or history)
  - Model snapshot immutability per queued job
  - Strictly separated ``proposed_events`` (``MODEL_PROPOSED``) and ``human_review``
    (``HUMAN_VERIFIED`` / ``HUMAN_REVIEWED``)
  - Read-only protection for external Phase 5F dataset videos
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import logging
from pathlib import Path
from threading import Condition, Event, RLock, Thread
import time
from typing import Any
from uuid import uuid4

import cv2
from sqlalchemy import delete, or_, select, update
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.database.models import (
    CaseSourceLink,
    Detection,
    Event as EventRecord,
    EventDetection,
    EventTrack,
    EvidenceAsset,
    IncidentCase,
    ObjectTrack,
    ReviewRecord,
    VehicleSighting,
    VideoAnalysisBatch,
    VideoAnalysisJob,
)
from app.database.session import SessionLocal
from app.services.analysis.dataset_import import is_contained_in_dataset_root
from app.services.analysis.engine import (
    EngineModelSpec,
    EngineRunRequest,
    VideoAnalysisEngine,
)
from app.services.observations.service import (
    ingest_completed_video_analysis_job,
    validate_f01_context,
)

logger = logging.getLogger(__name__)

CANONICAL_ACTIVE_STATES = frozenset(
    {"PENDING", "VALIDATING", "QUEUED", "PROCESSING", "CANCELLING"}
)
CANONICAL_TERMINAL_STATES = frozenset(
    {"COMPLETED", "FAILED", "CANCELLED"}
)
# Include legacy lowercase strings for SQL ``IN (...)`` queries on historical DB rows
DB_ACTIVE_STATE_VALUES = (
    "PENDING",
    "VALIDATING",
    "QUEUED",
    "PROCESSING",
    "CANCELLING",
    "pending",
    "validating",
    "queued",
    "running",
    "processing",
    "cancelling",
)


def normalize_job_status(raw: str | None) -> str:
    """Normalize legacy or mixed-case state strings to canonical uppercase queue states."""
    val = (raw or "QUEUED").strip().upper()
    if val in {"RUNNING", "PROCESSING"}:
        return "PROCESSING"
    if val == "ERROR":
        return "FAILED"
    if val in {
        "PENDING",
        "VALIDATING",
        "QUEUED",
        "CANCELLING",
        "COMPLETED",
        "FAILED",
        "CANCELLED",
    }:
        return val
    return "QUEUED"


def is_active_status(raw: str | None) -> bool:
    return normalize_job_status(raw) in CANONICAL_ACTIVE_STATES


def is_terminal_status(raw: str | None) -> bool:
    return normalize_job_status(raw) in CANONICAL_TERMINAL_STATES


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def parse_datetime(value: str | datetime | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except (TypeError, ValueError):
        return None


def format_datetime(value: datetime | str | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


@dataclass
class AnalysisJob:
    """Runtime and persistent representation of one video analysis job."""

    id: str
    path: str
    model_path: str
    owner_id: str
    source_filename: str

    confidence: float = 0.35
    state: str = "QUEUED"
    progress: float = 0.0
    processed_frames: int = 0
    total_frames: int = 0
    results: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None

    batch_id: str | None = None
    source_type: str = "upload"
    dataset_clip_id: str | None = None
    dataset_source_name: str | None = None
    source_recording_id: str | None = None
    source_group_id: str | None = None
    original_video_path: str | None = None
    effective_processing_path: str | None = None
    original_sha256: str | None = None

    model_id: str | None = None
    model_name: str | None = None
    model_role: str = "general"
    model_format: str = "pt"
    model_sha256: str | None = None
    sampling_fps: float | None = 2.0
    inference_config: dict[str, Any] = field(default_factory=dict)

    queue_position: int | None = None
    analyzed_frames_count: int = 0
    skipped_frames_count: int = 0
    video_duration_s: float | None = None
    source_fps: float | None = None
    resolution_width: int | None = None
    resolution_height: int | None = None
    video_codec: str | None = None
    processing_fps: float | None = None
    output_video_path_str: str | None = None
    results_json_path_str: str | None = None
    detection_summary: dict[str, Any] = field(default_factory=dict)
    proposed_events: dict[str, Any] = field(default_factory=dict)
    human_review: dict[str, Any] = field(default_factory=dict)
    runtime_stats: dict[str, Any] = field(default_factory=dict)
    hidden_from_queue: bool = False

    source_id: str | None = None
    site_id: str | None = None
    area_id: str | None = None
    site_zone_id: str | None = None
    camera_inventory_id: str | None = None
    camera_id: str | None = None
    model_provenance: dict[str, Any] = field(default_factory=dict)
    f02_ingested_at: str | None = None
    f02_ingest_status: str | None = None
    f02_ingest_error: str | None = None
    f05_evaluation_status: str | None = None
    f05_evaluation_error: str | None = None

    cancel: Event = field(default_factory=Event)
    created_at: str = field(default_factory=lambda: utcnow().isoformat())
    started_at: str | None = None
    finished_at: str | None = None

    preview_condition: Condition = field(default_factory=Condition, repr=False, compare=False)
    latest_preview_jpeg: bytes | None = field(default=None, repr=False, compare=False)
    frame_sequence: int = 0
    preview_subscribers: int = 0
    frame_width: int = 0
    frame_height: int = 0
    output_video_error: str | None = None

    @property
    def canonical_status(self) -> str:
        return normalize_job_status(self.state)

    @property
    def status(self) -> str:
        return self.canonical_status


class AnalysisManager:
    """Persistent FIFO video analysis queue manager (default concurrency = 1)."""

    def __init__(
        self,
        workers: int = 1,
        session_factory: Any = None,
    ) -> None:
        if workers < 1:
            raise ValueError("workers must be at least 1")
        self._max_workers = int(workers)
        self._session_factory = session_factory or SessionLocal
        self._jobs: dict[str, AnalysisJob] = {}
        self._queue_order: list[str] = []
        self._active_job_id: str | None = None
        self._paused: bool = False
        self._closed: bool = False

        self._lock = RLock()
        self._db_lock = RLock()
        self._queue_cond = Condition(self._lock)
        self._dispatcher_thread: Thread | None = None
        self._engine = VideoAnalysisEngine()

    # ------------------------------------------------------------------
    # Managed storage paths (always inside settings.storage_dir)
    # ------------------------------------------------------------------

    @staticmethod
    def managed_uploads_dir() -> Path:
        base = (Path(settings.storage_dir).expanduser().resolve() / "uploads")
        base.mkdir(parents=True, exist_ok=True)
        return base

    @classmethod
    def managed_output_dir(cls) -> Path:
        out = cls.managed_uploads_dir() / "analysis_output"
        out.mkdir(parents=True, exist_ok=True)
        return out

    @classmethod
    def managed_results_dir(cls) -> Path:
        res = cls.managed_uploads_dir() / "analysis_results"
        res.mkdir(parents=True, exist_ok=True)
        return res

    @classmethod
    def managed_source_previews_dir(cls) -> Path:
        prev = cls.managed_uploads_dir() / "source_previews"
        prev.mkdir(parents=True, exist_ok=True)
        return prev

    @classmethod
    def source_preview_cache_path(cls, job: AnalysisJob) -> Path:
        return cls.managed_source_previews_dir() / f"{job.id}_source_preview.mp4"

    @classmethod
    def results_json_path(cls, job: AnalysisJob) -> Path:
        if job.results_json_path_str:
            return Path(job.results_json_path_str)
        return cls.managed_results_dir() / f"{job.id}_results.json"

    @classmethod
    def output_video_candidates(cls, job: AnalysisJob) -> list[Path]:
        """Return candidate annotated video paths (managed storage first, legacy fallback second)."""
        candidates: list[Path] = []
        if job.output_video_path_str:
            candidates.append(Path(job.output_video_path_str))

        managed_dir = cls.managed_output_dir()
        candidates.extend(
            [
                managed_dir / f"{job.id}_annotated.mp4",
                managed_dir / f"{job.id}_annotated.webm",
                managed_dir / f"{job.id}_annotated.avi",
            ]
        )

        # Legacy fallback only if job.path is inside settings.storage_dir
        storage_root = Path(settings.storage_dir).expanduser().resolve()
        try:
            job_parent = Path(job.path).expanduser().resolve().parent
            if job_parent == storage_root or storage_root in job_parent.parents:
                legacy_dir = job_parent / "analysis_output"
                if legacy_dir != managed_dir:
                    candidates.append(legacy_dir / f"{job.id}_annotated.mp4")
        except OSError:
            pass

        return candidates

    @classmethod
    def working_video_candidates(cls, job: AnalysisJob) -> list[Path]:
        managed_dir = cls.managed_output_dir()
        return [
            managed_dir / f"{job.id}_working.mkv",
            managed_dir / f"{job.id}_working.mp4",
            managed_dir / f"{job.id}_working.avi",
            managed_dir / f"{job.id}_working.webm",
        ]

    @classmethod
    def output_video_path(cls, job: AnalysisJob) -> Path:
        candidates = cls.output_video_candidates(job)
        for path in candidates:
            if path.is_file() and path.stat().st_size > 0:
                return path
        return cls.managed_output_dir() / f"{job.id}_annotated.mp4"

    @classmethod
    def resolve_output_video_path(cls, job: AnalysisJob) -> Path | None:
        for path in cls.output_video_candidates(job):
            if path.is_file() and path.stat().st_size > 0:
                return path
        return None

    @classmethod
    def has_output_video(cls, job: AnalysisJob) -> bool:
        return cls.resolve_output_video_path(job) is not None

    # ------------------------------------------------------------------
    # Dispatcher thread lifecycle
    # ------------------------------------------------------------------

    def _ensure_dispatcher_started(self) -> None:
        with self._lock:
            if self._closed:
                return
            if self._dispatcher_thread is not None and self._dispatcher_thread.is_alive():
                return
            self._dispatcher_thread = Thread(
                target=self._dispatcher_loop,
                name="vimas-fifo-analysis-worker",
                daemon=True,
            )
            self._dispatcher_thread.start()

    def _recompute_queue_positions_locked(self) -> list[AnalysisJob]:
        """Update 1-based FIFO ``queue_position`` on queued/pending jobs; return changed jobs."""
        changed: list[AnalysisJob] = []
        cleaned_order: list[str] = []
        pos = 1
        for jid in self._queue_order:
            job = self._jobs.get(jid)
            if job is None:
                continue
            st = job.canonical_status
            if st in {"QUEUED", "PENDING", "VALIDATING"}:
                cleaned_order.append(jid)
                if job.queue_position != pos:
                    job.queue_position = pos
                    changed.append(job)
                pos += 1
            else:
                if job.queue_position is not None:
                    job.queue_position = None
                    changed.append(job)
        self._queue_order = cleaned_order
        return changed

    def _dispatcher_loop(self) -> None:
        while True:
            next_job: AnalysisJob | None = None
            positions_to_persist: list[AnalysisJob] = []

            with self._queue_cond:
                while not self._closed:
                    if not self._paused:
                        for jid in list(self._queue_order):
                            cand = self._jobs.get(jid)
                            if cand is not None and cand.canonical_status == "QUEUED":
                                next_job = cand
                                self._queue_order.remove(jid)
                                self._active_job_id = cand.id
                                cand.queue_position = 0
                                positions_to_persist = self._recompute_queue_positions_locked()
                                break
                        if next_job is not None:
                            break
                    # Release cached model resources while idle or paused with no active job
                    self._engine.release_cached_models()
                    self._queue_cond.wait(timeout=5.0)

                if self._closed and next_job is None:
                    self._engine.release_cached_models()
                    return

            for pos_job in positions_to_persist:
                try:
                    self._persist(pos_job)
                except Exception:
                    logger.exception("Failed persisting updated queue_position for %s", pos_job.id)

            if next_job is not None:
                try:
                    self._execute_job(next_job)
                except Exception:
                    logger.exception("Unhandled error executing analysis job %s", next_job.id)
                finally:
                    with self._queue_cond:
                        if self._active_job_id == next_job.id:
                            self._active_job_id = None
                        self._queue_cond.notify_all()

    # ------------------------------------------------------------------
    # Database persistence
    # ------------------------------------------------------------------

    def create_batch(
        self,
        *,
        owner_id: str,
        source_type: str,
        total_videos: int,
        name: str | None = None,
        model_id: str | None = None,
        model_name: str | None = None,
        model_role: str | None = None,
        sampling_fps: float | None = None,
    ) -> str:
        batch_id = str(uuid4())
        now = utcnow()
        with self._db_lock, self._session_factory() as db:
            batch = VideoAnalysisBatch(
                id=batch_id,
                user_id=str(owner_id),
                name=name or f"Batch {now.strftime('%Y-%m-%d %H:%M:%S')}",
                source_type=source_type,
                model_id=model_id,
                model_name=model_name,
                model_role=model_role,
                sampling_fps=sampling_fps,
                total_videos=int(total_videos),
                created_at=now,
                updated_at=now,
            )
            db.add(batch)
            db.commit()
        return batch_id

    def _persist(self, job: AnalysisJob) -> None:
        created_at = parse_datetime(job.created_at) or utcnow()
        started_at = parse_datetime(job.started_at)
        finished_at = parse_datetime(job.finished_at)

        with self._db_lock, self._session_factory() as db:
            record = db.get(VideoAnalysisJob, job.id)
            if record is None:
                record = VideoAnalysisJob(
                    id=job.id,
                    user_id=job.owner_id,
                    batch_id=job.batch_id,
                    source_type=job.source_type,
                    dataset_clip_id=job.dataset_clip_id,
                    dataset_source_name=job.dataset_source_name,
                    source_recording_id=job.source_recording_id,
                    source_group_id=job.source_group_id,
                    source_filename=job.source_filename,
                    video_path=job.path,
                    original_video_path=job.original_video_path or job.path,
                    effective_processing_path=job.effective_processing_path or job.path,
                    original_sha256=job.original_sha256,
                    model_id=job.model_id,
                    model_name=job.model_name,
                    model_role=job.model_role,
                    model_format=job.model_format,
                    model_sha256=job.model_sha256,
                    model_path=job.model_path,
                    confidence=job.confidence,
                    sampling_fps=job.sampling_fps,
                    inference_config=dict(job.inference_config or {}),
                    state=job.canonical_status,
                    queue_position=job.queue_position,
                    progress=job.progress,
                    processed_frames=job.processed_frames,
                    total_frames=job.total_frames,
                    analyzed_frames_count=job.analyzed_frames_count,
                    skipped_frames_count=job.skipped_frames_count,
                    video_duration_s=job.video_duration_s,
                    source_fps=job.source_fps,
                    resolution_width=job.resolution_width,
                    resolution_height=job.resolution_height,
                    video_codec=job.video_codec,
                    processing_fps=job.processing_fps,
                    output_video_path=job.output_video_path_str,
                    results_json_path=job.results_json_path_str,
                    results=list(job.results),
                    detection_summary=dict(job.detection_summary or {}),
                    proposed_events=dict(job.proposed_events or {}),
                    human_review=dict(job.human_review or {}),
                    runtime_stats=dict(job.runtime_stats or {}),
                    hidden_from_queue=bool(job.hidden_from_queue),
                    source_id=job.source_id,
                    site_id=job.site_id,
                    area_id=job.area_id,
                    site_zone_id=job.site_zone_id,
                    camera_inventory_id=job.camera_inventory_id,
                    camera_id=job.camera_id,
                    model_provenance=dict(job.model_provenance or {}),
                    f02_ingested_at=parse_datetime(job.f02_ingested_at),
                    f02_ingest_status=job.f02_ingest_status,
                    f02_ingest_error=job.f02_ingest_error,
                    f05_evaluation_status=job.f05_evaluation_status,
                    f05_evaluation_error=job.f05_evaluation_error,
                    error=job.error,
                    created_at=created_at,
                    started_at=started_at,
                    finished_at=finished_at,
                )
                db.add(record)
            else:
                if str(record.user_id) != str(job.owner_id):
                    raise PermissionError("Analysis job owner does not match database record")
                record.batch_id = job.batch_id
                record.source_type = job.source_type
                record.dataset_clip_id = job.dataset_clip_id
                record.dataset_source_name = job.dataset_source_name
                record.source_recording_id = job.source_recording_id
                record.source_group_id = job.source_group_id
                record.source_filename = job.source_filename
                record.video_path = job.path
                record.original_video_path = job.original_video_path or job.path
                record.effective_processing_path = job.effective_processing_path or job.path
                record.original_sha256 = job.original_sha256
                record.model_id = job.model_id
                record.model_name = job.model_name
                record.model_role = job.model_role
                record.model_format = job.model_format
                record.model_sha256 = job.model_sha256
                record.model_path = job.model_path
                record.confidence = job.confidence
                record.sampling_fps = job.sampling_fps
                record.inference_config = dict(job.inference_config or {})
                record.state = job.canonical_status
                record.queue_position = job.queue_position
                record.progress = job.progress
                record.processed_frames = job.processed_frames
                record.total_frames = job.total_frames
                record.analyzed_frames_count = job.analyzed_frames_count
                record.skipped_frames_count = job.skipped_frames_count
                record.video_duration_s = job.video_duration_s
                record.source_fps = job.source_fps
                record.resolution_width = job.resolution_width
                record.resolution_height = job.resolution_height
                record.video_codec = job.video_codec
                record.processing_fps = job.processing_fps
                record.output_video_path = job.output_video_path_str
                record.results_json_path = job.results_json_path_str
                record.results = list(job.results)
                record.detection_summary = dict(job.detection_summary or {})
                record.proposed_events = dict(job.proposed_events or {})
                record.human_review = dict(job.human_review or {})
                record.runtime_stats = dict(job.runtime_stats or {})
                record.hidden_from_queue = bool(job.hidden_from_queue)
                if job.source_id is not None:
                    record.source_id = job.source_id
                record.site_id = job.site_id
                record.area_id = job.area_id
                record.site_zone_id = job.site_zone_id
                record.camera_inventory_id = job.camera_inventory_id
                record.camera_id = job.camera_id
                if job.model_provenance:
                    record.model_provenance = dict(job.model_provenance)
                if job.f02_ingested_at is not None:
                    record.f02_ingested_at = parse_datetime(job.f02_ingested_at)
                if job.f02_ingest_status is not None:
                    record.f02_ingest_status = job.f02_ingest_status
                    record.f02_ingest_error = job.f02_ingest_error
                if job.f05_evaluation_status is not None:
                    record.f05_evaluation_status = job.f05_evaluation_status
                    record.f05_evaluation_error = job.f05_evaluation_error
                record.error = job.error
                record.started_at = started_at
                record.finished_at = finished_at

            db.commit()

    @staticmethod
    def _job_from_record(record: VideoAnalysisJob) -> AnalysisJob:
        source_filename = record.source_filename or Path(record.video_path).name
        runtime_stats = dict(record.runtime_stats or {})
        return AnalysisJob(
            id=str(record.id),
            path=str(record.video_path),
            model_path=str(record.model_path),
            owner_id=str(record.user_id),
            source_filename=str(source_filename),
            confidence=float(record.confidence) if record.confidence is not None else 0.35,
            state=normalize_job_status(record.state),
            progress=float(record.progress or 0.0),
            processed_frames=int(record.processed_frames or 0),
            total_frames=int(record.total_frames or 0),
            results=list(record.results or []),
            error=record.error,
            batch_id=record.batch_id,
            source_type=str(record.source_type or "upload"),
            dataset_clip_id=record.dataset_clip_id,
            dataset_source_name=record.dataset_source_name,
            source_recording_id=record.source_recording_id,
            source_group_id=record.source_group_id,
            original_video_path=record.original_video_path or str(record.video_path),
            effective_processing_path=record.effective_processing_path or str(record.video_path),
            original_sha256=record.original_sha256,
            model_id=record.model_id,
            model_name=record.model_name or Path(record.model_path).name,
            model_role=str(record.model_role or "general"),
            model_format=str(
                record.model_format
                or ("onnx" if str(record.model_path).lower().endswith(".onnx") else "pt")
            ),
            model_sha256=record.model_sha256,
            sampling_fps=record.sampling_fps,
            inference_config=dict(record.inference_config or {}),
            queue_position=record.queue_position,
            analyzed_frames_count=int(record.analyzed_frames_count or record.processed_frames or 0),
            skipped_frames_count=int(record.skipped_frames_count or 0),
            video_duration_s=record.video_duration_s,
            source_fps=record.source_fps,
            resolution_width=record.resolution_width,
            resolution_height=record.resolution_height,
            video_codec=record.video_codec,
            processing_fps=record.processing_fps,
            output_video_path_str=record.output_video_path,
            results_json_path_str=record.results_json_path,
            detection_summary=dict(record.detection_summary or {}),
            proposed_events=dict(record.proposed_events or {}),
            human_review=dict(record.human_review or {}),
            runtime_stats=runtime_stats,
            hidden_from_queue=bool(record.hidden_from_queue),
            source_id=record.source_id,
            site_id=record.site_id,
            area_id=record.area_id,
            site_zone_id=record.site_zone_id,
            camera_inventory_id=record.camera_inventory_id,
            camera_id=record.camera_id,
            model_provenance=dict(record.model_provenance or {}),
            f02_ingested_at=format_datetime(record.f02_ingested_at),
            f02_ingest_status=record.f02_ingest_status,
            f02_ingest_error=record.f02_ingest_error,
            f05_evaluation_status=record.f05_evaluation_status,
            f05_evaluation_error=record.f05_evaluation_error,
            created_at=format_datetime(record.created_at) or utcnow().isoformat(),
            started_at=format_datetime(record.started_at),
            finished_at=format_datetime(record.finished_at),
            frame_width=int(record.resolution_width or 0),
            frame_height=int(record.resolution_height or 0),
            output_video_error=runtime_stats.get("output_video_error"),
        )

    # ------------------------------------------------------------------
    # Job submission & FIFO enqueueing
    # ------------------------------------------------------------------

    def enqueue_job(
        self,
        *,
        owner_id: str,
        source_filename: str,
        original_video_path: Path,
        effective_processing_path: Path,
        model_spec: EngineModelSpec,
        model_specs: list[EngineModelSpec] | None = None,
        sampling_fps: float | None = 2.0,
        batch_id: str | None = None,
        source_type: str = "upload",
        dataset_clip_id: str | None = None,
        dataset_source_name: str | None = None,
        source_recording_id: str | None = None,
        source_group_id: str | None = None,
        original_sha256: str | None = None,
        video_metadata: dict[str, Any] | None = None,
        site_id: str | None = None,
        area_id: str | None = None,
        site_zone_id: str | None = None,
        camera_inventory_id: str | None = None,
        camera_id: str | None = None,
        vehicle_intelligence: dict[str, Any] | None = None,
        initial_state: str = "QUEUED",
        auto_start: bool = True,
    ) -> AnalysisJob:
        """Create, persist, and place a validated job into the persistent FIFO queue."""
        active_specs = list(model_specs) if model_specs else [model_spec]
        primary_spec = active_specs[0]

        orig_resolved = Path(original_video_path).expanduser().resolve()
        eff_resolved = Path(effective_processing_path).expanduser().resolve()
        weights_resolved = Path(primary_spec.weights_path).expanduser().resolve()

        if not orig_resolved.is_file():
            raise FileNotFoundError(f"Original source video not found: {orig_resolved}")
        if not eff_resolved.is_file():
            raise FileNotFoundError(f"Effective processing video not found: {eff_resolved}")
        for spec_item in active_specs:
            sp_weights = Path(spec_item.weights_path).expanduser().resolve()
            if not sp_weights.is_file():
                raise FileNotFoundError(f"Selected model weights not found: {sp_weights}")
        if not owner_id:
            raise ValueError("Authenticated owner_id is required")

        f01_ctx = {
            "site_id": None,
            "area_id": None,
            "site_zone_id": None,
            "camera_inventory_id": None,
            "camera_id": None,
        }
        if any(v is not None for v in (site_id, area_id, site_zone_id, camera_inventory_id, camera_id)):
            with self._session_factory() as db:
                resolved_ctx = validate_f01_context(
                    db,
                    site_id=site_id,
                    area_id=area_id,
                    site_zone_id=site_zone_id,
                    camera_inventory_id=camera_inventory_id,
                    camera_id=camera_id,
                )
                for k in f01_ctx:
                    f01_ctx[k] = resolved_ctx[k]

        safe_name = Path((source_filename or orig_resolved.name).replace("\\", "/")).name
        norm_sampling = (
            None if (sampling_fps is None or float(sampling_fps) <= 0.0) else float(sampling_fps)
        )
        vmeta = dict(video_metadata or {})
        state_val = "QUEUED" if auto_start else normalize_job_status(initial_state)

        combined_name = (
            " + ".join(s.model_name for s in active_specs)
            if len(active_specs) > 1
            else primary_spec.model_name
        )
        combined_role = (
            "+".join(dict.fromkeys(s.model_role for s in active_specs))
            if len(active_specs) > 1
            else primary_spec.model_role
        )
        combined_format = (
            "+".join(dict.fromkeys(s.model_format for s in active_specs))
            if len(active_specs) > 1
            else primary_spec.model_format
        )

        job = AnalysisJob(
            id=str(uuid4()),
            path=str(orig_resolved),
            original_video_path=str(orig_resolved),
            effective_processing_path=str(eff_resolved),
            original_sha256=original_sha256,
            model_path=str(weights_resolved),
            owner_id=str(owner_id),
            source_filename=safe_name,
            confidence=float(primary_spec.confidence),
            state=state_val,
            batch_id=batch_id,
            source_type=source_type,
            dataset_clip_id=dataset_clip_id,
            dataset_source_name=dataset_source_name,
            source_recording_id=source_recording_id,
            source_group_id=source_group_id,
            model_id=primary_spec.model_id,
            model_name=combined_name,
            model_role=combined_role,
            model_format=combined_format,
            model_sha256=primary_spec.model_sha256,
            sampling_fps=norm_sampling,
            inference_config={
                "confidence": float(primary_spec.confidence),
                "iou": float(primary_spec.iou),
                "image_size": int(primary_spec.image_size),
                "device": primary_spec.device,
                "intra_op_threads": int(primary_spec.intra_op_threads),
                "inter_op_threads": int(primary_spec.inter_op_threads),
                "sampling_fps": norm_sampling,
                "full_source_fps": norm_sampling is None,
                "multi_model": len(active_specs) > 1,
                "model_ids": [s.model_id for s in active_specs if s.model_id],
                "selected_models": [asdict(s) for s in active_specs],
                "vehicle_intelligence": dict(vehicle_intelligence) if vehicle_intelligence else None,
            },
            video_duration_s=vmeta.get("duration_seconds"),
            source_fps=vmeta.get("fps"),
            resolution_width=vmeta.get("width"),
            resolution_height=vmeta.get("height"),
            video_codec=vmeta.get("codec_name"),
            total_frames=int(vmeta.get("nb_frames") or 0),
            site_id=f01_ctx["site_id"],
            area_id=f01_ctx["area_id"],
            site_zone_id=f01_ctx["site_zone_id"],
            camera_inventory_id=f01_ctx["camera_inventory_id"],
            camera_id=f01_ctx["camera_id"],
        )

        changed_positions: list[AnalysisJob] = []
        with self._queue_cond:
            if self._closed:
                raise RuntimeError("Analysis manager is shutting down")
            self._jobs[job.id] = job
            self._queue_order.append(job.id)
            changed_positions = self._recompute_queue_positions_locked()
            self._persist(job)
            for other in changed_positions:
                if other.id != job.id:
                    self._persist(other)
            if auto_start and not self._paused:
                self._queue_cond.notify_all()

        self._ensure_dispatcher_started()
        return job

    def start(
        self,
        path: Path,
        model_path: str,
        confidence: float,
        owner_id: str,
        source_filename: str | None = None,
        *,
        model_spec: EngineModelSpec | None = None,
        sampling_fps: float | None = None,
        batch_id: str | None = None,
    ) -> AnalysisJob:
        """Backward-compatible single-job entry point delegating to ``enqueue_job``."""
        video_path = Path(path).expanduser().resolve()
        weights_path = Path(model_path).expanduser().resolve()
        fmt = "onnx" if weights_path.suffix.lower() == ".onnx" else "pt"
        spec = model_spec or EngineModelSpec(
            model_id=None,
            model_name=weights_path.name,
            model_role="fire_smoke" if "fire_smoke" in weights_path.stem.lower() else "general",
            model_format=fmt,
            weights_path=str(weights_path),
            model_sha256=None,
            confidence=float(confidence),
            iou=0.60 if fmt == "onnx" else 0.45,
            image_size=640,
            device=settings.inference_device,
            intra_op_threads=settings.onnx_intra_op_threads,
            inter_op_threads=settings.onnx_inter_op_threads,
        )
        eff_sampling = (
            settings.analysis_default_sampling_fps if sampling_fps is None else sampling_fps
        )
        return self.enqueue_job(
            owner_id=owner_id,
            source_filename=source_filename or video_path.name,
            original_video_path=video_path,
            effective_processing_path=video_path,
            model_spec=spec,
            sampling_fps=eff_sampling,
            batch_id=batch_id,
            source_type="upload",
            auto_start=True,
        )

    # ------------------------------------------------------------------
    # Queue Controls (Start, Pause, Resume, Retry, Cancel, Remove, Clear)
    # ------------------------------------------------------------------

    def pause_queue(self) -> dict[str, Any]:
        with self._queue_cond:
            self._paused = True
            self._queue_cond.notify_all()
        return {"paused": True, "active_job_id": self._active_job_id}

    def resume_queue(self) -> dict[str, Any]:
        changed: list[AnalysisJob] = []
        with self._queue_cond:
            self._paused = False
            for jid in list(self._queue_order):
                job = self._jobs.get(jid)
                if job is not None and job.canonical_status == "PENDING":
                    job.state = "QUEUED"
                    changed.append(job)
            changed.extend(self._recompute_queue_positions_locked())
            self._queue_cond.notify_all()

        seen: set[str] = set()
        for job in changed:
            if job.id not in seen:
                seen.add(job.id)
                try:
                    self._persist(job)
                except Exception:
                    logger.exception("Could not persist resumed job %s", job.id)

        self._ensure_dispatcher_started()
        return {"paused": False, "active_job_id": self._active_job_id}

    def start_queue(self) -> dict[str, Any]:
        return self.resume_queue()

    def cancel(
        self,
        job_id: str,
        owner_id: str | None = None,
    ) -> bool:
        job = self.get(job_id, owner_id=owner_id)
        if job is None:
            return False
        st = job.canonical_status
        if st in CANONICAL_TERMINAL_STATES:
            return False

        changed_positions: list[AnalysisJob] = []
        with self._queue_cond:
            job.cancel.set()
            if self._active_job_id == job.id or st == "PROCESSING":
                job.state = "CANCELLING"
            else:
                # Immediately cancel pending/queued job before execution starts
                job.state = "CANCELLED"
                job.queue_position = None
                job.finished_at = utcnow().isoformat()
                if job.id in self._queue_order:
                    self._queue_order.remove(job.id)
                changed_positions = self._recompute_queue_positions_locked()
            self._queue_cond.notify_all()

        with job.preview_condition:
            job.preview_condition.notify_all()

        try:
            self._persist(job)
            for other in changed_positions:
                if other.id != job.id:
                    self._persist(other)
        except Exception:
            logger.exception("Could not persist cancellation for job %s", job.id)
        return True

    def retry_job(
        self,
        job_id: str,
        owner_id: str,
    ) -> AnalysisJob:
        """Reset a FAILED or CANCELLED job back to QUEUED using its snapshotted configuration."""
        job = self.get(job_id, owner_id=owner_id)
        if job is None:
            raise LookupError("Analysis job not found")
        if job.canonical_status not in {"FAILED", "CANCELLED"}:
            raise ValueError(f"Only FAILED or CANCELLED jobs can be retried (current: {job.canonical_status})")

        eff_path = Path(job.effective_processing_path or job.path)
        if not eff_path.is_file():
            raise FileNotFoundError("Source/processing video file is no longer available on disk")
        if not Path(job.model_path).is_file():
            raise FileNotFoundError("Selected model weights file is no longer available on disk")
        for sm in (job.inference_config or {}).get("selected_models") or []:
            if isinstance(sm, dict) and sm.get("weights_path") and not Path(str(sm["weights_path"])).is_file():
                raise FileNotFoundError("One of the selected model weights files is no longer available on disk")

        changed_positions: list[AnalysisJob] = []
        with self._queue_cond:
            job.cancel = Event()
            job.state = "QUEUED"
            job.progress = 0.0
            job.processed_frames = 0
            job.analyzed_frames_count = 0
            job.skipped_frames_count = 0
            job.results = []
            job.detection_summary = {}
            job.proposed_events = {}
            job.runtime_stats = {}
            job.error = None
            job.output_video_error = None
            job.started_at = None
            job.finished_at = None
            job.hidden_from_queue = False
            if job.id not in self._queue_order:
                self._queue_order.append(job.id)
            changed_positions = self._recompute_queue_positions_locked()
            self._persist(job)
            for other in changed_positions:
                if other.id != job.id:
                    self._persist(other)
            if not self._paused:
                self._queue_cond.notify_all()

        self._ensure_dispatcher_started()
        return job

    def remove_pending_job(
        self,
        job_id: str,
        owner_id: str,
    ) -> bool:
        """Remove a non-running queued/pending job from the queue safely."""
        job = self.get(job_id, owner_id=owner_id)
        if job is None:
            return False
        if self._active_job_id == job.id or job.canonical_status in {"PROCESSING", "CANCELLING"}:
            raise ValueError("Cannot remove an actively running job; cancel it first.")

        with self._queue_cond:
            if job.id in self._queue_order:
                self._queue_order.remove(job.id)
            changed = self._recompute_queue_positions_locked()
            for other in changed:
                try:
                    self._persist(other)
                except Exception:
                    logger.exception("Failed updating queue_position after removal")

        return self.delete_job(job_id=job_id, owner_id=owner_id)

    def clear_completed_queue(
        self,
        owner_id: str,
    ) -> int:
        """Hide terminal jobs from the queue panel WITHOUT deleting source videos or history."""
        cleared = 0
        with self._session_factory() as db:
            records = list(
                db.scalars(
                    select(VideoAnalysisJob).where(
                        VideoAnalysisJob.user_id == str(owner_id),
                        VideoAnalysisJob.hidden_from_queue.is_(False),
                    )
                )
            )
            for rec in records:
                if is_terminal_status(rec.state):
                    rec.hidden_from_queue = True
                    cleared += 1
                    with self._lock:
                        cached = self._jobs.get(str(rec.id))
                        if cached is not None:
                            cached.hidden_from_queue = True
            db.commit()
        return cleared

    def get_queue_snapshot(
        self,
        owner_id: str,
        *,
        include_cleared: bool = False,
    ) -> dict[str, Any]:
        """Return live FIFO queue state, per-status counts, and batch progress summaries."""
        all_user_jobs = self.list_for_user(owner_id=owner_id, limit=500)
        queue_jobs = [
            j
            for j in all_user_jobs
            if include_cleared or not j.hidden_from_queue or is_active_status(j.state)
        ]

        # Order active/queued FIFO first (by queue_position / created_at asc), then recent terminal
        active_or_queued = sorted(
            [j for j in queue_jobs if is_active_status(j.state)],
            key=lambda j: (
                0 if j.canonical_status == "PROCESSING" else 1,
                j.queue_position if j.queue_position is not None else 999999,
                j.created_at,
            ),
        )
        terminal_items = sorted(
            [j for j in queue_jobs if not is_active_status(j.state)],
            key=lambda j: j.created_at,
            reverse=True,
        )
        ordered_jobs = [*active_or_queued, *terminal_items]

        counts = {
            "PENDING": 0,
            "VALIDATING": 0,
            "QUEUED": 0,
            "PROCESSING": 0,
            "COMPLETED": 0,
            "FAILED": 0,
            "CANCELLED": 0,
        }
        for j in all_user_jobs:
            st = j.canonical_status
            if st == "CANCELLING":
                counts["PROCESSING"] += 1
            elif st in counts:
                counts[st] += 1

        # Aggregate batch progress
        jobs_by_batch: dict[str, list[AnalysisJob]] = {}
        for j in all_user_jobs:
            if j.batch_id:
                jobs_by_batch.setdefault(j.batch_id, []).append(j)

        batches_out: list[dict[str, Any]] = []
        with self._session_factory() as db:
            batch_rows = list(
                db.scalars(
                    select(VideoAnalysisBatch)
                    .where(VideoAnalysisBatch.user_id == str(owner_id))
                    .order_by(VideoAnalysisBatch.created_at.desc())
                    .limit(50)
                )
            )
            for brow in batch_rows:
                bjobs = jobs_by_batch.get(str(brow.id), [])
                total_v = max(int(brow.total_videos or 0), len(bjobs))
                q_cnt = sum(
                    1 for j in bjobs if j.canonical_status in {"PENDING", "VALIDATING", "QUEUED"}
                )
                p_cnt = sum(
                    1 for j in bjobs if j.canonical_status in {"PROCESSING", "CANCELLING"}
                )
                c_cnt = sum(1 for j in bjobs if j.canonical_status == "COMPLETED")
                f_cnt = sum(1 for j in bjobs if j.canonical_status == "FAILED")
                x_cnt = sum(1 for j in bjobs if j.canonical_status == "CANCELLED")
                overall_pct = (
                    round(
                        sum(
                            100.0 if is_terminal_status(j.state) else float(j.progress or 0.0)
                            for j in bjobs
                        )
                        / len(bjobs),
                        2,
                    )
                    if bjobs
                    else 0.0
                )
                batches_out.append(
                    {
                        "id": brow.id,
                        "name": brow.name,
                        "source_type": brow.source_type,
                        "model_id": brow.model_id,
                        "model_name": brow.model_name,
                        "model_role": brow.model_role,
                        "sampling_fps": brow.sampling_fps,
                        "total_videos": total_v,
                        "queued_count": q_cnt,
                        "processing_count": p_cnt,
                        "completed_count": c_cnt,
                        "failed_count": f_cnt,
                        "cancelled_count": x_cnt,
                        "overall_progress": overall_pct,
                        "created_at": format_datetime(brow.created_at),
                    }
                )

        with self._lock:
            paused = self._paused
            active_id = self._active_job_id

        worker_state = (
            "processing"
            if active_id is not None
            else ("paused" if paused else ("queued" if counts["QUEUED"] > 0 else "idle"))
        )
        return {
            "paused": paused,
            "worker_state": worker_state,
            "concurrency": self._max_workers,
            "active_job_id": active_id,
            "counts": counts,
            "batches": batches_out,
            "jobs": ordered_jobs,
        }

    # ------------------------------------------------------------------
    # Human Review & Annotation Persistence (Phase 9)
    # ------------------------------------------------------------------

    def update_human_review(
        self,
        job_id: str,
        owner_id: str,
        review_data: dict[str, Any],
    ) -> AnalysisJob:
        """Persist human review annotations strictly separate from ``results`` & ``proposed_events``."""
        job = self.get(job_id, owner_id=owner_id)
        if job is None:
            raise LookupError("Analysis job not found")

        with self._lock:
            job.human_review = dict(review_data)
            self._persist(job)
        return job

    # ------------------------------------------------------------------
    # Retrieval & Safe Deletion
    # ------------------------------------------------------------------

    def get(
        self,
        job_id: str,
        owner_id: str | None = None,
    ) -> AnalysisJob | None:
        with self._lock:
            cached = self._jobs.get(job_id)
            if cached is not None:
                if owner_id is not None and cached.owner_id != str(owner_id):
                    return None
                return cached

        with self._session_factory() as db:
            record = db.get(VideoAnalysisJob, job_id)
            if record is None:
                return None
            if owner_id is not None and str(record.user_id) != str(owner_id):
                return None
            job = self._job_from_record(record)

        with self._lock:
            existing = self._jobs.get(job_id)
            if existing is not None:
                if owner_id is not None and existing.owner_id != str(owner_id):
                    return None
                return existing
            self._jobs[job_id] = job

        return job

    def list_for_user(
        self,
        owner_id: str,
        limit: int = 100,
    ) -> list[AnalysisJob]:
        safe_limit = max(1, min(int(limit), 500))
        with self._session_factory() as db:
            records = list(
                db.scalars(
                    select(VideoAnalysisJob)
                    .where(VideoAnalysisJob.user_id == str(owner_id))
                    .order_by(VideoAnalysisJob.created_at.desc())
                    .limit(safe_limit)
                )
            )
            loaded = [self._job_from_record(record) for record in records]

        result: list[AnalysisJob] = []
        with self._lock:
            for job in loaded:
                cached = self._jobs.get(job.id)
                if cached is not None and cached.owner_id == str(owner_id):
                    result.append(cached)
                    continue
                self._jobs[job.id] = job
                result.append(job)
        return result

    @classmethod
    def _remove_job_files(
        cls,
        job: AnalysisJob,
        *,
        remove_source: bool,
    ) -> None:
        """Remove job-owned generated artifacts inside ``settings.storage_dir``.

        NEVER deletes files inside ``settings.phase5f_dataset_dir`` or outside ``storage_dir``.
        """
        storage_root = Path(settings.storage_dir).expanduser().resolve()
        candidates = [
            *cls.output_video_candidates(job),
            *cls.working_video_candidates(job),
            cls.results_json_path(job),
            cls.source_preview_cache_path(job),
        ]
        if remove_source and job.source_type != "dataset_import":
            for src_str in {job.path, job.original_video_path, job.effective_processing_path}:
                if src_str:
                    candidates.append(Path(src_str))

        for candidate in candidates:
            try:
                resolved = candidate.expanduser().resolve()
                if is_contained_in_dataset_root(resolved):
                    logger.warning("Refusing to delete protected Phase 5F dataset file: %s", resolved)
                    continue
                if storage_root not in resolved.parents:
                    continue
                if resolved.is_file():
                    resolved.unlink(missing_ok=True)
            except OSError:
                logger.exception("Could not remove analysis artifact: %s", candidate)

    @classmethod
    def _unlink_managed_evidence_keys(cls, storage_keys: list[tuple[str, str]]) -> None:
        """Delete unreferenced job-owned evidence/crop files strictly inside ``settings.storage_dir``."""
        if not storage_keys:
            return
        storage_root = Path(settings.storage_dir).expanduser().resolve()
        for domain, rel_key in storage_keys:
            if domain != "storage" or not rel_key:
                continue
            try:
                candidate = (storage_root / rel_key).resolve()
                if is_contained_in_dataset_root(candidate):
                    continue
                if storage_root not in candidate.parents:
                    continue
                if candidate.is_file():
                    candidate.unlink(missing_ok=True)
            except OSError:
                logger.exception("Could not remove job evidence file: %s/%s", domain, rel_key)

    @classmethod
    def _cleanup_job_derived_records(
        cls,
        db: Any,
        record: VideoAnalysisJob,
    ) -> list[tuple[str, str]]:
        """Atomically purge unlinked derived records/crops and preserve PRIVATE_JOB scope on case-retained rows.

        Prevents VIMAS-AUD-SEC-003 where ``ON DELETE SET NULL`` on ``job_id`` previously declassified
        retained events, detections, tracks, evidence, vehicle sightings, and cases.
        Returns managed ``(storage_domain, storage_key)`` pairs safe to unlink after DB commit.
        """
        jid = str(record.id)
        owner_id = str(record.user_id)

        case_event_pairs = list(
            db.execute(
                select(CaseSourceLink.case_id, CaseSourceLink.event_id)
                .join(EventRecord, EventRecord.id == CaseSourceLink.event_id)
                .where(EventRecord.job_id == jid)
            ).all()
        )
        case_sighting_pairs = list(
            db.execute(
                select(CaseSourceLink.case_id, CaseSourceLink.vehicle_sighting_id)
                .join(VehicleSighting, VehicleSighting.id == CaseSourceLink.vehicle_sighting_id)
                .where(VehicleSighting.job_id == jid)
            ).all()
        )
        retained_case_ids = {str(cid) for cid, _ in case_event_pairs if cid} | {
            str(cid) for cid, _ in case_sighting_pairs if cid
        }
        retained_event_ids = {str(eid) for _, eid in case_event_pairs if eid}
        retained_sighting_ids = {str(sid) for _, sid in case_sighting_pairs if sid}

        retained_det_ids: set[str] = set()
        retained_track_ids: set[str] = set()
        retained_asset_ids: set[str] = set()
        if retained_event_ids:
            retained_det_ids = {
                str(did)
                for did in db.scalars(
                    select(EventDetection.detection_id).where(
                        EventDetection.event_id.in_(retained_event_ids)
                    )
                ).all()
            }
            retained_track_ids = {
                str(tid)
                for tid in db.scalars(
                    select(EventTrack.track_id).where(EventTrack.event_id.in_(retained_event_ids))
                ).all()
            }
            retained_sightings = list(
                db.scalars(
                    select(VehicleSighting).where(
                        VehicleSighting.job_id == jid,
                        VehicleSighting.event_id.in_(retained_event_ids),
                    )
                ).all()
            )
            for s_row in retained_sightings:
                retained_sighting_ids.add(str(s_row.id))
                for aid in (
                    s_row.vehicle_crop_evidence_id,
                    s_row.plate_crop_evidence_id,
                    s_row.full_frame_evidence_id,
                ):
                    if aid:
                        retained_asset_ids.add(str(aid))
            for aid in db.scalars(
                select(EvidenceAsset.id).where(
                    EvidenceAsset.event_id.in_(retained_event_ids)
                )
            ).all():
                retained_asset_ids.add(str(aid))

        if retained_sighting_ids:
            for s_row in db.scalars(
                select(VehicleSighting).where(VehicleSighting.id.in_(retained_sighting_ids))
            ).all():
                if s_row.track_id:
                    retained_track_ids.add(str(s_row.track_id))
                for aid in (
                    s_row.vehicle_crop_evidence_id,
                    s_row.plate_crop_evidence_id,
                    s_row.full_frame_evidence_id,
                ):
                    if aid:
                        retained_asset_ids.add(str(aid))

        if retained_case_ids:
            db.execute(
                update(IncidentCase)
                .where(IncidentCase.id.in_(retained_case_ids))
                .values(visibility_scope="PRIVATE_JOB", owner_user_id=owner_id)
            )
        if retained_event_ids:
            db.execute(
                update(EventRecord)
                .where(EventRecord.id.in_(retained_event_ids))
                .values(visibility_scope="PRIVATE_JOB", owner_user_id=owner_id, job_id=None)
            )
            db.execute(
                update(ReviewRecord)
                .where(ReviewRecord.event_id.in_(retained_event_ids))
                .values(visibility_scope="PRIVATE_JOB", owner_user_id=owner_id, job_id=None)
            )
        if retained_sighting_ids:
            db.execute(
                update(VehicleSighting)
                .where(VehicleSighting.id.in_(retained_sighting_ids))
                .values(visibility_scope="PRIVATE_JOB", owner_user_id=owner_id, job_id=None)
            )
        if retained_det_ids:
            db.execute(
                update(Detection)
                .where(Detection.id.in_(retained_det_ids))
                .values(visibility_scope="PRIVATE_JOB", owner_user_id=owner_id, job_id=None)
            )
        if retained_track_ids:
            db.execute(
                update(ObjectTrack)
                .where(ObjectTrack.id.in_(retained_track_ids))
                .values(visibility_scope="PRIVATE_JOB", owner_user_id=owner_id, job_id=None)
            )
        if retained_asset_ids:
            db.execute(
                update(EvidenceAsset)
                .where(EvidenceAsset.id.in_(retained_asset_ids))
                .values(visibility_scope="PRIVATE_JOB", owner_user_id=owner_id, job_id=None)
            )

        purge_sighting_conds = [VehicleSighting.job_id == jid]
        if retained_sighting_ids:
            purge_sighting_conds.append(~VehicleSighting.id.in_(retained_sighting_ids))
        if retained_event_ids:
            purge_sighting_conds.append(
                or_(
                    VehicleSighting.event_id.is_(None),
                    ~VehicleSighting.event_id.in_(retained_event_ids),
                )
            )
        purge_sightings = list(db.scalars(select(VehicleSighting).where(*purge_sighting_conds)).all())
        crop_asset_ids_to_purge: set[str] = set()
        for s_row in purge_sightings:
            for aid in (
                s_row.vehicle_crop_evidence_id,
                s_row.plate_crop_evidence_id,
                s_row.full_frame_evidence_id,
            ):
                if aid and str(aid) not in retained_asset_ids:
                    crop_asset_ids_to_purge.add(str(aid))
            db.delete(s_row)

        purge_asset_cond = (
            or_(EvidenceAsset.job_id == jid, EvidenceAsset.id.in_(crop_asset_ids_to_purge))
            if crop_asset_ids_to_purge
            else (EvidenceAsset.job_id == jid)
        )
        purge_asset_stmt = select(EvidenceAsset).where(purge_asset_cond)
        if retained_asset_ids:
            purge_asset_stmt = purge_asset_stmt.where(~EvidenceAsset.id.in_(retained_asset_ids))
        purge_asset_rows = list(db.scalars(purge_asset_stmt).all())
        candidate_disk_keys = [
            (str(a.storage_domain), str(a.storage_key))
            for a in purge_asset_rows
            if a.storage_domain == "storage" and a.storage_key
        ]
        for a_row in purge_asset_rows:
            db.delete(a_row)

        rev_conds = [ReviewRecord.job_id == jid]
        if retained_event_ids:
            rev_conds.append(
                or_(ReviewRecord.event_id.is_(None), ~ReviewRecord.event_id.in_(retained_event_ids))
            )
        db.execute(delete(ReviewRecord).where(*rev_conds))

        ev_conds = [EventRecord.job_id == jid]
        if retained_event_ids:
            ev_conds.append(~EventRecord.id.in_(retained_event_ids))
        for ev_row in db.scalars(select(EventRecord).where(*ev_conds)).all():
            db.delete(ev_row)

        det_conds = [Detection.job_id == jid]
        if retained_det_ids:
            det_conds.append(~Detection.id.in_(retained_det_ids))
        for det_row in db.scalars(select(Detection).where(*det_conds)).all():
            db.delete(det_row)

        tr_conds = [ObjectTrack.job_id == jid]
        if retained_track_ids:
            tr_conds.append(~ObjectTrack.id.in_(retained_track_ids))
        for tr_row in db.scalars(select(ObjectTrack).where(*tr_conds)).all():
            db.delete(tr_row)

        db.flush()

        safe_to_unlink: list[tuple[str, str]] = []
        for domain, rel_key in dict.fromkeys(candidate_disk_keys):
            still_ref = db.scalar(
                select(EvidenceAsset.id)
                .where(
                    EvidenceAsset.storage_domain == domain,
                    EvidenceAsset.storage_key == rel_key,
                )
                .limit(1)
            )
            if still_ref is None:
                safe_to_unlink.append((domain, rel_key))
        return safe_to_unlink

    @classmethod
    def _enqueue_job_files_for_deletion(
        cls,
        db: Any,
        job: AnalysisJob,
        *,
        remove_source: bool,
        evidence_keys: list[tuple[str, str]],
        reason: str = "analysis_job_deleted",
    ) -> int:
        """Record all job-owned managed artifacts in ``file_deletion_outbox`` inside ``db``'s transaction."""
        from app.services.storage_outbox import (
            enqueue_file_deletion,
            enqueue_managed_path_deletion,
        )

        enqueued = 0
        candidates = [
            *cls.output_video_candidates(job),
            *cls.working_video_candidates(job),
            cls.results_json_path(job),
            cls.source_preview_cache_path(job),
        ]
        if remove_source and job.source_type != "dataset_import":
            for src_str in {job.path, job.original_video_path, job.effective_processing_path}:
                if src_str:
                    candidates.append(Path(src_str))

        seen_paths: set[str] = set()
        for candidate in candidates:
            try:
                resolved = candidate.expanduser().resolve()
            except OSError:
                continue
            key_str = str(resolved)
            if key_str in seen_paths or not resolved.is_file():
                continue
            seen_paths.add(key_str)
            if enqueue_managed_path_deletion(db, resolved, reason=reason) is not None:
                enqueued += 1

        for domain, rel_key in dict.fromkeys(evidence_keys):
            if domain == "storage" and rel_key:
                if enqueue_file_deletion(
                    db,
                    storage_domain=domain,
                    storage_key=rel_key,
                    reason=reason,
                ) is not None:
                    enqueued += 1
        return enqueued

    def delete_job(
        self,
        job_id: str,
        owner_id: str,
    ) -> bool:
        from app.services.storage_outbox import drain_file_deletion_outbox

        with self._session_factory() as db:
            record = db.get(VideoAnalysisJob, job_id)
            if record is None or str(record.user_id) != str(owner_id):
                return False
            if self._active_job_id == job_id or normalize_job_status(record.state) in {
                "PROCESSING",
                "CANCELLING",
            }:
                raise ValueError("Cancel or finish the active analysis before deleting it.")

            job = self._job_from_record(record)
            source_path = str(record.video_path)
            evidence_keys_to_unlink = self._cleanup_job_derived_records(db, record)
            db.delete(record)
            db.flush()

            another_job_uses_source = (
                db.scalar(
                    select(VideoAnalysisJob.id)
                    .where(VideoAnalysisJob.video_path == source_path)
                    .limit(1)
                )
                is not None
            )
            self._enqueue_job_files_for_deletion(
                db,
                job,
                remove_source=not another_job_uses_source,
                evidence_keys=evidence_keys_to_unlink,
                reason="analysis_job_deleted",
            )
            db.commit()

        with self._queue_cond:
            if job_id in self._queue_order:
                self._queue_order.remove(job_id)
            self._jobs.pop(job_id, None)
            self._recompute_queue_positions_locked()

        drain_file_deletion_outbox(session_factory=self._session_factory)
        return True

    def delete_for_user(self, owner_id: str) -> int:
        from app.services.storage_outbox import drain_file_deletion_outbox

        with self._session_factory() as db:
            records = list(
                db.scalars(
                    select(VideoAnalysisJob).where(VideoAnalysisJob.user_id == str(owner_id))
                )
            )
            active = [r for r in records if is_active_status(r.state)]
            if active:
                raise ValueError(
                    "All active or queued analysis jobs must finish or be cancelled before clearing history."
                )

            jobs_with_keys: list[tuple[AnalysisJob, list[tuple[str, str]]]] = []
            source_paths = {str(r.video_path) for r in records}
            for r in records:
                job_obj = self._job_from_record(r)
                keys = self._cleanup_job_derived_records(db, r)
                jobs_with_keys.append((job_obj, keys))
                db.delete(r)
            db.flush()

            remaining_paths: set[str] = set()
            if source_paths:
                remaining_paths = set(
                    db.scalars(
                        select(VideoAnalysisJob.video_path).where(
                            VideoAnalysisJob.video_path.in_(source_paths)
                        )
                    )
                )
            for job_obj, keys in jobs_with_keys:
                self._enqueue_job_files_for_deletion(
                    db,
                    job_obj,
                    remove_source=str(job_obj.path) not in remaining_paths,
                    evidence_keys=keys,
                    reason="user_analysis_history_cleared",
                )
            db.commit()

        with self._lock:
            for job_obj, _ in jobs_with_keys:
                self._jobs.pop(job_obj.id, None)

        drain_file_deletion_outbox(session_factory=self._session_factory)
        return len(jobs_with_keys)

    # ------------------------------------------------------------------
    # Live MJPEG preview stream
    # ------------------------------------------------------------------

    @staticmethod
    def _publish_preview(job: AnalysisJob, annotated_frame: Any) -> None:
        with job.preview_condition:
            if job.preview_subscribers <= 0:
                return
        encoded, buffer = cv2.imencode(
            ".jpg",
            annotated_frame,
            [int(cv2.IMWRITE_JPEG_QUALITY), 78],
        )
        if not encoded:
            return
        jpeg = buffer.tobytes()
        height, width = annotated_frame.shape[:2]
        with job.preview_condition:
            job.latest_preview_jpeg = jpeg
            job.frame_width = int(width)
            job.frame_height = int(height)
            job.frame_sequence += 1
            job.preview_condition.notify_all()

    def stream_preview(
        self,
        job: AnalysisJob,
        *,
        user_id: str | None = None,
        session_id: str | None = None,
        token_version: int | None = None,
        session_factory=None,
    ):
        from app.services.auth_sessions import is_live_principal_active
        from app.services.live_revocation import live_connection_registry

        last_sequence = 0
        condition = job.preview_condition
        stream_handle = live_connection_registry.register_stream(
            user_id=user_id,
            session_id=session_id,
            wake_condition=condition,
        )
        with condition:
            job.preview_subscribers += 1
        last_check = time.monotonic()
        try:
            while not stream_handle.is_cancelled:
                heartbeat = max(0.05, float(settings.live_session_heartbeat_seconds))
                wait_slice = min(15.0, heartbeat)
                jpeg: bytes | None = None
                sequence = last_sequence
                with condition:
                    condition.wait_for(
                        lambda: (
                            job.frame_sequence > last_sequence
                            or is_terminal_status(job.state)
                            or stream_handle.is_cancelled
                        ),
                        timeout=wait_slice,
                    )
                    if stream_handle.is_cancelled:
                        return
                    if job.frame_sequence > last_sequence:
                        jpeg = job.latest_preview_jpeg
                        sequence = job.frame_sequence
                    elif is_terminal_status(job.state):
                        return

                if user_id and token_version is not None and session_factory is not None:
                    now_m = time.monotonic()
                    if (now_m - last_check) >= heartbeat:
                        last_check = now_m
                        with session_factory() as check_db:
                            if not is_live_principal_active(
                                check_db,
                                user_id=user_id,
                                session_id=session_id,
                                token_version=token_version,
                            ):
                                return

                if jpeg is None:
                    if is_terminal_status(job.state):
                        return
                    continue
                last_sequence = sequence
                yield (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n"
                    + f"Content-Length: {len(jpeg)}\r\n".encode("ascii")
                    + b"\r\n"
                    + jpeg
                    + b"\r\n"
                )
        finally:
            live_connection_registry.unregister_stream(stream_handle)
            with condition:
                job.preview_subscribers = max(0, job.preview_subscribers - 1)
                condition.notify_all()

    # ------------------------------------------------------------------
    # Startup recovery
    # ------------------------------------------------------------------

    def recover_pending(self) -> int:
        """Safely recover interrupted or queued jobs in FIFO creation order on startup."""
        with self._queue_cond:
            self._closed = False
        try:
            with self._session_factory() as db:
                records = list(
                    db.scalars(
                        select(VideoAnalysisJob)
                        .where(VideoAnalysisJob.state.in_(DB_ACTIVE_STATE_VALUES))
                        .order_by(VideoAnalysisJob.created_at.asc())
                    )
                )
                jobs = [self._job_from_record(r) for r in records]
        except SQLAlchemyError as exc:
            msg = str(exc).lower()
            if "no such table" in msg or "does not exist" in msg:
                logger.warning("Skipping analysis recovery (table unavailable): %s", exc)
                return 0
            raise

        recovered = 0
        for job in jobs:
            raw_norm = normalize_job_status(job.state)
            if raw_norm == "CANCELLING":
                job.state = "CANCELLED"
                job.queue_position = None
                job.finished_at = utcnow().isoformat()
                self._persist(job)
                with self._lock:
                    self._jobs[job.id] = job
                continue

            eff_path = Path(job.effective_processing_path or job.path)
            if not eff_path.is_file():
                job.state = "FAILED"
                job.queue_position = None
                job.error = "Source/processing video is missing; interrupted job cannot restart."
                job.finished_at = utcnow().isoformat()
                self._persist(job)
                with self._lock:
                    self._jobs[job.id] = job
                continue

            if not Path(job.model_path).is_file():
                job.state = "FAILED"
                job.queue_position = None
                job.error = "Model weights file is missing; interrupted job cannot restart."
                job.finished_at = utcnow().isoformat()
                self._persist(job)
                with self._lock:
                    self._jobs[job.id] = job
                continue

            # Reset interrupted PROCESSING / QUEUED job cleanly for deterministic restart
            job.state = "QUEUED"
            job.progress = 0.0
            job.processed_frames = 0
            job.analyzed_frames_count = 0
            job.skipped_frames_count = 0
            job.results = []
            job.error = None
            job.started_at = None
            job.finished_at = None
            job.cancel = Event()

            for working in self.working_video_candidates(job):
                working.unlink(missing_ok=True)

            with self._queue_cond:
                self._jobs[job.id] = job
                if job.id not in self._queue_order:
                    self._queue_order.append(job.id)
                recovered += 1

        with self._queue_cond:
            changed = self._recompute_queue_positions_locked()
            for j in self._jobs.values():
                if j.canonical_status == "QUEUED" or j in changed:
                    try:
                        self._persist(j)
                    except Exception:
                        logger.exception("Failed persisting recovered job %s", j.id)
            if recovered > 0 and not self._paused:
                self._queue_cond.notify_all()

        if recovered > 0:
            self._ensure_dispatcher_started()
        logger.info("Analysis FIFO queue recovery completed: %s job(s) queued", recovered)
        return recovered

    # ------------------------------------------------------------------
    # Single-job execution through VideoAnalysisEngine
    # ------------------------------------------------------------------

    def _execute_job(self, job: AnalysisJob) -> None:
        if job.cancel.is_set():
            job.state = "CANCELLED"
            job.queue_position = None
            job.finished_at = utcnow().isoformat()
            self._persist(job)
            with job.preview_condition:
                job.preview_condition.notify_all()
            return

        if self._closed:
            job.state = "QUEUED"
            self._persist(job)
            return

        job.state = "PROCESSING"
        job.started_at = utcnow().isoformat()
        job.error = None
        job.output_video_error = None
        self._persist(job)

        inf_cfg = dict(job.inference_config or {})
        raw_selected = inf_cfg.get("selected_models")
        specs: list[EngineModelSpec] = []
        if isinstance(raw_selected, list) and raw_selected:
            for item in raw_selected:
                if not isinstance(item, dict) or not item.get("weights_path"):
                    continue
                wp = str(item["weights_path"])
                fmt_i = str(
                    item.get("model_format")
                    or ("onnx" if wp.lower().endswith(".onnx") else "pt")
                )
                specs.append(
                    EngineModelSpec(
                        model_id=item.get("model_id"),
                        model_name=str(item.get("model_name") or Path(wp).name),
                        model_role=str(item.get("model_role") or "general"),
                        model_format=fmt_i,
                        weights_path=wp,
                        model_sha256=item.get("model_sha256"),
                        confidence=float(item.get("confidence", job.confidence)),
                        iou=float(item.get("iou", 0.60 if fmt_i == "onnx" else 0.45)),
                        image_size=int(item.get("image_size", 640)),
                        device=str(item.get("device", settings.inference_device)),
                        intra_op_threads=int(
                            item.get("intra_op_threads", settings.onnx_intra_op_threads)
                        ),
                        inter_op_threads=int(
                            item.get("inter_op_threads", settings.onnx_inter_op_threads)
                        ),
                    )
                )

        if not specs:
            fmt_fallback = (
                "onnx"
                if job.model_path.lower().endswith(".onnx")
                else ("onnx" if job.model_format == "onnx" else "pt")
            )
            specs = [
                EngineModelSpec(
                    model_id=job.model_id,
                    model_name=job.model_name or Path(job.model_path).name,
                    model_role=job.model_role or "general",
                    model_format=fmt_fallback,
                    weights_path=job.model_path,
                    model_sha256=job.model_sha256,
                    confidence=float(job.confidence),
                    iou=float(inf_cfg.get("iou", 0.60 if fmt_fallback == "onnx" else 0.45)),
                    image_size=int(inf_cfg.get("image_size", 640)),
                    device=str(inf_cfg.get("device", settings.inference_device)),
                    intra_op_threads=int(
                        inf_cfg.get("intra_op_threads", settings.onnx_intra_op_threads)
                    ),
                    inter_op_threads=int(
                        inf_cfg.get("inter_op_threads", settings.onnx_inter_op_threads)
                    ),
                )
            ]
        spec = specs[0]

        out_video = self.managed_output_dir() / f"{job.id}_annotated.mp4"
        out_json = self.managed_results_dir() / f"{job.id}_results.json"
        last_db_checkpoint = utcnow()

        def _on_progress(update: dict[str, Any]) -> None:
            nonlocal last_db_checkpoint
            job.processed_frames = int(update["processed_frames"])
            job.total_frames = int(update["total_frames"])
            job.analyzed_frames_count = int(update["analyzed_frames_count"])
            job.skipped_frames_count = int(update["skipped_frames_count"])
            job.progress = float(update["progress"])
            job.processing_fps = float(update["processing_fps"])
            job.results = list(update["results"])
            job.frame_width = int(update.get("frame_width") or job.frame_width)
            job.frame_height = int(update.get("frame_height") or job.frame_height)
            if update.get("video_duration_s"):
                job.video_duration_s = float(update["video_duration_s"])
            if update.get("source_fps"):
                job.source_fps = float(update["source_fps"])
            if update.get("video_codec"):
                job.video_codec = str(update["video_codec"])

            now = utcnow()
            if (now - last_db_checkpoint).total_seconds() >= 2.0:
                try:
                    self._persist(job)
                except Exception:
                    logger.exception("Periodic checkpoint persist failed for job %s", job.id)
                last_db_checkpoint = now

        # Resolve effective F11 Vehicle Intelligence configuration (per-job override -> DB setting -> config default)
        from app.core.ai_containment import resolve_effective_make_model_enabled

        vi_effective: dict[str, Any] = {
            "enabled": settings.vehicle_intelligence_enabled,
            "anpr_enabled": settings.vehicle_anpr_enabled,
            "ocr_model": settings.vehicle_ocr_model,
            "attributes_enabled": settings.vehicle_attributes_enabled,
            "make_model_enabled": resolve_effective_make_model_enabled(settings.vehicle_make_model_enabled),
        }
        try:
            with self._session_factory() as db:
                from app.database.models import AppSetting

                vi_row = db.get(AppSetting, "vehicle_intelligence")
                if vi_row and isinstance(vi_row.value, dict):
                    vi_effective.update(vi_row.value)
        except Exception:
            pass
        if isinstance(inf_cfg.get("vehicle_intelligence"), dict):
            vi_effective.update(inf_cfg["vehicle_intelligence"])
        # Phase 0 AI-001 containment: hard-gate VehicleDINO off unless explicitly enabled via env policy.
        vi_effective["make_model_enabled"] = resolve_effective_make_model_enabled(
            vi_effective.get("make_model_enabled")
        )

        req = EngineRunRequest(
            job_id=job.id,
            source_filename=job.source_filename,
            original_video_path=Path(job.original_video_path or job.path),
            effective_processing_path=Path(job.effective_processing_path or job.path),
            output_video_path=out_video,
            results_json_path=out_json,
            model_spec=spec,
            model_specs=specs,
            sampling_fps=job.sampling_fps,
            cancel_event=job.cancel,
            is_manager_closed=lambda: self._closed,
            on_frame_preview=lambda frame: self._publish_preview(job, frame),
            on_progress=_on_progress,
            vehicle_intelligence_config=vi_effective,
        )

        vehicle_consensus_results: list[Any] = []
        try:
            outcome = self._engine.run_job(req)
            vehicle_consensus_results = list(outcome.get("vehicle_sightings_consensus") or [])
            status = outcome["status"]
            job.processed_frames = int(outcome.get("processed_frames", job.processed_frames))
            job.total_frames = int(outcome.get("total_frames", job.total_frames))
            job.analyzed_frames_count = int(
                outcome.get("analyzed_frames_count", job.analyzed_frames_count)
            )
            job.skipped_frames_count = int(
                outcome.get("skipped_frames_count", job.skipped_frames_count)
            )
            job.results = list(outcome.get("results", job.results))

            if status == "CANCELLED":
                job.state = "CANCELLED"
                job.queue_position = None
                job.finished_at = utcnow().isoformat()
            elif status == "INTERRUPTED":
                job.state = "QUEUED"
                job.finished_at = None
            else:
                job.state = "COMPLETED"
                job.progress = 100.0
                job.queue_position = None
                job.video_duration_s = outcome.get("video_duration_s", job.video_duration_s)
                job.source_fps = outcome.get("source_fps", job.source_fps)
                job.resolution_width = outcome.get("resolution_width", job.resolution_width)
                job.resolution_height = outcome.get("resolution_height", job.resolution_height)
                job.video_codec = outcome.get("video_codec", job.video_codec)
                job.processing_fps = outcome.get("processing_fps", job.processing_fps)
                job.output_video_path_str = outcome.get("output_video_path")
                job.output_video_error = outcome.get("output_video_error")
                job.results_json_path_str = outcome.get("results_json_path")
                job.detection_summary = dict(outcome.get("detection_summary") or {})
                job.proposed_events = dict(outcome.get("proposed_events") or {})
                job.runtime_stats = dict(outcome.get("runtime_stats") or {})
                job.finished_at = utcnow().isoformat()

        except Exception as exc:
            # Failure isolation: mark ONLY this job FAILED; queue continues automatically
            job.state = "FAILED"
            job.queue_position = None
            job.error = f"{type(exc).__name__}: {exc}"
            job.finished_at = utcnow().isoformat()
            logger.exception("Video analysis job %s failed (isolated)", job.id)

        finally:
            for working in self.working_video_candidates(job):
                working.unlink(missing_ok=True)
            with job.preview_condition:
                job.preview_condition.notify_all()
            try:
                self._persist(job)
            except Exception:
                logger.exception("Could not persist terminal job state for %s", job.id)

            if job.canonical_status == "COMPLETED":
                try:
                    with self._db_lock, self._session_factory() as db:
                        rec = db.get(VideoAnalysisJob, job.id)
                        if rec is not None:
                            ingest_completed_video_analysis_job(db, rec)
                            if vehicle_consensus_results:
                                from app.database.models import ObjectTrack
                                from app.services.vehicles.service import persist_track_vehicle_sighting

                                job_tracks = {
                                    str(t.tracker_track_id): t.id
                                    for t in db.scalars(
                                        select(ObjectTrack).where(ObjectTrack.job_id == rec.id)
                                    ).all()
                                    if t.tracker_track_id
                                }
                                try:
                                    with db.begin_nested():
                                        for cons in vehicle_consensus_results:
                                            persist_track_vehicle_sighting(
                                                db,
                                                cons,
                                                source_scope_key=f"job:{rec.id}:track:{cons.local_track_key}",
                                                site_id=rec.site_id,
                                                area_id=rec.area_id,
                                                site_zone_id=rec.site_zone_id,
                                                camera_inventory_id=rec.camera_inventory_id,
                                                camera_id=rec.camera_id,
                                                camera_name=rec.source_filename,
                                                source_id=rec.source_id,
                                                job_id=rec.id,
                                                track_id=job_tracks.get(str(cons.local_track_key)),
                                                timestamp_quality="PTS_DERIVED",
                                                created_by_id=str(rec.user_id) if rec.user_id else None,
                                                commit=False,
                                            )
                                except Exception:
                                    logger.exception(
                                        "F11 vehicle sighting persistence failed for job %s (SAVEPOINT rolled back; F02 preserved)",
                                        job.id,
                                    )
                            db.commit()
                            job.source_id = rec.source_id
                            job.model_provenance = dict(rec.model_provenance or {})
                            job.f02_ingested_at = format_datetime(rec.f02_ingested_at)
                            job.f02_ingest_status = rec.f02_ingest_status
                            job.f02_ingest_error = rec.f02_ingest_error
                            job.f05_evaluation_status = rec.f05_evaluation_status
                            job.f05_evaluation_error = rec.f05_evaluation_error
                except Exception as exc:
                    from app.services.connectivity.security import redact_secrets

                    err_msg = redact_secrets(f"{type(exc).__name__}: {exc}")[:500]
                    logger.exception("F02 observation ingestion failed for job %s", job.id)
                    job.f02_ingest_status = "FAILED"
                    job.f02_ingest_error = err_msg
                    try:
                        with self._db_lock, self._session_factory() as err_db:
                            failed_rec = err_db.get(VideoAnalysisJob, job.id)
                            if failed_rec is not None:
                                failed_rec.f02_ingest_status = "FAILED"
                                failed_rec.f02_ingest_error = err_msg
                                err_db.commit()
                    except Exception:
                        logger.exception("Could not persist F02 FAILED ingestion status for job %s", job.id)

    # ------------------------------------------------------------------
    # Shutdown
    # ------------------------------------------------------------------

    def shutdown(self) -> None:
        thread: Thread | None = None
        with self._queue_cond:
            if self._closed:
                return
            self._closed = True
            thread = self._dispatcher_thread
            self._queue_cond.notify_all()
            for job in self._jobs.values():
                with job.preview_condition:
                    job.preview_condition.notify_all()
        if thread is not None and thread.is_alive():
            thread.join(timeout=3.0)
        self._engine.release_cached_models()


analysis_manager = AnalysisManager(workers=settings.analysis_worker_concurrency)
