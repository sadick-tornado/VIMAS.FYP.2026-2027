"""F01: site profiles, areas, zones and camera inventory (metadata only).

Revision ID: a1f3c9d27e64
Revises: f8a4c2d91b05
Create Date: 2026-12-12
"""

from alembic import op
import sqlalchemy as sa


revision = "a1f3c9d27e64"
down_revision = "f8a4c2d91b05"
branch_labels = None
depends_on = None


def _ts(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False)


def upgrade() -> None:
    # Extend the pre-existing (unused) ``sites`` table instead of creating a competing one.
    with op.batch_alter_table("sites") as batch:
        batch.add_column(sa.Column("code", sa.String(length=40), nullable=True))
        batch.add_column(sa.Column("description", sa.Text(), nullable=True))
        batch.add_column(sa.Column("address", sa.String(length=300), nullable=True))
        batch.add_column(
            sa.Column("status", sa.String(length=16), nullable=False, server_default="ACTIVE")
        )
        batch.add_column(sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("created_by_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("profile_environment", sa.String(length=40), nullable=True))
        batch.add_column(sa.Column("profile_description", sa.Text(), nullable=True))
        batch.add_column(sa.Column("profile_notes", sa.Text(), nullable=True))
        batch.add_column(
            sa.Column("profile_use_cases", sa.JSON(), nullable=False, server_default="[]")
        )
        batch.add_column(
            sa.Column("profile_version", sa.Integer(), nullable=False, server_default="1")
        )
        batch.add_column(sa.Column("profile_updated_at", sa.DateTime(timezone=True), nullable=True))

    # Back-fill any legacy rows so the new NOT NULL / UNIQUE constraints hold.
    op.execute("UPDATE sites SET code = 'SITE-' || substr(id, 1, 8) WHERE code IS NULL")
    op.execute("UPDATE sites SET updated_at = created_at WHERE updated_at IS NULL")
    op.execute("UPDATE sites SET facility_type = upper(replace(facility_type, ' ', '_'))")

    with op.batch_alter_table("sites") as batch:
        batch.alter_column("code", existing_type=sa.String(length=40), nullable=False)
        batch.alter_column("updated_at", existing_type=sa.DateTime(timezone=True), nullable=False)
        batch.create_unique_constraint("uq_sites_code", ["code"])
        batch.create_index("ix_sites_status", ["status"])
        batch.create_foreign_key(
            "fk_sites_created_by_id_users", "users", ["created_by_id"], ["id"], ondelete="SET NULL"
        )

    op.create_table(
        "site_areas",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("site_id", sa.String(length=36), nullable=False),
        sa.Column("parent_area_id", sa.String(length=36), nullable=True),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("area_type", sa.String(length=32), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="ACTIVE"),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_id", sa.String(length=36), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.ForeignKeyConstraint(["site_id"], ["sites.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["parent_area_id"], ["site_areas.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
    )
    op.create_index("ix_site_areas_site_id", "site_areas", ["site_id"])
    op.create_index("ix_site_areas_parent_area_id", "site_areas", ["parent_area_id"])
    op.create_index("ix_site_areas_status", "site_areas", ["status"])

    op.create_table(
        "site_zones",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("site_id", sa.String(length=36), nullable=False),
        sa.Column("area_id", sa.String(length=36), nullable=True),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("code", sa.String(length=40), nullable=True),
        sa.Column("zone_type", sa.String(length=32), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "operator_priority", sa.String(length=16), nullable=False, server_default="NORMAL"
        ),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="ACTIVE"),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_id", sa.String(length=36), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.ForeignKeyConstraint(["site_id"], ["sites.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["area_id"], ["site_areas.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("site_id", "code", name="uq_site_zones_site_code"),
    )
    op.create_index("ix_site_zones_site_id", "site_zones", ["site_id"])
    op.create_index("ix_site_zones_area_id", "site_zones", ["area_id"])
    op.create_index("ix_site_zones_status", "site_zones", ["status"])

    op.create_table(
        "camera_inventory",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("site_id", sa.String(length=36), nullable=False),
        sa.Column("area_id", sa.String(length=36), nullable=True),
        sa.Column("zone_id", sa.String(length=36), nullable=True),
        sa.Column("code", sa.String(length=40), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("purpose", sa.String(length=32), nullable=False, server_default="GENERAL"),
        sa.Column("purpose_custom", sa.String(length=120), nullable=True),
        sa.Column("camera_type", sa.String(length=16), nullable=False, server_default="UNKNOWN"),
        sa.Column(
            "capability_certainty", sa.String(length=24), nullable=False, server_default="UNKNOWN"
        ),
        sa.Column(
            "connection_state",
            sa.String(length=24),
            nullable=False,
            server_default="NOT_CONFIGURED",
        ),
        sa.Column("view_direction", sa.String(length=200), nullable=True),
        sa.Column("mounting_notes", sa.Text(), nullable=True),
        sa.Column("manufacturer", sa.String(length=120), nullable=True),
        sa.Column("device_model", sa.String(length=120), nullable=True),
        sa.Column("firmware_version", sa.String(length=80), nullable=True),
        sa.Column("recorder_channel_ref", sa.String(length=120), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="ACTIVE"),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_id", sa.String(length=36), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.ForeignKeyConstraint(["site_id"], ["sites.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["area_id"], ["site_areas.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["zone_id"], ["site_zones.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("site_id", "code", name="uq_camera_inventory_site_code"),
    )
    for col in ("site_id", "area_id", "zone_id", "purpose", "camera_type", "status"):
        op.create_index(f"ix_camera_inventory_{col}", "camera_inventory", [col])


def downgrade() -> None:
    op.drop_table("camera_inventory")
    op.drop_table("site_zones")
    op.drop_table("site_areas")
    with op.batch_alter_table("sites") as batch:
        batch.drop_index("ix_sites_status")
        batch.drop_constraint("uq_sites_code", type_="unique")
        batch.drop_constraint("fk_sites_created_by_id_users", type_="foreignkey")
        for col in (
            "profile_updated_at",
            "profile_version",
            "profile_use_cases",
            "profile_notes",
            "profile_description",
            "profile_environment",
            "updated_at",
            "created_by_id",
            "archived_at",
            "status",
            "address",
            "description",
            "code",
        ):
            batch.drop_column(col)
