"""Add timestamp provenance occurred_at_is_synthetic flags on events/detections and
legal_hold retention-protection flags on events/evidence_assets/vehicle_sightings
(VIMAS-AUD-DB-005 & VIMAS-AUD-PRV-002).

Revision ID: a4e9d3b7c102
Revises: f9c4a1e8b210
Create Date: 2026-12-30 14:25:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a4e9d3b7c102"
down_revision: Union[str, Sequence[str], None] = "f9c4a1e8b210"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _existing_columns(bind, table_name: str) -> set[str]:
    return {c["name"] for c in sa.inspect(bind).get_columns(table_name)}


def _existing_indexes(bind, table_name: str) -> set[str]:
    return {ix["name"] for ix in sa.inspect(bind).get_indexes(table_name) if ix.get("name")}


def upgrade() -> None:
    bind = op.get_bind()

    # 1. DB-005: occurred_at_is_synthetic on events and detections
    if "occurred_at_is_synthetic" not in _existing_columns(bind, "events"):
        op.add_column(
            "events",
            sa.Column(
                "occurred_at_is_synthetic",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
        )
    if "occurred_at_is_synthetic" not in _existing_columns(bind, "detections"):
        op.add_column(
            "detections",
            sa.Column(
                "occurred_at_is_synthetic",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
        )

    # 2. PRV-002: legal_hold (+ indexes) on events, evidence_assets, and vehicle_sightings
    for table_name in ("events", "evidence_assets", "vehicle_sightings"):
        if "legal_hold" not in _existing_columns(bind, table_name):
            op.add_column(
                table_name,
                sa.Column(
                    "legal_hold",
                    sa.Boolean(),
                    nullable=False,
                    server_default=sa.text("false"),
                ),
            )
        ix_name = f"ix_{table_name}_legal_hold"
        if ix_name not in _existing_indexes(bind, table_name):
            op.create_index(ix_name, table_name, ["legal_hold"])

    # Backfill legal_hold=true for any existing records already linked to an active F10 IncidentCase
    op.execute(
        sa.text(
            "UPDATE events SET legal_hold = true "
            "WHERE id IN ("
            "  SELECT csl.event_id FROM case_source_links csl "
            "  JOIN incident_cases ic ON ic.id = csl.case_id "
            "  WHERE csl.event_id IS NOT NULL "
            "    AND ic.status NOT IN ('RESOLVED', 'CLOSED', 'ARCHIVED')"
            ")"
        )
    )
    op.execute(
        sa.text(
            "UPDATE vehicle_sightings SET legal_hold = true "
            "WHERE id IN ("
            "  SELECT csl.vehicle_sighting_id FROM case_source_links csl "
            "  JOIN incident_cases ic ON ic.id = csl.case_id "
            "  WHERE csl.vehicle_sighting_id IS NOT NULL "
            "    AND ic.status NOT IN ('RESOLVED', 'CLOSED', 'ARCHIVED')"
            ")"
        )
    )
    op.execute(
        sa.text(
            "UPDATE evidence_assets SET legal_hold = true "
            "WHERE event_id IN (SELECT id FROM events WHERE legal_hold = true)"
        )
    )


def downgrade() -> None:
    bind = op.get_bind()

    for table_name in ("vehicle_sightings", "evidence_assets", "events"):
        ix_name = f"ix_{table_name}_legal_hold"
        if ix_name in _existing_indexes(bind, table_name):
            op.drop_index(ix_name, table_name=table_name)
        if "legal_hold" in _existing_columns(bind, table_name):
            op.drop_column(table_name, "legal_hold")

    if "occurred_at_is_synthetic" in _existing_columns(bind, "detections"):
        op.drop_column("detections", "occurred_at_is_synthetic")
    if "occurred_at_is_synthetic" in _existing_columns(bind, "events"):
        op.drop_column("events", "occurred_at_is_synthetic")
