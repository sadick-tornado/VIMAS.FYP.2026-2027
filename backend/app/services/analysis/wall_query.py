"""Cross-video forensic query service for the VIMAS Multi-Video Analysis Wall.

Queries completed ``VideoAnalysisJob`` records enriched with F01 Site/Camera names,
F02 Event context, and F11 VehicleSighting plates/attributes so operators can load
multiple related analyzed videos into one synchronized wall (same day, same week,
custom date range, detected classes, or bilingual EN/SW resembling search).

Security invariants:
- Strictly enforces VideoAnalysisJob ownership isolation (matching ``/source-video`` and
  ``/annotated-video`` streaming authorization).
- Respects ``vehicles.read_full`` RBAC: ``viewer`` users receive masked plates
  (``T *** ABC``) and receive ``PermissionError`` (HTTP 403) if they pass an explicit
  unmasked ``plate_query``.
- Zero N+1 queries (batched lookups across Sites, Cameras, Events, and VehicleSightings).
"""

from __future__ import annotations

from datetime import date, datetime, time as dt_time, timedelta, timezone
from pathlib import Path
import re
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.permissions import has_permission
from app.core.sql_safety import LIKE_ESCAPE_CHAR, like_contains
from app.database.models import (
    Camera,
    CameraInventory,
    Event,
    Site,
    User,
    VehicleSighting,
    VideoAnalysisJob,
)
from app.services.vehicles.plates import clean_plate_compact, mask_plate_for_viewer

MAX_WALL_QUERY_LIMIT = 100
MAX_TIMELINE_MARKERS_PER_VIDEO = 40

# Bilingual Kiswahili -> English semantic token expansion for resembling search
_SW_TO_EN_TERMS: dict[str, tuple[str, ...]] = {
    "moto": ("fire",),
    "mwali": ("fire",),
    "moshi": ("smoke",),
    "mtu": ("person",),
    "watu": ("person",),
    "gari": ("car", "truck", "bus", "van", "suv", "vehicle"),
    "magari": ("car", "truck", "bus", "van", "suv", "vehicle"),
    "lori": ("truck",),
    "malori": ("truck",),
    "basi": ("bus",),
    "mabasi": ("bus",),
    "pikipiki": ("motorcycle",),
    "nyeupe": ("white",),
    "jeupe": ("white",),
    "nyeusi": ("black",),
    "jeusi": ("black",),
    "nyekundu": ("red",),
    "jekundu": ("red",),
    "bluu": ("blue",),
    "buluu": ("blue",),
    "kijani": ("green",),
    "njano": ("yellow",),
    "kijivu": ("gray", "grey", "silver"),
}

_COLOR_TERMS = frozenset({"white", "black", "gray", "grey", "silver", "red", "blue", "green", "yellow"})
_TZ_PLATE_PATTERN = re.compile(
    r"\b((?:T|MC)\s*\d{3}\s*[A-Z]{3}|(?:DFPA|DFP|STK|STJ|STL|STM|SU|SM|PT|JW)\s*\d{2,5}(?:\s*[A-Z])?|Z\s*\d{3,4}\s*[A-Z]{1,3})\b",
    re.I,
)


class AnalysisWallQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date_preset: Literal[
        "all",
        "today",
        "same_day",
        "this_week",
        "same_week",
        "last_30_days",
        "custom",
    ] = "all"
    anchor_job_id: str | None = Field(default=None, max_length=36)
    from_date: date | None = None
    to_date: date | None = None
    timezone_name: str = Field(default="UTC", max_length=80)

    site_id: str | None = Field(default=None, max_length=36)
    camera_id: str | None = Field(default=None, max_length=36)
    model_role: str | None = Field(default=None, max_length=32)
    review_status: str | None = Field(default=None, max_length=32)
    detected_classes: list[str] = Field(default_factory=list, max_length=20)
    query_text: str | None = Field(default=None, max_length=200)
    plate_query: str | None = Field(default=None, max_length=40)
    vehicle_color: str | None = Field(default=None, max_length=32)
    vehicle_make: str | None = Field(default=None, max_length=64)
    only_with_annotated: bool = False
    job_ids: list[str] = Field(default_factory=list, max_length=50)
    limit: int = Field(default=60, ge=1, le=MAX_WALL_QUERY_LIMIT)

    @field_validator("timezone_name")
    @classmethod
    def _validate_tz(cls, v: str) -> str:
        cleaned = (v or "UTC").strip() or "UTC"
        try:
            ZoneInfo(cleaned)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Unsupported timezone '{cleaned}'.") from exc
        return cleaned

    @field_validator("detected_classes")
    @classmethod
    def _norm_classes(cls, items: list[str]) -> list[str]:
        out: list[str] = []
        for x in items:
            c = str(x).strip().lower()
            if c and c not in out:
                out.append(c)
        return out

    @field_validator("query_text", "plate_query", "vehicle_color", "vehicle_make", "model_role", "review_status")
    @classmethod
    def _strip_opt(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = " ".join(v.strip().split())
        return s or None


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _format_mmss(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    m, s = divmod(total, 60)
    return f"{m:02d}:{s:02d}"


def _resolve_date_window(
    req: AnalysisWallQueryRequest,
    *,
    anchor_dt_utc: datetime | None,
    now_utc: datetime,
) -> tuple[datetime | None, datetime | None, str | None]:
    tz = ZoneInfo(req.timezone_name)
    now_local = now_utc.astimezone(tz)

    if req.date_preset == "all":
        return None, None, None

    if req.date_preset == "today":
        d = now_local.date()
        start = datetime.combine(d, dt_time.min, tzinfo=tz).astimezone(timezone.utc)
        end = datetime.combine(d, dt_time.max, tzinfo=tz).astimezone(timezone.utc)
        return start, end, f"Today ({d.isoformat()})"

    if req.date_preset == "same_day":
        ref_local = (anchor_dt_utc or now_utc).astimezone(tz)
        d = ref_local.date()
        start = datetime.combine(d, dt_time.min, tzinfo=tz).astimezone(timezone.utc)
        end = datetime.combine(d, dt_time.max, tzinfo=tz).astimezone(timezone.utc)
        return start, end, f"Same day ({d.isoformat()})"

    if req.date_preset == "this_week":
        monday = now_local.date() - timedelta(days=now_local.weekday())
        sunday = monday + timedelta(days=6)
        start = datetime.combine(monday, dt_time.min, tzinfo=tz).astimezone(timezone.utc)
        end = datetime.combine(sunday, dt_time.max, tzinfo=tz).astimezone(timezone.utc)
        return start, end, f"This week ({monday.isoformat()} – {sunday.isoformat()})"

    if req.date_preset == "same_week":
        ref_local = (anchor_dt_utc or now_utc).astimezone(tz)
        monday = ref_local.date() - timedelta(days=ref_local.weekday())
        sunday = monday + timedelta(days=6)
        start = datetime.combine(monday, dt_time.min, tzinfo=tz).astimezone(timezone.utc)
        end = datetime.combine(sunday, dt_time.max, tzinfo=tz).astimezone(timezone.utc)
        return start, end, f"Same week ({monday.isoformat()} – {sunday.isoformat()})"

    if req.date_preset == "last_30_days":
        start = (now_local - timedelta(days=30)).astimezone(timezone.utc)
        return start, now_utc, "Last 30 days"

    if req.date_preset == "custom":
        start = (
            datetime.combine(req.from_date, dt_time.min, tzinfo=tz).astimezone(timezone.utc)
            if req.from_date
            else None
        )
        end = (
            datetime.combine(req.to_date, dt_time.max, tzinfo=tz).astimezone(timezone.utc)
            if req.to_date
            else None
        )
        label = (
            f"{req.from_date.isoformat() if req.from_date else '...'} – "
            f"{req.to_date.isoformat() if req.to_date else '...'}"
        )
        return start, end, f"Date range ({label})"

    return None, None, None


def _build_timeline_markers(
    job: VideoAnalysisJob,
    sightings: list[VehicleSighting],
    *,
    can_read_full_plate: bool,
    matched_timestamps: list[float],
) -> list[dict[str, Any]]:
    markers: list[dict[str, Any]] = []
    proposed = job.proposed_events if isinstance(job.proposed_events, dict) else {}

    def _add_events(items: Any, default_cat: str) -> None:
        if not isinstance(items, list):
            return
        for ev in items:
            if not isinstance(ev, dict):
                continue
            start_s = float(ev.get("start_seconds") or ev.get("start_timestamp_s") or 0.0)
            end_s = float(ev.get("end_seconds") or ev.get("end_timestamp_s") or start_s)
            cls_name = str(ev.get("class_name") or ev.get("event_type") or default_cat).lower()
            cat = default_cat
            if "fire" in cls_name:
                cat = "fire"
            elif "smoke" in cls_name:
                cat = "smoke"
            elif cls_name in {"car", "truck", "bus", "van", "suv", "motorcycle", "vehicle"}:
                cat = "vehicle"
            elif cls_name == "person":
                cat = "person"
            markers.append(
                {
                    "start_s": round(max(0.0, start_s), 2),
                    "end_s": round(max(start_s, end_s), 2),
                    "category": cat,
                    "label": f"{cls_name.title()} @ {_format_mmss(start_s)}",
                }
            )

    _add_events(proposed.get("fire_events"), "fire")
    _add_events(proposed.get("smoke_events"), "smoke")
    _add_events(proposed.get("combined_events"), "fire")
    _add_events(proposed.get("general_events"), "general")

    for vs in sightings:
        pts = vs.best_frame_pts_seconds
        if pts is None:
            continue
        eff_plate = vs.verified_plate or vs.normalized_plate or vs.raw_ocr_text
        shown_plate = eff_plate if can_read_full_plate else mask_plate_for_viewer(eff_plate)
        lbl = f"Plate {shown_plate}" if shown_plate else f"Vehicle ({vs.vehicle_color or vs.vehicle_type or 'detected'})"
        markers.append(
            {
                "start_s": round(max(0.0, float(pts)), 2),
                "end_s": round(max(0.0, float(pts)) + 1.0, 2),
                "category": "plate" if shown_plate else "vehicle",
                "label": f"{lbl} @ {_format_mmss(float(pts))}",
            }
        )

    for ts in matched_timestamps[:8]:
        markers.append(
            {
                "start_s": round(max(0.0, ts), 2),
                "end_s": round(max(0.0, ts) + 0.8, 2),
                "category": "match",
                "label": f"Search Match @ {_format_mmss(ts)}",
            }
        )

    markers.sort(key=lambda m: (m["start_s"], m["category"]))
    return markers[:MAX_TIMELINE_MARKERS_PER_VIDEO]


def _extract_class_timestamps(job: VideoAnalysisJob, target_classes: set[str]) -> list[float]:
    timestamps: list[float] = []
    proposed = job.proposed_events if isinstance(job.proposed_events, dict) else {}
    for key in ("fire_events", "smoke_events", "combined_events", "general_events"):
        for ev in proposed.get(key) or []:
            if not isinstance(ev, dict):
                continue
            cname = str(ev.get("class_name") or "").lower()
            if cname in target_classes or (key == "fire_events" and "fire" in target_classes) or (key == "smoke_events" and "smoke" in target_classes):
                ts = ev.get("start_seconds")
                if isinstance(ts, (int, float)):
                    timestamps.append(round(float(ts), 2))

    # Fall back to job.results sampled frames when proposed_events didn't break out general classes
    if not timestamps and isinstance(job.results, list):
        for fr in job.results:
            if not isinstance(fr, dict):
                continue
            for d in fr.get("detections") or []:
                cname = str(d.get("class_name") or "").lower()
                if cname in target_classes:
                    ts = fr.get("timestamp_seconds", fr.get("source_timestamp"))
                    if isinstance(ts, (int, float)):
                        timestamps.append(round(float(ts), 2))
                        break
            if len(timestamps) >= 12:
                break
    return sorted(set(timestamps))


def query_analysis_wall_videos(
    db: Session,
    req: AnalysisWallQueryRequest,
    user: User,
) -> dict[str, Any]:
    """Query completed analyzed videos for the Multi-Video Analysis Wall."""
    can_full_plate = has_permission(user, "vehicles.read_full")

    if req.plate_query and not can_full_plate:
        raise PermissionError(
            "Filtering videos by license plate number requires Operator or Administrator permission."
        )

    # Check if query_text embeds an explicit Tanzanian plate when user is viewer
    inline_plate_match = _TZ_PLATE_PATTERN.search(req.query_text or "")
    if inline_plate_match and not can_full_plate:
        raise PermissionError(
            "Searching by license plate number requires Operator or Administrator permission."
        )

    # Strict ownership matching /source-video & /annotated-video authorization
    base_conds: list[Any] = [
        func.upper(VideoAnalysisJob.state) == "COMPLETED",
        VideoAnalysisJob.user_id == str(user.id),
    ]

    if req.job_ids:
        base_conds.append(VideoAnalysisJob.id.in_(req.job_ids))
    if req.site_id:
        base_conds.append(VideoAnalysisJob.site_id == req.site_id)
    if req.camera_id:
        base_conds.append(
            (VideoAnalysisJob.camera_inventory_id == req.camera_id)
            | (VideoAnalysisJob.camera_id == req.camera_id)
        )
    if req.model_role:
        base_conds.append(
            func.lower(VideoAnalysisJob.model_role).like(
                like_contains(req.model_role.lower()),
                escape=LIKE_ESCAPE_CHAR,
            )
        )

    # Resolve anchor timestamp for same_day / same_week presets
    anchor_dt_utc: datetime | None = None
    if req.anchor_job_id:
        anchor_row = db.get(VideoAnalysisJob, req.anchor_job_id)
        if anchor_row is not None and str(anchor_row.user_id) == str(user.id):
            anchor_dt_utc = _ensure_utc(anchor_row.created_at)

    now_utc = datetime.now(timezone.utc)
    start_utc, end_utc, date_window_label = _resolve_date_window(
        req,
        anchor_dt_utc=anchor_dt_utc,
        now_utc=now_utc,
    )
    if start_utc is not None:
        base_conds.append(VideoAnalysisJob.created_at >= start_utc)
    if end_utc is not None:
        base_conds.append(VideoAnalysisJob.created_at <= end_utc)

    jobs = list(
        db.scalars(
            select(VideoAnalysisJob)
            .where(*base_conds)
            .order_by(VideoAnalysisJob.created_at.desc(), VideoAnalysisJob.id.desc())
            .limit(250)
        ).all()
    )

    if not jobs:
        return {
            "total": 0,
            "date_window_label": date_window_label,
            "plate_masked": not can_full_plate,
            "items": [],
        }

    job_ids = [j.id for j in jobs]
    site_ids = {j.site_id for j in jobs if j.site_id}
    cinv_ids = {j.camera_inventory_id for j in jobs if j.camera_inventory_id}
    cam_ids = {j.camera_id for j in jobs if j.camera_id}

    sites_map = (
        {s.id: s.name for s in db.scalars(select(Site).where(Site.id.in_(site_ids))).all()}
        if site_ids
        else {}
    )
    cinvs_map = (
        {c.id: c.name for c in db.scalars(select(CameraInventory).where(CameraInventory.id.in_(cinv_ids))).all()}
        if cinv_ids
        else {}
    )
    cams_map = (
        {c.id: c.name for c in db.scalars(select(Camera).where(Camera.id.in_(cam_ids))).all()}
        if cam_ids
        else {}
    )

    # Batch load linked F02 Events and F11 VehicleSightings (zero N+1)
    events_by_job: dict[str, list[Event]] = {}
    for ev in db.scalars(select(Event).where(Event.job_id.in_(job_ids))).all():
        if ev.job_id:
            events_by_job.setdefault(ev.job_id, []).append(ev)

    sightings_by_job: dict[str, list[VehicleSighting]] = {}
    for vs in db.scalars(select(VehicleSighting).where(VehicleSighting.job_id.in_(job_ids))).all():
        if vs.job_id:
            sightings_by_job.setdefault(vs.job_id, []).append(vs)

    # Pre-expand bilingual query tokens
    raw_tokens = [tok.lower() for tok in re.findall(r"[a-zA-Z0-9_-]+", req.query_text or "") if len(tok) >= 2]
    expanded_terms: set[str] = set(raw_tokens)
    for tok in raw_tokens:
        for mapped in _SW_TO_EN_TERMS.get(tok, ()):
            expanded_terms.add(mapped)

    plate_compact_filter = clean_plate_compact(req.plate_query) if req.plate_query else ""
    inline_plate_compact = clean_plate_compact(inline_plate_match.group(1)) if inline_plate_match else ""
    query_compact_alnum = clean_plate_compact(req.query_text) if (req.query_text and any(c.isdigit() for c in req.query_text)) else ""

    items_out: list[dict[str, Any]] = []
    for job in jobs:
        out_path = Path(job.output_video_path) if job.output_video_path else None
        annotated_ok = bool(out_path and out_path.is_file() and out_path.stat().st_size > 0)
        if req.only_with_annotated and not annotated_ok:
            continue

        det_summary = job.detection_summary if isinstance(job.detection_summary, dict) else {}
        class_counts = {
            str(k).lower(): int(v)
            for k, v in (det_summary.get("class_counts") or {}).items()
            if isinstance(v, (int, float)) and int(v) > 0
        }
        job_review_status = str(
            (job.human_review or {}).get("review_status") or "UNREVIEWED"
        ).upper()
        if req.review_status and job_review_status != req.review_status.upper():
            continue

        job_events = events_by_job.get(job.id, [])
        job_sightings = sightings_by_job.get(job.id, [])
        matched_reasons: list[str] = []
        matched_timestamps: list[float] = []

        if date_window_label:
            matched_reasons.append(date_window_label)

        # 1. Detected classes filter
        if req.detected_classes:
            present = [c for c in req.detected_classes if c in class_counts]
            if not present:
                continue
            ts_list = _extract_class_timestamps(job, set(present))
            matched_timestamps.extend(ts_list)
            for c in present:
                matched_reasons.append(f"{c.title()} ({class_counts[c]})")

        # 2. Explicit plate / vehicle filters
        if plate_compact_filter:
            plate_hits = [
                vs
                for vs in job_sightings
                if plate_compact_filter in (vs.plate_compact or "")
                or plate_compact_filter in (vs.verified_plate_compact or "")
            ]
            if not plate_hits:
                continue
            for vs in plate_hits:
                eff = vs.verified_plate or vs.normalized_plate or vs.raw_ocr_text or ""
                if vs.best_frame_pts_seconds is not None:
                    matched_timestamps.append(round(float(vs.best_frame_pts_seconds), 2))
                    matched_reasons.append(f"Plate {eff} @ {_format_mmss(float(vs.best_frame_pts_seconds))}")
                else:
                    matched_reasons.append(f"Plate {eff}")

        if req.vehicle_color:
            col = req.vehicle_color.lower()
            col_hits = [
                vs
                for vs in job_sightings
                if (vs.verified_color or vs.vehicle_color or "").lower() == col
            ]
            if not col_hits:
                continue
            for vs in col_hits:
                if vs.best_frame_pts_seconds is not None:
                    matched_timestamps.append(round(float(vs.best_frame_pts_seconds), 2))
            matched_reasons.append(f"Vehicle colour: {col.title()}")

        if req.vehicle_make:
            mk = req.vehicle_make.lower()
            mk_hits = [
                vs
                for vs in job_sightings
                if mk in (vs.verified_make or vs.vehicle_make or "").lower()
            ]
            if not mk_hits:
                continue
            for vs in mk_hits:
                if vs.best_frame_pts_seconds is not None:
                    matched_timestamps.append(round(float(vs.best_frame_pts_seconds), 2))
            matched_reasons.append(f"Make: {req.vehicle_make.title()}")

        # 3. Free-text bilingual "resembling information" matching across filename, classes, events & vehicles
        if req.query_text:
            q_lower = req.query_text.lower()
            matched_any = False

            if q_lower in (job.source_filename or "").lower():
                matched_any = True
                matched_reasons.append("Filename match")
            if q_lower in (job.model_name or "").lower():
                matched_any = True
                matched_reasons.append(f"Model: {job.model_name}")

            # Match detected classes (EN + SW expanded)
            cls_hits = [c for c in class_counts if c in expanded_terms]
            if cls_hits:
                matched_any = True
                matched_timestamps.extend(_extract_class_timestamps(job, set(cls_hits)))
                for c in cls_hits[:3]:
                    matched_reasons.append(f"Detected {c} ({class_counts[c]})")

            # Match F02 Events
            for ev in job_events:
                hay = f"{ev.title or ''} {ev.event_type or ''} {ev.object_class or ''} {ev.explanation or ''}".lower()
                if q_lower in hay or any(t in hay for t in expanded_terms if len(t) >= 3):
                    matched_any = True
                    if ev.start_timestamp_s is not None:
                        matched_timestamps.append(round(float(ev.start_timestamp_s), 2))
                    matched_reasons.append(f"Event: {ev.title[:36]}")
                    break

            # Match F11 VehicleSightings (plates if permitted, plus colour/type/make/model)
            for vs in job_sightings:
                vs_hit = False
                eff_plate = vs.verified_plate or vs.normalized_plate or vs.raw_ocr_text
                if can_full_plate and (inline_plate_compact or (query_compact_alnum and len(query_compact_alnum) >= 3)):
                    needle = inline_plate_compact or query_compact_alnum
                    if needle in (vs.plate_compact or "") or needle in (vs.verified_plate_compact or ""):
                        vs_hit = True
                        ts_str = f" @ {_format_mmss(float(vs.best_frame_pts_seconds))}" if vs.best_frame_pts_seconds is not None else ""
                        matched_reasons.append(f"Plate {eff_plate}{ts_str}")
                v_col = (vs.verified_color or vs.vehicle_color or "").lower()
                v_make = (vs.verified_make or vs.vehicle_make or "").lower()
                v_model = (vs.verified_model or vs.vehicle_model or "").lower()
                v_type = (vs.verified_type or vs.vehicle_type or "").lower()
                if v_col and v_col in expanded_terms:
                    vs_hit = True
                    matched_reasons.append(f"{v_col.title()} vehicle")
                if v_make and (v_make in q_lower or any(t in v_make for t in raw_tokens if len(t) >= 3)):
                    vs_hit = True
                    matched_reasons.append(f"Make: {(vs.verified_make or vs.vehicle_make)}")
                if v_model and (v_model in q_lower or any(t in v_model for t in raw_tokens if len(t) >= 3)):
                    vs_hit = True
                    matched_reasons.append(f"Model: {(vs.verified_model or vs.vehicle_model)}")
                if v_type and v_type in expanded_terms:
                    vs_hit = True
                    matched_reasons.append(f"Type: {v_type.upper()}")
                if vs_hit:
                    matched_any = True
                    if vs.best_frame_pts_seconds is not None:
                        matched_timestamps.append(round(float(vs.best_frame_pts_seconds), 2))

            if not matched_any:
                continue

        unique_ts = sorted(set(round(t, 2) for t in matched_timestamps if t >= 0.0))
        unique_reasons = list(dict.fromkeys(matched_reasons))[:5]
        timeline_markers = _build_timeline_markers(
            job,
            job_sightings,
            can_read_full_plate=can_full_plate,
            matched_timestamps=unique_ts,
        )
        first_activity_s = (
            unique_ts[0]
            if unique_ts
            else (timeline_markers[0]["start_s"] if timeline_markers else 0.0)
        )

        plates_list: list[str] = []
        for vs in job_sightings:
            eff_plate = vs.verified_plate or vs.normalized_plate or vs.raw_ocr_text
            if not eff_plate:
                continue
            shown = eff_plate if can_full_plate else (mask_plate_for_viewer(eff_plate) or "")
            if shown and shown not in plates_list:
                plates_list.append(shown)

        created_utc = _ensure_utc(job.created_at)
        items_out.append(
            {
                "id": job.id,
                "source_filename": job.source_filename,
                "created_at": created_utc.isoformat() if created_utc else None,
                "finished_at": _ensure_utc(job.finished_at).isoformat() if job.finished_at else None,
                "video_duration_s": job.video_duration_s,
                "resolution_width": job.resolution_width,
                "resolution_height": job.resolution_height,
                "model_name": job.model_name,
                "model_role": job.model_role,
                "site_id": job.site_id,
                "site_name": sites_map.get(job.site_id or ""),
                "camera_id": job.camera_inventory_id or job.camera_id,
                "camera_name": cinvs_map.get(job.camera_inventory_id or "")
                or cams_map.get(job.camera_id or ""),
                "annotated_video_available": annotated_ok,
                "source_video_url": f"/api/analysis/{job.id}/source-video",
                "annotated_video_url": f"/api/analysis/{job.id}/annotated-video",
                "review_status": job_review_status,
                "class_counts": class_counts,
                "total_detections": int(det_summary.get("total_detections") or sum(class_counts.values())),
                "proposed_video_classification": det_summary.get("proposed_video_classification"),
                "vehicle_plates": plates_list[:8],
                "matched_reasons": unique_reasons,
                "matched_timestamps_s": unique_ts[:16],
                "first_activity_s": round(float(first_activity_s), 2),
                "timeline_markers": timeline_markers,
            }
        )
        if len(items_out) >= req.limit:
            break

    return {
        "total": len(items_out),
        "date_window_label": date_window_label,
        "plate_masked": not can_full_plate,
        "items": items_out,
    }
