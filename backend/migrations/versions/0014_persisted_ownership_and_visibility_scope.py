"""SEC-003: Persist immutable visibility_scope and owner_user_id on surveillance tables
so deleting a private VideoAnalysisJob (ON DELETE SET NULL) never declassifies retained rows.

Revision ID: d82a4f91e30b
Revises: c41b9e2d8a73
Create Date: 2026-12-24
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "d82a4f91e30b"
down_revision = "c41b9e2d8a73"
branch_labels = None
depends_on = None

_OWNERSHIP_TABLES = (
    "events",
    "detections",
    "object_tracks",
    "evidence_assets",
    "review_records",
    "vehicle_sightings",
    "incident_cases",
)

_JOB_SCOPED_TABLES = (
    "events",
    "detections",
    "object_tracks",
    "evidence_assets",
    "review_records",
    "vehicle_sightings",
)

_TABLES_WITH_CREATED_BY = frozenset({"events", "evidence_assets", "vehicle_sightings"})


def upgrade() -> None:
    for table in _OWNERSHIP_TABLES:
        op.add_column(
            table,
            sa.Column(
                "visibility_scope",
                sa.String(length=16),
                nullable=False,
                server_default="SHARED_SITE",
            ),
        )
        op.add_column(
            table,
            sa.Column("owner_user_id", sa.String(length=36), nullable=True),
        )
        op.create_index(f"ix_{table}_visibility_scope", table, ["visibility_scope"])
        op.create_index(f"ix_{table}_owner_user_id", table, ["owner_user_id"])

    conn = op.get_bind()

    # 1. Backfill rows directly linked to a VideoAnalysisJob
    for table in _JOB_SCOPED_TABLES:
        conn.execute(
            sa.text(
                f"""
                UPDATE {table}
                SET visibility_scope = 'PRIVATE_JOB',
                    owner_user_id = (
                        SELECT video_analysis_jobs.user_id
                        FROM video_analysis_jobs
                        WHERE video_analysis_jobs.id = {table}.job_id
                    )
                WHERE job_id IS NOT NULL
                """
            )
        )

    # 2. Fail-closed backfill for already-detached uploaded-video rows (job_id IS NULL)
    for table in _JOB_SCOPED_TABLES:
        owner_expr = "COALESCE(owner_user_id, created_by_id)" if table in _TABLES_WITH_CREATED_BY else "owner_user_id"
        conn.execute(
            sa.text(
                f"""
                UPDATE {table}
                SET visibility_scope = 'PRIVATE_JOB',
                    owner_user_id = {owner_expr}
                WHERE job_id IS NULL
                  AND source_id IN (
                      SELECT id FROM media_sources WHERE source_type = 'UPLOADED_VIDEO'
                  )
                """
            )
        )

    # 3. Fail-closed backfill for detached private uploads/ or analysis/ evidence assets
    conn.execute(
        sa.text(
            """
            UPDATE evidence_assets
            SET visibility_scope = 'PRIVATE_JOB',
                owner_user_id = COALESCE(owner_user_id, created_by_id)
            WHERE job_id IS NULL
              AND storage_domain = 'storage'
              AND (storage_key LIKE 'uploads/%' OR storage_key LIKE 'analysis/%')
            """
        )
    )

    # 4. Backfill incident_cases linked to any PRIVATE_JOB event
    conn.execute(
        sa.text(
            """
            UPDATE incident_cases
            SET visibility_scope = 'PRIVATE_JOB',
                owner_user_id = (
                    SELECT e.owner_user_id
                    FROM case_source_links l
                    JOIN events e ON e.id = l.event_id
                    WHERE l.case_id = incident_cases.id
                      AND e.visibility_scope = 'PRIVATE_JOB'
                    LIMIT 1
                )
            WHERE id IN (
                SELECT l.case_id
                FROM case_source_links l
                JOIN events e ON e.id = l.event_id
                WHERE e.visibility_scope = 'PRIVATE_JOB'
            )
            """
        )
    )


def downgrade() -> None:
    for table in reversed(_OWNERSHIP_TABLES):
        op.drop_index(f"ix_{table}_owner_user_id", table_name=table)
        op.drop_index(f"ix_{table}_visibility_scope", table_name=table)
        with op.batch_alter_table(table) as batch_op:
            batch_op.drop_column("owner_user_id")
            batch_op.drop_column("visibility_scope")
