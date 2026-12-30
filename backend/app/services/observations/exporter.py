"""F02 Phase H — Versioned JSON and JSONL export & schema validator.

Guarantees
----------
* Versioned export contract (``schema_id="vimas.f02.observations.v1"``, ``schema_version="1.0.0"``).
* Full referential consistency across sources, jobs, model snapshots, detections, tracks,
  candidate events, evidence assets, and append-only human reviews.
* Zero secrets, credentials, or raw server filesystem paths (all media references use
  managed ``vimas://<domain>/<key>`` URIs and authorized API ``content_url`` paths).
* Preserves explicit distinction between ``MODEL_PROPOSED`` predictions and ``HUMAN_VERIFIED``
  reviews, and between original media and normalized/annotated derivatives.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any, Iterator

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.database.models import (
    Detection,
    Event,
    EventDetection,
    EventTrack,
    EvidenceAsset,
    MediaSource,
    ModelSnapshot,
    ObjectTrack,
    ReviewRecord,
    TrackObservation,
    User,
    VideoAnalysisJob,
)
from app.services.observations.authorization import (
    assert_event_visible,
    assert_job_visible,
    assert_source_visible,
    is_admin,
    owned_job_ids_subquery,
    visible_detection_condition,
    visible_event_condition,
    visible_evidence_condition,
    visible_review_condition,
    visible_track_condition,
)
from app.services.observations.service import (
    serialize_detection,
    serialize_event_summary,
    serialize_evidence_asset,
    serialize_media_source,
    serialize_model_snapshot,
    serialize_review_record,
    serialize_track,
)

F02_EXPORT_SCHEMA_ID = "vimas.f02.observations.v1"
F02_EXPORT_SCHEMA_VERSION = "1.0.0"

_RAW_PATH_RE = re.compile(r"(^/home/|^/root/|^/tmp/|^/var/|^[A-Za-z]:\\)")
_CREDENTIAL_URI_RE = re.compile(r"[a-z][a-z0-9+.\-]*://[^/\s?#]+:[^/\s?#]+@", re.IGNORECASE)


def _sanitize_inference_config(cfg: dict[str, Any] | None) -> dict[str, Any]:
    """Remove raw server filesystem paths (such as ``weights_path``) from exported config snapshots."""
    out: dict[str, Any] = {}
    for k, v in (cfg or {}).items():
        if k in {"weights_path", "model_path", "original_video_path", "effective_processing_path", "video_path"}:
            if isinstance(v, str) and v:
                out[f"{k}_name"] = Path(v).name
            continue
        if k == "selected_models" and isinstance(v, list):
            cleaned_models = []
            for item in v:
                if isinstance(item, dict):
                    cleaned_models.append(_sanitize_inference_config(item))
                else:
                    cleaned_models.append(item)
            out[k] = cleaned_models
            continue
        if isinstance(v, dict):
            out[k] = _sanitize_inference_config(v)
        else:
            out[k] = v
    return out


def _serialize_job_provenance(job: VideoAnalysisJob) -> dict[str, Any]:
    return {
        "id": job.id,
        "batch_id": job.batch_id,
        "source_id": job.source_id,
        "source_type": job.source_type,
        "source_filename": job.source_filename,
        "original_sha256": job.original_sha256,
        "is_normalized_processing_copy": (
            bool(job.original_video_path and job.effective_processing_path)
            and str(job.original_video_path) != str(job.effective_processing_path)
        ),
        "site_id": job.site_id,
        "area_id": job.area_id,
        "site_zone_id": job.site_zone_id,
        "camera_inventory_id": job.camera_inventory_id,
        "camera_id": job.camera_id,
        "state": job.state,
        "model_id": job.model_id,
        "model_name": job.model_name,
        "model_role": job.model_role,
        "model_format": job.model_format,
        "model_sha256": job.model_sha256,
        "confidence_threshold": job.confidence,
        "sampling_fps": job.sampling_fps,
        "inference_config": _sanitize_inference_config(job.inference_config),
        "model_provenance": _sanitize_inference_config(job.model_provenance),
        "analyzed_frames_count": job.analyzed_frames_count,
        "skipped_frames_count": job.skipped_frames_count,
        "total_frames": job.total_frames,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }


def _collect_scope_entities(
    db: Session,
    *,
    job_id: str | None = None,
    event_id: str | None = None,
    source_id: str | None = None,
    viewer_user: User | None = None,
) -> dict[str, Any]:
    if not any([job_id, event_id, source_id]):
        raise ValueError("Provide at least one export scope: job_id, event_id, or source_id.")

    if viewer_user is not None and not is_admin(viewer_user):
        if job_id:
            assert_job_visible(db, job_id, viewer_user)
        if event_id:
            assert_event_visible(db, event_id, viewer_user)
        if source_id:
            assert_source_visible(db, source_id, viewer_user)

    vis_det = visible_detection_condition(viewer_user)
    vis_tr = visible_track_condition(viewer_user)
    vis_ev = visible_event_condition(viewer_user)
    vis_evd = visible_evidence_condition(viewer_user)
    vis_rev = visible_review_condition(viewer_user)

    jobs: dict[str, VideoAnalysisJob] = {}
    sources: dict[str, MediaSource] = {}
    events: dict[str, Event] = {}
    detections: dict[str, Detection] = {}
    tracks: dict[str, ObjectTrack] = {}
    evidence: dict[str, EvidenceAsset] = {}
    reviews: dict[str, ReviewRecord] = {}

    if job_id:
        j = db.get(VideoAnalysisJob, job_id)
        if j is None:
            raise LookupError(f"Analysis job {job_id!r} not found.")
        jobs[j.id] = j
        if j.source_id:
            s = db.get(MediaSource, j.source_id)
            if s:
                sources[s.id] = s
        det_stmt = select(Detection).where(Detection.job_id == j.id, Detection.is_superseded.is_(False))
        if vis_det is not None:
            det_stmt = det_stmt.where(vis_det)
        for d in db.scalars(
            det_stmt.order_by(Detection.source_frame_index.asc().nulls_last(), Detection.id.asc())
        ).all():
            detections[d.id] = d
        tr_stmt = select(ObjectTrack).where(ObjectTrack.job_id == j.id, ObjectTrack.lifecycle_state != "SUPERSEDED")
        if vis_tr is not None:
            tr_stmt = tr_stmt.where(vis_tr)
        for t in db.scalars(tr_stmt.order_by(ObjectTrack.first_timestamp_s.asc().nulls_last())).all():
            tracks[t.id] = t
        ev_stmt = select(Event).where(Event.job_id == j.id)
        if vis_ev is not None:
            ev_stmt = ev_stmt.where(vis_ev)
        for e in db.scalars(ev_stmt.order_by(Event.occurred_at.asc())).all():
            events[e.id] = e
        evd_stmt = select(EvidenceAsset).where(
            or_(
                EvidenceAsset.job_id == j.id,
                (
                    (EvidenceAsset.source_id == j.source_id)
                    & (EvidenceAsset.job_id.is_(None))
                )
                if j.source_id
                else False,
            )
        )
        if vis_evd is not None:
            evd_stmt = evd_stmt.where(vis_evd)
        for a in db.scalars(evd_stmt).all():
            evidence[a.id] = a
        rev_stmt = select(ReviewRecord).where(ReviewRecord.job_id == j.id)
        if vis_rev is not None:
            rev_stmt = rev_stmt.where(vis_rev)
        for r in db.scalars(rev_stmt.order_by(ReviewRecord.created_at.asc())).all():
            reviews[r.id] = r

    if event_id:
        e = db.get(Event, event_id)
        if e is None:
            raise LookupError(f"Event {event_id!r} not found.")
        events[e.id] = e
        if e.job_id and e.job_id not in jobs:
            j = db.get(VideoAnalysisJob, e.job_id)
            if j and (viewer_user is None or is_admin(viewer_user) or str(j.user_id) == str(viewer_user.id)):
                jobs[j.id] = j
        if e.source_id and e.source_id not in sources:
            s = db.get(MediaSource, e.source_id)
            if s:
                sources[s.id] = s
        det_stmt = (
            select(Detection)
            .join(EventDetection, EventDetection.detection_id == Detection.id)
            .where(EventDetection.event_id == e.id)
        )
        if vis_det is not None:
            det_stmt = det_stmt.where(vis_det)
        for d in db.scalars(
            det_stmt.order_by(Detection.source_timestamp_s.asc().nulls_last(), Detection.observed_at.asc())
        ).all():
            detections[d.id] = d
        tr_stmt = (
            select(ObjectTrack)
            .join(EventTrack, EventTrack.track_id == ObjectTrack.id)
            .where(EventTrack.event_id == e.id)
        )
        if vis_tr is not None:
            tr_stmt = tr_stmt.where(vis_tr)
        for t in db.scalars(tr_stmt).all():
            tracks[t.id] = t
        evd_stmt = select(EvidenceAsset).where(
            or_(
                EvidenceAsset.event_id == e.id,
                (
                    (EvidenceAsset.source_id == e.source_id)
                    & (EvidenceAsset.job_id.is_(None) if not e.job_id else or_(EvidenceAsset.job_id.is_(None), EvidenceAsset.job_id == e.job_id))
                )
                if e.source_id
                else False,
            )
        )
        if vis_evd is not None:
            evd_stmt = evd_stmt.where(vis_evd)
        for a in db.scalars(evd_stmt).all():
            evidence[a.id] = a
        rev_stmt = select(ReviewRecord).where(ReviewRecord.event_id == e.id)
        if vis_rev is not None:
            rev_stmt = rev_stmt.where(vis_rev)
        for r in db.scalars(rev_stmt.order_by(ReviewRecord.created_at.asc())).all():
            reviews[r.id] = r

    if source_id:
        s = db.get(MediaSource, source_id)
        if s is None:
            raise LookupError(f"MediaSource {source_id!r} not found.")
        sources[s.id] = s
        job_stmt = select(VideoAnalysisJob).where(VideoAnalysisJob.source_id == s.id)
        if viewer_user is not None and not is_admin(viewer_user):
            job_stmt = job_stmt.where(VideoAnalysisJob.id.in_(owned_job_ids_subquery(viewer_user)))
        for j in db.scalars(job_stmt).all():
            jobs[j.id] = j
        det_stmt = select(Detection).where(Detection.source_id == s.id, Detection.is_superseded.is_(False))
        if vis_det is not None:
            det_stmt = det_stmt.where(vis_det)
        for d in db.scalars(
            det_stmt.order_by(Detection.source_timestamp_s.asc().nulls_last(), Detection.observed_at.asc())
        ).all():
            detections[d.id] = d
        tr_stmt = select(ObjectTrack).where(ObjectTrack.source_id == s.id, ObjectTrack.lifecycle_state != "SUPERSEDED")
        if vis_tr is not None:
            tr_stmt = tr_stmt.where(vis_tr)
        for t in db.scalars(tr_stmt).all():
            tracks[t.id] = t
        ev_stmt = select(Event).where(Event.source_id == s.id)
        if vis_ev is not None:
            ev_stmt = ev_stmt.where(vis_ev)
        for e in db.scalars(ev_stmt).all():
            events[e.id] = e
        evd_stmt = select(EvidenceAsset).where(EvidenceAsset.source_id == s.id)
        if vis_evd is not None:
            evd_stmt = evd_stmt.where(vis_evd)
        for a in db.scalars(evd_stmt).all():
            evidence[a.id] = a
        rev_stmt = select(ReviewRecord).where(ReviewRecord.source_id == s.id)
        if vis_rev is not None:
            rev_stmt = rev_stmt.where(vis_rev)
        for r in db.scalars(rev_stmt.order_by(ReviewRecord.created_at.asc())).all():
            reviews[r.id] = r

    # Ensure every detection's source and snapshot, every track's observations, and every event's associations are included
    for d in detections.values():
        if d.source_id not in sources:
            s = db.get(MediaSource, d.source_id)
            if s:
                sources[s.id] = s

    # Include any parent evidence assets so parent_asset_id references stay closed
    parent_ids = {
        a.parent_asset_id for a in evidence.values() if a.parent_asset_id and a.parent_asset_id not in evidence
    }
    if parent_ids:
        for pa in db.scalars(select(EvidenceAsset).where(EvidenceAsset.id.in_(parent_ids))).all():
            evidence[pa.id] = pa

    # Include reviews attached directly to exported events, detections, or tracks
    if events:
        for r in db.scalars(
            select(ReviewRecord).where(ReviewRecord.event_id.in_(list(events.keys())))
        ).all():
            reviews[r.id] = r
    if detections:
        det_pks = list(detections.keys())
        for start in range(0, len(det_pks), 400):
            for r in db.scalars(
                select(ReviewRecord).where(ReviewRecord.detection_id.in_(det_pks[start : start + 400]))
            ).all():
                reviews[r.id] = r
    if tracks:
        for r in db.scalars(
            select(ReviewRecord).where(ReviewRecord.track_id.in_(list(tracks.keys())))
        ).all():
            reviews[r.id] = r

    snap_ids = {d.model_snapshot_id for d in detections.values() if d.model_snapshot_id}
    snap_ids.update(t.model_snapshot_id for t in tracks.values() if t.model_snapshot_id)
    snap_ids.update(e.model_snapshot_id for e in events.values() if e.model_snapshot_id)
    snapshots = (
        {s.id: s for s in db.scalars(select(ModelSnapshot).where(ModelSnapshot.id.in_(snap_ids))).all()}
        if snap_ids
        else {}
    )

    obs_by_track: dict[str, list[TrackObservation]] = {tid: [] for tid in tracks}
    det_track_lookup: dict[str, tuple[str, str]] = {}
    if tracks:
        for obs in db.scalars(
            select(TrackObservation)
            .where(TrackObservation.track_id.in_(list(tracks.keys())))
            .order_by(TrackObservation.sequence_index.asc())
        ).all():
            if obs.detection_id in detections:
                obs_by_track.setdefault(obs.track_id, []).append(obs)
                det_track_lookup[obs.detection_id] = (obs.track_id, tracks[obs.track_id].tracker_track_id)

    event_det_ids: dict[str, list[str]] = {eid: [] for eid in events}
    event_track_ids: dict[str, list[str]] = {eid: [] for eid in events}
    if events:
        for eid_val, did_val in db.execute(
            select(EventDetection.event_id, EventDetection.detection_id).where(
                EventDetection.event_id.in_(list(events.keys()))
            )
        ).all():
            if str(did_val) in detections:
                event_det_ids.setdefault(str(eid_val), []).append(str(did_val))
        for eid_val, tid_val in db.execute(
            select(EventTrack.event_id, EventTrack.track_id).where(
                EventTrack.event_id.in_(list(events.keys()))
            )
        ).all():
            if str(tid_val) in tracks:
                event_track_ids.setdefault(str(eid_val), []).append(str(tid_val))

    user_ids = {r.reviewer_id for r in reviews.values() if r.reviewer_id}
    users = (
        {u.id: u for u in db.scalars(select(User).where(User.id.in_(user_ids))).all()}
        if user_ids
        else {}
    )

    return {
        "sources": sources,
        "jobs": jobs,
        "snapshots": snapshots,
        "detections": detections,
        "tracks": tracks,
        "obs_by_track": obs_by_track,
        "det_track_lookup": det_track_lookup,
        "events": events,
        "event_det_ids": event_det_ids,
        "event_track_ids": event_track_ids,
        "evidence": evidence,
        "reviews": sorted(reviews.values(), key=lambda r: r.created_at),
        "users": users,
    }


def build_f02_json_export(
    db: Session,
    *,
    job_id: str | None = None,
    event_id: str | None = None,
    source_id: str | None = None,
    exported_by: User | None = None,
) -> dict[str, Any]:
    """Build a versioned F02 JSON export package with full provenance and zero path leakage."""
    collected = _collect_scope_entities(
        db,
        job_id=job_id,
        event_id=event_id,
        source_id=source_id,
        viewer_user=exported_by,
    )

    serialized_events = []
    for ev in collected["events"].values():
        ev_dict = serialize_event_summary(
            ev,
            detections_count=len(collected["event_det_ids"].get(ev.id, [])),
            tracks_count=len(collected["event_track_ids"].get(ev.id, [])),
        )
        ev_dict["detection_ids"] = collected["event_det_ids"].get(ev.id, [])
        ev_dict["track_ids"] = collected["event_track_ids"].get(ev.id, [])
        serialized_events.append(ev_dict)

    serialized_dets = []
    for det in collected["detections"].values():
        tr_pair = collected["det_track_lookup"].get(det.id)
        serialized_dets.append(
            serialize_detection(
                det,
                snapshot=None,  # Referentially normalized via model_snapshot_id -> model_snapshots[]
                track_id=tr_pair[0] if tr_pair else None,
                tracker_track_id=tr_pair[1] if tr_pair else None,
            )
        )

    package = {
        "schema_id": F02_EXPORT_SCHEMA_ID,
        "schema_version": F02_EXPORT_SCHEMA_VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "export_scope": {
            "job_id": job_id,
            "event_id": event_id,
            "source_id": source_id,
            "exported_by_user_id": str(exported_by.id) if exported_by else None,
        },
        "provenance_contract": {
            "model_vs_human_separation": "strict",
            "track_identity_scope": "session_or_camera_scoped_only",
            "media_path_policy": "managed_logical_uris_only",
            "phase5f_compatibility": "vimas-phase5f-manifest-v1.0.0-compatible",
        },
        "sources": [serialize_media_source(s) for s in collected["sources"].values()],
        "analysis_jobs": [_serialize_job_provenance(j) for j in collected["jobs"].values()],
        "model_snapshots": [
            serialize_model_snapshot(s) for s in collected["snapshots"].values()
        ],
        "detections": serialized_dets,
        "tracks": [
            serialize_track(t, observations=collected["obs_by_track"].get(t.id, []))
            for t in collected["tracks"].values()
        ],
        "events": serialized_events,
        "evidence_assets": [
            serialize_evidence_asset(a) for a in collected["evidence"].values()
        ],
        "reviews": [
            serialize_review_record(
                r, reviewer_user=collected["users"].get(r.reviewer_id or "")
            )
            for r in collected["reviews"]
        ],
    }
    return package


def iter_f02_jsonl_export(
    db: Session,
    *,
    job_id: str | None = None,
    event_id: str | None = None,
    source_id: str | None = None,
    exported_by: User | None = None,
) -> Iterator[str]:
    """Stream a versioned F02 JSONL export suitable for large frame-level detection sets."""
    pkg = build_f02_json_export(
        db,
        job_id=job_id,
        event_id=event_id,
        source_id=source_id,
        exported_by=exported_by,
    )
    yield json.dumps(
        {
            "record_type": "header",
            "schema_id": pkg["schema_id"],
            "schema_version": pkg["schema_version"],
            "exported_at": pkg["exported_at"],
            "export_scope": pkg["export_scope"],
            "provenance_contract": pkg["provenance_contract"],
        },
        separators=(",", ":"),
    ) + "\n"

    for section_key, rec_type in (
        ("sources", "source"),
        ("analysis_jobs", "analysis_job"),
        ("model_snapshots", "model_snapshot"),
        ("tracks", "track"),
        ("events", "event"),
        ("evidence_assets", "evidence_asset"),
        ("reviews", "review"),
        ("detections", "detection"),
    ):
        for item in pkg[section_key]:
            yield json.dumps(
                {"record_type": rec_type, "schema_version": pkg["schema_version"], "data": item},
                separators=(",", ":"),
            ) + "\n"


def _scan_for_leaks(value: Any, path_trace: str = "$") -> list[str]:
    violations: list[str] = []
    if isinstance(value, str):
        if _RAW_PATH_RE.search(value):
            violations.append(f"Raw filesystem path leaked at {path_trace}: {value!r}")
        if _CREDENTIAL_URI_RE.search(value):
            violations.append(f"Credential-bearing URI leaked at {path_trace}")
    elif isinstance(value, dict):
        for k, v in value.items():
            low_k = str(k).lower()
            if low_k in {"password", "password_encrypted", "app_secret"} and v:
                violations.append(f"Secret field {k!r} leaked at {path_trace}")
            violations.extend(_scan_for_leaks(v, f"{path_trace}.{k}"))
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            violations.extend(_scan_for_leaks(item, f"{path_trace}[{idx}]"))
    return violations


def validate_f02_export_package(package: dict[str, Any]) -> dict[str, Any]:
    """Validate schema version, referential consistency, provenance separation, and zero leaks."""
    errors: list[str] = []
    if package.get("schema_id") != F02_EXPORT_SCHEMA_ID:
        errors.append(f"Unexpected schema_id: {package.get('schema_id')!r}")
    if package.get("schema_version") != F02_EXPORT_SCHEMA_VERSION:
        errors.append(f"Unsupported schema_version: {package.get('schema_version')!r}")

    source_ids = {s["id"] for s in package.get("sources", [])}
    snap_ids = {s["id"] for s in package.get("model_snapshots", [])}
    det_ids = {d["id"] for d in package.get("detections", [])}
    track_ids = {t["id"] for t in package.get("tracks", [])}
    asset_ids = {a["id"] for a in package.get("evidence_assets", [])}
    reviewed_event_ids = {
        r["event_id"]
        for r in package.get("reviews", [])
        if r.get("event_id") and r.get("action") in {"CONFIRM", "CORRECT_CLASS", "ADJUST_TIME_RANGE", "MANUAL_ANNOTATION"}
    }

    for det in package.get("detections", []):
        if det.get("source_id") not in source_ids:
            errors.append(f"Detection {det.get('id')} references missing source_id {det.get('source_id')}")
        if det.get("model_snapshot_id") not in snap_ids:
            errors.append(
                f"Detection {det.get('id')} references missing model_snapshot_id {det.get('model_snapshot_id')}"
            )

    for tr in package.get("tracks", []):
        if tr.get("source_id") not in source_ids:
            errors.append(f"Track {tr.get('id')} references missing source_id")
        for obs in tr.get("observations", []):
            if obs.get("detection_id") not in det_ids:
                errors.append(
                    f"Track {tr.get('id')} observation references missing detection_id {obs.get('detection_id')}"
                )

    for ev in package.get("events", []):
        for did in ev.get("detection_ids", []):
            if did not in det_ids:
                errors.append(f"Event {ev.get('id')} references missing detection_id {did}")
        for tid in ev.get("track_ids", []):
            if tid not in track_ids:
                errors.append(f"Event {ev.get('id')} references missing track_id {tid}")
        if (
            ev.get("origin") in {"model_proposed", "rule_engine"}
            and ev.get("provenance_status") == "HUMAN_VERIFIED"
            and ev.get("id") not in reviewed_event_ids
        ):
            errors.append(
                f"Model/rule event {ev.get('id')} is marked HUMAN_VERIFIED without a confirming review record."
            )

    for asset in package.get("evidence_assets", []):
        if asset.get("parent_asset_id") and asset["parent_asset_id"] not in asset_ids:
            errors.append(
                f"EvidenceAsset {asset.get('id')} references missing parent_asset_id {asset['parent_asset_id']}"
            )

    errors.extend(_scan_for_leaks(package))
    return {"valid": len(errors) == 0, "errors": errors}
