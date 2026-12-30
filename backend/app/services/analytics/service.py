"""F05 integration service: F02 recorded-job evaluation, bounded live coordinator, and summaries."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import logging
import threading
import time
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.database.models import (
    Camera,
    CameraAnalyticsRegion,
    CameraConnection,
    CameraInventory,
    Detection,
    Event,
    EventDetection,
    EventTrack,
    ObjectTrack,
    Site,
    SiteArea,
    SiteZone,
    TrackObservation,
    User,
    VideoAnalysisJob,
)
from app.services.analytics.engine import (
    AnalyticsEventType,
    DerivedAnalyticsEvent,
    RegionEvalState,
    RegionRuleSpec,
    SpatialAnalyticsEngine,
    SpatialObservation,
)
from app.services.analytics.regions import region_to_rule_spec, serialize_region
from app.services.observations.authorization import (
    resolve_job_ownership,
    visible_event_condition,
)
from app.services.observations.service import (
    EffectiveReviewStatus,
    EventOrigin,
    ProvenanceStatus,
)
from app.services.observations.timestamps import TimestampQuality

logger = logging.getLogger(__name__)

F05_EVENT_TYPES = tuple(e.value for e in AnalyticsEventType)
MULTI_CAMERA_DISCLAIMER = (
    "Aggregated counts reflect per-camera tracked observations and may count the same "
    "person or vehicle across overlapping camera views. VIMAS does not perform cross-camera "
    "person identification or re-identification."
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def persist_derived_analytics_events(
    db: Session,
    derived_events: list[DerivedAnalyticsEvent],
    *,
    source_id: str | None = None,
    job_id: str | None = None,
    camera_id: str | None = None,
    snapshot_path: str | None = None,
) -> list[Event]:
    """Persist derived F05 events idempotently into canonical F02 Event + EventTrack/EventDetection tables."""
    if not derived_events:
        return []

    keys = [ev.idempotency_key for ev in derived_events]
    existing_by_key = {
        e.idempotency_key: e
        for e in db.scalars(select(Event).where(Event.idempotency_key.in_(keys))).all()
        if e.idempotency_key
    }

    vis_scope, vis_owner = resolve_job_ownership(db, job_id)
    created: list[Event] = []
    for dev in derived_events:
        if dev.idempotency_key in existing_by_key:
            continue

        proposal = {
            "event_type": dev.event_type.value,
            "region_id": dev.region_id,
            "region_name": dev.region_name,
            "region_config_version": dev.region_config_version,
            "object_class": dev.object_class,
            "confidence": dev.confidence,
            "severity": dev.severity,
            "measured_value": dev.measured_value,
            "crossing_direction": dev.crossing_direction,
            "movement_direction": dev.movement_direction,
            "start_timestamp_s": dev.start_timestamp_s,
            "end_timestamp_s": dev.end_timestamp_s,
            "timestamp_quality": dev.timestamp_quality,
            "timestamp_uncertain": dev.timestamp_uncertain,
        }

        row = Event(
            camera_id=camera_id,
            object_class=dev.object_class,
            confidence=dev.confidence,
            severity=dev.severity,
            title=dev.title,
            explanation=dev.explanation,
            status="new",
            snapshot_path=snapshot_path,
            occurred_at=dev.occurred_at,
            event_type=dev.event_type.value,
            origin=EventOrigin.RULE_ENGINE.value,
            provenance_status=ProvenanceStatus.MODEL_PROPOSED.value,
            effective_review_status=EffectiveReviewStatus.UNREVIEWED.value,
            source_id=source_id,
            job_id=job_id,
            visibility_scope=vis_scope,
            owner_user_id=vis_owner,
            site_id=dev.site_id,
            area_id=dev.area_id,
            site_zone_id=dev.site_zone_id,
            camera_inventory_id=dev.camera_inventory_id,
            analytics_region_id=dev.region_id,
            model_id=dev.model_id,
            model_snapshot_id=dev.model_snapshot_id,
            start_pts=dev.start_pts,
            end_pts=dev.end_pts,
            time_base_num=dev.time_base_num,
            time_base_den=dev.time_base_den,
            start_timestamp_s=dev.start_timestamp_s,
            end_timestamp_s=dev.end_timestamp_s,
            timestamp_quality=dev.timestamp_quality,
            original_proposal_json=proposal,
            idempotency_key=dev.idempotency_key,
            metadata_json={
                "analytics_phase": "F05",
                "region_id": dev.region_id,
                "region_name": dev.region_name,
                "region_config_version": dev.region_config_version,
                "track_key": dev.track_key,
                "measured_value": dev.measured_value,
                "crossing_direction": dev.crossing_direction,
                "movement_direction": dev.movement_direction,
                "timestamp_uncertain": dev.timestamp_uncertain,
            },
        )
        db.add(row)
        db.flush()

        for tid in dict.fromkeys(dev.supporting_track_ids):
            db.add(EventTrack(event_id=row.id, track_id=tid))
        for did in dict.fromkeys(dev.supporting_detection_ids):
            db.add(EventDetection(event_id=row.id, detection_id=did, link_role="analytics_evidence"))

        existing_by_key[dev.idempotency_key] = row
        created.append(row)

    if created:
        db.flush()
    return created


def evaluate_recorded_job_analytics(
    db: Session,
    *,
    job: VideoAnalysisJob,
    camera_inventory_id: str | None = None,
    region_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Evaluate enabled F05 regions over canonical persisted F02 TrackObservations for a completed job.

    Performs ZERO video decoding and ZERO additional AI model inference.
    """
    eff_cam_inv_id = camera_inventory_id or job.camera_inventory_id
    if not eff_cam_inv_id:
        return {
            "job_id": job.id,
            "camera_inventory_id": None,
            "evaluated_regions": 0,
            "observations_evaluated": 0,
            "events_created": 0,
            "region_snapshots": [],
            "reason": "Job is not linked to an F01 camera_inventory_id; select a camera to evaluate regions.",
        }

    reg_stmt = select(CameraAnalyticsRegion).where(
        CameraAnalyticsRegion.camera_inventory_id == eff_cam_inv_id,
        CameraAnalyticsRegion.status == "ACTIVE",
        CameraAnalyticsRegion.enabled.is_(True),
    )
    if region_ids:
        reg_stmt = reg_stmt.where(CameraAnalyticsRegion.id.in_(region_ids))
    regions = db.scalars(reg_stmt.order_by(CameraAnalyticsRegion.created_at.asc())).all()
    if not regions:
        return {
            "job_id": job.id,
            "camera_inventory_id": eff_cam_inv_id,
            "evaluated_regions": 0,
            "observations_evaluated": 0,
            "events_created": 0,
            "region_snapshots": [],
            "reason": "No enabled analytics regions configured for this camera.",
        }

    # Batched query loading active (non-SUPERSEDED) F02 ObjectTracks + TrackObservations + Detection metadata
    tracks = db.scalars(
        select(ObjectTrack)
        .where(
            ObjectTrack.job_id == job.id,
            ObjectTrack.lifecycle_state != "SUPERSEDED",
        )
        .order_by(ObjectTrack.first_timestamp_s.asc(), ObjectTrack.id.asc())
    ).all()
    if not tracks:
        return {
            "job_id": job.id,
            "camera_inventory_id": eff_cam_inv_id,
            "evaluated_regions": len(regions),
            "observations_evaluated": 0,
            "events_created": 0,
            "region_snapshots": [
                {
                    "region_id": r.id,
                    "region_name": r.name,
                    "evaluation_state": RegionEvalState.NO_OBSERVATIONS.value,
                    "occupancy_available": False,
                    "current_occupancy": None,
                }
                for r in regions
            ],
            "reason": "No canonical F02 tracks exist for this analysis job.",
        }

    track_by_id = {t.id: t for t in tracks}
    obs_rows = db.scalars(
        select(TrackObservation)
        .where(TrackObservation.track_id.in_(list(track_by_id.keys())))
        .order_by(
            TrackObservation.source_timestamp_s.asc(),
            TrackObservation.sequence_index.asc(),
            TrackObservation.id.asc(),
        )
    ).all()
    det_ids = [o.detection_id for o in obs_rows if o.detection_id]
    det_by_id = (
        {
            d.id: d
            for d in db.scalars(select(Detection).where(Detection.id.in_(det_ids))).all()
        }
        if det_ids
        else {}
    )

    source_key = f"job:{job.id}"
    spatial_obs: list[SpatialObservation] = []
    max_ts_s: float | None = None
    for row in obs_rows:
        tr = track_by_id.get(row.track_id)
        if tr is None:
            continue
        det = det_by_id.get(row.detection_id) if row.detection_id else None
        ts_val = row.source_timestamp_s
        if ts_val is not None and (max_ts_s is None or ts_val > max_ts_s):
            max_ts_s = ts_val
        spatial_obs.append(
            SpatialObservation(
                source_key=source_key,
                track_key=f"{source_key}:{tr.model_role}:{tr.tracker_track_id}",
                class_name=tr.class_name,
                confidence=float(row.confidence),
                bbox_x1=float(row.bbox_x1),
                bbox_y1=float(row.bbox_y1),
                bbox_x2=float(row.bbox_x2),
                bbox_y2=float(row.bbox_y2),
                timestamp_s=ts_val,
                observed_at=row.observed_at,
                timestamp_quality=(
                    det.timestamp_quality if det else TimestampQuality.UNKNOWN.value
                ),
                frame_index=row.source_frame_index,
                pts=row.source_pts,
                time_base_num=det.time_base_num if det else None,
                time_base_den=det.time_base_den if det else None,
                object_track_id=tr.id,
                detection_id=row.detection_id,
                model_id=tr.model_id,
                model_snapshot_id=tr.model_snapshot_id,
            )
        )

    engine = SpatialAnalyticsEngine()
    specs = [region_to_rule_spec(r) for r in regions]
    derived = engine.process_batch(spatial_obs, specs)
    persisted = persist_derived_analytics_events(
        db,
        derived,
        source_id=job.source_id,
        job_id=job.id,
        camera_id=job.camera_id,
    )
    snapshots = [
        engine.get_region_snapshot(source_key, sp, current_timestamp_s=max_ts_s)
        for sp in specs
    ]
    return {
        "job_id": job.id,
        "camera_inventory_id": eff_cam_inv_id,
        "evaluated_regions": len(specs),
        "observations_evaluated": len(spatial_obs),
        "events_created": len(persisted),
        "event_ids": [e.id for e in persisted],
        "region_snapshots": snapshots,
    }


def persist_live_analytics_events(
    db: Session,
    *,
    camera: Any | None,
    session_id: str,
    frame_sequence: int,
    frame_width: int,
    frame_height: int,
    observed_at: datetime,
    normalized_detections: list[dict[str, Any]],
    general_model_cfg: dict[str, Any] | None,
    fire_model_cfg: dict[str, Any] | None,
    derived_events: list[DerivedAnalyticsEvent],
    snapshot_file: Any | None = None,
) -> list[Event]:
    """Persist live F05 events with full F02 MediaSource, ObjectTrack, Detection, and Snapshot EvidenceAsset lineage."""
    if not derived_events:
        return []

    from pathlib import Path
    from app.services.observations.service import (
        EvidenceType,
        SourceType,
        ingest_detection_batch,
        register_evidence_asset,
        resolve_or_create_media_source,
        resolve_or_create_model_snapshot,
    )

    source_id: str | None = None
    tracks_by_suffix: dict[tuple[str, str], str] = {}
    dets_by_track_and_class: dict[tuple[str, str], str] = {}
    dets_by_class: dict[str, list[str]] = {}
    snap_path_obj = Path(snapshot_file) if snapshot_file else None

    if camera is not None:
        source = resolve_or_create_media_source(
            db,
            source_type=SourceType.LIVE_CAMERA.value,
            display_name=camera.name,
            width=frame_width,
            height=frame_height,
            timestamp_quality=TimestampQuality.LIVE_WALLCLOCK.value,
            site_id=camera.site_id,
            area_id=camera.area_id,
            site_zone_id=camera.site_zone_id,
            camera_inventory_id=camera.camera_inventory_id,
            camera_id=camera.id,
            metadata_json={
                "camera_location": camera.location,
                "camera_source_type": camera.source_type,
            },
        )
        source_id = source.id

        snapshots_by_key: dict[str, Any] = {}
        for cfg in (general_model_cfg, fire_model_cfg):
            if not cfg:
                continue
            wp = str(cfg.get("weights_path") or "")
            fmt = "onnx" if wp.lower().endswith(".onnx") else "pt"
            snap = resolve_or_create_model_snapshot(
                db,
                model_id=cfg.get("id"),
                model_name=str(cfg.get("name") or Path(wp).name or "YOLO"),
                model_role=str(cfg.get("role") or "general"),
                model_format=fmt,
                confidence_threshold=float(cfg.get("confidence", 0.35)),
                iou_threshold=float(cfg.get("iou", 0.45)),
                input_size=int(cfg.get("image_size", 640)),
            )
            snapshots_by_key[snap.model_role] = snap
            if snap.model_id:
                snapshots_by_key[snap.model_id] = snap

        default_snap = next(iter(snapshots_by_key.values())) if snapshots_by_key else resolve_or_create_model_snapshot(
            db,
            model_id=None,
            model_name="Live Detector",
            model_role="general",
            model_format="pt",
            confidence_threshold=0.35,
            iou_threshold=0.45,
        )

        if normalized_detections:
            prepared_dets = [
                {
                    **det,
                    **(
                        {"class_id": 0}
                        if det.get("class_id") is None and det.get("class_name")
                        else {}
                    ),
                    "frame_width": frame_width,
                    "frame_height": frame_height,
                    "source_frame_index": frame_sequence,
                    "timestamp_quality": TimestampQuality.LIVE_WALLCLOCK.value,
                    "observed_at": observed_at,
                    "processing_timestamp": observed_at,
                    "detection_ordinal": ord_idx,
                }
                for ord_idx, det in enumerate(normalized_detections)
            ]
            batch_res = ingest_detection_batch(
                db,
                source=source,
                detections=prepared_dets,
                default_snapshot=default_snap,
                snapshots_by_key=snapshots_by_key,
                job_id=None,
                scope_prefix=f"live:{camera.id}:{session_id}:seq:{frame_sequence}",
                track_scope=f"live:{camera.id}:{session_id}",
                tracker_type="centroid_tracker",
                batch_size=200,
            )
            det_rows: list[Detection] = batch_res["detections"]
            tracks_map = batch_res["tracks"]
            for (role, tid), tr_obj in tracks_map.items():
                tracks_by_suffix[(str(role), str(tid))] = tr_obj.id
            for idx, det in enumerate(normalized_detections):
                if idx >= len(det_rows):
                    break
                d_row = det_rows[idx]
                cls_l = str(det.get("class_name") or "").strip().lower()
                dets_by_class.setdefault(cls_l, []).append(d_row.id)
                role = str(det.get("source_model") or "general")
                tid = det.get("tracking_id")
                if tid is not None:
                    dets_by_track_and_class[(role, str(tid))] = d_row.id

    enriched_events: list[DerivedAnalyticsEvent] = []
    for dev in derived_events:
        sup_tracks = list(dev.supporting_track_ids)
        sup_dets = list(dev.supporting_detection_ids)
        if dev.track_key:
            parts = dev.track_key.rsplit(":", 2)
            if len(parts) == 3:
                role_part, tid_part = parts[1], parts[2]
                tr_id = tracks_by_suffix.get((role_part, tid_part))
                if tr_id and tr_id not in sup_tracks:
                    sup_tracks.append(tr_id)
                d_id = dets_by_track_and_class.get((role_part, tid_part))
                if d_id and d_id not in sup_dets:
                    sup_dets.append(d_id)
        if not sup_dets and dev.object_class:
            for d_id in dets_by_class.get(dev.object_class.strip().lower(), []):
                if d_id not in sup_dets:
                    sup_dets.append(d_id)
        if tuple(sup_tracks) != dev.supporting_track_ids or tuple(sup_dets) != dev.supporting_detection_ids:
            enriched_events.append(
                replace(
                    dev,
                    supporting_track_ids=tuple(sup_tracks),
                    supporting_detection_ids=tuple(sup_dets),
                )
            )
        else:
            enriched_events.append(dev)

    persisted = persist_derived_analytics_events(
        db,
        enriched_events,
        source_id=source_id,
        camera_id=camera.id if camera is not None else None,
        snapshot_path=str(snap_path_obj) if snap_path_obj else None,
    )
    if snap_path_obj is not None and snap_path_obj.is_file():
        for ev in persisted:
            register_evidence_asset(
                db,
                asset_type=EvidenceType.SNAPSHOT_IMAGE.value,
                file_path=snap_path_obj,
                display_name=snap_path_obj.name,
                mime_type="image/jpeg",
                is_original=False,
                source_id=source_id,
                event_id=ev.id,
                frame_index=frame_sequence,
                provenance="f05_live_spatial_analytics",
                idempotency_key=f"evidence:event:{ev.id}:snapshot",
            )
    return persisted


class LiveSpatialAnalyticsCoordinator:
    """Bounded, thread-safe in-memory coordinator for canonical Live Monitoring frames.

    Evaluates F05 regions inline from MonitoringService's already-tracked detections without
    opening a second stream, running a second YOLO pass, or writing per-frame DB state.
    """

    def __init__(self, *, max_sources: int = 32, cache_ttl_seconds: float = 15.0) -> None:
        self._lock = threading.RLock()
        self._engine = SpatialAnalyticsEngine()
        self._max_sources = max(4, int(max_sources))
        self._cache_ttl = float(cache_ttl_seconds)
        # camera_inventory_id -> (cached_at_mono, list[RegionRuleSpec])
        self._rule_cache: dict[str, tuple[float, list[RegionRuleSpec]]] = {}
        # camera_inventory_id -> monotonic invalidation epoch preventing TOCTOU cache races
        self._cache_epoch: dict[str, int] = {}
        # camera_inventory_id -> active live source_key
        self._active_source_by_cam: dict[str, str] = {}
        self._uses_monotonic: dict[str, bool] = {}
        self._last_frame_mono: dict[str, float] = {}

    def invalidate_camera(self, camera_inventory_id: str) -> None:
        with self._lock:
            self._cache_epoch[camera_inventory_id] = self._cache_epoch.get(camera_inventory_id, 0) + 1
            self._rule_cache.pop(camera_inventory_id, None)

    def invalidate_region(self, camera_inventory_id: str, region_id: str) -> None:
        with self._lock:
            self._cache_epoch[camera_inventory_id] = self._cache_epoch.get(camera_inventory_id, 0) + 1
            self._rule_cache.pop(camera_inventory_id, None)
            self._engine.reset_region(region_id)

    def reset_camera(self, camera_inventory_id: str) -> None:
        with self._lock:
            src_key = self._active_source_by_cam.pop(camera_inventory_id, None)
            self._uses_monotonic.pop(camera_inventory_id, None)
            self._last_frame_mono.pop(camera_inventory_id, None)
            if src_key:
                self._engine.reset_source(src_key)

    def clear_all(self) -> None:
        with self._lock:
            for src_key in list(self._active_source_by_cam.values()):
                self._engine.reset_source(src_key)
            self._active_source_by_cam.clear()
            self._uses_monotonic.clear()
            self._last_frame_mono.clear()
            for cam_id in list(self._cache_epoch.keys()) + list(self._rule_cache.keys()):
                self._cache_epoch[cam_id] = self._cache_epoch.get(cam_id, 0) + 1
            self._rule_cache.clear()

    def _load_rules_cached(
        self,
        db: Session | None,
        camera_inventory_id: str,
        *,
        session_factory: Any = None,
    ) -> list[RegionRuleSpec]:
        now_m = time.monotonic()
        with self._lock:
            cached = self._rule_cache.get(camera_inventory_id)
            if cached is not None and (now_m - cached[0]) <= self._cache_ttl:
                return cached[1]
            epoch_before = self._cache_epoch.get(camera_inventory_id, 0)

        if db is not None:
            rows = db.scalars(
                select(CameraAnalyticsRegion).where(
                    CameraAnalyticsRegion.camera_inventory_id == camera_inventory_id,
                    CameraAnalyticsRegion.status == "ACTIVE",
                    CameraAnalyticsRegion.enabled.is_(True),
                )
            ).all()
            specs = [region_to_rule_spec(r) for r in rows]
        elif session_factory is not None:
            with session_factory() as local_db:
                rows = local_db.scalars(
                    select(CameraAnalyticsRegion).where(
                        CameraAnalyticsRegion.camera_inventory_id == camera_inventory_id,
                        CameraAnalyticsRegion.status == "ACTIVE",
                        CameraAnalyticsRegion.enabled.is_(True),
                    )
                ).all()
                specs = [region_to_rule_spec(r) for r in rows]
        else:
            specs = []
        with self._lock:
            # Never store stale DB results if invalidate_camera/invalidate_region ran concurrently!
            if self._cache_epoch.get(camera_inventory_id, 0) == epoch_before:
                if len(self._rule_cache) >= self._max_sources:
                    oldest = min(self._rule_cache.items(), key=lambda kv: kv[1][0])[0]
                    self._rule_cache.pop(oldest, None)
                self._rule_cache[camera_inventory_id] = (now_m, specs)
        return specs

    def process_live_frame(
        self,
        db: Session | None,
        *,
        camera_inventory_id: str,
        session_id: str,
        observed_at: datetime,
        frame_sequence: int,
        normalized_detections: list[dict[str, Any]],
        model_id: str | None = None,
        session_factory: Any = None,
        monotonic_s: float | None = None,
    ) -> list[DerivedAnalyticsEvent]:
        """Evaluate already-tracked live detections against enabled F05 regions in memory."""
        specs = self._load_rules_cached(
            db,
            camera_inventory_id,
            session_factory=session_factory,
        )
        if not specs:
            return []

        source_key = f"live:{camera_inventory_id}:{session_id}"
        with self._lock:
            prev_src = self._active_source_by_cam.get(camera_inventory_id)
            if prev_src and prev_src != source_key:
                self._engine.reset_source(prev_src)
            self._active_source_by_cam[camera_inventory_id] = source_key
            self._uses_monotonic[camera_inventory_id] = monotonic_s is not None
            self._last_frame_mono[camera_inventory_id] = time.monotonic()

            ts_value = float(monotonic_s) if monotonic_s is not None else observed_at.timestamp()
            obs_batch: list[SpatialObservation] = []
            for det in normalized_detections:
                tid = det.get("tracking_id")
                bbox = det.get("bbox") or {}
                if not tid or not all(k in bbox for k in ("x1", "y1", "x2", "y2")):
                    continue
                role = str(det.get("source_model") or "general")
                obs_batch.append(
                    SpatialObservation(
                        source_key=source_key,
                        track_key=f"{source_key}:{role}:{tid}",
                        class_name=str(det.get("class_name") or "unknown"),
                        confidence=float(det.get("confidence", 0.0)),
                        bbox_x1=float(bbox["x1"]),
                        bbox_y1=float(bbox["y1"]),
                        bbox_x2=float(bbox["x2"]),
                        bbox_y2=float(bbox["y2"]),
                        timestamp_s=ts_value,
                        observed_at=observed_at,
                        timestamp_quality=TimestampQuality.LIVE_WALLCLOCK.value,
                        frame_index=frame_sequence,
                        model_id=model_id,
                    )
                )

            if not obs_batch:
                # FNC-006: Never return early on empty live frames! Update heartbeat and
                # expire departed tracks so occupancy decays cleanly to 0 without going STALE.
                self._engine.advance_empty_frame(
                    source_key,
                    specs,
                    timestamp_s=ts_value,
                    observed_at=observed_at,
                    timestamp_quality=TimestampQuality.LIVE_WALLCLOCK.value,
                )
                return []

            emitted = self._engine.process_batch(obs_batch, specs)
            # Also advance heartbeat & expire stale tracks for rules whose class/confidence
            # filter matched zero detections in this frame.
            unmatched_rules = [
                sp
                for sp in specs
                if sp.enabled
                and not any(
                    (not sp.eligible_classes or o.class_name.strip().lower() in sp.eligible_classes)
                    and o.confidence >= sp.min_confidence
                    for o in obs_batch
                )
            ]
            if unmatched_rules:
                self._engine.advance_empty_frame(
                    source_key,
                    unmatched_rules,
                    timestamp_s=ts_value,
                    observed_at=observed_at,
                    timestamp_quality=TimestampQuality.LIVE_WALLCLOCK.value,
                )
            return emitted

    def get_live_region_snapshot(
        self,
        camera_inventory_id: str,
        rule: RegionRuleSpec,
        *,
        current_monotonic_s: float | None = None,
        current_wall_time: datetime | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            src_key = self._active_source_by_cam.get(camera_inventory_id)
            if not src_key:
                return self._engine.get_region_snapshot(f"live:{camera_inventory_id}:none", rule)
            if self._uses_monotonic.get(camera_inventory_id, False):
                mono_now = current_monotonic_s if current_monotonic_s is not None else time.monotonic()
                return self._engine.get_region_snapshot(
                    src_key,
                    rule,
                    current_timestamp_s=mono_now,
                    current_wall_time=current_wall_time or _utcnow(),
                )
            return self._engine.get_region_snapshot(
                src_key,
                rule,
                current_wall_time=current_wall_time or _utcnow(),
            )

    def diagnostics(self) -> dict[str, Any]:
        with self._lock:
            return {
                "active_live_sources": len(self._active_source_by_cam),
                "cached_rule_cameras": len(self._rule_cache),
                **self._engine.state_counts(),
            }


live_spatial_analytics = LiveSpatialAnalyticsCoordinator()


def get_camera_analytics_status(
    db: Session,
    *,
    camera_inventory_id: str,
    user: User,
    window_hours: int = 24,
) -> dict[str, Any]:
    """Return truthful configured/enabled/receiving/evaluating/stale/unavailable status for one camera."""
    cam = db.get(CameraInventory, camera_inventory_id)
    if cam is None:
        raise LookupError("Camera inventory record not found.")

    conn = db.scalar(
        select(CameraConnection).where(CameraConnection.camera_inventory_id == cam.id)
    )
    regions = db.scalars(
        select(CameraAnalyticsRegion)
        .where(
            CameraAnalyticsRegion.camera_inventory_id == cam.id,
            CameraAnalyticsRegion.status == "ACTIVE",
        )
        .order_by(CameraAnalyticsRegion.created_at.asc())
    ).all()

    cutoff = _utcnow() - timedelta(hours=max(1, int(window_hours)))
    ev_stmt = select(Event.event_type, func.count()).where(
        Event.camera_inventory_id == cam.id,
        Event.event_type.in_(F05_EVENT_TYPES),
        Event.occurred_at >= cutoff,
    )
    vis_cond = visible_event_condition(user)
    if vis_cond is not None:
        ev_stmt = ev_stmt.where(vis_cond)

    event_counts_by_type = {
        et: int(cnt) for et, cnt in db.execute(ev_stmt.group_by(Event.event_type)).all()
    }

    region_statuses: list[dict[str, Any]] = []
    any_evaluating = False
    any_stale = False
    for reg in regions:
        spec = region_to_rule_spec(reg)
        snap = live_spatial_analytics.get_live_region_snapshot(cam.id, spec)
        if snap["evaluation_state"] == RegionEvalState.EVALUATING.value:
            any_evaluating = True
        elif snap["evaluation_state"] == RegionEvalState.STALE_OBSERVATIONS.value:
            any_stale = True
        region_statuses.append(
            {
                **snap,
                "geometry_type": reg.geometry_type,
                "enabled": reg.enabled,
            }
        )

    if not regions:
        overall = "not_configured"
    elif not any(r.enabled for r in regions):
        overall = "configured_disabled"
    elif any_evaluating:
        overall = "evaluating"
    elif any_stale:
        overall = "stale_observations"
    elif conn is None or conn.connection_state in ("NOT_CONFIGURED", "DISABLED"):
        overall = "unavailable_camera_not_connected"
    else:
        overall = "no_current_observations"

    return {
        "camera_inventory_id": cam.id,
        "camera_code": cam.code,
        "camera_name": cam.name,
        "connection_state": conn.connection_state if conn else "NOT_CONFIGURED",
        "overall_status": overall,
        "configured_regions": len(regions),
        "enabled_regions": sum(1 for r in regions if r.enabled),
        "window_hours": window_hours,
        "event_counts_by_type": event_counts_by_type,
        "regions": region_statuses,
        "coordinator_diagnostics": live_spatial_analytics.diagnostics(),
    }


def get_analytics_summary(
    db: Session,
    *,
    user: User,
    site_id: str | None = None,
    area_id: str | None = None,
    zone_id: str | None = None,
    camera_inventory_id: str | None = None,
    window_hours: int = 24,
) -> dict[str, Any]:
    """Batched occupancy/event count summary across scoped cameras with explicit cross-camera disclaimer."""
    reg_stmt = select(CameraAnalyticsRegion).where(CameraAnalyticsRegion.status == "ACTIVE")
    if site_id:
        reg_stmt = reg_stmt.where(CameraAnalyticsRegion.site_id == site_id)
    if area_id:
        reg_stmt = reg_stmt.where(CameraAnalyticsRegion.area_id == area_id)
    if zone_id:
        reg_stmt = reg_stmt.where(CameraAnalyticsRegion.site_zone_id == zone_id)
    if camera_inventory_id:
        reg_stmt = reg_stmt.where(CameraAnalyticsRegion.camera_inventory_id == camera_inventory_id)
    regions = db.scalars(reg_stmt.order_by(CameraAnalyticsRegion.created_at.asc())).all()

    cutoff = _utcnow() - timedelta(hours=max(1, int(window_hours)))
    ev_stmt = select(Event.event_type, func.count()).where(
        Event.event_type.in_(F05_EVENT_TYPES),
        Event.occurred_at >= cutoff,
    )
    vis_cond = visible_event_condition(user)
    if vis_cond is not None:
        ev_stmt = ev_stmt.where(vis_cond)
    if site_id:
        ev_stmt = ev_stmt.where(Event.site_id == site_id)
    if area_id:
        ev_stmt = ev_stmt.where(Event.area_id == area_id)
    if zone_id:
        ev_stmt = ev_stmt.where(Event.site_zone_id == zone_id)
    if camera_inventory_id:
        ev_stmt = ev_stmt.where(Event.camera_inventory_id == camera_inventory_id)

    event_totals = {
        et: int(cnt) for et, cnt in db.execute(ev_stmt.group_by(Event.event_type)).all()
    }

    cam_ids = {r.camera_inventory_id for r in regions}
    cams_by_id = (
        {
            c.id: c
            for c in db.scalars(select(CameraInventory).where(CameraInventory.id.in_(cam_ids))).all()
        }
        if cam_ids
        else {}
    )

    evaluating_occupancy_total = 0
    evaluating_region_count = 0
    region_cards: list[dict[str, Any]] = []
    for r in regions:
        spec = region_to_rule_spec(r)
        snap = live_spatial_analytics.get_live_region_snapshot(r.camera_inventory_id, spec)
        if snap["occupancy_available"] and snap["current_occupancy"] is not None:
            evaluating_occupancy_total += int(snap["current_occupancy"])
            evaluating_region_count += 1
        cam = cams_by_id.get(r.camera_inventory_id)
        region_cards.append(
            {
                **snap,
                "camera_inventory_id": r.camera_inventory_id,
                "camera_code": cam.code if cam else None,
                "camera_name": cam.name if cam else None,
                "geometry_type": r.geometry_type,
                "enabled": r.enabled,
            }
        )

    return {
        "window_hours": window_hours,
        "configured_regions": len(regions),
        "enabled_regions": sum(1 for r in regions if r.enabled),
        "evaluating_regions": evaluating_region_count,
        "camera_observation_occupancy_total": (
            evaluating_occupancy_total if evaluating_region_count > 0 else None
        ),
        "occupancy_available": evaluating_region_count > 0,
        "event_totals": {
            "zone_entries": event_totals.get(AnalyticsEventType.ZONE_ENTRY.value, 0),
            "zone_exits": event_totals.get(AnalyticsEventType.ZONE_EXIT.value, 0),
            "line_crossings": event_totals.get(AnalyticsEventType.LINE_CROSSING.value, 0),
            "dwell_events": event_totals.get(AnalyticsEventType.DWELL_THRESHOLD.value, 0),
            "occupancy_threshold_events": event_totals.get(
                AnalyticsEventType.OCCUPANCY_THRESHOLD.value, 0
            ),
        },
        "regions": region_cards,
        "multi_camera_disclaimer": MULTI_CAMERA_DISCLAIMER,
    }
