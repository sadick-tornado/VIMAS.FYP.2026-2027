"""F04 — Multi-camera wall camera-inventory projection and explainable F02 priority-ranking service.

Design guarantees
-----------------
* Reuses F01 Site / SiteArea / SiteZone / CameraInventory, F02 Event / EvidenceAsset /
  ReviewRecord, and F03 CameraConnection / DeviceCapabilitySnapshot / StreamSessionManager.
* Zero N+1 queries: all inventory, capability, evidence, and site lookups use batched
  ``IN (...)`` queries.
* Priority is strictly an explainable operator-attention ranking, never a threat probability
  or autonomous security decision.
* Respects F02 non-admin job-ownership boundaries and never exposes credentials or raw URIs.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.permissions import has_permission
from app.core.tenancy import site_scope_sql_condition
from app.database.models import (
    Camera,
    CameraConnection,
    CameraInventory,
    DeviceCapabilitySnapshot,
    Event,
    EvidenceAsset,
    Site,
    SiteArea,
    SiteZone,
    User,
    VideoAnalysisJob,
)
from app.services.connectivity.rtsp import stream_session_manager
from app.services.connectivity.state_machine import DeviceConnectionState
from app.services.observations.authorization import visible_event_condition
from app.services.vehicles.privacy import redact_plate_text_for_viewer
from app.services.observations.service import (
    EvidenceType,
    ProvenanceStatus,
    format_logical_uri,
)

ATTENTION_DISCLAIMER = (
    "Explainable operator-attention recommendation based on recorded F02 event metadata. "
    "Not proof of danger or a verified threat."
)

SEVERITY_WEIGHTS: dict[str, float] = {
    "critical": 100.0,
    "high": 75.0,
    "medium": 45.0,
    "low": 20.0,
    "informational": 10.0,
    "info": 10.0,
}

CLOSED_STATUSES = frozenset({"closed", "resolved", "rejected", "archived"})
IMAGE_EVIDENCE_TYPES = frozenset(
    {
        EvidenceType.SNAPSHOT_IMAGE.value,
        EvidenceType.EXTRACTED_FRAME.value,
        EvidenceType.THUMBNAIL.value,
    }
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_age(age_seconds: float) -> str:
    sec = max(0, int(age_seconds))
    if sec < 60:
        return f"{sec}s ago"
    if sec < 3600:
        return f"{sec // 60}m ago"
    if sec < 86400:
        return f"{sec // 3600}h ago"
    return f"{sec // 86400}d ago"


def list_wall_cameras(
    db: Session,
    *,
    user: User | None = None,
    site_id: str | None = None,
    area_id: str | None = None,
    zone_id: str | None = None,
    status: str = "ACTIVE",
    q: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    """Return safe F01 + F03 camera summaries for the Multi-Camera Wall in bounded batched queries."""
    stmt = select(CameraInventory)
    if user is not None:
        site_cond = site_scope_sql_condition(CameraInventory.site_id, user, allow_null=False)
        if site_cond is not None:
            stmt = stmt.where(site_cond)
    if status and status.upper() != "ALL":
        stmt = stmt.where(CameraInventory.status == status.upper())
    if site_id:
        stmt = stmt.where(CameraInventory.site_id == site_id)
    if area_id:
        stmt = stmt.where(CameraInventory.area_id == area_id)
    if zone_id:
        stmt = stmt.where(CameraInventory.zone_id == zone_id)
    if q and q.strip():
        from app.core.sql_safety import LIKE_ESCAPE_CHAR, like_contains

        pat = like_contains(q.strip())
        stmt = stmt.where(
            CameraInventory.name.ilike(pat, escape=LIKE_ESCAPE_CHAR)
            | CameraInventory.code.ilike(pat, escape=LIKE_ESCAPE_CHAR)
            | CameraInventory.manufacturer.ilike(pat, escape=LIKE_ESCAPE_CHAR)
            | CameraInventory.device_model.ilike(pat, escape=LIKE_ESCAPE_CHAR)
        )

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    cameras = db.scalars(
        stmt.order_by(CameraInventory.code.asc(), CameraInventory.id.asc())
        .limit(limit)
        .offset(offset)
    ).all()

    if not cameras:
        return {"items": [], "total": total, "limit": limit, "offset": offset}

    cam_ids = [c.id for c in cameras]
    site_ids = {c.site_id for c in cameras}
    area_ids = {c.area_id for c in cameras if c.area_id}
    zone_ids = {c.zone_id for c in cameras if c.zone_id}

    sites_by_id = {
        s.id: s for s in db.scalars(select(Site).where(Site.id.in_(site_ids))).all()
    }
    areas_by_id = (
        {a.id: a for a in db.scalars(select(SiteArea).where(SiteArea.id.in_(area_ids))).all()}
        if area_ids
        else {}
    )
    zones_by_id = (
        {z.id: z for z in db.scalars(select(SiteZone).where(SiteZone.id.in_(zone_ids))).all()}
        if zone_ids
        else {}
    )
    conns_by_cam = {
        conn.camera_inventory_id: conn
        for conn in db.scalars(
            select(CameraConnection).where(CameraConnection.camera_inventory_id.in_(cam_ids))
        ).all()
    }
    snap_ids = [
        conn.current_capability_snapshot_id
        for conn in conns_by_cam.values()
        if conn.current_capability_snapshot_id
    ]
    snaps_by_id = (
        {
            s.id: s
            for s in db.scalars(
                select(DeviceCapabilitySnapshot).where(DeviceCapabilitySnapshot.id.in_(snap_ids))
            ).all()
        }
        if snap_ids
        else {}
    )

    items: list[dict[str, Any]] = []
    for cam in cameras:
        site = sites_by_id.get(cam.site_id)
        area = areas_by_id.get(cam.area_id) if cam.area_id else None
        zone = zones_by_id.get(cam.zone_id) if cam.zone_id else None
        conn = conns_by_cam.get(cam.id)
        snap = (
            snaps_by_id.get(conn.current_capability_snapshot_id)
            if (conn and conn.current_capability_snapshot_id)
            else None
        )

        has_main = bool(conn and conn.rtsp_path)
        has_sub = bool(conn and conn.substream_path)
        available_profiles: list[str] = []
        if has_sub:
            available_profiles.append("substream")
        if has_main:
            available_profiles.append("main")

        active_sub = stream_session_manager.get_status(cam.id, "substream")
        active_main = stream_session_manager.get_status(cam.id, "main")

        # Never expose credentials, password hashes, or full raw secret-bearing URIs
        items.append(
            {
                "id": cam.id,
                "code": cam.code,
                "name": cam.name,
                "description": cam.description,
                "site_id": cam.site_id,
                "site_name": site.name if site else None,
                "site_code": site.code if site else None,
                "area_id": cam.area_id,
                "area_name": area.name if area else None,
                "zone_id": cam.zone_id,
                "zone_name": zone.name if zone else None,
                "zone_operator_priority": zone.operator_priority if zone else None,
                "purpose": cam.purpose,
                "camera_type": cam.camera_type,
                "status": cam.status,
                "capability_certainty": cam.capability_certainty,
                "connection_state": (
                    conn.connection_state if conn else DeviceConnectionState.NOT_CONFIGURED.value
                ),
                "configured": conn is not None,
                "enabled": bool(conn.enabled) if conn else False,
                "protocol_mode": conn.protocol_mode if conn else None,
                "is_test_source": bool(conn.is_test_source) if conn else False,
                "preview_available": bool(conn and conn.enabled and available_profiles),
                "has_main_profile": has_main,
                "has_substream_profile": has_sub,
                "available_profiles": available_profiles,
                "preferred_monitoring_profile": (
                    conn.selected_monitoring_profile if conn else "substream"
                ),
                "runtime_camera_id": conn.runtime_camera_id if conn else None,
                "last_error_code": conn.last_error_code if conn else None,
                "last_error_message": conn.last_error_message if conn else None,
                "last_latency_ms": conn.last_latency_ms if conn else None,
                "last_seen_at": conn.last_seen_at.isoformat() if (conn and conn.last_seen_at) else None,
                "ptz_supported": bool(
                    snap and (snap.ptz_capabilities_json or {}).get("supported")
                ),
                "active_streams": {
                    "substream": active_sub,
                    "main": active_main,
                },
            }
        )

    return {"items": items, "total": total, "limit": limit, "offset": offset}


def compute_attention_rank(
    *,
    severity: str | None,
    status: str | None,
    effective_review_status: str | None,
    provenance_status: str | None,
    origin: str | None,
    occurred_at: datetime | None,
    confidence: float | None,
    zone_operator_priority: str | None,
    has_evidence: bool,
    reference_time: datetime | None = None,
) -> tuple[float, list[str]]:
    """Compute a deterministic, explainable operator-attention score and reason list.

    This ranking orders items for operator attention only; it is NOT a threat probability.
    """
    ref = _as_utc(reference_time) or _utcnow()
    occ = _as_utc(occurred_at) or ref
    age_s = max(0.0, (ref - occ).total_seconds())

    sev = (severity or "medium").strip().lower()
    st = (status or "new").strip().lower()
    rev = (effective_review_status or "UNREVIEWED").strip().upper()
    prov = (provenance_status or ProvenanceStatus.MODEL_PROPOSED.value).strip().upper()
    orig = (origin or "model_proposed").strip().lower()

    score = SEVERITY_WEIGHTS.get(sev, 15.0)
    reasons: list[str] = []

    if sev in ("critical", "high"):
        reasons.append(f"{sev.capitalize()} severity event")
    elif sev == "medium":
        reasons.append("Medium severity event")
    else:
        reasons.append(f"{sev.capitalize()} severity event")

    # Lifecycle & review state
    if st in CLOSED_STATUSES or prov == ProvenanceStatus.HUMAN_REJECTED.value or rev == "REJECTED":
        score -= 60.0
        reasons.append(f"Closed or rejected ({st})")
    elif st == "acknowledged":
        score -= 10.0
        reasons.append("Previously acknowledged — lower display priority")
    elif st == "reviewed":
        score -= 12.0
        reasons.append("Previously reviewed")
    elif rev == "CONFIRMED" or prov == ProvenanceStatus.HUMAN_VERIFIED.value:
        score += 12.0
        reasons.append("Human-verified active event")
    else:
        score += 25.0
        reasons.append("Human review pending")

    # Origin & provenance signal
    if orig == "rule_engine":
        score += 12.0
        reasons.append("Rule-triggered event")
    elif orig == "model_proposed":
        score += 6.0
        reasons.append("Model-proposed candidate")
    elif orig == "manual_human":
        score += 4.0
        reasons.append("Operator-logged event")

    # Piecewise recency boost (deterministic, bounded)
    if age_s <= 300:
        score += 25.0
        reasons.append(f"Very recent ({_format_age(age_s)})")
    elif age_s <= 1800:
        score += 18.0
        reasons.append(f"Recent ({_format_age(age_s)})")
    elif age_s <= 7200:
        score += 10.0
        reasons.append(f"Occurred {_format_age(age_s)}")
    elif age_s <= 43200:
        score += 4.0

    # Authoritative F01 zone priority metadata (only if assigned)
    z_prio = (zone_operator_priority or "").strip().upper()
    if z_prio == "CRITICAL":
        score += 12.0
        reasons.append("Zone operator priority: CRITICAL")
    elif z_prio == "HIGH":
        score += 8.0
        reasons.append("Zone operator priority: HIGH")
    elif z_prio == "LOW":
        score -= 3.0

    # Linked detection confidence (when genuinely present)
    if confidence is not None and 0.0 <= float(confidence) <= 1.0:
        score += round(float(confidence) * 10.0, 2)

    if has_evidence:
        score += 4.0
        reasons.append("Evidence available")

    return round(score, 2), reasons


def query_priority_events(
    db: Session,
    *,
    user: User,
    site_id: str | None = None,
    area_id: str | None = None,
    zone_id: str | None = None,
    severity: str | None = None,
    event_type: str | None = None,
    status: str | None = None,
    include_closed: bool = False,
    window_hours: int | None = 72,
    group_window_seconds: int = 300,
    limit: int = 30,
    offset: int = 0,
    reference_time: datetime | None = None,
) -> dict[str, Any]:
    """Query F02 events, enforce ownership, rank deterministically, and group duplicates cleanly."""
    ref = _as_utc(reference_time) or _utcnow()

    stmt = select(Event)

    # Enforce F02 ownership & persisted visibility_scope isolation for non-admin users.
    vis_cond = visible_event_condition(user)
    if vis_cond is not None:
        stmt = stmt.where(vis_cond)

    if site_id:
        stmt = stmt.where(Event.site_id == site_id)
    if area_id:
        stmt = stmt.where(Event.area_id == area_id)
    if zone_id:
        stmt = stmt.where(Event.site_zone_id == zone_id)
    if severity:
        stmt = stmt.where(func.lower(Event.severity) == severity.strip().lower())
    if event_type:
        et = event_type.strip().lower()
        stmt = stmt.where(
            func.lower(Event.event_type) == et
            | func.lower(Event.object_class) == et
        )
    if status:
        stmt = stmt.where(func.lower(Event.status) == status.strip().lower())
    elif not include_closed:
        stmt = stmt.where(func.lower(Event.status).notin_(list(CLOSED_STATUSES)))
        stmt = stmt.where(
            or_(
                Event.provenance_status.is_(None),
                Event.provenance_status != ProvenanceStatus.HUMAN_REJECTED.value,
            )
        )

    if window_hours is not None and window_hours > 0:
        cutoff = ref - timedelta(hours=int(window_hours))
        stmt = stmt.where(Event.occurred_at >= cutoff)

    # Fetch bounded candidate pool (ordered deterministically) for ranking + grouping
    events = db.scalars(
        stmt.order_by(Event.occurred_at.desc(), Event.id.asc()).limit(500)
    ).all()

    if not events:
        return {
            "items": [],
            "total": 0,
            "total_underlying_events": 0,
            "limit": limit,
            "offset": offset,
            "reference_time": ref.isoformat(),
            "disclaimer": ATTENTION_DISCLAIMER,
        }

    # Batched metadata lookups (zero N+1!)
    event_ids = [e.id for e in events]
    site_ids = {e.site_id for e in events if e.site_id}
    area_ids = {e.area_id for e in events if e.area_id}
    zone_ids = {e.site_zone_id for e in events if e.site_zone_id}
    cam_inv_ids = {e.camera_inventory_id for e in events if e.camera_inventory_id}
    runtime_cam_ids = {e.camera_id for e in events if e.camera_id}

    sites_by_id = (
        {s.id: s for s in db.scalars(select(Site).where(Site.id.in_(site_ids))).all()}
        if site_ids
        else {}
    )
    areas_by_id = (
        {a.id: a for a in db.scalars(select(SiteArea).where(SiteArea.id.in_(area_ids))).all()}
        if area_ids
        else {}
    )
    zones_by_id = (
        {z.id: z for z in db.scalars(select(SiteZone).where(SiteZone.id.in_(zone_ids))).all()}
        if zone_ids
        else {}
    )
    cams_inv_by_id = (
        {
            c.id: c
            for c in db.scalars(
                select(CameraInventory).where(CameraInventory.id.in_(cam_inv_ids))
            ).all()
        }
        if cam_inv_ids
        else {}
    )
    runtime_cams_by_id = (
        {
            c.id: c
            for c in db.scalars(select(Camera).where(Camera.id.in_(runtime_cam_ids))).all()
        }
        if runtime_cam_ids
        else {}
    )

    # Resolve any camera_inventory linked via runtime Camera when Event.camera_inventory_id is null
    missing_inv_ids = {
        rc.camera_inventory_id
        for rc in runtime_cams_by_id.values()
        if rc.camera_inventory_id and rc.camera_inventory_id not in cams_inv_by_id
    }
    if missing_inv_ids:
        for c in db.scalars(
            select(CameraInventory).where(CameraInventory.id.in_(missing_inv_ids))
        ).all():
            cams_inv_by_id[c.id] = c

    # Batch-load EvidenceAssets linked to these events
    ev_assets = db.scalars(
        select(EvidenceAsset)
        .where(EvidenceAsset.event_id.in_(event_ids))
        .order_by(EvidenceAsset.created_at.desc())
    ).all()
    assets_by_event: dict[str, list[EvidenceAsset]] = {}
    for asset in ev_assets:
        if asset.event_id:
            assets_by_event.setdefault(asset.event_id, []).append(asset)

    # Score every event deterministically
    scored: list[tuple[float, datetime, str, dict[str, Any]]] = []
    for ev in events:
        occ = _as_utc(ev.occurred_at) or ref
        age_s = max(0.0, (ref - occ).total_seconds())

        rc = runtime_cams_by_id.get(ev.camera_id) if ev.camera_id else None
        resolved_inv_id = ev.camera_inventory_id or (rc.camera_inventory_id if rc else None)
        cinv = cams_inv_by_id.get(resolved_inv_id) if resolved_inv_id else None
        site = sites_by_id.get(ev.site_id) if ev.site_id else None
        area = areas_by_id.get(ev.area_id) if ev.area_id else None
        zone = zones_by_id.get(ev.site_zone_id) if ev.site_zone_id else None

        ev_asset_list = assets_by_event.get(ev.id, [])
        image_asset = next((a for a in ev_asset_list if a.asset_type in IMAGE_EVIDENCE_TYPES), None)
        any_evidence = bool(ev_asset_list or ev.snapshot_path or ev.clip_path)

        score, reasons = compute_attention_rank(
            severity=ev.severity,
            status=ev.status,
            effective_review_status=ev.effective_review_status,
            provenance_status=ev.provenance_status,
            origin=ev.origin,
            occurred_at=occ,
            confidence=ev.confidence,
            zone_operator_priority=zone.operator_priority if zone else None,
            has_evidence=any_evidence,
            reference_time=ref,
        )

        # Build safe evidence thumbnail reference ONLY if a real image asset exists
        thumbnail_asset_id = image_asset.id if image_asset else None
        thumbnail_logical_uri = (
            format_logical_uri(image_asset.storage_domain, image_asset.storage_key)
            if image_asset
            else None
        )

        entry = {
            "event_id": ev.id,
            "event_ids": [ev.id],
            "grouped_count": 1,
            "attention_score": score,
            "ranking_reasons": reasons,
            "title": (
                ev.title
                if has_permission(user, "vehicles.read_full")
                else redact_plate_text_for_viewer(ev.title)
            ),
            "event_type": ev.event_type or ev.object_class or "detection",
            "object_class": ev.object_class,
            "severity": (ev.severity or "informational").lower(),
            "status": ev.status,
            "origin": ev.origin,
            "provenance_status": ev.provenance_status,
            "effective_review_status": ev.effective_review_status,
            "confidence": ev.confidence,
            "occurred_at": occ.isoformat(),
            "age_seconds": round(age_s, 1),
            "age_label": _format_age(age_s),
            "start_timestamp_s": ev.start_timestamp_s,
            "end_timestamp_s": ev.end_timestamp_s,
            "timestamp_quality": ev.timestamp_quality,
            "site_id": ev.site_id,
            "site_name": site.name if site else None,
            "area_id": ev.area_id,
            "area_name": area.name if area else None,
            "site_zone_id": ev.site_zone_id,
            "zone_name": zone.name if zone else None,
            "zone_operator_priority": zone.operator_priority if zone else None,
            "camera_inventory_id": resolved_inv_id,
            "camera_code": cinv.code if cinv else None,
            "camera_name": (cinv.name if cinv else (rc.name if rc else None)),
            "camera_id": ev.camera_id,
            "source_id": ev.source_id,
            "job_id": ev.job_id,
            "has_evidence": any_evidence,
            "evidence_count": len(ev_asset_list),
            "thumbnail_asset_id": thumbnail_asset_id,
            "thumbnail_logical_uri": thumbnail_logical_uri,
            "thumbnail_url": (
                f"/api/observations/evidence/{thumbnail_asset_id}/content"
                if thumbnail_asset_id
                else (f"/api/analysis/{ev.job_id}/thumbnail" if ev.job_id else None)
            ),
            "_group_key": (
                resolved_inv_id or ev.camera_id or ev.source_id or "unassigned",
                (ev.event_type or ev.object_class or "detection").lower(),
                (ev.severity or "informational").lower(),
                (
                    (ev.status or "").lower() in CLOSED_STATUSES
                    or (ev.provenance_status or "").upper() == ProvenanceStatus.HUMAN_REJECTED.value
                ),
            ),
            "_occurred_dt": occ,
        }
        scored.append((score, occ, ev.id, entry))

    # Deterministic primary sort: score DESC, occurred_at DESC, event_id ASC
    scored.sort(key=lambda item: (-item[0], -item[1].timestamp(), item[2]))

    # Presentation grouping (preserves ALL underlying event_ids and never erases provenance)
    grouped: list[dict[str, Any]] = []
    if group_window_seconds > 0:
        for _, occ, ev_id, entry in scored:
            matched_group: dict[str, Any] | None = None
            for existing in grouped:
                if existing["_group_key"] != entry["_group_key"]:
                    continue
                if abs((existing["_occurred_dt"] - occ).total_seconds()) <= group_window_seconds:
                    matched_group = existing
                    break
            if matched_group is not None:
                matched_group["event_ids"].append(ev_id)
                matched_group["grouped_count"] = len(matched_group["event_ids"])
                if not matched_group["thumbnail_asset_id"] and entry["thumbnail_asset_id"]:
                    matched_group["thumbnail_asset_id"] = entry["thumbnail_asset_id"]
                    matched_group["thumbnail_logical_uri"] = entry["thumbnail_logical_uri"]
                    matched_group["thumbnail_url"] = entry["thumbnail_url"]
                elif not matched_group["thumbnail_url"] and entry["thumbnail_url"]:
                    matched_group["thumbnail_url"] = entry["thumbnail_url"]
                if not matched_group["job_id"] and entry["job_id"]:
                    matched_group["job_id"] = entry["job_id"]
                matched_group["evidence_count"] += entry["evidence_count"]
                matched_group["has_evidence"] = matched_group["has_evidence"] or entry["has_evidence"]
            else:
                grouped.append(entry)
    else:
        grouped = [entry for _, _, _, entry in scored]

    for g in grouped:
        g.pop("_group_key", None)
        g.pop("_occurred_dt", None)

    total_groups = len(grouped)
    page_items = grouped[offset : offset + limit]

    return {
        "items": page_items,
        "total": total_groups,
        "total_underlying_events": len(events),
        "limit": limit,
        "offset": offset,
        "reference_time": ref.isoformat(),
        "disclaimer": ATTENTION_DISCLAIMER,
    }


def get_wall_stream_capacity() -> dict[str, Any]:
    sessions = stream_session_manager.list_sessions()
    return {
        "max_active_preview_streams": settings.max_active_preview_streams,
        "active_count": len(sessions),
        "available_slots": max(0, settings.max_active_preview_streams - len(sessions)),
        "stream_preview_max_fps": settings.stream_preview_max_fps,
        "stream_idle_timeout_seconds": settings.stream_idle_timeout_seconds,
        "sessions": sessions,
    }
