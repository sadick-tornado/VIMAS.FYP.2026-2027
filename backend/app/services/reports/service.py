"""F07 — Database-grounded Operational Analytics & Reporting aggregate service.

Computes all KPIs, timezone-aware time series, breakdowns, detection/track stats,
F05 spatial summaries, review workload/turnaround, evidence presence, current
connectivity snapshot, deterministic report narratives, and bounded CSV exports
exclusively from authorized persisted VIMAS records.
"""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
import io
from statistics import median
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import and_, case, exists, func, literal_column, or_, select
from sqlalchemy.orm import Session

from app.database.models import (
    Camera,
    CameraAnalyticsRegion,
    CameraConnection,
    CameraInventory,
    CaseActivity,
    Detection,
    DeviceHealthIncident,
    DeviceHealthObservation,
    DeviceHealthState,
    Event,
    EvidenceAsset,
    IncidentCase,
    ObjectTrack,
    RecorderDevice,
    RecordingRetrievalTask,
    ReviewRecord,
    Site,
    SiteArea,
    SiteZone,
    User,
    VideoAnalysisJob,
)
from app.services.analytics.service import F05_EVENT_TYPES, MULTI_CAMERA_DISCLAIMER
from app.services.health_monitoring.service import get_health_policy
from app.services.observations.service import ensure_utc
from app.services.reports.schemas import (
    BucketGranularity,
    MAX_CSV_EXPORT_ROWS,
    METRIC_DICTIONARY,
    ReportGenerateRequest,
    ReportPeriodPreset,
    ReportScopeRequest,
    ResolvedPeriodWindow,
    UNAVAILABLE_METRICS,
    resolve_period_window,
)
from app.services.observations.authorization import (
    visible_detection_condition,
    visible_event_condition,
    visible_track_condition,
)
from app.core.csv_safety import sanitize_csv_row
from app.services.search.service import (
    EVENT_TYPE_TO_F05_RULE,
    get_search_meta,
)

# Kept for backward-compatible imports if external callers reference it; aggregations no longer silently truncate at 50k.
_MAX_BUCKET_SCAN_ROWS = 50_000


def _is_postgres(db: Session) -> bool:
    bind = db.get_bind()
    return bool(bind is not None and bind.dialect.name == "postgresql")


def _owned_jobs_subquery(user: User):
    return select(VideoAnalysisJob.id).where(VideoAnalysisJob.user_id == str(user.id))


def _event_scope_conditions_without_time(
    req: ReportScopeRequest,
    user: User,
) -> list[Any]:
    conds: list[Any] = []
    if user.role != "admin":
        vis_ev = visible_event_condition(user)
        if vis_ev is not None:
            conds.append(vis_ev)
    if req.site_id:
        conds.append(Event.site_id == req.site_id)
    if req.area_id:
        conds.append(Event.area_id == req.area_id)
    if req.zone_id:
        conds.append(or_(Event.site_zone_id == req.zone_id, Event.runtime_zone_id == req.zone_id))
    if req.analytics_region_id:
        conds.append(Event.analytics_region_id == req.analytics_region_id)
    if req.camera_id:
        conds.append(or_(Event.camera_inventory_id == req.camera_id, Event.camera_id == req.camera_id))
    if req.event_types:
        conds.append(func.lower(Event.event_type).in_(req.event_types))
    if req.provenance_statuses:
        conds.append(func.upper(Event.provenance_status).in_(req.provenance_statuses))
    if req.review_statuses:
        conds.append(func.upper(Event.effective_review_status).in_(req.review_statuses))
    if req.severities:
        conds.append(func.lower(Event.severity).in_(req.severities))
    return conds


def _event_scope_conditions(
    req: ReportScopeRequest,
    window: ResolvedPeriodWindow,
    user: User,
) -> list[Any]:
    return [
        Event.occurred_at >= window.from_utc,
        Event.occurred_at <= window.to_utc,
        *_event_scope_conditions_without_time(req, user),
    ]


def _detection_scope_conditions(
    req: ReportScopeRequest,
    window: ResolvedPeriodWindow,
    user: User,
) -> list[Any]:
    conds: list[Any] = [
        Detection.is_superseded.is_(False),
        Detection.observed_at >= window.from_utc,
        Detection.observed_at <= window.to_utc,
    ]
    if user.role != "admin":
        vis_det = visible_detection_condition(user)
        if vis_det is not None:
            conds.append(vis_det)
    if req.site_id:
        conds.append(Detection.site_id == req.site_id)
    if req.area_id:
        conds.append(Detection.area_id == req.area_id)
    if req.zone_id:
        conds.append(Detection.site_zone_id == req.zone_id)
    if req.camera_id:
        conds.append(or_(Detection.camera_inventory_id == req.camera_id, Detection.camera_id == req.camera_id))
    return conds


def _track_scope_conditions(
    req: ReportScopeRequest,
    window: ResolvedPeriodWindow,
    user: User,
) -> list[Any]:
    conds: list[Any] = [
        ObjectTrack.first_observed_at >= window.from_utc,
        ObjectTrack.first_observed_at <= window.to_utc,
    ]
    if user.role != "admin":
        vis_tr = visible_track_condition(user)
        if vis_tr is not None:
            conds.append(vis_tr)
    if req.site_id:
        conds.append(ObjectTrack.site_id == req.site_id)
    if req.area_id:
        conds.append(ObjectTrack.area_id == req.area_id)
    if req.zone_id:
        conds.append(ObjectTrack.site_zone_id == req.zone_id)
    if req.camera_id:
        conds.append(or_(ObjectTrack.camera_inventory_id == req.camera_id, ObjectTrack.camera_id == req.camera_id))
    return conds


def _window_has_dst_transition(window: ResolvedPeriodWindow) -> bool:
    tz = ZoneInfo(window.timezone_name)
    return window.from_utc.astimezone(tz).utcoffset() != window.to_utc.astimezone(tz).utcoffset()


def _bucket_key(
    dt_utc: datetime,
    tz: ZoneInfo,
    gran: BucketGranularity,
    *,
    include_offset: bool = False,
) -> str:
    local = ensure_utc(dt_utc).astimezone(tz)
    if gran == BucketGranularity.HOUR:
        if include_offset:
            return local.strftime("%Y-%m-%d %H:00%z")
        return local.strftime("%Y-%m-%d %H:00")
    if gran == BucketGranularity.DAY:
        return local.strftime("%Y-%m-%d")
    if gran == BucketGranularity.WEEK:
        monday = local.date() - timedelta(days=local.weekday())
        return monday.strftime("%Y-%m-%d")
    return local.strftime("%Y-%m")


def _generate_bucket_spine(window: ResolvedPeriodWindow) -> list[str]:
    """Generate exact DST-aware local bucket labels covering [from_utc, to_utc] without fall-back collapse."""
    tz = ZoneInfo(window.timezone_name)
    include_offset = window.granularity == BucketGranularity.HOUR and _window_has_dst_transition(window)
    start_local = window.from_utc.astimezone(tz)
    end_local = window.to_utc.astimezone(tz)
    keys: list[str] = []

    if window.granularity == BucketGranularity.HOUR:
        cur = start_local.replace(minute=0, second=0, microsecond=0, fold=0).astimezone(timezone.utc)
        while cur <= window.to_utc and len(keys) < 72:
            k = _bucket_key(cur, tz, BucketGranularity.HOUR, include_offset=include_offset)
            if not keys or keys[-1] != k:
                keys.append(k)
            cur += timedelta(hours=1)
    elif window.granularity == BucketGranularity.DAY:
        cur_d = start_local.date()
        end_d = end_local.date()
        while cur_d <= end_d and len(keys) < 90:
            keys.append(cur_d.strftime("%Y-%m-%d"))
            cur_d += timedelta(days=1)
    elif window.granularity == BucketGranularity.WEEK:
        cur_d = start_local.date() - timedelta(days=start_local.weekday())
        end_d = end_local.date()
        while cur_d <= end_d and len(keys) < 60:
            keys.append(cur_d.strftime("%Y-%m-%d"))
            cur_d += timedelta(days=7)
    else:
        y, m = start_local.year, start_local.month
        end_ym = (end_local.year, end_local.month)
        while (y, m) <= end_ym and len(keys) < 24:
            keys.append(f"{y:04d}-{m:02d}")
            if m == 12:
                y += 1
                m = 1
            else:
                m += 1
    return keys


def _compute_time_weighted_f09_success_rate(
    observations: list[tuple[str, str, str, datetime]],
    *,
    window_end_utc: datetime,
    now_utc: datetime,
    lightweight_interval_s: float,
    heartbeat_interval_s: float,
    stale_threshold_s: float,
) -> tuple[float | None, float, float]:
    """Compute unbiased time-weighted healthy ratio from compacted F09 observations.

    Compensates for F09 healthy-heartbeat compaction (default 1800s) vs uncompacted failure
    persistence (default 120s) by weighting each device's observed state over the elapsed interval
    until its next observation, clamped against monitoring gaps so prolonged server downtime never
    inflates uptime.
    """
    if not observations:
        return None, 0.0, 0.0

    by_device: dict[tuple[str, str], list[tuple[str, datetime]]] = {}
    for dtype, did, status, chk in observations:
        if chk is None:
            continue
        by_device.setdefault((str(dtype), str(did)), []).append((str(status or "").upper(), ensure_utc(chk)))

    max_healthy_span = max(float(heartbeat_interval_s) * 1.5, float(stale_threshold_s), 60.0)
    max_fail_span = max(float(stale_threshold_s), float(lightweight_interval_s) * 4.5, 60.0)
    tail_cap_healthy = max(float(heartbeat_interval_s), float(lightweight_interval_s), 60.0)
    tail_cap_fail = max(float(lightweight_interval_s), 60.0)
    cap_end = min(now_utc, window_end_utc)

    healthy_s = 0.0
    monitored_s = 0.0

    for timeline in by_device.values():
        timeline.sort(key=lambda item: item[1])
        n = len(timeline)
        for idx, (st, ts) in enumerate(timeline):
            if st not in ("HEALTHY", "DEGRADED", "OFFLINE"):
                continue
            if idx + 1 < n:
                raw_dt = (timeline[idx + 1][1] - ts).total_seconds()
                if raw_dt <= 0.0:
                    raw_dt = 1.0
                span = min(raw_dt, max_healthy_span if st == "HEALTHY" else max_fail_span)
            else:
                raw_tail = max(0.0, (cap_end - ts).total_seconds())
                tcap = tail_cap_healthy if st == "HEALTHY" else tail_cap_fail
                span = min(raw_tail, tcap) if raw_tail > 0.0 else min(tcap, float(lightweight_interval_s))
            monitored_s += span
            if st == "HEALTHY":
                healthy_s += span

    if monitored_s <= 0.0:
        return None, 0.0, 0.0
    return round(healthy_s / monitored_s, 4), round(healthy_s, 2), round(monitored_s, 2)


def _percentile(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = (len(sorted_vals) - 1) * p
    lo = int(idx)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = idx - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def get_reports_meta(db: Session) -> dict[str, Any]:
    """Return shared scope options, report presets, canonical metric dictionary, and unavailable metric disclosures."""
    base = get_search_meta(db)
    return {
        "sites": base["sites"],
        "areas": base["areas"],
        "zones": base["zones"],
        "analytics_regions": base["analytics_regions"],
        "cameras": base["cameras"],
        "event_types": base["event_types"],
        "provenance_statuses": base["provenance_statuses"],
        "review_statuses": base["review_statuses"],
        "severities": base["severities"],
        "presets": [p.value for p in ReportPeriodPreset],
        "max_range_days": 366,
        "metric_dictionary": METRIC_DICTIONARY,
        "unavailable_metrics": UNAVAILABLE_METRICS,
        "supported_export_formats": ["json", "csv"],
        "pdf_export_supported": False,
        "pdf_export_note": (
            "Structured JSON and CSV exports are supported. Direct server-side PDF rendering "
            "is not currently implemented; export CSV or use browser Print-to-PDF from the generated report view."
        ),
    }


def build_dashboard_analytics(
    db: Session,
    *,
    req: ReportScopeRequest,
    user: User,
) -> dict[str, Any]:
    """Compute all authorized operational analytics using bounded database-side aggregations."""
    window = resolve_period_window(req)
    tz = ZoneInfo(window.timezone_name)
    is_pg = _is_postgres(db)
    now_utc = datetime.now(timezone.utc)
    ev_conds_notime = _event_scope_conditions_without_time(req, user)
    ev_conds = [
        Event.occurred_at >= window.from_utc,
        Event.occurred_at <= window.to_utc,
        *ev_conds_notime,
    ]

    # 1. Overview KPIs + provenance & timestamp-quality breakdowns (2 consolidated SQL queries)
    prov_tsq_rows = db.execute(
        select(Event.provenance_status, Event.timestamp_quality, func.count(Event.id))
        .where(*ev_conds)
        .group_by(Event.provenance_status, Event.timestamp_quality)
    ).all()
    events_by_provenance: dict[str, int] = {}
    timestamp_quality_breakdown: dict[str, int] = {}
    for prov_val, tsq_val, cnt in prov_tsq_rows:
        c = int(cnt)
        pk = str(prov_val)
        tk = str(tsq_val)
        events_by_provenance[pk] = events_by_provenance.get(pk, 0) + c
        timestamp_quality_breakdown[tk] = timestamp_quality_breakdown.get(tk, 0) + c
    events_total = sum(events_by_provenance.values())

    # Evidence attached vs unattached counts (matches F02/F06 including job-level EvidenceAsset rows)
    has_ev_pred = or_(
        Event.snapshot_path.is_not(None),
        Event.clip_path.is_not(None),
        exists(select(1).where(EvidenceAsset.event_id == Event.id)),
        and_(
            Event.job_id.is_not(None),
            exists(
                select(1).where(
                    EvidenceAsset.job_id == Event.job_id,
                    EvidenceAsset.event_id.is_(None),
                )
            ),
        ),
    )
    if events_total > 0:
        ov_row = db.execute(
            select(
                func.coalesce(
                    func.sum(case((Event.effective_review_status == "UNREVIEWED", 1), else_=0)),
                    0,
                ),
                func.count(func.distinct(func.coalesce(Event.camera_inventory_id, Event.camera_id))),
                func.coalesce(func.sum(case((has_ev_pred, 1), else_=0)), 0),
            ).where(*ev_conds)
        ).one()
        unreviewed_backlog = int(ov_row[0] or 0)
        cameras_with_activity = int(ov_row[1] or 0)
        events_with_evidence = int(ov_row[2] or 0)
    else:
        unreviewed_backlog = 0
        cameras_with_activity = 0
        events_with_evidence = 0

    # 2. Event breakdowns via SQL GROUP BY (type+severity combined into 1 query; legacy cameras included)
    if events_total > 0:
        type_sev_rows = db.execute(
            select(Event.event_type, Event.severity, func.count(Event.id))
            .where(*ev_conds)
            .group_by(Event.event_type, Event.severity)
        ).all()
        type_totals: dict[str, int] = {}
        sev_totals: dict[str, int] = {}
        for et_v, sev_v, cnt in type_sev_rows:
            c = int(cnt)
            type_totals[str(et_v)] = type_totals.get(str(et_v), 0) + c
            sev_totals[str(sev_v)] = sev_totals.get(str(sev_v), 0) + c
        events_by_type = [
            {"key": k, "count": v}
            for k, v in sorted(type_totals.items(), key=lambda kv: (-kv[1], kv[0]))
        ]
        events_by_severity = [
            {"key": k, "count": v}
            for k, v in sorted(sev_totals.items(), key=lambda kv: (-kv[1], kv[0]))
        ]

        site_rows = db.execute(
            select(Event.site_id, func.count(Event.id))
            .where(*ev_conds, Event.site_id.is_not(None))
            .group_by(Event.site_id)
            .order_by(func.count(Event.id).desc())
            .limit(20)
        ).all()
        area_rows = db.execute(
            select(Event.area_id, func.count(Event.id))
            .where(*ev_conds, Event.area_id.is_not(None))
            .group_by(Event.area_id)
            .order_by(func.count(Event.id).desc())
            .limit(20)
        ).all()
        zone_rows = db.execute(
            select(Event.site_zone_id, func.count(Event.id))
            .where(*ev_conds, Event.site_zone_id.is_not(None))
            .group_by(Event.site_zone_id)
            .order_by(func.count(Event.id).desc())
            .limit(20)
        ).all()
        cam_key_expr = func.coalesce(Event.camera_inventory_id, Event.camera_id)
        cam_rows = db.execute(
            select(cam_key_expr, func.count(Event.id))
            .where(*ev_conds, cam_key_expr.is_not(None))
            .group_by(cam_key_expr)
            .order_by(func.count(Event.id).desc())
            .limit(20)
        ).all()
    else:
        events_by_type = []
        events_by_severity = []
        site_rows = []
        area_rows = []
        zone_rows = []
        cam_rows = []

    # Batch resolve entity labels (zero N+1; falls back to legacy Camera table when needed)
    site_ids = [r[0] for r in site_rows if r[0]]
    area_ids = [r[0] for r in area_rows if r[0]]
    zone_ids = [r[0] for r in zone_rows if r[0]]
    cam_ids = [r[0] for r in cam_rows if r[0]]

    sites_map = {s.id: s.name for s in db.scalars(select(Site).where(Site.id.in_(site_ids))).all()} if site_ids else {}
    areas_map = {a.id: a.name for a in db.scalars(select(SiteArea).where(SiteArea.id.in_(area_ids))).all()} if area_ids else {}
    zones_map = {z.id: z.name for z in db.scalars(select(SiteZone).where(SiteZone.id.in_(zone_ids))).all()} if zone_ids else {}
    cams_map = {c.id: f"{c.name} ({c.code})" for c in db.scalars(select(CameraInventory).where(CameraInventory.id.in_(cam_ids))).all()} if cam_ids else {}
    missing_cam_ids = [cid for cid in cam_ids if cid not in cams_map]
    if missing_cam_ids:
        for legacy_cam in db.scalars(select(Camera).where(Camera.id.in_(missing_cam_ids))).all():
            cams_map[legacy_cam.id] = legacy_cam.name

    events_by_site = [{"id": sid, "label": sites_map.get(sid, sid), "count": int(cnt)} for sid, cnt in site_rows]
    events_by_area = [{"id": aid, "label": areas_map.get(aid, aid), "count": int(cnt)} for aid, cnt in area_rows]
    events_by_zone = [{"id": zid, "label": zones_map.get(zid, zid), "count": int(cnt)} for zid, cnt in zone_rows]
    events_by_camera = [{"id": cid, "label": cams_map.get(cid, cid), "count": int(cnt)} for cid, cnt in cam_rows]

    # 3. Timezone & DST-aware SQL GROUP BY time-series buckets (zero 50k truncation, zero fall-back collapse)
    has_dst = _window_has_dst_transition(window)
    include_offset = window.granularity == BucketGranularity.HOUR and has_dst
    spine = _generate_bucket_spine(window)
    spine_set = set(spine)
    bucket_map: dict[str, dict[str, Any]] = {
        k: {
            "bucket": k,
            "total": 0,
            "MODEL_PROPOSED": 0,
            "HUMAN_VERIFIED": 0,
            "HUMAN_REJECTED": 0,
            "UNCERTAIN": 0,
        }
        for k in spine
    }

    def _add_bucket_count(bk: str, prov: str | None, cnt: int) -> None:
        slot = bucket_map.get(bk)
        if slot is None:
            slot = {
                "bucket": bk,
                "total": 0,
                "MODEL_PROPOSED": 0,
                "HUMAN_VERIFIED": 0,
                "HUMAN_REJECTED": 0,
                "UNCERTAIN": 0,
            }
            bucket_map[bk] = slot
        slot["total"] += cnt
        ps = str(prov or "MODEL_PROPOSED").upper()
        if ps in slot:
            slot[ps] += cnt

    if events_total > 0:
        start_off_s = int(round((window.from_utc.astimezone(tz).utcoffset() or timedelta(0)).total_seconds()))
        end_off_s = int(round((window.to_utc.astimezone(tz).utcoffset() or timedelta(0)).total_seconds()))
        whole_hour_tz = (start_off_s % 3600 == 0) and (end_off_s % 3600 == 0)

        if is_pg:
            if window.granularity == BucketGranularity.HOUR:
                if whole_hour_tz:
                    pg_bucket = func.date_trunc("hour", Event.occurred_at).label("pg_bucket")
                    ts_rows = db.execute(
                        select(pg_bucket, Event.provenance_status, func.count(Event.id))
                        .where(*ev_conds)
                        .group_by(literal_column("1"), Event.provenance_status)
                    ).all()
                    for b_dt, prov, cnt in ts_rows:
                        if b_dt is not None:
                            bk = _bucket_key(b_dt, tz, BucketGranularity.HOUR, include_offset=include_offset)
                            _add_bucket_count(bk, prov, int(cnt))
                else:
                    qtr_bin = func.floor(func.extract("epoch", Event.occurred_at) / 900.0).label("qtr_bin")
                    ts_rows = db.execute(
                        select(qtr_bin, Event.provenance_status, func.count(Event.id))
                        .where(*ev_conds)
                        .group_by(literal_column("1"), Event.provenance_status)
                    ).all()
                    for bin_idx, prov, cnt in ts_rows:
                        if bin_idx is not None:
                            b_dt = datetime.fromtimestamp(int(bin_idx) * 900, tz=timezone.utc)
                            bk = _bucket_key(b_dt, tz, BucketGranularity.HOUR, include_offset=include_offset)
                            _add_bucket_count(bk, prov, int(cnt))
            else:
                pg_local_day = func.date_trunc("day", func.timezone(window.timezone_name, Event.occurred_at)).label("pg_local_day")
                ts_rows = db.execute(
                    select(pg_local_day, Event.provenance_status, func.count(Event.id))
                    .where(*ev_conds)
                    .group_by(literal_column("1"), Event.provenance_status)
                ).all()
                for local_dt, prov, cnt in ts_rows:
                    if local_dt is None:
                        continue
                    d = local_dt.date()
                    if window.granularity == BucketGranularity.DAY:
                        bk = d.strftime("%Y-%m-%d")
                    elif window.granularity == BucketGranularity.WEEK:
                        bk = (d - timedelta(days=d.weekday())).strftime("%Y-%m-%d")
                    else:
                        bk = d.strftime("%Y-%m")
                    _add_bucket_count(bk, prov, int(cnt))
        else:
            # SQLite SQL-side GROUP BY (zero 50k cap; exact DST & fractional-offset handling)
            if window.granularity != BucketGranularity.HOUR and not has_dst:
                offset_min = int(round(start_off_s / 60))
                local_day_expr = (
                    func.strftime("%Y-%m-%d", Event.occurred_at, f"{offset_min:+d} minutes")
                    if offset_min != 0
                    else func.strftime("%Y-%m-%d", Event.occurred_at)
                )
                ts_rows = db.execute(
                    select(local_day_expr, Event.provenance_status, func.count(Event.id))
                    .where(*ev_conds)
                    .group_by(local_day_expr, Event.provenance_status)
                ).all()
                for day_str, prov, cnt in ts_rows:
                    if not day_str:
                        continue
                    if window.granularity == BucketGranularity.DAY:
                        bk = str(day_str)
                    elif window.granularity == BucketGranularity.WEEK:
                        d = datetime.strptime(str(day_str), "%Y-%m-%d").date()
                        bk = (d - timedelta(days=d.weekday())).strftime("%Y-%m-%d")
                    else:
                        bk = str(day_str)[:7]
                    _add_bucket_count(bk, prov, int(cnt))
            else:
                if whole_hour_tz:
                    slice_expr = func.strftime("%Y-%m-%dT%H:00:00+00:00", Event.occurred_at)
                else:
                    min_str = func.strftime("%M", Event.occurred_at)
                    qtr_expr = case(
                        (min_str < "15", "00"),
                        (min_str < "30", "15"),
                        (min_str < "45", "30"),
                        else_="45",
                    )
                    slice_expr = func.strftime("%Y-%m-%dT%H:", Event.occurred_at).concat(qtr_expr).concat(":00+00:00")
                ts_rows = db.execute(
                    select(slice_expr, Event.provenance_status, func.count(Event.id))
                    .where(*ev_conds)
                    .group_by(slice_expr, Event.provenance_status)
                ).all()
                for slice_str, prov, cnt in ts_rows:
                    if not slice_str:
                        continue
                    b_dt = datetime.fromisoformat(str(slice_str))
                    bk = _bucket_key(b_dt, tz, window.granularity, include_offset=include_offset)
                    _add_bucket_count(bk, prov, int(cnt))

    timeseries_truncated = False
    ordered_keys = list(spine) + sorted(k for k in bucket_map if k not in spine_set)
    events_timeseries = [bucket_map[k] for k in ordered_keys]

    # 4. Object & Track analytics (strict SQL aggregates, ZERO .limit(30) total truncation!)
    det_conds = _detection_scope_conditions(req, window, user)
    det_rows = db.execute(
        select(Detection.class_name, func.count(Detection.id))
        .where(*det_conds)
        .group_by(Detection.class_name)
        .order_by(func.count(Detection.id).desc(), Detection.class_name.asc())
    ).all()
    all_det_classes = [{"class_name": str(k), "count": int(v)} for k, v in det_rows]
    detections_total = sum(d["count"] for d in all_det_classes)
    detections_by_class = all_det_classes[:30]
    det_other_slice = all_det_classes[30:]
    detections_other_classes_count = len(det_other_slice)
    detections_other_classes_total = sum(d["count"] for d in det_other_slice)

    tr_conds = _track_scope_conditions(req, window, user)
    tr_class_rows = db.execute(
        select(
            ObjectTrack.class_name,
            func.count(ObjectTrack.id),
            func.coalesce(func.sum(ObjectTrack.observation_count), 0),
        )
        .where(*tr_conds)
        .group_by(ObjectTrack.class_name)
        .order_by(func.count(ObjectTrack.id).desc(), ObjectTrack.class_name.asc())
    ).all()
    all_tr_classes = [
        {"class_name": str(c), "tracks": int(tcnt), "observations": int(ocnt)}
        for c, tcnt, ocnt in tr_class_rows
    ]
    tracks_total = sum(t["tracks"] for t in all_tr_classes)
    track_observations_total = sum(t["observations"] for t in all_tr_classes)
    tracks_by_class = all_tr_classes[:30]
    tr_other_slice = all_tr_classes[30:]
    tracks_other_classes_count = len(tr_other_slice)
    tracks_other_classes_total = sum(t["tracks"] for t in tr_other_slice)
    tracks_other_observations_total = sum(t["observations"] for t in tr_other_slice)

    # Track duration stats over ALL scoped tracks with valid non-negative source timestamps (zero 50k cap)
    if tracks_total == 0:
        track_duration_stats = {
            "valid_track_count": 0,
            "excluded_missing_timestamp_count": 0,
            "min_seconds": None,
            "median_seconds": None,
            "p90_seconds": None,
            "max_seconds": None,
        }
    elif is_pg:
        dur_valid_pred = and_(
            ObjectTrack.first_timestamp_s.is_not(None),
            ObjectTrack.last_timestamp_s.is_not(None),
            ObjectTrack.last_timestamp_s >= ObjectTrack.first_timestamp_s,
        )
        valid_dur_expr = case(
            (dur_valid_pred, ObjectTrack.last_timestamp_s - ObjectTrack.first_timestamp_s),
            else_=None,
        )
        td_row = db.execute(
            select(
                func.count(valid_dur_expr),
                func.min(valid_dur_expr),
                func.percentile_cont(0.5).within_group(valid_dur_expr),
                func.percentile_cont(0.9).within_group(valid_dur_expr),
                func.max(valid_dur_expr),
            ).where(*tr_conds)
        ).one()
        valid_cnt = int(td_row[0] or 0)
        track_duration_stats = {
            "valid_track_count": valid_cnt,
            "excluded_missing_timestamp_count": max(0, tracks_total - valid_cnt),
            "min_seconds": round(float(td_row[1]), 3) if td_row[1] is not None else None,
            "median_seconds": round(float(td_row[2]), 3) if td_row[2] is not None else None,
            "p90_seconds": round(float(td_row[3]), 3) if td_row[3] is not None else None,
            "max_seconds": round(float(td_row[4]), 3) if td_row[4] is not None else None,
        }
    else:
        tr_dur_valid_pred = and_(
            ObjectTrack.first_timestamp_s.is_not(None),
            ObjectTrack.last_timestamp_s.is_not(None),
            ObjectTrack.last_timestamp_s >= ObjectTrack.first_timestamp_s,
        )
        valid_durs = sorted(
            round(float(val), 3)
            for (val,) in db.execute(
                select(ObjectTrack.last_timestamp_s - ObjectTrack.first_timestamp_s)
                .where(*tr_conds, tr_dur_valid_pred)
                .execution_options(yield_per=5000)
            )
            if val is not None
        )
        track_duration_stats = {
            "valid_track_count": len(valid_durs),
            "excluded_missing_timestamp_count": max(0, tracks_total - len(valid_durs)),
            "min_seconds": valid_durs[0] if valid_durs else None,
            "median_seconds": round(float(median(valid_durs)), 3) if valid_durs else None,
            "p90_seconds": round(_percentile(valid_durs, 0.9), 3) if valid_durs else None,
            "max_seconds": valid_durs[-1] if valid_durs else None,
        }

    # 5. F05 Zone & Motion Analytics (honest persisted summary only; zero 50k drop!)
    f05_lower_types = {t.lower() for t in F05_EVENT_TYPES}
    f05_by_rule = [
        {
            "event_type": item["key"],
            "rule_type": EVENT_TYPE_TO_F05_RULE.get(item["key"].lower(), item["key"].lower()),
            "count": item["count"],
        }
        for item in events_by_type
        if item["key"].lower() in f05_lower_types
    ]
    f05_total = sum(item["count"] for item in f05_by_rule)

    crossing_dirs: dict[str, int] = {"A_TO_B": 0, "B_TO_A": 0}
    dwell_vals: list[float] = []
    dwell_excluded_uncertain = 0
    region_counts: dict[str, dict[str, Any]] = {}
    f05_unknown_ts = 0

    if f05_total > 0:
        f05_upper_types = tuple(t.upper() for t in F05_EVENT_TYPES)
        f05_conds = [*ev_conds, func.upper(Event.event_type).in_(f05_upper_types)]

        # Exact SQL GROUP BY for region counts and UNKNOWN timestamp_quality across ALL F05 events
        f05_reg_rows = db.execute(
            select(
                Event.analytics_region_id,
                func.count(Event.id),
                func.coalesce(
                    func.sum(case((func.upper(Event.timestamp_quality) == "UNKNOWN", 1), else_=0)),
                    0,
                ),
            )
            .where(*f05_conds)
            .group_by(Event.analytics_region_id)
        ).all()
        has_null_region_f05 = False
        for rid, cnt, unk_cnt in f05_reg_rows:
            f05_unknown_ts += int(unk_cnt or 0)
            if rid is not None:
                region_counts[str(rid)] = {
                    "region_id": str(rid),
                    "region_name": None,
                    "config_versions": set(),
                    "count": int(cnt),
                }
            elif int(cnt) > 0:
                has_null_region_f05 = True

        # Stream only detail rows needing JSON metadata (line_crossing, dwell_threshold, or null region_id)
        detail_pred = func.lower(Event.event_type).in_(("line_crossing", "dwell_threshold"))
        if has_null_region_f05:
            detail_pred = or_(detail_pred, Event.analytics_region_id.is_(None))
        f05_detail_iter = db.execute(
            select(Event.event_type, Event.analytics_region_id, Event.timestamp_quality, Event.metadata_json)
            .where(*f05_conds, detail_pred)
            .execution_options(yield_per=5000)
        )
        for et, rid, tsq, meta in f05_detail_iter:
            et_low = str(et or "").lower()
            m = meta if isinstance(meta, dict) else {}
            tsq_upper = str(tsq or "").upper()
            if tsq_upper != "UNKNOWN" and m.get("timestamp_uncertain") is True:
                f05_unknown_ts += 1

            eff_rid = str(rid) if rid else (str(m["region_id"]) if m.get("region_id") else None)
            if eff_rid:
                rc = region_counts.get(eff_rid)
                if rc is None:
                    rc = {
                        "region_id": eff_rid,
                        "region_name": m.get("region_name"),
                        "config_versions": set(),
                        "count": 0,
                    }
                    region_counts[eff_rid] = rc
                if rid is None:
                    rc["count"] += 1
                if rc["region_name"] is None and m.get("region_name"):
                    rc["region_name"] = m.get("region_name")
                if m.get("region_config_version") is not None:
                    try:
                        rc["config_versions"].add(int(m["region_config_version"]))
                    except (TypeError, ValueError):
                        pass

            if et_low == "line_crossing":
                cd = str(m.get("crossing_direction") or "").upper()
                if cd in crossing_dirs:
                    crossing_dirs[cd] += 1
            elif et_low == "dwell_threshold":
                if tsq_upper == "UNKNOWN" or m.get("timestamp_uncertain") is True:
                    dwell_excluded_uncertain += 1
                elif isinstance(m.get("measured_value"), (int, float)):
                    dwell_vals.append(float(m["measured_value"]))

    reg_ids = list(region_counts.keys())
    reg_objs = (
        {
            r.id: r
            for r in db.scalars(
                select(CameraAnalyticsRegion).where(CameraAnalyticsRegion.id.in_(reg_ids))
            ).all()
        }
        if reg_ids
        else {}
    )
    f05_by_region = sorted(
        [
            {
                "region_id": rid,
                "region_name": (reg_objs[rid].name if rid in reg_objs else info["region_name"]) or rid,
                "geometry_type": reg_objs[rid].geometry_type if rid in reg_objs else None,
                "config_versions_seen": sorted(info["config_versions"]),
                "count": info["count"],
            }
            for rid, info in region_counts.items()
        ],
        key=lambda x: x["count"],
        reverse=True,
    )[:20]

    dwell_vals.sort()
    f05_dwell_summary = {
        "valid_event_count": len(dwell_vals),
        "excluded_uncertain_timestamp_count": dwell_excluded_uncertain,
        "min_seconds": round(dwell_vals[0], 2) if dwell_vals else None,
        "mean_seconds": round(sum(dwell_vals) / len(dwell_vals), 2) if dwell_vals else None,
        "max_seconds": round(dwell_vals[-1], 2) if dwell_vals else None,
    }

    # 6. Review Workload & Turnaround
    # FNC-009: Query ReviewRecord.created_at directly against authorized events WITHOUT restricting Event.occurred_at
    # to the period, so backlog reviews performed during the period on older events are truthfully counted!
    scoped_ev_ids_subq = select(Event.id).where(*ev_conds)
    scoped_ev_ids_notime_subq = select(Event.id).where(*ev_conds_notime)
    rev_action_rows = db.execute(
        select(ReviewRecord.action, func.count(ReviewRecord.id))
        .where(
            ReviewRecord.event_id.in_(scoped_ev_ids_notime_subq),
            ReviewRecord.created_at >= window.from_utc,
            ReviewRecord.created_at <= window.to_utc,
        )
        .group_by(ReviewRecord.action)
    ).all()
    reviews_by_action = {str(k): int(v) for k, v in rev_action_rows}
    reviews_total = sum(reviews_by_action.values())

    # Review turnaround: first review timestamp minus event occurred_at (zero 50k cap)
    if events_total == 0:
        review_turnaround = {
            "sample_count": 0,
            "min_seconds": None,
            "median_seconds": None,
            "mean_seconds": None,
            "p90_seconds": None,
        }
    else:
        first_rev_subq = (
            select(
                ReviewRecord.event_id.label("ev_id"),
                func.min(ReviewRecord.created_at).label("first_rev_at"),
            )
            .where(ReviewRecord.event_id.in_(scoped_ev_ids_subq))
            .group_by(ReviewRecord.event_id)
            .subquery()
        )
        if is_pg:
            raw_delta = func.extract("epoch", first_rev_subq.c.first_rev_at - Event.occurred_at)
            pos_delta = case((raw_delta >= 0.0, raw_delta), else_=None)
            ta_row = db.execute(
                select(
                    func.count(pos_delta),
                    func.min(pos_delta),
                    func.percentile_cont(0.5).within_group(pos_delta),
                    func.avg(pos_delta),
                    func.percentile_cont(0.9).within_group(pos_delta),
                )
                .select_from(Event)
                .join(first_rev_subq, first_rev_subq.c.ev_id == Event.id)
            ).one()
            review_turnaround = {
                "sample_count": int(ta_row[0] or 0),
                "min_seconds": round(float(ta_row[1]), 2) if ta_row[1] is not None else None,
                "median_seconds": round(float(ta_row[2]), 2) if ta_row[2] is not None else None,
                "mean_seconds": round(float(ta_row[3]), 2) if ta_row[3] is not None else None,
                "p90_seconds": round(float(ta_row[4]), 2) if ta_row[4] is not None else None,
            }
        else:
            turnaround_secs: list[float] = []
            for occ_at, rev_at in db.execute(
                select(Event.occurred_at, first_rev_subq.c.first_rev_at)
                .join(first_rev_subq, first_rev_subq.c.ev_id == Event.id)
                .execution_options(yield_per=5000)
            ):
                if occ_at and rev_at:
                    delta = (ensure_utc(rev_at) - ensure_utc(occ_at)).total_seconds()
                    if delta >= 0.0:
                        turnaround_secs.append(round(delta, 2))
            turnaround_secs.sort()
            review_turnaround = {
                "sample_count": len(turnaround_secs),
                "min_seconds": turnaround_secs[0] if turnaround_secs else None,
                "median_seconds": round(float(median(turnaround_secs)), 2) if turnaround_secs else None,
                "mean_seconds": round(sum(turnaround_secs) / len(turnaround_secs), 2) if turnaround_secs else None,
                "p90_seconds": round(_percentile(turnaround_secs, 0.9), 2) if turnaround_secs else None,
            }

    # Reviewer-specific workload is strictly ADMIN-ONLY per Section 4.6 & 9
    reviewer_workload: list[dict[str, Any]] | None = None
    if user.role == "admin":
        if reviews_total > 0:
            rw_rows = db.execute(
                select(ReviewRecord.reviewer_id, func.count(ReviewRecord.id))
                .where(
                    ReviewRecord.event_id.in_(scoped_ev_ids_notime_subq),
                    ReviewRecord.created_at >= window.from_utc,
                    ReviewRecord.created_at <= window.to_utc,
                    ReviewRecord.reviewer_id.is_not(None),
                )
                .group_by(ReviewRecord.reviewer_id)
                .order_by(func.count(ReviewRecord.id).desc())
                .limit(20)
            ).all()
            r_uids = [r[0] for r in rw_rows if r[0]]
            u_map = (
                {u.id: u.name for u in db.scalars(select(User).where(User.id.in_(r_uids))).all()}
                if r_uids
                else {}
            )
            reviewer_workload = [
                {"reviewer_id": uid, "reviewer_name": u_map.get(uid, "Unknown"), "review_count": int(cnt)}
                for uid, cnt in rw_rows
            ]
        else:
            reviewer_workload = []

    # 7. Evidence assets summary (DB-side GROUP BY over scoped events & job-level assets)
    if events_total > 0:
        scoped_job_ids_subq = select(Event.job_id).where(*ev_conds, Event.job_id.is_not(None))
        ev_asset_rows = db.execute(
            select(EvidenceAsset.asset_type, func.count(EvidenceAsset.id))
            .where(
                or_(
                    EvidenceAsset.event_id.in_(scoped_ev_ids_subq),
                    and_(
                        EvidenceAsset.event_id.is_(None),
                        EvidenceAsset.job_id.in_(scoped_job_ids_subq),
                    ),
                )
            )
            .group_by(EvidenceAsset.asset_type)
        ).all()
        evidence_assets_by_type = {str(k): int(v) for k, v in ev_asset_rows}
    else:
        evidence_assets_by_type = {}

    # 8. Current Point-in-Time Connectivity Snapshot & Persisted Recording Retrieval Tasks
    cam_inv_conds = [CameraInventory.status == "ACTIVE"]
    if req.site_id:
        cam_inv_conds.append(CameraInventory.site_id == req.site_id)
    if req.area_id:
        cam_inv_conds.append(CameraInventory.area_id == req.area_id)
    if req.zone_id:
        cam_inv_conds.append(CameraInventory.zone_id == req.zone_id)
    if req.camera_id:
        cam_inv_conds.append(CameraInventory.id == req.camera_id)

    total_registered_cameras = int(
        db.scalar(select(func.count(CameraInventory.id)).where(*cam_inv_conds)) or 0
    )
    scoped_cam_ids_subq = select(CameraInventory.id).where(*cam_inv_conds)
    conn_state_rows = db.execute(
        select(CameraConnection.connection_state, func.count(CameraConnection.id))
        .where(CameraConnection.camera_inventory_id.in_(scoped_cam_ids_subq))
        .group_by(CameraConnection.connection_state)
    ).all()
    conn_states = {str(k): int(v) for k, v in conn_state_rows}
    configured_conn_total = sum(conn_states.values())
    unconfigured_cameras = max(0, total_registered_cameras - configured_conn_total)
    if unconfigured_cameras > 0:
        conn_states["NOT_CONFIGURED"] = conn_states.get("NOT_CONFIGURED", 0) + unconfigured_cameras

    ret_conds: list[Any] = [
        RecordingRetrievalTask.created_at >= window.from_utc,
        RecordingRetrievalTask.created_at <= window.to_utc,
    ]
    if req.camera_id or req.site_id or req.area_id or req.zone_id:
        ret_conds.append(RecordingRetrievalTask.camera_inventory_id.in_(scoped_cam_ids_subq))
    ret_rows = db.execute(
        select(RecordingRetrievalTask.state, func.count(RecordingRetrievalTask.id))
        .where(*ret_conds)
        .group_by(RecordingRetrievalTask.state)
    ).all()
    retrieval_by_state = {str(k): int(v) for k, v in ret_rows}

    # 9. F09 measured operational health & reliability summary
    # FNC-009: Dynamic stale threshold from F09 policy, active-only devices, unprobed active devices -> UNKNOWN,
    # and unbiased time-weighted probe_success_rate compensating for heartbeat compaction.
    f09_policy = get_health_policy(db)
    stale_threshold_s = float(f09_policy.stale_threshold_seconds)

    camera_only_scope = bool(req.camera_id or req.area_id or req.zone_id)
    if camera_only_scope:
        total_active_recorders = 0
        scoped_rec_ids_subq = None
    else:
        rec_conds: list[Any] = [RecorderDevice.status == "ACTIVE"]
        if req.site_id:
            rec_conds.append(RecorderDevice.site_id == req.site_id)
        scoped_rec_ids_subq = select(RecorderDevice.id).where(*rec_conds)
        total_active_recorders = int(
            db.scalar(select(func.count(RecorderDevice.id)).where(*rec_conds)) or 0
        )

    active_devices_in_scope = total_registered_cameras + total_active_recorders

    if camera_only_scope:
        active_state_filter = and_(
            DeviceHealthState.device_type == "CAMERA",
            DeviceHealthState.camera_inventory_id.in_(scoped_cam_ids_subq),
        )
    else:
        assert scoped_rec_ids_subq is not None
        active_state_filter = or_(
            and_(
                DeviceHealthState.device_type == "CAMERA",
                DeviceHealthState.camera_inventory_id.in_(scoped_cam_ids_subq),
            ),
            and_(
                DeviceHealthState.device_type == "RECORDER",
                DeviceHealthState.recorder_id.in_(scoped_rec_ids_subq),
            ),
        )

    f09_states = list(
        db.scalars(select(DeviceHealthState).where(active_state_filter)).all()
    )
    f09_state_counts: dict[str, int] = {
        "HEALTHY": 0,
        "DEGRADED": 0,
        "OFFLINE": 0,
        "UNKNOWN": 0,
        "DISABLED": 0,
    }
    f09_rec_avail: dict[str, int] = {}
    f09_stale_count = 0
    for st_row in f09_states:
        chk = ensure_utc(st_row.checked_at) if st_row.checked_at else None
        is_stale = st_row.health_status != "DISABLED" and (
            chk is None or (now_utc - chk).total_seconds() > stale_threshold_s
        )
        eff = "UNKNOWN" if is_stale else str(st_row.health_status)
        f09_state_counts[eff] = f09_state_counts.get(eff, 0) + 1
        if is_stale:
            f09_stale_count += 1
        ra = str(st_row.recording_availability_status or "NOT_CHECKED")
        f09_rec_avail[ra] = f09_rec_avail.get(ra, 0) + 1

    unprobed_active_devices_count = max(0, active_devices_in_scope - len(f09_states))
    if unprobed_active_devices_count > 0:
        f09_state_counts["UNKNOWN"] = f09_state_counts.get("UNKNOWN", 0) + unprobed_active_devices_count

    f09_obs_conds: list[Any] = [
        DeviceHealthObservation.checked_at >= window.from_utc,
        DeviceHealthObservation.checked_at <= window.to_utc,
    ]
    f09_inc_conds: list[Any] = [
        DeviceHealthIncident.opened_at >= window.from_utc,
        DeviceHealthIncident.opened_at <= window.to_utc,
    ]
    if req.site_id:
        f09_obs_conds.append(DeviceHealthObservation.site_id == req.site_id)
        f09_inc_conds.append(DeviceHealthIncident.site_id == req.site_id)
    if req.area_id:
        f09_obs_conds.append(DeviceHealthObservation.area_id == req.area_id)
        f09_inc_conds.append(DeviceHealthIncident.area_id == req.area_id)
    if req.zone_id:
        f09_obs_conds.append(DeviceHealthObservation.camera_inventory_id.in_(scoped_cam_ids_subq))
        f09_inc_conds.append(DeviceHealthIncident.camera_inventory_id.in_(scoped_cam_ids_subq))
    if req.camera_id:
        f09_obs_conds.append(DeviceHealthObservation.camera_inventory_id == req.camera_id)
        f09_inc_conds.append(DeviceHealthIncident.camera_inventory_id == req.camera_id)

    f09_obs_tuples: list[tuple[str, str, str, datetime]] = []
    f09_obs_by_status: dict[str, int] = {}
    for dtype, did, st_val, chk_at in db.execute(
        select(
            DeviceHealthObservation.device_type,
            DeviceHealthObservation.device_id,
            DeviceHealthObservation.health_status,
            DeviceHealthObservation.checked_at,
        )
        .where(*f09_obs_conds)
        .execution_options(yield_per=5000)
    ):
        st_key = str(st_val)
        f09_obs_by_status[st_key] = f09_obs_by_status.get(st_key, 0) + 1
        if chk_at is not None:
            f09_obs_tuples.append((str(dtype), str(did), st_key, chk_at))

    f09_probes_total = sum(f09_obs_by_status.values())
    f09_probes_healthy = f09_obs_by_status.get("HEALTHY", 0)
    f09_probe_success_rate, f09_healthy_s, f09_monitored_s = _compute_time_weighted_f09_success_rate(
        f09_obs_tuples,
        window_end_utc=window.to_utc,
        now_utc=now_utc,
        lightweight_interval_s=float(f09_policy.lightweight_interval_seconds),
        heartbeat_interval_s=float(f09_policy.heartbeat_persist_interval_seconds),
        stale_threshold_s=stale_threshold_s,
    )

    f09_inc_rows = list(
        db.scalars(select(DeviceHealthIncident).where(*f09_inc_conds)).all()
    )
    f09_outage_count = len(f09_inc_rows)
    f09_resolved_durs = [
        float(i.duration_seconds)
        for i in f09_inc_rows
        if i.state == "RESOLVED" and not i.duration_uncertain and i.duration_seconds is not None
    ]

    health_monitoring_summary = {
        "active_devices_in_scope": active_devices_in_scope,
        "devices_with_health_state": len(f09_states),
        "unprobed_active_devices_count": unprobed_active_devices_count,
        "current_state_counts": f09_state_counts,
        "stale_devices_count": f09_stale_count,
        "stale_threshold_seconds_policy": int(f09_policy.stale_threshold_seconds),
        "probe_checks_in_period": f09_probes_total,
        "probe_healthy_count": f09_probes_healthy,
        "probe_success_rate": f09_probe_success_rate,
        "probe_success_rate_methodology": "time_weighted_state_intervals",
        "healthy_monitored_seconds": f09_healthy_s,
        "monitored_seconds_total": f09_monitored_s,
        "probe_counts_by_status": f09_obs_by_status,
        "observed_outage_count": f09_outage_count,
        "observed_outage_open_count": sum(1 for i in f09_inc_rows if i.state == "OPEN"),
        "observed_outage_resolved_with_valid_duration": len(f09_resolved_durs),
        "observed_outage_total_seconds": round(sum(f09_resolved_durs), 2) if f09_resolved_durs else None,
        "recording_availability_counts": f09_rec_avail,
        "methodology_caveat": (
            "Probe success rate is time-weighted over bounded periodic F09 state intervals "
            "(compensating for healthy-heartbeat compaction) and observed outage intervals come "
            "from sparse periodic probes only — NOT continuous 24/7 video stream uptime percentage."
        ),
    }

    # 10. F10 measured case workflow summary (ZERO 5k cap, historical as_of backlog, preserved reopened resolutions)
    from app.services.cases.service import _case_visibility_condition

    f10_base_conds: list[Any] = []
    f10_vis = _case_visibility_condition(user)
    if f10_vis is not None:
        f10_base_conds.append(f10_vis)
    if req.site_id:
        f10_base_conds.append(IncidentCase.site_id == req.site_id)
    if req.area_id:
        f10_base_conds.append(IncidentCase.area_id == req.area_id)
    if req.camera_id:
        f10_base_conds.append(IncidentCase.camera_inventory_id == req.camera_id)

    as_of = min(now_utc, window.to_utc)
    is_historical = window.to_utc < (now_utc - timedelta(seconds=60))

    # 10a. Cases created in period + time-to-acknowledge (SQL on PG; streamed exact on SQLite)
    created_conds = [
        *f10_base_conds,
        IncidentCase.created_at >= window.from_utc,
        IncidentCase.created_at <= window.to_utc,
    ]
    if is_pg:
        ack_delta = func.extract("epoch", IncidentCase.acknowledged_at - IncidentCase.created_at)
        valid_ack = case(
            (and_(IncidentCase.acknowledged_at.is_not(None), ack_delta >= 0.0), ack_delta),
            else_=None,
        )
        excl_ack = case(
            (and_(IncidentCase.acknowledged_at.is_not(None), ack_delta < 0.0), 1),
            else_=0,
        )
        cr_row = db.execute(
            select(
                func.count(IncidentCase.id),
                func.count(valid_ack),
                func.coalesce(func.sum(excl_ack), 0),
                func.min(valid_ack),
                func.percentile_cont(0.5).within_group(valid_ack),
                func.avg(valid_ack),
            ).where(*created_conds)
        ).one()
        cases_created = int(cr_row[0] or 0)
        ack_summary = {
            "sample_count": int(cr_row[1] or 0),
            "excluded_uncertain_count": int(cr_row[2] or 0),
            "min": round(float(cr_row[3]), 2) if cr_row[3] is not None else None,
            "median": round(float(cr_row[4]), 2) if cr_row[4] is not None else None,
            "mean": round(float(cr_row[5]), 2) if cr_row[5] is not None else None,
        }
    else:
        cases_created = 0
        ack_durs: list[float] = []
        ack_excluded = 0
        for cr_at, ack_at in db.execute(
            select(IncidentCase.created_at, IncidentCase.acknowledged_at)
            .where(*created_conds)
            .execution_options(yield_per=5000)
        ):
            cases_created += 1
            if cr_at and ack_at:
                d_ack = (ensure_utc(ack_at) - ensure_utc(cr_at)).total_seconds()
                if d_ack >= 0.0:
                    ack_durs.append(d_ack)
                else:
                    ack_excluded += 1
        ack_durs.sort()
        ack_summary = {
            "sample_count": len(ack_durs),
            "excluded_uncertain_count": ack_excluded,
            "min": round(ack_durs[0], 2) if ack_durs else None,
            "median": round(float(median(ack_durs)), 2) if ack_durs else None,
            "mean": round(sum(ack_durs) / len(ack_durs), 2) if ack_durs else None,
        }

    # 10b. Cases resolved in period (preserves historical resolutions even after case REOPEN via CaseActivity!)
    res_act_subq = (
        select(
            CaseActivity.case_id.label("cid"),
            func.min(CaseActivity.created_at).label("act_res_at"),
        )
        .where(
            CaseActivity.action == "RESOLVE",
            CaseActivity.created_at >= window.from_utc,
            CaseActivity.created_at <= window.to_utc,
        )
        .group_by(CaseActivity.case_id)
        .subquery()
    )
    direct_res_pred = and_(
        IncidentCase.resolved_at.is_not(None),
        IncidentCase.resolved_at >= window.from_utc,
        IncidentCase.resolved_at <= window.to_utc,
    )
    eff_res_at = case((direct_res_pred, IncidentCase.resolved_at), else_=res_act_subq.c.act_res_at)
    resolved_in_period_pred = or_(direct_res_pred, res_act_subq.c.act_res_at.is_not(None))

    if is_pg:
        res_delta = func.extract("epoch", eff_res_at - IncidentCase.created_at)
        valid_res = case(
            (and_(IncidentCase.created_at.is_not(None), eff_res_at.is_not(None), res_delta >= 0.0), res_delta),
            else_=None,
        )
        excl_res = case(
            (and_(IncidentCase.created_at.is_not(None), eff_res_at.is_not(None), res_delta >= 0.0), 0),
            else_=1,
        )
        rs_row = db.execute(
            select(
                func.count(IncidentCase.id),
                func.count(valid_res),
                func.coalesce(func.sum(excl_res), 0),
                func.min(valid_res),
                func.percentile_cont(0.5).within_group(valid_res),
                func.avg(valid_res),
            )
            .select_from(IncidentCase)
            .outerjoin(res_act_subq, res_act_subq.c.cid == IncidentCase.id)
            .where(*f10_base_conds, resolved_in_period_pred)
        ).one()
        cases_resolved = int(rs_row[0] or 0)
        res_summary = {
            "sample_count": int(rs_row[1] or 0),
            "excluded_uncertain_count": int(rs_row[2] or 0),
            "min": round(float(rs_row[3]), 2) if rs_row[3] is not None else None,
            "median": round(float(rs_row[4]), 2) if rs_row[4] is not None else None,
            "mean": round(float(rs_row[5]), 2) if rs_row[5] is not None else None,
        }
    else:
        cases_resolved = 0
        res_durs: list[float] = []
        res_excluded = 0
        for cr_at, r_at in db.execute(
            select(IncidentCase.created_at, eff_res_at)
            .select_from(IncidentCase)
            .outerjoin(res_act_subq, res_act_subq.c.cid == IncidentCase.id)
            .where(*f10_base_conds, resolved_in_period_pred)
            .execution_options(yield_per=5000)
        ):
            cases_resolved += 1
            if cr_at and r_at:
                d_res = (ensure_utc(r_at) - ensure_utc(cr_at)).total_seconds()
                if d_res >= 0.0:
                    res_durs.append(d_res)
                else:
                    res_excluded += 1
            else:
                res_excluded += 1
        res_durs.sort()
        res_summary = {
            "sample_count": len(res_durs),
            "excluded_uncertain_count": res_excluded,
            "min": round(res_durs[0], 2) if res_durs else None,
            "median": round(float(median(res_durs)), 2) if res_durs else None,
            "mean": round(sum(res_durs) / len(res_durs), 2) if res_durs else None,
        }

    # 10c. Open backlog as-of `as_of` (strictly isolates historical windows from later creations/resolutions!)
    open_by_status: dict[str, int] = {}
    open_by_priority: dict[str, int] = {}
    unassigned_open_cases = 0
    escalated_open_cases = 0
    open_backlog_age_median: float | None = None

    if is_historical:
        last_res_subq = (
            select(
                CaseActivity.case_id.label("cid"),
                func.max(CaseActivity.created_at).label("last_res_at"),
            )
            .where(CaseActivity.action == "RESOLVE", CaseActivity.created_at <= as_of)
            .group_by(CaseActivity.case_id)
            .subquery()
        )
        last_reopen_subq = (
            select(
                CaseActivity.case_id.label("cid"),
                func.max(CaseActivity.created_at).label("last_reopen_at"),
            )
            .where(CaseActivity.action == "REOPEN", CaseActivity.created_at <= as_of)
            .group_by(CaseActivity.case_id)
            .subquery()
        )
        hist_open_pred = and_(
            IncidentCase.created_at <= as_of,
            or_(
                and_(
                    last_res_subq.c.last_res_at.is_(None),
                    or_(IncidentCase.resolved_at.is_(None), IncidentCase.resolved_at > as_of),
                ),
                and_(
                    last_res_subq.c.last_res_at.is_not(None),
                    last_reopen_subq.c.last_reopen_at.is_not(None),
                    last_reopen_subq.c.last_reopen_at > last_res_subq.c.last_res_at,
                ),
            ),
        )
        open_from = (
            select(
                IncidentCase.status,
                IncidentCase.priority,
                func.coalesce(
                    func.sum(case((IncidentCase.assignee_id.is_(None), 1), else_=0)),
                    0,
                ),
                func.count(IncidentCase.id),
            )
            .select_from(IncidentCase)
            .outerjoin(last_res_subq, last_res_subq.c.cid == IncidentCase.id)
            .outerjoin(last_reopen_subq, last_reopen_subq.c.cid == IncidentCase.id)
            .where(*f10_base_conds, hist_open_pred)
            .group_by(IncidentCase.status, IncidentCase.priority)
        )
        open_grp_rows = db.execute(open_from).all()
    else:
        open_grp_rows = db.execute(
            select(
                IncidentCase.status,
                IncidentCase.priority,
                func.coalesce(
                    func.sum(case((IncidentCase.assignee_id.is_(None), 1), else_=0)),
                    0,
                ),
                func.count(IncidentCase.id),
            )
            .where(*f10_base_conds, IncidentCase.status != "RESOLVED")
            .group_by(IncidentCase.status, IncidentCase.priority)
        ).all()

    for st_v, pr_v, unass_cnt, cnt in open_grp_rows:
        c = int(cnt)
        # Historical open case that was resolved later maps to OPEN rather than RESOLVED in open_by_status
        st_key = "OPEN" if (is_historical and str(st_v) == "RESOLVED") else str(st_v)
        pr_key = str(pr_v)
        open_by_status[st_key] = open_by_status.get(st_key, 0) + c
        open_by_priority[pr_key] = open_by_priority.get(pr_key, 0) + c
        unassigned_open_cases += int(unass_cnt or 0)
        if st_key == "ESCALATED":
            escalated_open_cases += c

    open_cases_total = sum(open_by_status.values())
    if open_cases_total > 0:
        if is_pg:
            age_expr = func.extract("epoch", as_of - IncidentCase.created_at)
            pos_age = case((age_expr >= 0.0, age_expr), else_=None)
            if is_historical:
                med_age = db.scalar(
                    select(func.percentile_cont(0.5).within_group(pos_age))
                    .select_from(IncidentCase)
                    .outerjoin(last_res_subq, last_res_subq.c.cid == IncidentCase.id)
                    .outerjoin(last_reopen_subq, last_reopen_subq.c.cid == IncidentCase.id)
                    .where(*f10_base_conds, hist_open_pred)
                )
            else:
                med_age = db.scalar(
                    select(func.percentile_cont(0.5).within_group(pos_age))
                    .where(*f10_base_conds, IncidentCase.status != "RESOLVED")
                )
            open_backlog_age_median = round(float(med_age), 2) if med_age is not None else None
        else:
            if is_historical:
                age_stmt = (
                    select(IncidentCase.created_at)
                    .select_from(IncidentCase)
                    .outerjoin(last_res_subq, last_res_subq.c.cid == IncidentCase.id)
                    .outerjoin(last_reopen_subq, last_reopen_subq.c.cid == IncidentCase.id)
                    .where(*f10_base_conds, hist_open_pred)
                    .execution_options(yield_per=5000)
                )
            else:
                age_stmt = (
                    select(IncidentCase.created_at)
                    .where(*f10_base_conds, IncidentCase.status != "RESOLVED")
                    .execution_options(yield_per=5000)
                )
            backlog_ages: list[float] = []
            for (cr_at,) in db.execute(age_stmt):
                if cr_at:
                    age = (as_of - ensure_utc(cr_at)).total_seconds()
                    if age >= 0.0:
                        backlog_ages.append(age)
            open_backlog_age_median = round(float(median(backlog_ages)), 2) if backlog_ages else None

    case_workflow_summary = {
        "cases_created_in_period": cases_created,
        "cases_resolved_in_period": cases_resolved,
        "open_cases_total": open_cases_total,
        "open_cases_by_status": open_by_status,
        "open_cases_by_priority": open_by_priority,
        "unassigned_open_count": unassigned_open_cases,
        "escalated_open_count": escalated_open_cases,
        "open_backlog_age_median_seconds": open_backlog_age_median,
        "backlog_as_of_utc": as_of.isoformat(),
        "backlog_is_historical": is_historical,
        "time_to_acknowledge_seconds": ack_summary,
        "time_to_resolve_seconds": res_summary,
        "calendar_elapsed_caveat": (
            "Case durations reflect elapsed calendar time only (not business-hours SLA compliance). "
            "No SLA compliance percentage is claimed without an explicit configured SLA calendar."
        ),
    }

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "period": {
            "preset": window.preset,
            "timezone_name": window.timezone_name,
            "from_utc": window.from_utc.isoformat(),
            "to_utc": window.to_utc.isoformat(),
            "from_local": window.from_local,
            "to_local": window.to_local,
            "granularity": window.granularity.value,
            "span_hours": window.span_hours,
        },
        "scope": {
            "site_id": req.site_id,
            "area_id": req.area_id,
            "zone_id": req.zone_id,
            "analytics_region_id": req.analytics_region_id,
            "camera_id": req.camera_id,
            "event_types": req.event_types,
            "provenance_statuses": req.provenance_statuses,
            "review_statuses": req.review_statuses,
            "severities": req.severities,
        },
        "overview": {
            "events_total": events_total,
            "model_proposed_events": events_by_provenance.get("MODEL_PROPOSED", 0),
            "human_verified_events": events_by_provenance.get("HUMAN_VERIFIED", 0),
            "human_rejected_events": events_by_provenance.get("HUMAN_REJECTED", 0),
            "uncertain_events": events_by_provenance.get("UNCERTAIN", 0),
            "unreviewed_backlog": unreviewed_backlog,
            "cameras_with_activity": cameras_with_activity,
            "detections_total": detections_total,
            "tracks_total": tracks_total,
            "track_observations_total": track_observations_total,
            "f05_events_total": f05_total,
            "events_with_evidence": events_with_evidence,
            "events_without_evidence": max(0, events_total - events_with_evidence),
        },
        "events_timeseries": events_timeseries,
        "timeseries_truncated": timeseries_truncated,
        "breakdowns": {
            "by_type": events_by_type,
            "by_provenance": events_by_provenance,
            "by_severity": events_by_severity,
            "by_site": events_by_site,
            "by_area": events_by_area,
            "by_zone": events_by_zone,
            "by_camera": events_by_camera,
            "by_timestamp_quality": timestamp_quality_breakdown,
        },
        "object_track_analytics": {
            "detections_total": detections_total,
            "detections_by_class": detections_by_class,
            "total_distinct_detection_classes": len(all_det_classes),
            "detections_other_classes_count": detections_other_classes_count,
            "detections_other_classes_total": detections_other_classes_total,
            "tracks_total": tracks_total,
            "track_observations_total": track_observations_total,
            "tracks_by_class": tracks_by_class,
            "total_distinct_track_classes": len(all_tr_classes),
            "tracks_other_classes_count": tracks_other_classes_count,
            "tracks_other_classes_total": tracks_other_classes_total,
            "tracks_other_observations_total": tracks_other_observations_total,
            "track_duration_stats": track_duration_stats,
            "unit_caveat": (
                "Frame-level detections are NOT unique people or objects. Tracks are strictly "
                "single-camera session-scoped; cross-camera identity is not inferred."
            ),
        },
        "f05_spatial_analytics": {
            "total_events": f05_total,
            "by_rule_type": f05_by_rule,
            "by_region": f05_by_region,
            "line_crossings_by_direction": crossing_dirs,
            "dwell_summary": f05_dwell_summary,
            "unknown_timestamp_events": f05_unknown_ts,
            "historical_occupancy_status": "not_currently_measurable",
            "multi_camera_disclaimer": MULTI_CAMERA_DISCLAIMER,
        },
        "review_workload": {
            "unreviewed_backlog": unreviewed_backlog,
            "reviews_total_in_period": reviews_total,
            "reviews_by_action": reviews_by_action,
            "turnaround": review_turnaround,
            "reviewer_workload": reviewer_workload,
            "reviewer_workload_restricted": user.role != "admin",
        },
        "evidence_summary": {
            "events_with_evidence": events_with_evidence,
            "events_without_evidence": max(0, events_total - events_with_evidence),
            "assets_by_type": evidence_assets_by_type,
        },
        "coverage_snapshot": {
            "registered_cameras_in_scope": total_registered_cameras,
            "current_connection_states": conn_states,
            "recording_retrievals_in_period": retrieval_by_state,
            "historical_uptime_status": "not_currently_measurable",
            "caveat": (
                "Connection counts reflect current point-in-time configuration/probe state ONLY. "
                "Continuous 24/7 video stream uptime percentage and continuous recording gaps are "
                "not currently measurable; sparse F09 probe summaries are reported under health_monitoring_summary."
            ),
        },
        "health_monitoring_summary": health_monitoring_summary,
        "case_workflow_summary": case_workflow_summary,
        "unavailable_metrics": UNAVAILABLE_METRICS,
        "caveats": [
            "MODEL_PROPOSED events are AI detections/rule proposals and must not be treated as confirmed real-world incidents until human reviewed.",
            "Zero persisted events in a bucket or scope does not prove zero real-world incidents; it may reflect absent streams, unmonitored cameras, or disabled rules.",
            MULTI_CAMERA_DISCLAIMER,
        ],
    }


def generate_operational_report(
    db: Session,
    *,
    req: ReportGenerateRequest,
    user: User,
) -> dict[str, Any]:
    """Generate a structured daily/weekly/monthly/custom operational report backed by identical dashboard aggregates."""
    data = build_dashboard_analytics(db, req=req, user=user)
    ov = data["overview"]
    period = data["period"]

    preset_titles = {
        "daily": "Daily Operational Monitoring Report",
        "today": "Daily Operational Monitoring Report (Today)",
        "yesterday": "Daily Operational Monitoring Report (Yesterday)",
        "weekly": "Weekly Operational Monitoring Report",
        "this_week": "Weekly Operational Monitoring Report (This Week)",
        "previous_week": "Weekly Operational Monitoring Report (Previous Week)",
        "monthly": "Monthly Operational Monitoring Report",
        "this_month": "Monthly Operational Monitoring Report (This Month)",
        "previous_month": "Monthly Operational Monitoring Report (Previous Month)",
        "last_7_days": "7-Day Operational Monitoring Report",
        "last_30_days": "30-Day Operational Monitoring Report",
        "custom": "Custom-Range Operational Monitoring Report",
    }
    report_title = (req.title or "").strip() or preset_titles.get(period["preset"], "Operational Monitoring Report")

    summary_lines = [
        (
            f"During {period['from_local']} to {period['to_local']} ({period['timezone_name']}), "
            f"VIMAS recorded {ov['events_total']} persisted event(s) across {ov['cameras_with_activity']} camera(s) with activity."
        ),
        (
            f"Provenance breakdown: {ov['model_proposed_events']} MODEL_PROPOSED, "
            f"{ov['human_verified_events']} HUMAN_VERIFIED, {ov['human_rejected_events']} HUMAN_REJECTED, "
            f"{ov['uncertain_events']} UNCERTAIN; {ov['unreviewed_backlog']} event(s) remain unreviewed."
        ),
        (
            f"Persisted model observations in scope: {ov['detections_total']} frame-level detection(s), "
            f"{ov['tracks_total']} session-scoped track(s) ({ov['track_observations_total']} track observation(s)), "
            f"and {ov['f05_events_total']} F05 spatial analytics event(s)."
        ),
        (
            f"Evidence metadata: {ov['events_with_evidence']} event(s) have attached evidence references; "
            f"{ov['events_without_evidence']} event(s) have no attached evidence."
        ),
    ]

    return {
        "report_title": report_title,
        "report_type": period["preset"],
        "summary_mode": "deterministic_measured_only",
        "deterministic_summary": summary_lines,
        "metric_dictionary": METRIC_DICTIONARY,
        **data,
    }


def export_report_csv(
    db: Session,
    *,
    req: ReportGenerateRequest,
    user: User,
    max_rows: int = MAX_CSV_EXPORT_ROWS,
) -> tuple[str, int, bool]:
    """Produce a bounded, authorization-safe, formula-escaped CSV report matching dashboard totals exactly."""
    report = generate_operational_report(db, req=req, user=user)
    period = report["period"]
    ov = report["overview"]

    data_rows: list[list[Any]] = [
        ["metadata", "report_title", "title", report["report_title"], "text", ""],
        ["metadata", "period_preset", "preset", period["preset"], "text", ""],
        ["metadata", "period_start_local", "from_local", period["from_local"], period["timezone_name"], period["from_utc"]],
        ["metadata", "period_end_local", "to_local", period["to_local"], period["timezone_name"], period["to_utc"]],
        ["metadata", "generated_at_utc", "generated_at", report["generated_at"], "UTC", ""],
    ]

    # Overview metrics
    for k, unit in [
        ("events_total", "events"),
        ("model_proposed_events", "events"),
        ("human_verified_events", "events"),
        ("human_rejected_events", "events"),
        ("uncertain_events", "events"),
        ("unreviewed_backlog", "events"),
        ("cameras_with_activity", "cameras"),
        ("detections_total", "detections"),
        ("tracks_total", "tracks"),
        ("track_observations_total", "observations"),
        ("f05_events_total", "events"),
        ("events_with_evidence", "events"),
        ("events_without_evidence", "events"),
    ]:
        data_rows.append(["overview", k, k, ov[k], unit, ""])

    # Time series buckets
    for b in report["events_timeseries"]:
        data_rows.append([
            "events_timeseries",
            b["bucket"],
            period["granularity"],
            b["total"],
            "events",
            f"proposed={b['MODEL_PROPOSED']},verified={b['HUMAN_VERIFIED']},rejected={b['HUMAN_REJECTED']},uncertain={b['UNCERTAIN']}",
        ])

    # Event breakdowns (including site, area, zone, and camera)
    for item in report["breakdowns"]["by_type"]:
        data_rows.append(["events_by_type", item["key"], item["key"], item["count"], "events", ""])
    for item in report["breakdowns"]["by_severity"]:
        data_rows.append(["events_by_severity", item["key"], item["key"], item["count"], "events", ""])
    for item in report["breakdowns"]["by_site"]:
        data_rows.append(["events_by_site", item["label"], item["id"], item["count"], "events", ""])
    for item in report["breakdowns"]["by_area"]:
        data_rows.append(["events_by_area", item["label"], item["id"], item["count"], "events", ""])
    for item in report["breakdowns"]["by_zone"]:
        data_rows.append(["events_by_zone", item["label"], item["id"], item["count"], "events", ""])
    for item in report["breakdowns"]["by_camera"]:
        data_rows.append(["events_by_camera", item["label"], item["id"], item["count"], "events", ""])

    # F05 spatial analytics (rule types, regions, line crossings, dwell summary)
    f05 = report["f05_spatial_analytics"]
    for item in f05["by_rule_type"]:
        data_rows.append(["f05_by_rule_type", item["rule_type"], item["event_type"], item["count"], "events", ""])
    for item in f05["by_region"]:
        vers = ",".join(str(v) for v in item.get("config_versions_seen", []))
        data_rows.append([
            "f05_by_region",
            item["region_name"],
            item["region_id"],
            item["count"],
            "events",
            f"geometry={item.get('geometry_type') or 'unknown'},config_versions={vers}",
        ])
    for direction, cnt in f05["line_crossings_by_direction"].items():
        data_rows.append(["f05_line_crossings", direction, direction, cnt, "events", ""])
    dwell = f05["dwell_summary"]
    data_rows.append([
        "f05_dwell_summary",
        "valid_event_count",
        "valid_event_count",
        dwell["valid_event_count"],
        "events",
        f"excluded_uncertain={dwell['excluded_uncertain_timestamp_count']}",
    ])
    for dk in ("min_seconds", "mean_seconds", "max_seconds"):
        if dwell.get(dk) is not None:
            data_rows.append(["f05_dwell_summary", dk, dk, dwell[dk], "seconds", "excludes uncertain timestamps"])

    # Object & track analytics (top-N + explicit overflow bucket when >30 distinct classes)
    ota = report["object_track_analytics"]
    for item in ota["detections_by_class"]:
        data_rows.append(["detections_by_class", item["class_name"], item["class_name"], item["count"], "detections", "frame-level detections"])
    if ota.get("detections_other_classes_count", 0) > 0:
        data_rows.append([
            "detections_by_class",
            "__other_classes__",
            "other_classes",
            ota["detections_other_classes_total"],
            "detections",
            f"{ota['detections_other_classes_count']} additional class(es) beyond top 30",
        ])
    for item in ota["tracks_by_class"]:
        data_rows.append(["tracks_by_class", item["class_name"], item["class_name"], item["tracks"], "tracks", f"observations={item['observations']}"])
    if ota.get("tracks_other_classes_count", 0) > 0:
        data_rows.append([
            "tracks_by_class",
            "__other_classes__",
            "other_classes",
            ota["tracks_other_classes_total"],
            "tracks",
            f"{ota['tracks_other_classes_count']} additional class(es); observations={ota['tracks_other_observations_total']}",
        ])

    # Review workload & turnaround
    rw = report["review_workload"]
    data_rows.append(["review_workload", "reviews_total_in_period", "reviews_total_in_period", rw["reviews_total_in_period"], "reviews", ""])
    if rw["turnaround"].get("median_seconds") is not None:
        data_rows.append([
            "review_workload",
            "turnaround_median_seconds",
            "median_seconds",
            rw["turnaround"]["median_seconds"],
            "seconds",
            f"sample_count={rw['turnaround']['sample_count']}",
        ])
    for act, cnt in rw["reviews_by_action"].items():
        data_rows.append(["reviews_by_action", act, act, cnt, "reviews", ""])
    if rw.get("reviewer_workload") is not None:
        for item in rw["reviewer_workload"]:
            data_rows.append(["reviewer_workload", item["reviewer_name"], item["reviewer_id"], item["review_count"], "reviews", "admin-only"])

    # Connectivity snapshot
    for st, cnt in report["coverage_snapshot"]["current_connection_states"].items():
        data_rows.append(["current_camera_connection_snapshot", st, st, cnt, "cameras", "point-in-time only, not historical uptime"])

    # F09 Health Monitoring summary
    hm = report["health_monitoring_summary"]
    data_rows.append(["f09_health_monitoring", "active_devices_in_scope", "active_devices_in_scope", hm["active_devices_in_scope"], "devices", ""])
    data_rows.append(["f09_health_monitoring", "devices_with_health_state", "devices_with_health_state", hm["devices_with_health_state"], "devices", ""])
    data_rows.append(["f09_health_monitoring", "unprobed_active_devices_count", "unprobed_active_devices_count", hm["unprobed_active_devices_count"], "devices", "counted under UNKNOWN"])
    data_rows.append(["f09_health_monitoring", "stale_devices_count", "stale_devices_count", hm["stale_devices_count"], "devices", f"stale_threshold_seconds={hm['stale_threshold_seconds_policy']}"])
    for st, cnt in hm["current_state_counts"].items():
        data_rows.append(["f09_health_monitoring", f"state_{st}", st, cnt, "devices", ""])
    data_rows.append(["f09_health_monitoring", "probe_checks_in_period", "probe_checks_in_period", hm["probe_checks_in_period"], "probes", ""])
    data_rows.append([
        "f09_health_monitoring",
        "probe_success_rate",
        "probe_success_rate",
        "" if hm["probe_success_rate"] is None else hm["probe_success_rate"],
        "ratio",
        f"methodology={hm['probe_success_rate_methodology']},monitored_s={hm['monitored_seconds_total']}",
    ])
    data_rows.append(["f09_health_monitoring", "observed_outage_count", "observed_outage_count", hm["observed_outage_count"], "incidents", f"open={hm['observed_outage_open_count']}"])
    data_rows.append([
        "f09_health_monitoring",
        "observed_outage_total_seconds",
        "observed_outage_total_seconds",
        "" if hm["observed_outage_total_seconds"] is None else hm["observed_outage_total_seconds"],
        "seconds",
        f"resolved_with_valid_duration={hm['observed_outage_resolved_with_valid_duration']}",
    ])

    # F10 Incident & Case Workflow summary
    cw = report["case_workflow_summary"]
    data_rows.append(["f10_case_workflow", "cases_created_in_period", "cases_created_in_period", cw["cases_created_in_period"], "cases", ""])
    data_rows.append(["f10_case_workflow", "cases_resolved_in_period", "cases_resolved_in_period", cw["cases_resolved_in_period"], "cases", ""])
    data_rows.append([
        "f10_case_workflow",
        "open_cases_total",
        "open_cases_total",
        cw["open_cases_total"],
        "cases",
        f"as_of={cw['backlog_as_of_utc']},historical={cw['backlog_is_historical']}",
    ])
    data_rows.append(["f10_case_workflow", "unassigned_open_count", "unassigned_open_count", cw["unassigned_open_count"], "cases", ""])
    data_rows.append(["f10_case_workflow", "escalated_open_count", "escalated_open_count", cw["escalated_open_count"], "cases", ""])
    for st, cnt in cw["open_cases_by_status"].items():
        data_rows.append(["f10_case_workflow", f"open_status_{st}", st, cnt, "cases", ""])
    for pr, cnt in cw["open_cases_by_priority"].items():
        data_rows.append(["f10_case_workflow", f"open_priority_{pr}", pr, cnt, "cases", ""])
    if cw["open_backlog_age_median_seconds"] is not None:
        data_rows.append(["f10_case_workflow", "open_backlog_age_median_seconds", "open_backlog_age_median_seconds", cw["open_backlog_age_median_seconds"], "seconds", "calendar elapsed"])
    if cw["time_to_acknowledge_seconds"]["median"] is not None:
        data_rows.append(["f10_case_workflow", "time_to_acknowledge_median_seconds", "ack_median", cw["time_to_acknowledge_seconds"]["median"], "seconds", "calendar elapsed"])
    if cw["time_to_resolve_seconds"]["median"] is not None:
        data_rows.append(["f10_case_workflow", "time_to_resolve_median_seconds", "resolve_median", cw["time_to_resolve_seconds"]["median"], "seconds", "calendar elapsed"])

    # Unavailable metric disclosures
    for u in report["unavailable_metrics"]:
        data_rows.append(["unavailable_metric", u["id"], u["status"], "not_currently_measurable", "n/a", u["reason"]])

    # Strictly enforce MAX_CSV_EXPORT_ROWS (reserve 1 row for explicit truncation notice when capped)
    effective_cap = max(2, int(max_rows))
    header = ["section", "metric_or_bucket", "key", "value", "unit", "notes"]
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    rows_written = 0

    def _emit(row: list[Any]) -> None:
        nonlocal rows_written
        writer.writerow(sanitize_csv_row(row))
        rows_written += 1

    _emit(header)
    truncated = False
    if len(data_rows) <= effective_cap - 1:
        for row in data_rows:
            _emit(row)
    else:
        truncated = True
        keep = max(0, effective_cap - 2)
        omitted = len(data_rows) - keep
        for row in data_rows[:keep]:
            _emit(row)
        _emit([
            "metadata",
            "export_truncated",
            "truncated",
            "true",
            "boolean",
            f"Export reached max row limit ({effective_cap}); {omitted} row(s) omitted.",
        ])

    return buf.getvalue(), rows_written, truncated
