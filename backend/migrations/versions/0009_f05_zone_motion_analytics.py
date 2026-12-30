"""F05: Camera-relative analytics regions (polygons and virtual lines) and rule configs.

Revision ID: d41e7b209f18
Revises: c94f1a8e5d21
Create Date: 2026-12-14
"""

from alembic import op
import sqlalchemy as sa


revision = "d41e7b209f18"
down_revision = "c94f1a8e5d21"
branch_labels = None
depends_on = None


def _ts(name: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "camera_analytics_regions",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "camera_inventory_id",
            sa.String(length=36),
            sa.ForeignKey("camera_inventory.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "site_id",
            sa.String(length=36),
            sa.ForeignKey("sites.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "area_id",
            sa.String(length=36),
            sa.ForeignKey("site_areas.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "site_zone_id",
            sa.String(length=36),
            sa.ForeignKey("site_zones.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("geometry_type", sa.String(length=16), nullable=False),
        sa.Column(
            "geometry_schema_version",
            sa.String(length=40),
            nullable=False,
            server_default="vimas.f05.geometry.v1",
        ),
        sa.Column("geometry_json", sa.JSON(), nullable=False),
        sa.Column("rule_config_json", sa.JSON(), nullable=False),
        sa.Column("config_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="ACTIVE"),
        _ts("archived_at", nullable=True),
        sa.Column(
            "created_by_id",
            sa.String(length=36),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "updated_by_id",
            sa.String(length=36),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        _ts("created_at"),
        _ts("updated_at"),
    )
    op.create_index("ix_analytics_regions_camera", "camera_analytics_regions", ["camera_inventory_id"])
    op.create_index("ix_analytics_regions_site", "camera_analytics_regions", ["site_id"])
    op.create_index("ix_analytics_regions_area", "camera_analytics_regions", ["area_id"])
    op.create_index("ix_analytics_regions_site_zone", "camera_analytics_regions", ["site_zone_id"])
    op.create_index("ix_analytics_regions_geom_type", "camera_analytics_regions", ["geometry_type"])
    op.create_index(
        "ix_analytics_regions_cam_status",
        "camera_analytics_regions",
        ["camera_inventory_id", "status", "enabled"],
    )
    op.create_index(
        "ix_analytics_regions_site_status",
        "camera_analytics_regions",
        ["site_id", "status"],
    )


def downgrade() -> None:
    op.drop_table("camera_analytics_regions")
