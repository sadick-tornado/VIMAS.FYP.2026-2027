"""F07 — Operational Analytics & Reporting API routes (/api/reports/*).

All endpoints are read-only, authenticated via ``current_user``, enforce server-side
private VideoAnalysisJob ownership isolation, restrict reviewer-specific workload
metrics to administrators, and share identical aggregate logic across dashboard,
structured reports, and CSV exports.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.api.dependencies import current_user
from app.core.http_safety import build_content_disposition
from app.core.tenancy import assert_site_access
from app.database.models import User
from app.database.session import get_db
from app.services.reports.schemas import ReportGenerateRequest, ReportScopeRequest
from app.services.reports.service import (
    build_dashboard_analytics,
    export_report_csv,
    generate_operational_report,
    get_reports_meta,
)
from app.services.system_settings import resolve_default_timezone

router = APIRouter(prefix="/api/reports", tags=["operational-analytics-reports"])


def _apply_default_report_timezone(db: Session, payload: ReportScopeRequest):
    if "timezone_name" not in payload.model_fields_set:
        return payload.model_copy(update={"timezone_name": resolve_default_timezone(db)})
    return payload


@router.get("/meta")
def reports_meta(
    db: Session = Depends(get_db),
    _: User = Depends(current_user),
):
    """Return metric dictionary, unavailable metric disclosures, presets, and scope options."""
    return get_reports_meta(db)


@router.post("/dashboard")
def analytics_dashboard(
    payload: ReportScopeRequest,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    """Return bounded database-side operational analytics aggregates for the dashboard."""
    if payload.site_id:
        assert_site_access(db, user, payload.site_id)
    eff_payload = _apply_default_report_timezone(db, payload)
    return build_dashboard_analytics(db, req=eff_payload, user=user)


@router.post("/generate")
def generate_report(
    payload: ReportGenerateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    """Generate a daily, weekly, monthly, or custom operational report with deterministic numeric summary."""
    if payload.site_id:
        assert_site_access(db, user, payload.site_id)
    eff_payload = _apply_default_report_timezone(db, payload)
    return generate_operational_report(db, req=eff_payload, user=user)


@router.post("/export.csv")
def export_report_csv_route(
    payload: ReportGenerateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    """Export an authorized, bounded, formula-safe CSV matching the dashboard and report totals exactly."""
    if payload.site_id:
        assert_site_access(db, user, payload.site_id)
    eff_payload = _apply_default_report_timezone(db, payload)
    csv_body, row_count, truncated = export_report_csv(db, req=eff_payload, user=user)
    from app.services.site_registry import record_audit

    record_audit(
        db,
        user,
        action="reports.export_csv",
        entity_type="report",
        entity_id=payload.preset.value,
        details={"row_count": row_count, "truncated": truncated, "site_id": eff_payload.site_id},
    )
    db.commit()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return Response(
        content=csv_body,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": build_content_disposition(
                "attachment",
                f"vimas-operational-report-{payload.preset.value}-{stamp}.csv",
                fallback="vimas-operational-report.csv",
            ),
            "Cache-Control": "private, no-store",
            "X-VIMAS-Export-Rows": str(row_count),
            "X-VIMAS-Export-Truncated": "true" if truncated else "false",
        },
    )
