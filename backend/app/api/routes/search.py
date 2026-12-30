"""F06 — Intelligent Event Search & Evidence Retrieval API routes (/api/search/*).

All endpoints are strictly read-only, require authentication (``current_user``),
enforce server-side private VideoAnalysisJob ownership isolation, and delegate
all database query construction to ``app.services.search.service``.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.api.dependencies import current_user
from app.core.http_safety import build_content_disposition
from app.core.tenancy import assert_site_access
from app.database.models import User
from app.database.session import get_db
from app.services.system_settings import resolve_default_locale, resolve_default_timezone
from app.services.search.parser import default_search_parser
from app.services.search.schemas import (
    CsvExportRequest,
    ParseSearchRequest,
    ParsedQueryProposal,
    StructuredSearchRequest,
)
from app.services.search.service import (
    export_search_results_csv,
    get_search_event_detail,
    get_search_meta,
    search_events,
)

router = APIRouter(prefix="/api/search", tags=["event-search"])


def _resolve_request_language(
    explicit: str | None = None,
    accept_language: str | None = None,
    default_locale: str = "en",
) -> str:
    if explicit and explicit.lower().startswith("sw"):
        return "sw"
    if explicit and explicit.lower().startswith("en"):
        return "en"
    if accept_language and accept_language.lower().strip().startswith("sw"):
        return "sw"
    if accept_language and accept_language.lower().strip().startswith("en"):
        return "en"
    return "sw" if default_locale == "sw" else "en"


@router.get("/meta")
def search_meta(
    accept_language: str | None = Header(default=None),
    db: Session = Depends(get_db),
    _: User = Depends(current_user),
):
    """Return real persisted filter options, model classes, and NL grammar examples."""
    lang = _resolve_request_language(
        accept_language=accept_language,
        default_locale=resolve_default_locale(db),
    )
    return get_search_meta(db, language=lang)


@router.post("/parse", response_model=ParsedQueryProposal)
def parse_natural_language_query(
    payload: ParseSearchRequest,
    accept_language: str | None = Header(default=None),
    db: Session = Depends(get_db),
    _: User = Depends(current_user),
):
    """Translate user text (English or Swahili) into a transparent, validated structured search proposal (never SQL)."""
    lang = _resolve_request_language(
        payload.language,
        accept_language,
        default_locale=resolve_default_locale(db),
    )
    eff_tz = (
        payload.timezone_name
        if "timezone_name" in payload.model_fields_set
        else resolve_default_timezone(db)
    )
    return default_search_parser.parse(
        db,
        query_text=payload.query_text,
        timezone_name=eff_tz,
        reference_time=payload.reference_time,
        language=lang,
    )


@router.post("/events")
def execute_structured_search(
    payload: StructuredSearchRequest,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    """Run an authorized, bounded, paginated structured search over F02/F05 events."""
    if payload.filters and payload.filters.site_id:
        assert_site_access(db, user, payload.filters.site_id)
    if (
        payload.filters
        and (payload.filters.from_time is not None or payload.filters.to_time is not None)
        and "timezone_name" not in payload.filters.model_fields_set
    ):
        payload = payload.model_copy(
            update={
                "filters": payload.filters.model_copy(
                    update={"timezone_name": resolve_default_timezone(db)}
                )
            }
        )
    try:
        return search_events(db, request=payload, user=user)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get("/events/{event_id}")
def get_search_result_detail(
    event_id: str,
    detections_limit: int = Query(default=50, ge=1, le=200),
    detections_offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    """Return authorized event detail, detections, tracks, F05 region, reviews, and honest evidence availability."""
    try:
        return get_search_event_detail(
            db,
            event_id=event_id,
            user=user,
            detections_limit=detections_limit,
            detections_offset=detections_offset,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Event not found.") from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.post("/export.csv")
def export_search_csv(
    payload: CsvExportRequest,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    """Export a bounded, authorized, formula-safe CSV of matching event search results."""
    if payload.filters and payload.filters.site_id:
        assert_site_access(db, user, payload.filters.site_id)
    eff_filters = payload.filters
    if eff_filters and "timezone_name" not in eff_filters.model_fields_set:
        eff_filters = eff_filters.model_copy(
            update={"timezone_name": resolve_default_timezone(db)}
        )
    try:
        csv_body, row_count = export_search_results_csv(
            db,
            filters=eff_filters,
            sort=payload.sort,
            max_rows=payload.max_rows,
            user=user,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    from app.services.site_registry import record_audit

    record_audit(
        db,
        user,
        action="search.events.export_csv",
        entity_type="event_search",
        entity_id="csv_export",
        details={"row_count": row_count, "site_id": eff_filters.site_id},
    )
    db.commit()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return Response(
        content=csv_body,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": build_content_disposition(
                "attachment", f"vimas-event-search-{stamp}.csv", fallback="vimas-event-search.csv"
            ),
            "Cache-Control": "private, no-store",
            "X-VIMAS-Export-Rows": str(row_count),
        },
    )
