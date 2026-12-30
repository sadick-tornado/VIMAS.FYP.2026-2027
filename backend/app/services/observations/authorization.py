"""Centralized SQL-level and entity-level authorization helpers for F02/F06/F07/F08/F10/F11.

Implements VIMAS-AUD-SEC-002 & VIMAS-AUD-SEC-003 private-job & persisted ownership enforcement:
- Persisted ``visibility_scope == 'PRIVATE_JOB'`` strictly requires ``owner_user_id == user.id``
  even after a parent ``VideoAnalysisJob`` is deleted (``job_id IS NULL``).
- Legacy/raw ORM rows with ``job_id IS NOT NULL`` continue to enforce live ``VideoAnalysisJob``
  ownership alongside persisted scope checks.
"""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any

from sqlalchemy import and_, exists, not_, or_, select
from sqlalchemy.orm import Session

from app.core.tenancy import has_site_access, site_scope_sql_condition
from app.database.models import (
    CaseSourceLink,
    Detection,
    Event,
    EvidenceAsset,
    IncidentCase,
    MediaSource,
    ObjectTrack,
    ReviewRecord,
    User,
    VehicleSighting,
    VideoAnalysisJob,
)

VISIBILITY_SHARED_SITE = "SHARED_SITE"
VISIBILITY_PRIVATE_JOB = "PRIVATE_JOB"

LIVE_CAMERA_SOURCE_TYPE = "LIVE_CAMERA"
UPLOADED_VIDEO_SOURCE_TYPE = "UPLOADED_VIDEO"
PRIVATE_ANALYSIS_STORAGE_DIRS = frozenset({"uploads", "analysis"})


def is_admin(user: User | None) -> bool:
    return user is not None and str(user.role).lower() == "admin"


def resolve_job_ownership(
    db: Session,
    job_id: str | None,
    *,
    fallback_owner_id: str | None = None,
) -> tuple[str, str | None]:
    """Return ``(visibility_scope, owner_user_id)`` for a record linked to ``job_id``."""
    if not job_id:
        return VISIBILITY_SHARED_SITE, None
    job = db.get(VideoAnalysisJob, job_id)
    if job is not None and job.user_id:
        return VISIBILITY_PRIVATE_JOB, str(job.user_id)
    return VISIBILITY_PRIVATE_JOB, (str(fallback_owner_id) if fallback_owner_id else None)


def owned_job_ids_subquery(user: User):
    return select(VideoAnalysisJob.id).where(VideoAnalysisJob.user_id == str(user.id))


def owned_job_source_ids_subquery(user: User):
    return select(VideoAnalysisJob.source_id).where(
        VideoAnalysisJob.user_id == str(user.id),
        VideoAnalysisJob.source_id.is_not(None),
    )


def any_job_source_ids_subquery():
    return select(VideoAnalysisJob.source_id).where(VideoAnalysisJob.source_id.is_not(None))


def visible_source_condition(user: User | None):
    """SQL predicate restricting ``MediaSource`` rows to those visible to ``user``."""
    if user is None or is_admin(user):
        return None
    uid = str(user.id)
    base_cond = or_(
        MediaSource.source_type == LIVE_CAMERA_SOURCE_TYPE,
        MediaSource.created_by_id == uid,
        MediaSource.id.in_(owned_job_source_ids_subquery(user)),
        and_(
            MediaSource.source_type != UPLOADED_VIDEO_SOURCE_TYPE,
            MediaSource.created_by_id.is_(None),
            not_(MediaSource.id.in_(any_job_source_ids_subquery())),
        ),
    )
    site_cond = site_scope_sql_condition(MediaSource.site_id, user, allow_null=True)
    if site_cond is not None:
        return and_(base_cond, site_cond)
    return base_cond


def visible_source_ids_subquery(user: User):
    cond = visible_source_condition(user)
    stmt = select(MediaSource.id)
    if cond is not None:
        stmt = stmt.where(cond)
    return stmt


def _persisted_scope_allows(model_cls: Any, user: User):
    """SQL predicate enforcing persisted ``visibility_scope`` + ``owner_user_id``."""
    uid = str(user.id)
    return or_(
        and_(
            model_cls.visibility_scope == VISIBILITY_PRIVATE_JOB,
            model_cls.owner_user_id == uid,
        ),
        model_cls.visibility_scope != VISIBILITY_PRIVATE_JOB,
    )


def visible_job_scoped_condition(model_cls: Any, user: User | None):
    """SQL predicate for models with ``visibility_scope``, ``owner_user_id``, ``job_id``, ``source_id``.

    Enforces persisted ``PRIVATE_JOB`` ownership even when ``job_id IS NULL`` AND
    multi-site tenancy (``user_site_memberships``) for site-scoped records (VIMAS-AUD-SEC-012).
    """
    if user is None or is_admin(user):
        return None
    uid = str(user.id)
    own_jobs = owned_job_ids_subquery(user)
    vis_sources = visible_source_ids_subquery(user)

    shared_pred = and_(
        model_cls.visibility_scope != VISIBILITY_PRIVATE_JOB,
        or_(
            model_cls.job_id.in_(own_jobs),
            and_(
                model_cls.job_id.is_(None),
                or_(model_cls.source_id.is_(None), model_cls.source_id.in_(vis_sources)),
            ),
        ),
    )
    if hasattr(model_cls, "site_id"):
        site_cond = site_scope_sql_condition(model_cls.site_id, user, allow_null=True)
        if site_cond is not None:
            shared_pred = and_(shared_pred, site_cond)

    return or_(
        # 1. Explicitly persisted PRIVATE_JOB row: visible ONLY to owner_user_id
        and_(
            model_cls.visibility_scope == VISIBILITY_PRIVATE_JOB,
            model_cls.owner_user_id == uid,
            or_(model_cls.job_id.is_(None), model_cls.job_id.in_(own_jobs)),
        ),
        # 2. Non-PRIVATE_JOB rows (live/shared or unbackfilled raw inserts)
        shared_pred,
    )


def visible_event_condition(user: User | None):
    return visible_job_scoped_condition(Event, user)


def visible_detection_condition(user: User | None):
    return visible_job_scoped_condition(Detection, user)


def visible_track_condition(user: User | None):
    return visible_job_scoped_condition(ObjectTrack, user)


def visible_vehicle_sighting_condition(user: User | None):
    return visible_job_scoped_condition(VehicleSighting, user)


def visible_case_condition(user: User | None):
    """SQL predicate restricting ``IncidentCase`` rows using sticky persisted ownership AND linked private events."""
    if user is None or is_admin(user):
        return None
    uid = str(user.id)
    foreign_private_event_by_job = exists(
        select(1)
        .select_from(CaseSourceLink)
        .join(Event, Event.id == CaseSourceLink.event_id)
        .join(VideoAnalysisJob, VideoAnalysisJob.id == Event.job_id)
        .where(
            CaseSourceLink.case_id == IncidentCase.id,
            VideoAnalysisJob.user_id != uid,
        )
    )
    foreign_private_event_persisted = exists(
        select(1)
        .select_from(CaseSourceLink)
        .join(Event, Event.id == CaseSourceLink.event_id)
        .where(
            CaseSourceLink.case_id == IncidentCase.id,
            Event.visibility_scope == VISIBILITY_PRIVATE_JOB,
            or_(Event.owner_user_id.is_(None), Event.owner_user_id != uid),
        )
    )
    foreign_private_sighting_by_job = exists(
        select(1)
        .select_from(CaseSourceLink)
        .join(VehicleSighting, VehicleSighting.id == CaseSourceLink.vehicle_sighting_id)
        .join(VideoAnalysisJob, VideoAnalysisJob.id == VehicleSighting.job_id)
        .where(
            CaseSourceLink.case_id == IncidentCase.id,
            VideoAnalysisJob.user_id != uid,
        )
    )
    foreign_private_sighting_persisted = exists(
        select(1)
        .select_from(CaseSourceLink)
        .join(VehicleSighting, VehicleSighting.id == CaseSourceLink.vehicle_sighting_id)
        .where(
            CaseSourceLink.case_id == IncidentCase.id,
            VehicleSighting.visibility_scope == VISIBILITY_PRIVATE_JOB,
            or_(VehicleSighting.owner_user_id.is_(None), VehicleSighting.owner_user_id != uid),
        )
    )
    conds = [
        _persisted_scope_allows(IncidentCase, user),
        not_(foreign_private_event_by_job),
        not_(foreign_private_event_persisted),
        not_(foreign_private_sighting_by_job),
        not_(foreign_private_sighting_persisted),
    ]
    site_cond = site_scope_sql_condition(IncidentCase.site_id, user, allow_null=True)
    if site_cond is not None:
        conds.append(site_cond)
    return and_(*conds)


def visible_evidence_condition(user: User | None):
    """SQL predicate restricting ``EvidenceAsset`` rows to those visible to ``user``."""
    if user is None or is_admin(user):
        return None
    uid = str(user.id)
    own_jobs = owned_job_ids_subquery(user)
    own_job_sources = owned_job_source_ids_subquery(user)
    vis_sources = visible_source_ids_subquery(user)
    vis_events = select(Event.id).where(visible_event_condition(user))
    vis_dets = select(Detection.id).where(visible_detection_condition(user))

    is_private_analysis_dir = and_(
        EvidenceAsset.storage_domain == "storage",
        or_(
            EvidenceAsset.storage_key.like("uploads/%"),
            EvidenceAsset.storage_key.like("analysis/%"),
        ),
    )

    vis_vs = visible_vehicle_sighting_condition(user)
    foreign_vs_evidence = (
        exists(
            select(1)
            .select_from(VehicleSighting)
            .where(
                or_(
                    VehicleSighting.vehicle_crop_evidence_id == EvidenceAsset.id,
                    VehicleSighting.plate_crop_evidence_id == EvidenceAsset.id,
                    VehicleSighting.full_frame_evidence_id == EvidenceAsset.id,
                ),
                not_(vis_vs),
            )
        )
        if vis_vs is not None
        else None
    )

    shared_evd = and_(
        EvidenceAsset.visibility_scope != VISIBILITY_PRIVATE_JOB,
        or_(
            EvidenceAsset.job_id.in_(own_jobs),
            and_(
                EvidenceAsset.job_id.is_(None),
                or_(EvidenceAsset.event_id.is_(None), EvidenceAsset.event_id.in_(vis_events)),
                or_(EvidenceAsset.detection_id.is_(None), EvidenceAsset.detection_id.in_(vis_dets)),
                or_(EvidenceAsset.source_id.is_(None), EvidenceAsset.source_id.in_(vis_sources)),
                or_(
                    not_(is_private_analysis_dir),
                    EvidenceAsset.created_by_id == uid,
                    EvidenceAsset.source_id.in_(own_job_sources),
                ),
            ),
        ),
    )
    if foreign_vs_evidence is not None:
        shared_evd = and_(shared_evd, not_(foreign_vs_evidence))

    return or_(
        and_(
            EvidenceAsset.visibility_scope == VISIBILITY_PRIVATE_JOB,
            EvidenceAsset.owner_user_id == uid,
            or_(EvidenceAsset.job_id.is_(None), EvidenceAsset.job_id.in_(own_jobs)),
        ),
        shared_evd,
    )


def visible_review_condition(user: User | None):
    """SQL predicate restricting ``ReviewRecord`` rows to those visible to ``user``."""
    if user is None or is_admin(user):
        return None
    uid = str(user.id)
    own_jobs = owned_job_ids_subquery(user)
    vis_sources = visible_source_ids_subquery(user)
    vis_events = select(Event.id).where(visible_event_condition(user))
    vis_dets = select(Detection.id).where(visible_detection_condition(user))
    vis_tracks = select(ObjectTrack.id).where(visible_track_condition(user))
    return or_(
        and_(
            ReviewRecord.visibility_scope == VISIBILITY_PRIVATE_JOB,
            ReviewRecord.owner_user_id == uid,
            or_(ReviewRecord.job_id.is_(None), ReviewRecord.job_id.in_(own_jobs)),
        ),
        and_(
            ReviewRecord.visibility_scope != VISIBILITY_PRIVATE_JOB,
            or_(
                ReviewRecord.job_id.in_(own_jobs),
                and_(
                    ReviewRecord.job_id.is_(None),
                    or_(ReviewRecord.event_id.is_(None), ReviewRecord.event_id.in_(vis_events)),
                    or_(ReviewRecord.detection_id.is_(None), ReviewRecord.detection_id.in_(vis_dets)),
                    or_(ReviewRecord.track_id.is_(None), ReviewRecord.track_id.in_(vis_tracks)),
                    or_(ReviewRecord.source_id.is_(None), ReviewRecord.source_id.in_(vis_sources)),
                ),
            ),
        ),
    )


# ---------------------------------------------------------------------------
# Entity-Level Visibility Assertions (Raise PermissionError)
# ---------------------------------------------------------------------------


def _assert_persisted_row_owner(row: Any, user: User, entity_label: str) -> bool:
    """Return True if persisted PRIVATE_JOB ownership matched ``user``; raise on mismatch."""
    if getattr(row, "visibility_scope", VISIBILITY_SHARED_SITE) == VISIBILITY_PRIVATE_JOB:
        owner = getattr(row, "owner_user_id", None)
        if not owner or str(owner) != str(user.id):
            raise PermissionError(
                f"You do not have access to another user's private {entity_label}."
            )
        return True
    return False


def assert_job_visible(db: Session, job_id: str | None, user: User | None) -> None:
    if not job_id or user is None or is_admin(user):
        return
    job = db.get(VideoAnalysisJob, job_id)
    if job is not None and str(job.user_id) != str(user.id):
        raise PermissionError(
            "You do not have access to observations from another user's analysis job."
        )


def assert_source_visible(db: Session, source: MediaSource | str | None, user: User | None) -> None:
    if source is None or user is None or is_admin(user):
        return
    src = db.get(MediaSource, source) if isinstance(source, str) else source
    if src is None:
        return
    if src.site_id and not has_site_access(db, user, src.site_id):
        raise PermissionError("You do not have permission to access media sources in this site.")
    if src.source_type == LIVE_CAMERA_SOURCE_TYPE:
        return
    uid = str(user.id)
    if src.created_by_id and str(src.created_by_id) == uid:
        return
    source_jobs = list(
        db.scalars(select(VideoAnalysisJob).where(VideoAnalysisJob.source_id == src.id)).all()
    )
    if source_jobs:
        if any(str(j.user_id) == uid for j in source_jobs):
            return
        raise PermissionError(
            "You do not have access to another user's private media source."
        )
    if src.created_by_id and str(src.created_by_id) != uid:
        raise PermissionError("You do not have access to this media source.")
    if src.source_type == UPLOADED_VIDEO_SOURCE_TYPE:
        raise PermissionError(
            "You do not have access to another user's private uploaded video source."
        )


def assert_event_visible(db: Session, event: Event | str | None, user: User | None) -> None:
    if event is None or user is None or is_admin(user):
        return
    ev = db.get(Event, event) if isinstance(event, str) else event
    if ev is None:
        return
    if _assert_persisted_row_owner(ev, user, "event"):
        if ev.job_id:
            assert_job_visible(db, ev.job_id, user)
        return
    if ev.site_id and not has_site_access(db, user, ev.site_id):
        raise PermissionError("You do not have permission to access events in this site.")
    if ev.job_id:
        assert_job_visible(db, ev.job_id, user)
        return
    if ev.source_id:
        assert_source_visible(db, ev.source_id, user)


def assert_detection_visible(
    db: Session, detection: Detection | str | None, user: User | None
) -> None:
    if detection is None or user is None or is_admin(user):
        return
    det = db.get(Detection, detection) if isinstance(detection, str) else detection
    if det is None:
        return
    if _assert_persisted_row_owner(det, user, "detection"):
        if det.job_id:
            assert_job_visible(db, det.job_id, user)
        return
    if det.site_id and not has_site_access(db, user, det.site_id):
        raise PermissionError("You do not have permission to access detections in this site.")
    if det.job_id:
        assert_job_visible(db, det.job_id, user)
        return
    if det.source_id:
        assert_source_visible(db, det.source_id, user)


def assert_track_visible(
    db: Session, track: ObjectTrack | str | None, user: User | None
) -> None:
    if track is None or user is None or is_admin(user):
        return
    tr = db.get(ObjectTrack, track) if isinstance(track, str) else track
    if tr is None:
        return
    if _assert_persisted_row_owner(tr, user, "track"):
        if tr.job_id:
            assert_job_visible(db, tr.job_id, user)
        return
    if tr.site_id and not has_site_access(db, user, tr.site_id):
        raise PermissionError("You do not have permission to access tracks in this site.")
    if tr.job_id:
        assert_job_visible(db, tr.job_id, user)
        return
    if tr.source_id:
        assert_source_visible(db, tr.source_id, user)


def assert_vehicle_sighting_visible(
    db: Session, sighting: VehicleSighting | str | None, user: User | None
) -> None:
    if sighting is None or user is None or is_admin(user):
        return
    row = db.get(VehicleSighting, sighting) if isinstance(sighting, str) else sighting
    if row is None:
        return
    if _assert_persisted_row_owner(row, user, "vehicle sighting"):
        if row.job_id:
            assert_job_visible(db, row.job_id, user)
        return
    if row.site_id and not has_site_access(db, user, row.site_id):
        raise PermissionError("You do not have permission to access vehicle sightings in this site.")
    if row.job_id:
        assert_job_visible(db, row.job_id, user)
        return
    if row.source_id:
        assert_source_visible(db, row.source_id, user)


def assert_evidence_asset_visible(
    db: Session, asset: EvidenceAsset | str | None, user: User | None
) -> None:
    """Enforce persisted, direct, transitive, and fail-closed ownership checks on an EvidenceAsset."""
    if asset is None or user is None or is_admin(user):
        return
    row = db.get(EvidenceAsset, asset) if isinstance(asset, str) else asset
    if row is None:
        return

    verified_owner = _assert_persisted_row_owner(row, user, "evidence asset")

    linked_job_ids: list[str] = []
    if row.job_id:
        linked_job_ids.append(str(row.job_id))
    if row.event_id:
        ev = db.get(Event, row.event_id)
        if ev is not None:
            if getattr(ev, "visibility_scope", VISIBILITY_SHARED_SITE) == VISIBILITY_PRIVATE_JOB:
                _assert_persisted_row_owner(ev, user, "evidence asset")
                verified_owner = True
            elif ev.site_id and not verified_owner and not has_site_access(db, user, ev.site_id):
                raise PermissionError(
                    "You do not have permission to access evidence assets in this site."
                )
            if ev.job_id:
                linked_job_ids.append(str(ev.job_id))
            elif ev.source_id and not verified_owner:
                assert_source_visible(db, ev.source_id, user)
    if row.detection_id:
        det = db.get(Detection, row.detection_id)
        if det is not None:
            if getattr(det, "visibility_scope", VISIBILITY_SHARED_SITE) == VISIBILITY_PRIVATE_JOB:
                _assert_persisted_row_owner(det, user, "evidence asset")
                verified_owner = True
            elif det.site_id and not verified_owner and not has_site_access(db, user, det.site_id):
                raise PermissionError(
                    "You do not have permission to access evidence assets in this site."
                )
            if det.job_id:
                linked_job_ids.append(str(det.job_id))
            elif det.source_id and not verified_owner:
                assert_source_visible(db, det.source_id, user)
    if row.parent_asset_id:
        parent = db.get(EvidenceAsset, row.parent_asset_id)
        if parent is not None:
            if getattr(parent, "visibility_scope", VISIBILITY_SHARED_SITE) == VISIBILITY_PRIVATE_JOB:
                _assert_persisted_row_owner(parent, user, "evidence asset")
                verified_owner = True
            if parent.job_id:
                linked_job_ids.append(str(parent.job_id))

    uid = str(user.id)
    for jid in dict.fromkeys(linked_job_ids):
        assert_job_visible(db, jid, user)
        job = db.get(VideoAnalysisJob, jid)
        if job is not None and str(job.user_id) == uid:
            verified_owner = True

    if row.source_id and not verified_owner:
        source_jobs = list(
            db.scalars(
                select(VideoAnalysisJob).where(VideoAnalysisJob.source_id == row.source_id)
            ).all()
        )
        if source_jobs:
            if any(str(j.user_id) == uid for j in source_jobs):
                verified_owner = True
            else:
                raise PermissionError(
                    "You do not have access to evidence from another user's private media source."
                )
        else:
            src = db.get(MediaSource, row.source_id)
            if src is not None:
                if src.site_id and not has_site_access(db, user, src.site_id):
                    raise PermissionError(
                        "You do not have permission to access evidence assets in this site."
                    )
                if src.source_type == UPLOADED_VIDEO_SOURCE_TYPE:
                    if row.created_by_id and str(row.created_by_id) == uid:
                        verified_owner = True
                    else:
                        raise PermissionError(
                            "You do not have access to evidence from another user's private uploaded video."
                        )

    if not verified_owner:
        linked_sightings = list(
            db.scalars(
                select(VehicleSighting).where(
                    or_(
                        VehicleSighting.vehicle_crop_evidence_id == row.id,
                        VehicleSighting.plate_crop_evidence_id == row.id,
                        VehicleSighting.full_frame_evidence_id == row.id,
                    )
                )
            ).all()
        )
        for vs in linked_sightings:
            assert_vehicle_sighting_visible(db, vs, user)

    if row.storage_domain == "storage" and not verified_owner:
        top_dir = PurePosixPath((row.storage_key or "").replace("\\", "/")).parts[:1]
        if top_dir and top_dir[0] in PRIVATE_ANALYSIS_STORAGE_DIRS:
            if not (row.created_by_id and str(row.created_by_id) == uid):
                raise PermissionError(
                    "You do not have access to this private analysis evidence asset."
                )


def assert_review_target_visible(
    db: Session, target_type: str, target_id: str, user: User | None
) -> None:
    if user is None or is_admin(user):
        return
    norm = (target_type or "").strip().upper()
    if norm == "EVENT":
        assert_event_visible(db, target_id, user)
    elif norm == "DETECTION":
        assert_detection_visible(db, target_id, user)
    elif norm == "TRACK":
        assert_track_visible(db, target_id, user)
    elif norm == "EVIDENCE_ASSET":
        assert_evidence_asset_visible(db, target_id, user)
