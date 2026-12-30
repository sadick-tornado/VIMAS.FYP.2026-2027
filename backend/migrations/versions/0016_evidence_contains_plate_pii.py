"""PRV-001: Add evidence_assets.contains_plate_pii flag, backfill vehicle crop assets,
and redact raw unmasked plates from any pre-existing vehicle_watchlist_match events.

Revision ID: f31e8b40c92a
Revises: e94c7a12f50d
Create Date: 2026-12-28
"""

from __future__ import annotations

import json
import re
from alembic import op
import sqlalchemy as sa


revision = "f31e8b40c92a"
down_revision = "e94c7a12f50d"
branch_labels = None
depends_on = None

_PLATE_RE = re.compile(
    r"\b(?:T\s*\d{3}\s*[A-Z]{3}|MC\s*\d{3}\s*[A-Z]{3}|SM\s*\d{3,4}(?:\s*[A-Z]{1,2})?|"
    r"STK\s*\d{3,4}|SU\s*\d{3,4}|STJ\s*\d{3,4}|DFPA\s*\d{3,4}|DFP\s*\d{3,4}|"
    r"CD\s*\d{2,4}\s*[A-Z]{1,3}|PT\s*\d{3,4}|Z\s*\d{3}\s*[A-Z]{2,3})\b",
    re.IGNORECASE,
)


def _mask_simple(raw: str) -> str:
    compact = re.sub(r"[^A-Z0-9]", "", raw.upper())
    if len(compact) <= 3:
        return "***"
    if compact.startswith("T") and len(compact) == 7:
        return f"T *** {compact[-3:]}"
    return f"{compact[:2]}***{compact[-2:]}"


def upgrade() -> None:
    op.add_column(
        "evidence_assets",
        sa.Column(
            "contains_plate_pii",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.create_index(
        "ix_evidence_assets_contains_plate_pii",
        "evidence_assets",
        ["contains_plate_pii"],
    )

    conn = op.get_bind()

    # 1. Backfill contains_plate_pii=TRUE on all vehicle/plate crop evidence assets
    conn.execute(
        sa.text(
            """
            UPDATE evidence_assets
            SET contains_plate_pii = TRUE
            WHERE provenance = 'vehicle_intelligence'
               OR storage_key LIKE 'evidence/vehicles/%'
               OR id IN (
                   SELECT vehicle_crop_evidence_id FROM vehicle_sightings WHERE vehicle_crop_evidence_id IS NOT NULL
                   UNION
                   SELECT plate_crop_evidence_id FROM vehicle_sightings WHERE plate_crop_evidence_id IS NOT NULL
               )
            """
        )
    )

    # 2. One-time redaction of raw unmasked plates in any pre-existing vehicle_watchlist_match events
    rows = conn.execute(
        sa.text(
            "SELECT id, title, explanation, metadata_json FROM events WHERE event_type = 'vehicle_watchlist_match'"
        )
    ).all()
    for ev_id, title, explanation, meta in rows:
        new_title = _PLATE_RE.sub(lambda m: _mask_simple(m.group(0)), title or "")
        new_expl = _PLATE_RE.sub(lambda m: _mask_simple(m.group(0)), explanation or "")
        if isinstance(meta, str):
            try:
                meta_obj = json.loads(meta)
            except Exception:
                meta_obj = {}
        elif isinstance(meta, dict):
            meta_obj = dict(meta)
        else:
            meta_obj = {}
        raw_pc = meta_obj.pop("plate_compact", None)
        if raw_pc and "plate_masked_display" not in meta_obj:
            meta_obj["plate_masked_display"] = _mask_simple(str(raw_pc))
        conn.execute(
            sa.text(
                "UPDATE events SET title = :title, explanation = :expl, metadata_json = :meta WHERE id = :id"
            ),
            {
                "id": ev_id,
                "title": new_title,
                "expl": new_expl,
                "meta": json.dumps(meta_obj),
            },
        )


def downgrade() -> None:
    op.drop_index("ix_evidence_assets_contains_plate_pii", table_name="evidence_assets")
    with op.batch_alter_table("evidence_assets") as batch_op:
        batch_op.drop_column("contains_plate_pii")
