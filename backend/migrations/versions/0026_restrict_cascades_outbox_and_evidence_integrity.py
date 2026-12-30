"""Replace destructive ON DELETE CASCADE FKs on evidentiary parents with ON DELETE RESTRICT,
add transactional file_deletion_outbox table, and add evidence_assets cryptographic integrity
tracking columns & CHECK constraint (VIMAS-AUD-DB-003 & VIMAS-AUD-DB-001).

Revision ID: f9c4a1e8b210
Revises: e7a3c9f1d452
Create Date: 2026-12-30 14:15:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f9c4a1e8b210"
down_revision: Union[str, Sequence[str], None] = "e7a3c9f1d452"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# 10 evidentiary FKs converted from ON DELETE CASCADE -> ON DELETE RESTRICT
# Tuple format: (table_name, column_name, referred_table, canonical_fk_name)
_EVIDENTIARY_FKS: tuple[tuple[str, str, str, str], ...] = (
    ("video_analysis_batches", "user_id", "users", "fk_video_analysis_batches_user_id"),
    ("video_analysis_jobs", "user_id", "users", "fk_video_analysis_jobs_user_id"),
    ("camera_analytics_regions", "camera_inventory_id", "camera_inventory", "fk_camera_analytics_regions_camera_inventory_id"),
    ("device_capability_snapshots", "camera_inventory_id", "camera_inventory", "fk_device_capability_snapshots_camera_inventory_id"),
    ("device_capability_snapshots", "recorder_id", "recorder_devices", "fk_device_capability_snapshots_recorder_id"),
    ("device_health_observations", "camera_inventory_id", "camera_inventory", "fk_device_health_observations_camera_inventory_id"),
    ("device_health_observations", "recorder_id", "recorder_devices", "fk_device_health_observations_recorder_id"),
    ("device_health_incidents", "camera_inventory_id", "camera_inventory", "fk_device_health_incidents_camera_inventory_id"),
    ("device_health_incidents", "recorder_id", "recorder_devices", "fk_device_health_incidents_recorder_id"),
    ("recording_retrieval_tasks", "recorder_id", "recorder_devices", "fk_recording_retrieval_tasks_recorder_id"),
)

_INTEGRITY_CHECK_SQL = (
    "integrity_status IN ('VERIFIED_AT_WRITE', 'HASHED_RETROACTIVELY', "
    "'HASH_MISMATCH', 'FILE_MISSING', 'UNVERIFIED')"
)

_SQLITE_NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s",
    "pk": "pk_%(table_name)s",
}


def _existing_table_names(bind) -> set[str]:
    return set(sa.inspect(bind).get_table_names())


def _existing_column_names(bind, table_name: str) -> set[str]:
    return {col["name"] for col in sa.inspect(bind).get_columns(table_name)}


def _existing_index_names(bind, table_name: str) -> set[str]:
    return {ix["name"] for ix in sa.inspect(bind).get_indexes(table_name) if ix.get("name")}


def _pg_constraint_exists(bind, table_name: str, constraint_name: str) -> bool:
    row = bind.execute(
        sa.text(
            "SELECT 1 FROM pg_constraint c "
            "JOIN pg_class t ON c.conrelid = t.oid "
            "WHERE t.relname = :tbl AND c.conname = :cname"
        ),
        {"tbl": table_name, "cname": constraint_name},
    ).scalar()
    return row is not None


def _find_fk_name(bind, table_name: str, col_name: str, ref_table: str) -> str | None:
    for fk in sa.inspect(bind).get_foreign_keys(table_name):
        if fk.get("constrained_columns") == [col_name] and fk.get("referred_table") == ref_table:
            return fk.get("name")
    return None


def _alter_evidentiary_fks(bind, *, target_ondelete: str) -> None:
    dialect = bind.dialect.name
    if dialect == "postgresql":
        for table_name, col_name, ref_table, canonical_fk in _EVIDENTIARY_FKS:
            existing_name = _find_fk_name(bind, table_name, col_name, ref_table)
            if existing_name:
                op.drop_constraint(existing_name, table_name, type_="foreignkey")
            op.create_foreign_key(
                canonical_fk,
                table_name,
                ref_table,
                [col_name],
                ["id"],
                ondelete=target_ondelete,
            )
    else:
        by_table: dict[str, list[tuple[str, str, str]]] = {}
        for table_name, col_name, ref_table, canonical_fk in _EVIDENTIARY_FKS:
            by_table.setdefault(table_name, []).append((col_name, ref_table, canonical_fk))

        for table_name, fk_specs in by_table.items():
            # Inspect existing FK names before batch recreate
            existing_fks = sa.inspect(bind).get_foreign_keys(table_name)
            with op.batch_alter_table(
                table_name,
                recreate="always",
                naming_convention=_SQLITE_NAMING_CONVENTION,
            ) as batch_op:
                for col_name, ref_table, canonical_fk in fk_specs:
                    for fk in existing_fks:
                        if (
                            fk.get("constrained_columns") == [col_name]
                            and fk.get("referred_table") == ref_table
                        ):
                            fk_drop_name = fk.get("name") or canonical_fk
                            batch_op.drop_constraint(fk_drop_name, type_="foreignkey")
                            break
                    batch_op.create_foreign_key(
                        canonical_fk,
                        ref_table,
                        [col_name],
                        ["id"],
                        ondelete=target_ondelete,
                    )

        # Ensure partial unique index on device_health_incidents remains intact on SQLite
        op.execute(
            sa.text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_device_health_open_incident "
                "ON device_health_incidents (device_type, device_id) "
                "WHERE state = 'OPEN'"
            )
        )


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    # 1. Create transactional file_deletion_outbox table (VIMAS-AUD-DB-003)
    if "file_deletion_outbox" not in _existing_table_names(bind):
        op.create_table(
            "file_deletion_outbox",
            sa.Column("id", sa.String(length=36), primary_key=True, nullable=False),
            sa.Column("storage_domain", sa.String(length=32), nullable=False),
            sa.Column("storage_key", sa.Text(), nullable=False),
            sa.Column(
                "reason",
                sa.String(length=80),
                nullable=False,
                server_default="record_deleted",
            ),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
            sa.CheckConstraint("attempts >= 0", name="ck_file_deletion_outbox_attempts"),
        )
        op.create_index(
            "ix_file_deletion_outbox_pending",
            "file_deletion_outbox",
            ["deleted_at", "created_at"],
        )

    # 2. Add evidence_assets cryptographic integrity columns & CHECK constraint (VIMAS-AUD-DB-001)
    ev_cols = _existing_column_names(bind, "evidence_assets")
    if dialect == "postgresql":
        if "integrity_status" not in ev_cols:
            op.add_column(
                "evidence_assets",
                sa.Column(
                    "integrity_status",
                    sa.String(length=32),
                    nullable=False,
                    server_default="UNVERIFIED",
                ),
            )
        if "integrity_verified_at" not in ev_cols:
            op.add_column(
                "evidence_assets",
                sa.Column("integrity_verified_at", sa.DateTime(timezone=True), nullable=True),
            )
        if "ix_evidence_assets_integrity_status" not in _existing_index_names(bind, "evidence_assets"):
            op.create_index(
                "ix_evidence_assets_integrity_status",
                "evidence_assets",
                ["integrity_status"],
            )
        if not _pg_constraint_exists(bind, "evidence_assets", "ck_evidence_assets_integrity_status"):
            op.create_check_constraint(
                "ck_evidence_assets_integrity_status",
                "evidence_assets",
                _INTEGRITY_CHECK_SQL,
            )
    else:
        with op.batch_alter_table(
            "evidence_assets",
            recreate="always",
            naming_convention=_SQLITE_NAMING_CONVENTION,
        ) as batch_op:
            if "integrity_status" not in ev_cols:
                batch_op.add_column(
                    sa.Column(
                        "integrity_status",
                        sa.String(length=32),
                        nullable=False,
                        server_default="UNVERIFIED",
                    )
                )
            if "integrity_verified_at" not in ev_cols:
                batch_op.add_column(
                    sa.Column("integrity_verified_at", sa.DateTime(timezone=True), nullable=True)
                )
            batch_op.create_check_constraint(
                "integrity_status",
                _INTEGRITY_CHECK_SQL,
            )
        if "ix_evidence_assets_integrity_status" not in _existing_index_names(bind, "evidence_assets"):
            op.create_index(
                "ix_evidence_assets_integrity_status",
                "evidence_assets",
                ["integrity_status"],
            )

    # Mark pre-existing rows that already had a SHA-256 digest as VERIFIED_AT_WRITE
    op.execute(
        sa.text(
            "UPDATE evidence_assets SET integrity_status = 'VERIFIED_AT_WRITE' "
            "WHERE sha256 IS NOT NULL AND integrity_status = 'UNVERIFIED'"
        )
    )

    # 3. Replace 10 destructive ON DELETE CASCADE FKs with ON DELETE RESTRICT (VIMAS-AUD-DB-003)
    _alter_evidentiary_fks(bind, target_ondelete="RESTRICT")


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    # 1. Restore original ON DELETE CASCADE on the 10 FKs
    _alter_evidentiary_fks(bind, target_ondelete="CASCADE")

    # 2. Remove integrity columns & check constraint from evidence_assets
    if "ix_evidence_assets_integrity_status" in _existing_index_names(bind, "evidence_assets"):
        op.drop_index("ix_evidence_assets_integrity_status", table_name="evidence_assets")

    ev_cols = _existing_column_names(bind, "evidence_assets")
    if dialect == "postgresql":
        if _pg_constraint_exists(bind, "evidence_assets", "ck_evidence_assets_integrity_status"):
            op.drop_constraint("ck_evidence_assets_integrity_status", "evidence_assets", type_="check")
        if "integrity_verified_at" in ev_cols:
            op.drop_column("evidence_assets", "integrity_verified_at")
        if "integrity_status" in ev_cols:
            op.drop_column("evidence_assets", "integrity_status")
    else:
        with op.batch_alter_table(
            "evidence_assets",
            recreate="always",
            naming_convention=_SQLITE_NAMING_CONVENTION,
        ) as batch_op:
            batch_op.drop_constraint("integrity_status", type_="check")
            if "integrity_verified_at" in ev_cols:
                batch_op.drop_column("integrity_verified_at")
            if "integrity_status" in ev_cols:
                batch_op.drop_column("integrity_status")

    # 3. Drop file_deletion_outbox table
    if "file_deletion_outbox" in _existing_table_names(bind):
        if "ix_file_deletion_outbox_pending" in _existing_index_names(bind, "file_deletion_outbox"):
            op.drop_index("ix_file_deletion_outbox_pending", table_name="file_deletion_outbox")
        op.drop_table("file_deletion_outbox")
