"""Contextual Video Information Overlay service for VIMAS Video Analysis.

Reads persisted JSON / JSONL analysis artifacts (with clean fallback to DB job.results),
linked F02 Events, proposed temporal windows, human reviews, and F11 VehicleSightings,
then transforms raw technical detection data (timestamps, frames, bounding boxes, class IDs,
confidence scores, track IDs, plate reads) into clear, human-readable, time-synchronized
contextual narration entries.

Security & honesty guarantees:
- Enforces strict job ownership (caller passes owned VideoAnalysisJob).
- Masks license plates (`T *** ABC`) whenever the user lacks `vehicles.read_full` permission.
- Never invents detections or timestamps; every entry traces to actual analyzed frames/events.
"""

from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.permissions import has_permission
from app.database.models import Event, User, VehicleSighting, VideoAnalysisJob
from app.services.vehicles.plates import mask_plate_for_viewer

_VEHICLE_CLASSES = frozenset({"car", "truck", "bus", "motorcycle", "van", "suv", "bicycle"})
_HAZARD_CLASSES = frozenset({"fire", "smoke"})

_PLURAL_MAP: dict[str, str] = {
    "person": "people",
    "bus": "buses",
    "truck": "trucks",
    "car": "cars",
    "motorcycle": "motorcycles",
    "bicycle": "bicycles",
    "fire": "fire spots",
    "smoke": "smoke plumes",
    "traffic light": "traffic lights",
    "dog": "dogs",
    "cat": "cats",
    "bird": "birds",
    "backpack": "backpacks",
    "handbag": "handbags",
    "suitcase": "suitcases",
}


def _pluralize(cls_name: str, count: int) -> str:
    low = cls_name.strip().lower()
    if count == 1:
        return low
    if low in _PLURAL_MAP:
        return _PLURAL_MAP[low]
    if low.endswith(("s", "x", "ch", "sh")):
        return f"{low}es"
    return f"{low}s"


def _format_mmss(seconds: float) -> str:
    safe = max(0.0, float(seconds))
    mins = int(safe // 60)
    rem = safe - mins * 60
    return f"{mins:02d}:{rem:04.1f}"


def _confidence_phrase(conf: float) -> str:
    if conf >= 0.85:
        return "high confidence"
    if conf >= 0.60:
        return "moderate confidence"
    return "low confidence"


def _spatial_phrase(bbox: Any) -> str:
    """Convert normalized [0..1] bbox into plain human-readable frame position."""
    if not isinstance(bbox, dict):
        return ""
    try:
        x1 = float(bbox.get("x1", 0.0))
        y1 = float(bbox.get("y1", 0.0))
        x2 = float(bbox.get("x2", 0.0))
        y2 = float(bbox.get("y2", 0.0))
    except (TypeError, ValueError):
        return ""
    if x2 <= x1 or y2 <= y1:
        return ""
    # Handle pixel-space bboxes gracefully if values > 1.5
    if x2 > 1.5 or y2 > 1.5:
        return ""
    cx = (x1 + x2) / 2.0
    cy = (y1 + y2) / 2.0
    horiz = "on the left" if cx < 0.34 else "on the right" if cx > 0.66 else "near the center"
    vert = "in the background" if cy < 0.32 else "in the foreground" if cy > 0.70 else ""
    if vert and horiz == "near the center":
        return f"{vert}"
    if vert:
        return f"{horiz}, {vert}"
    return horiz


def load_analysis_artifact_frames(job: Any) -> tuple[list[dict[str, Any]], dict[str, Any], str]:
    """Load analysed frames & metadata from persisted JSON or JSONL file, falling back to DB."""
    meta: dict[str, Any] = {
        "width": getattr(job, "resolution_width", None),
        "height": getattr(job, "resolution_height", None),
        "duration_seconds": getattr(job, "video_duration_s", None),
        "fps": getattr(job, "source_fps", None),
        "model_name": getattr(job, "model_name", None),
    }
    raw_path = str(
        getattr(job, "results_json_path", None)
        or getattr(job, "results_json_path_str", None)
        or ""
    ).strip()
    if raw_path:
        p = Path(raw_path)
        if p.is_file():
            try:
                suffix = p.suffix.lower()
                text = p.read_text(encoding="utf-8", errors="replace").strip()
                if suffix == ".jsonl":
                    frames: list[dict[str, Any]] = []
                    for line in text.splitlines():
                        line = line.strip()
                        if not line:
                            continue
                        rec = json.loads(line)
                        if not isinstance(rec, dict):
                            continue
                        if "video_metadata" in rec and isinstance(rec["video_metadata"], dict):
                            meta.update({k: v for k, v in rec["video_metadata"].items() if v is not None})
                        if "detections" in rec or "frame" in rec or "timestamp_seconds" in rec:
                            frames.append(rec)
                    if frames:
                        return frames, meta, "jsonl_file"
                else:
                    parsed = json.loads(text)
                    if isinstance(parsed, dict):
                        if isinstance(parsed.get("video_metadata"), dict):
                            meta.update(
                                {k: v for k, v in parsed["video_metadata"].items() if v is not None}
                            )
                        af = parsed.get("analysed_frames") or parsed.get("results") or parsed.get("frames")
                        if isinstance(af, list):
                            return [f for f in af if isinstance(f, dict)], meta, "json_file"
                    elif isinstance(parsed, list):
                        return [f for f in parsed if isinstance(f, dict)], meta, "json_file"
            except Exception:
                # Fall through safely to database results if file is corrupt/unreadable
                pass

    db_frames = [f for f in (job.results or []) if isinstance(f, dict)]
    return db_frames, meta, "database_results"


def _describe_class_counts(counts: Counter[str], max_parts: int = 3) -> str:
    if not counts:
        return "No active objects"
    parts: list[str] = []
    for cls_name, cnt in counts.most_common(max_parts):
        parts.append(f"{cnt} {_pluralize(cls_name, cnt)}")
    return ", ".join(parts)


def build_contextual_video_feed(
    db: Session,
    job: VideoAnalysisJob,
    user: User,
) -> dict[str, Any]:
    """Generate human-readable, time-synchronized contextual overlay entries for a video job."""
    can_full_plate = has_permission(user, "vehicles.read_full")
    frames, meta, source_kind = load_analysis_artifact_frames(job)

    # Sort frames chronologically by authoritative source_timestamp / timestamp_seconds
    def _frame_ts(fr: dict[str, Any]) -> float:
        raw = fr.get("source_timestamp", fr.get("timestamp_seconds", 0.0))
        try:
            return max(0.0, float(raw or 0.0))
        except (TypeError, ValueError):
            return 0.0

    frames_sorted = sorted(frames, key=lambda fr: (_frame_ts(fr), int(fr.get("frame", 0) or 0)))

    # Fetch linked F11 VehicleSightings & F02 Events (batched, zero N+1)
    sightings = list(
        db.scalars(
            select(VehicleSighting)
            .where(VehicleSighting.job_id == job.id)
            .order_by(VehicleSighting.best_frame_pts_seconds.asc())
        ).all()
    )
    events = list(
        db.scalars(
            select(Event)
            .where(Event.job_id == job.id)
            .order_by(Event.start_timestamp_s.asc())
        ).all()
    )

    items: list[dict[str, Any]] = []
    snapshots: list[dict[str, Any]] = []
    item_seq = 0

    def _add_item(
        *,
        timestamp_s: float,
        end_timestamp_s: float | None,
        category: str,
        severity: str,
        channel: str,
        headline: str,
        detail: str,
        meta_label: str,
    ) -> None:
        nonlocal item_seq
        item_seq += 1
        items.append(
            {
                "id": f"ctx-{item_seq}",
                "timestamp_s": round(max(0.0, timestamp_s), 2),
                "end_timestamp_s": round(end_timestamp_s, 2) if end_timestamp_s is not None else None,
                "category": category,
                "severity": severity,
                "channel": channel,  # "left" (scene narration) | "right" (alerts, plates, highlights)
                "headline": headline,
                "detail": detail,
                "meta_label": meta_label,
            }
        )

    # 1. Proposed Temporal Events (Fire, Smoke, Combined, General sustained windows)
    proposed = job.proposed_events if isinstance(job.proposed_events, dict) else {}
    for ev_key, cat_name, sev in (
        ("fire_events", "hazard", "critical"),
        ("smoke_events", "hazard", "warn"),
        ("combined_events", "hazard", "critical"),
        ("general_events", "event", "info"),
    ):
        for ev in proposed.get(ev_key) or []:
            if not isinstance(ev, dict):
                continue
            start_s = float(ev.get("start_seconds") or 0.0)
            end_s = float(ev.get("end_seconds") or start_s)
            dur = max(0.0, end_s - start_s)
            cls_name = str(ev.get("class_name") or ev_key.replace("_events", "")).replace("_", " ").strip()
            peak_conf = ev.get("max_confidence") or ev.get("peak_confidence")
            conf_str = f" · peak {round(float(peak_conf) * 100)}%" if isinstance(peak_conf, (int, float)) else ""
            if cat_name == "hazard":
                headline = f"Sustained {cls_name} alert window"
                detail = f"Continuous {cls_name} activity lasted {dur:.1f}s ({_format_mmss(start_s)} – {_format_mmss(end_s)})."
            else:
                headline = f"Sustained {cls_name} activity"
                detail = f"{cls_name.title()} tracked continuously for {dur:.1f}s ({_format_mmss(start_s)} – {_format_mmss(end_s)})."
            _add_item(
                timestamp_s=start_s,
                end_timestamp_s=end_s,
                category=cat_name,
                severity=sev,
                channel="right",
                headline=headline,
                detail=detail,
                meta_label=f"{_format_mmss(start_s)}{conf_str}",
            )

    # 2. Linked F11 Vehicle Sightings (Consensus Plates & Vehicle Appearance)
    announced_plates: set[str] = set()
    for vs in sightings:
        pts = float(vs.best_frame_pts_seconds) if vs.best_frame_pts_seconds is not None else 0.0
        raw_plate = vs.verified_plate or vs.normalized_plate or vs.raw_ocr_text
        shown_plate = raw_plate if can_full_plate else mask_plate_for_viewer(raw_plate)
        color = (vs.verified_color or vs.vehicle_color or "").strip().lower()
        vtype = (vs.verified_type or vs.vehicle_type or "vehicle").strip().lower()
        make = (vs.verified_make or vs.vehicle_make or "").strip()
        model = (vs.verified_model or vs.vehicle_model or "").strip()
        desc = " ".join(p for p in [color.title() if color else "", make, model, vtype if not make else ""] if p).strip()
        if not desc:
            desc = "Vehicle"

        if shown_plate:
            announced_plates.add(shown_plate.upper())
            conf_pct = f" · {round(vs.plate_confidence * 100)}%" if isinstance(vs.plate_confidence, float) else ""
            _add_item(
                timestamp_s=pts,
                end_timestamp_s=pts + 3.0,
                category="plate",
                severity="warn" if vs.watchlist_entry_id else "info",
                channel="right",
                headline=f"Plate {shown_plate} spotted",
                detail=f"{desc} captured with license plate {shown_plate} (model-proposed read).",
                meta_label=f"{_format_mmss(pts)}{conf_pct}",
            )
        else:
            _add_item(
                timestamp_s=pts,
                end_timestamp_s=pts + 2.5,
                category="vehicle",
                severity="neutral",
                channel="right",
                headline=f"{desc} identified",
                detail=f"Vehicle appearance recognized across {vs.frames_evaluated} sampled frame(s).",
                meta_label=_format_mmss(pts),
            )

    # 3. Linked F02 Events (Human-verified or rule-engine incidents)
    from app.services.vehicles.privacy import redact_plate_text_for_viewer

    for ev in events:
        if ev.start_timestamp_s is None:
            continue
        ts = float(ev.start_timestamp_s)
        prov = str(ev.provenance_status or "MODEL_PROPOSED").upper()
        prov_label = "Operator verified" if prov == "HUMAN_VERIFIED" else "Model-proposed"
        raw_title = (ev.title or ev.event_type or "Recorded event").strip()
        title = raw_title if can_full_plate else (redact_plate_text_for_viewer(raw_title) or raw_title)
        raw_detail = (ev.explanation or f"{prov_label} incident recorded at {_format_mmss(ts)}.").strip()
        detail_txt = raw_detail if can_full_plate else (redact_plate_text_for_viewer(raw_detail) or raw_detail)
        sev = "critical" if str(ev.severity or "").lower() in {"critical", "high"} else "warn" if str(ev.severity or "").lower() == "medium" else "info"
        _add_item(
            timestamp_s=ts,
            end_timestamp_s=float(ev.end_timestamp_s) if ev.end_timestamp_s is not None else ts + 2.0,
            category="event",
            severity=sev,
            channel="right",
            headline=title,
            detail=detail_txt[:160],
            meta_label=f"{_format_mmss(ts)} · {prov_label}",
        )

    # 4. Walk Chronological Analyzed Frames -> Intelligent Transition-Aware Human Narration
    prev_counts: Counter[str] = Counter()
    prev_total = 0
    seen_tracks: set[str] = set()
    seen_frame_plates: set[str] = set(announced_plates)
    last_activity_narrated_ts = -10.0
    last_hazard_narrated_ts = -10.0
    quiet_announced = False

    for idx, fr in enumerate(frames_sorted):
        ts = _frame_ts(fr)
        frame_num = int(fr.get("source_frame_index", fr.get("frame", idx)) or 0)
        dets = [d for d in (fr.get("detections") or []) if isinstance(d, dict)]

        counts: Counter[str] = Counter()
        active_plates: list[str] = []
        hazard_dets: list[dict[str, Any]] = []
        vehicle_dets: list[dict[str, Any]] = []
        person_dets: list[dict[str, Any]] = []
        other_dets: list[dict[str, Any]] = []
        new_track_classes: list[str] = []

        for d in dets:
            cname = str(d.get("class_name") or "object").strip().lower()
            counts[cname] += 1
            tid = d.get("tracking_id")
            if tid is not None:
                tkey = f"{cname}:{tid}"
                if tkey not in seen_tracks:
                    seen_tracks.add(tkey)
                    new_track_classes.append(cname)

            # Inline plate read inside JSON frame (when F11 ran during video analysis)
            raw_pt = str(d.get("plate_text") or "").strip()
            if raw_pt:
                shown_pt = raw_pt if can_full_plate else (mask_plate_for_viewer(raw_pt) or "")
                if shown_pt:
                    if shown_pt not in active_plates:
                        active_plates.append(shown_pt)
                    if shown_pt.upper() not in seen_frame_plates:
                        seen_frame_plates.add(shown_pt.upper())
                        vcol = str(d.get("vehicle_color") or "").strip().lower()
                        vtyp = str(d.get("vehicle_type") or cname).strip().lower()
                        pconf = d.get("plate_confidence")
                        pconf_s = f" · {round(float(pconf) * 100)}%" if isinstance(pconf, (int, float)) else ""
                        vdesc = f"{vcol.title()} {vtyp}" if vcol else vtyp.title()
                        _add_item(
                            timestamp_s=ts,
                            end_timestamp_s=ts + 2.5,
                            category="plate",
                            severity="info",
                            channel="right",
                            headline=f"License plate {shown_pt}",
                            detail=f"{vdesc} {_spatial_phrase(d.get('bbox')) or 'in view'} read as {shown_pt}.".replace("  ", " "),
                            meta_label=f"{_format_mmss(ts)} · Frame {frame_num}{pconf_s}",
                        )

            if cname in _HAZARD_CLASSES:
                hazard_dets.append(d)
            elif cname in _VEHICLE_CLASSES:
                vehicle_dets.append(d)
            elif cname == "person":
                person_dets.append(d)
            else:
                other_dets.append(d)

        total_now = sum(counts.values())
        dominant_summary = _describe_class_counts(counts, max_parts=3)
        snapshots.append(
            {
                "timestamp_s": round(ts, 2),
                "frame": frame_num,
                "total_objects": total_now,
                "class_counts": dict(counts),
                "active_plates": active_plates[:4],
                "hazard_active": len(hazard_dets) > 0,
                "summary": dominant_summary,
            }
        )

        # A. Hazard narration (always prioritized, throttled to every 2.0s unless class changed)
        if hazard_dets and (
            ts - last_hazard_narrated_ts >= 2.0
            or any(c not in prev_counts for c in _HAZARD_CLASSES if counts[c] > 0)
        ):
            top_h = max(hazard_dets, key=lambda x: float(x.get("confidence") or 0.0))
            h_cls = str(top_h.get("class_name") or "hazard").lower()
            h_conf = float(top_h.get("confidence") or 0.0)
            where = _spatial_phrase(top_h.get("bbox"))
            h_count = counts[h_cls]
            headline = f"{h_cls.title()} detected" if h_count == 1 else f"{h_count} {_pluralize(h_cls, h_count)} detected"
            loc_text = f" {where}" if where else " in the scene"
            _add_item(
                timestamp_s=ts,
                end_timestamp_s=ts + 2.2,
                category="hazard",
                severity="critical" if h_cls == "fire" else "warn",
                channel="right",
                headline=headline,
                detail=f"{h_cls.title()} visible{loc_text} with {_confidence_phrase(h_conf)} ({round(h_conf * 100)}%).",
                meta_label=f"{_format_mmss(ts)} · Frame {frame_num}",
            )
            last_hazard_narrated_ts = ts

        # B. Scene transitions: empty -> active, active -> cleared, or notable composition change
        if total_now == 0:
            if prev_total > 0 and not quiet_announced:
                _add_item(
                    timestamp_s=ts,
                    end_timestamp_s=ts + 2.0,
                    category="summary",
                    severity="neutral",
                    channel="left",
                    headline="Scene cleared",
                    detail="Previously tracked activity left the frame; view is currently clear.",
                    meta_label=f"{_format_mmss(ts)} · Frame {frame_num}",
                )
                quiet_announced = True
            elif idx == 0:
                _add_item(
                    timestamp_s=ts,
                    end_timestamp_s=ts + 2.0,
                    category="summary",
                    severity="neutral",
                    channel="left",
                    headline="Quiet opening scene",
                    detail="Monitoring started — no objects or hazards detected at frame start.",
                    meta_label=f"{_format_mmss(ts)} · Frame {frame_num}",
                )
                quiet_announced = True
        else:
            quiet_announced = False
            meaningful_delta = (
                idx == 0
                or prev_total == 0
                or abs(total_now - prev_total) >= 2
                or bool(new_track_classes)
                or set(counts.keys()) != set(prev_counts.keys())
            )
            if meaningful_delta and (ts - last_activity_narrated_ts >= 1.4 or idx == 0):
                # Craft natural human narration for the dominant activity at this moment
                if vehicle_dets and person_dets:
                    v_cnt = len(vehicle_dets)
                    p_cnt = len(person_dets)
                    headline = f"{v_cnt} {_pluralize('vehicle', v_cnt)} & {p_cnt} {_pluralize('person', p_cnt)}"
                    top_v = max(vehicle_dets, key=lambda x: float(x.get("confidence") or 0.0))
                    vcol = str(top_v.get("vehicle_color") or "").strip().lower()
                    vname = str(top_v.get("class_name") or "vehicle").lower()
                    col_prefix = f"{vcol} " if vcol else ""
                    where = _spatial_phrase(top_v.get("bbox"))
                    detail = f"Mixed traffic and foot activity — {col_prefix}{vname} {where or 'in view'} alongside {p_cnt} {_pluralize('person', p_cnt)}."
                    cat = "vehicle"
                elif vehicle_dets:
                    v_cnt = len(vehicle_dets)
                    top_v = max(vehicle_dets, key=lambda x: float(x.get("confidence") or 0.0))
                    vcol = str(top_v.get("vehicle_color") or "").strip().lower()
                    vname = str(top_v.get("class_name") or "vehicle").lower()
                    where = _spatial_phrase(top_v.get("bbox"))
                    if v_cnt == 1:
                        headline = f"{(vcol.title() + ' ') if vcol else ''}{vname.title()} in view"
                        detail = f"A {vcol + ' ' if vcol else ''}{vname} is moving {where or 'through the scene'} ({round(float(top_v.get('confidence') or 0) * 100)}% confidence)."
                    else:
                        v_counts = Counter(str(d.get("class_name") or "vehicle").lower() for d in vehicle_dets)
                        headline = f"{v_cnt} vehicles in frame"
                        detail = f"Active traffic: {_describe_class_counts(v_counts, 3)} visible across the scene."
                    cat = "vehicle"
                elif person_dets:
                    p_cnt = len(person_dets)
                    top_p = max(person_dets, key=lambda x: float(x.get("confidence") or 0.0))
                    where = _spatial_phrase(top_p.get("bbox"))
                    headline = "Person spotted" if p_cnt == 1 else f"{p_cnt} people in frame"
                    if prev_counts.get("person", 0) == 0:
                        detail = f"{'A person' if p_cnt == 1 else f'{p_cnt} people'} entered the scene {where or 'in view'}."
                    elif p_cnt > prev_counts.get("person", 0):
                        detail = f"Foot activity increased to {p_cnt} people {where or 'in view'}."
                    else:
                        detail = f"{'1 person' if p_cnt == 1 else f'{p_cnt} people'} tracked {where or 'across the frame'}."
                    cat = "person"
                else:
                    top_o = max(dets, key=lambda x: float(x.get("confidence") or 0.0))
                    oname = str(top_o.get("class_name") or "object").lower()
                    where = _spatial_phrase(top_o.get("bbox"))
                    headline = f"{oname.title()} detected"
                    detail = f"{_describe_class_counts(counts, 3).capitalize()} spotted {where or 'in the frame'}."
                    cat = "summary"

                top_conf = max((float(d.get("confidence") or 0.0) for d in dets), default=0.0)
                _add_item(
                    timestamp_s=ts,
                    end_timestamp_s=ts + 2.0,
                    category=cat,
                    severity="info" if total_now >= 4 else "neutral",
                    channel="left",
                    headline=headline,
                    detail=detail.replace("  ", " ").strip(),
                    meta_label=f"{_format_mmss(ts)} · Frame {frame_num} · {round(top_conf * 100)}%",
                )
                last_activity_narrated_ts = ts

        prev_counts = counts
        prev_total = total_now

    # 5. Human review badge if reviewer saved a classification/note
    hrev = job.human_review if isinstance(job.human_review, dict) else {}
    hrev_status = str(hrev.get("review_status") or "").upper()
    if hrev_status in {"HUMAN_VERIFIED", "HUMAN_REVIEWED"}:
        cls_lbl = hrev.get("video_classification")
        note = str(hrev.get("notes") or "").strip()
        _add_item(
            timestamp_s=0.0,
            end_timestamp_s=4.0,
            category="event",
            severity="good",
            channel="right",
            headline=f"Operator review: {cls_lbl or hrev_status.replace('_', ' ').title()}",
            detail=note[:140] if note else "This video has been reviewed by a human operator.",
            meta_label="Human Review",
        )

    # Sort all contextual items chronologically (ties keep right/hazard highlights orderly)
    items.sort(key=lambda x: (x["timestamp_s"], 0 if x["category"] == "hazard" else 1, x["id"]))

    width = meta.get("width") or job.resolution_width
    height = meta.get("height") or job.resolution_height
    orientation = "portrait" if (width and height and height > width) else "landscape"

    return {
        "job_id": job.id,
        "source_filename": job.source_filename,
        "source_artifact": source_kind,
        "model_name": job.model_name or meta.get("model_name"),
        "duration_seconds": job.video_duration_s or meta.get("duration_seconds"),
        "width": width,
        "height": height,
        "orientation": orientation,
        "plate_masked": not can_full_plate,
        "total_items": len(items),
        "items": items,
        "snapshots": snapshots,
    }
