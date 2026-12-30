"""F10: Add incident_cases, case_source_links, and case_activities tables.

Revision ID: a93d4e7c2b15
Revises: f19c8e3a7b42
Create Date: 2026-12-14
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "a93d4e7c2b15"
down_revision = "f19c8e3a7b42"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "incident_cases",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("reference_code", sa.String(length=32), nullable=False, unique=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("category", sa.String(length=32), nullable=False, server_default="SECURITY_REVIEW"),
        sa.Column("priority", sa.String(length=16), nullable=False, server_default="NORMAL"),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="OPEN"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("site_id", sa.String(length=36), sa.ForeignKey("sites.id", ondelete="SET NULL"), nullable=True),
        sa.Column("area_id", sa.String(length=36), sa.ForeignKey("site_areas.id", ondelete="SET NULL"), nullable=True),
        sa.Column("camera_inventory_id", sa.String(length=36), sa.ForeignKey("camera_inventory.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_by_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("assignee_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acknowledged_by_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("escalation_level", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("escalated_by_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("escalated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("escalation_target_role", sa.String(length=32), nullable=True),
        sa.Column("escalation_reason", sa.Text(), nullable=True),
        sa.Column("resolved_by_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolution_category", sa.String(length=48), nullable=True),
        sa.Column("resolution_summary", sa.Text(), nullable=True),
        sa.Column("reopen_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("prior_resolutions_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_incident_cases_reference_code", "incident_cases", ["reference_code"], unique=True)
    op.create_index("ix_incident_cases_priority", "incident_cases", ["priority"])
    op.create_index("ix_incident_cases_status", "incident_cases", ["status"])
    op.create_index("ix_incident_cases_site_id", "incident_cases", ["site_id"])
    op.create_index("ix_incident_cases_area_id", "incident_cases", ["area_id"])
    op.create_index("ix_incident_cases_camera_inventory_id", "incident_cases", ["camera_inventory_id"])
    op.create_index("ix_incident_cases_created_by_id", "incident_cases", ["created_by_id"])
    op.create_index("ix_incident_cases_assignee_id", "incident_cases", ["assignee_id"])
    op.create_index("ix_incident_cases_created_at", "incident_cases", ["created_at"])
    op.create_index("ix_incident_cases_updated_at", "incident_cases", ["updated_at"])
    op.create_index("ix_incident_cases_status_updated", "incident_cases", ["status", "updated_at"])
    op.create_index("ix_incident_cases_site_status", "incident_cases", ["site_id", "status"])
    op.create_index("ix_incident_cases_assignee_status", "incident_cases", ["assignee_id", "status"])

    op.create_table(
        "case_source_links",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("case_id", sa.String(length=36), sa.ForeignKey("incident_cases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("event_id", sa.String(length=36), sa.ForeignKey("events.id", ondelete="SET NULL"), nullable=True),
        sa.Column("health_incident_id", sa.String(length=36), sa.ForeignKey("device_health_incidents.id", ondelete="SET NULL"), nullable=True),
        sa.Column("linked_by_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("linked_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("case_id", "event_id", name="uq_case_source_links_case_event"),
        sa.UniqueConstraint("case_id", "health_incident_id", name="uq_case_source_links_case_health"),
    )
    op.create_index("ix_case_source_links_case_id", "case_source_links", ["case_id"])
    op.create_index("ix_case_source_links_source_type", "case_source_links", ["source_type"])
    op.create_index("ix_case_source_links_event_id", "case_source_links", ["event_id"])
    op.create_index("ix_case_source_links_health_incident_id", "case_source_links", ["health_incident_id"])
    op.create_index("ix_case_source_links_case_type", "case_source_links", ["case_id", "source_type"])

    op.create_table(
        "case_activities",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("case_id", sa.String(length=36), sa.ForeignKey("incident_cases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("actor_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("action", sa.String(length=48), nullable=False),
        sa.Column("is_note", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("details_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_case_activities_case_id", "case_activities", ["case_id"])
    op.create_index("ix_case_activities_actor_id", "case_activities", ["actor_id"])
    op.create_index("ix_case_activities_action", "case_activities", ["action"])
    op.create_index("ix_case_activities_created_at", "case_activities", ["created_at"])
    op.create_index("ix_case_activities_case_created", "case_activities", ["case_id", "created_at"])


def downgrade() -> None:
    op.drop_table("case_activities")
    op.drop_table("case_source_links")
    op.drop_table("incident_cases")
