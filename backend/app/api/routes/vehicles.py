"""F11 — FastAPI router for Vehicle Intelligence, ANPR Sightings, Human Review & Plate Watchlist."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from app.api.dependencies import current_user
from app.core.http_safety import build_content_disposition
from app.core.ai_containment import assert_vehicledino_allowed_if_requested
from app.core.permissions import require_admin, require_permission
from app.database.models import User
from app.database.session import get_db
from app.services.ai.vehicle_runtime import vehicle_intelligence_session
from app.services.security_logs import prune_expired_vehicle_sightings
from app.services.site_registry import record_audit
from app.services.vehicles.schemas import (
    PlateWatchlistCreateRequest,
    PlateWatchlistUpdateRequest,
    VehicleSightingReviewRequest,
    VehicleSightingSearchRequest,
    WorkerReloadRequest,
)
from app.services.vehicles.service import (
    create_watchlist_entry,
    delete_watchlist_entry,
    export_vehicle_sightings_csv,
    get_vehicle_intelligence_meta,
    get_vehicle_sighting_detail,
    list_watchlist_entries,
    review_vehicle_sighting,
    search_vehicle_sightings,
    update_watchlist_entry,
)

router = APIRouter(prefix="/api/vehicles", tags=["vehicles"])


@router.get("/meta")
def vehicle_meta(
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    return get_vehicle_intelligence_meta(db, user)


@router.post("/sightings/search")
def search_sightings_endpoint(
    payload: VehicleSightingSearchRequest,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    try:
        return search_vehicle_sightings(db, payload, user)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/sightings/export.csv")
def export_sightings_endpoint(
    payload: VehicleSightingSearchRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("vehicles.export")),
):
    try:
        csv_text = export_vehicle_sightings_csv(db, payload, user)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": build_content_disposition(
                "attachment", "vimas_vehicle_sightings.csv", fallback="vimas_vehicle_sightings.csv"
            ),
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/sightings/{sighting_id}")
def get_sighting_endpoint(
    sighting_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    try:
        return get_vehicle_sighting_detail(db, sighting_id, user)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.post("/sightings/{sighting_id}/review")
def review_sighting_endpoint(
    sighting_id: str,
    payload: VehicleSightingReviewRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("vehicles.review")),
):
    try:
        return review_vehicle_sighting(db, sighting_id, payload, user)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/watchlist")
def list_watchlist_endpoint(
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    return {"items": list_watchlist_entries(db, user)}


@router.post("/watchlist", status_code=201)
def create_watchlist_endpoint(
    payload: PlateWatchlistCreateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("vehicles.watchlist.manage")),
):
    try:
        return create_watchlist_entry(db, payload, user)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.patch("/watchlist/{entry_id}")
def update_watchlist_endpoint(
    entry_id: str,
    payload: PlateWatchlistUpdateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("vehicles.watchlist.manage")),
):
    try:
        return update_watchlist_entry(db, entry_id, payload, user)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete("/watchlist/{entry_id}")
def delete_watchlist_endpoint(
    entry_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("vehicles.watchlist.manage")),
):
    try:
        return delete_watchlist_entry(db, entry_id, user)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/worker/status")
def worker_status_endpoint(
    _: User = Depends(require_admin),
):
    return {
        "runtime": vehicle_intelligence_session.status(),
        "inspect": vehicle_intelligence_session.inspect(),
    }


@router.post("/worker/reload")
def worker_reload_endpoint(
    payload: WorkerReloadRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("models.manage")),
):
    try:
        assert_vehicledino_allowed_if_requested(payload.make_model_enabled)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    status = vehicle_intelligence_session.configure(
        ocr_model=payload.ocr_model,
        anpr_enabled=payload.anpr_enabled,
        attributes_enabled=payload.attributes_enabled,
        make_model_enabled=payload.make_model_enabled,
        execution_provider=payload.execution_provider,
    )
    loaded = vehicle_intelligence_session.ensure_loaded()
    record_audit(
        db,
        user,
        action="vehicles.worker.reload",
        entity_type="vehicle_ai_worker",
        entity_id="default",
        details={"loaded": loaded, "config": status.get("config")},
    )
    db.commit()
    return {
        "loaded": loaded,
        "runtime": vehicle_intelligence_session.status(),
    }


@router.post("/retention/prune")
def prune_vehicle_retention_endpoint(
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("settings.manage")),
):
    deleted = prune_expired_vehicle_sightings(db)
    record_audit(
        db,
        user,
        action="vehicles.retention.prune",
        entity_type="vehicle_sighting",
        entity_id="retention",
        details={"deleted_sightings": deleted},
    )
    db.commit()
    return {"deleted_sightings": deleted}
