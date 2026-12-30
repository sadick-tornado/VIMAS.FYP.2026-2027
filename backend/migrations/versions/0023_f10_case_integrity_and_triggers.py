"""F10 case integrity: ON DELETE RESTRICT on source links, F11 vehicle sighting link support,
and database append-only triggers on case_activities (VIMAS-AUD-FNC-012).

Revision ID: c9e4a1f6b823
Revises: b7d2e8a4c915
Create Date: 2026-12-30
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "c9e4a1f6b823"
down_revision = "b7d2e8a4c915"
branch_labels = None
depends_on = None


def _dialect_name() -> str:
    return op.get_bind().dialect.name


def upgrade() -> None:
    dialect = _dialect_name()

    if dialect == "postgresql":
        op.add_column(
            "case_source_links",
            sa.Column("vehicle_sighting_id", sa.String(length=36), nullable=True),
        )
        op.create_index(
            "ix_case_source_links_vehicle_sighting_id",
            "case_source_links",
            ["vehicle_sighting_id"],
            unique=False,
        )
        op.create_unique_constraint(
            "uq_case_source_links_case_sighting",
            "case_source_links",
            ["case_id", "vehicle_sighting_id"],
        )
        op.create_foreign_key(
            "case_source_links_vehicle_sighting_id_fkey",
            "case_source_links",
            "vehicle_sightings",
            ["vehicle_sighting_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        op.drop_constraint(
            "case_source_links_event_id_fkey", "case_source_links", type_="foreignkey"
        )
        op.create_foreign_key(
            "case_source_links_event_id_fkey",
            "case_source_links",
            "events",
            ["event_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        op.drop_constraint(
            "case_source_links_health_incident_id_fkey",
            "case_source_links",
            type_="foreignkey",
        )
        op.create_foreign_key(
            "case_source_links_health_incident_id_fkey",
            "case_source_links",
            "device_health_incidents",
            ["health_incident_id"],
            ["id"],
            ondelete="RESTRICT",
        )

        op.execute(
            """
            CREATE OR REPLACE FUNCTION vimas_case_activities_append_only()
            RETURNS TRIGGER AS $$
            BEGIN
                IF TG_OP = 'UPDATE' THEN
                    IF NEW.id = OLD.id
                       AND NEW.case_id = OLD.case_id
                       AND NEW.action = OLD.action
                       AND NEW.is_note = OLD.is_note
                       AND NEW.body IS NOT DISTINCT FROM OLD.body
                       AND NEW.details_json::text = OLD.details_json::text
                       AND NEW.created_at = OLD.created_at
                       AND OLD.actor_id IS NOT NULL
                       AND NEW.actor_id IS NULL THEN
                        RETURN NEW;
                    END IF;
                    RAISE EXCEPTION 'case_activities is append-only; UPDATE is prohibited';
                ELSIF TG_OP = 'DELETE' THEN
                    IF NOT EXISTS (SELECT 1 FROM incident_cases WHERE id = OLD.case_id) THEN
                        RETURN OLD;
                    END IF;
                    RAISE EXCEPTION 'case_activities is append-only; DELETE is prohibited';
                END IF;
                RETURN NULL;
            END;
            $$ LANGUAGE plpgsql;
            """
        )
        op.execute("DROP TRIGGER IF EXISTS trg_case_activities_append_only ON case_activities")
        op.execute(
            """
            CREATE TRIGGER trg_case_activities_append_only
            BEFORE UPDATE OR DELETE ON case_activities
            FOR EACH ROW EXECUTE FUNCTION vimas_case_activities_append_only();
            """
        )
    else:
        with op.batch_alter_table("case_source_links", recreate="always") as batch_op:
            batch_op.add_column(
                sa.Column("vehicle_sighting_id", sa.String(length=36), nullable=True)
            )
            batch_op.create_index(
                "ix_case_source_links_vehicle_sighting_id",
                ["vehicle_sighting_id"],
                unique=False,
            )
            batch_op.create_unique_constraint(
                "uq_case_source_links_case_sighting",
                ["case_id", "vehicle_sighting_id"],
            )
            batch_op.create_foreign_key(
                "fk_case_source_links_vehicle_sighting",
                "vehicle_sightings",
                ["vehicle_sighting_id"],
                ["id"],
                ondelete="RESTRICT",
            )

        op.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_case_activities_no_update
            BEFORE UPDATE ON case_activities
            WHEN NEW.id != OLD.id
              OR NEW.case_id != OLD.case_id
              OR NEW.action != OLD.action
              OR NEW.is_note != OLD.is_note
              OR COALESCE(NEW.body, '') != COALESCE(OLD.body, '')
              OR COALESCE(NEW.details_json, '') != COALESCE(OLD.details_json, '')
              OR NEW.created_at != OLD.created_at
              OR (NEW.actor_id IS NOT NULL AND NEW.actor_id != COALESCE(OLD.actor_id, ''))
            BEGIN
                SELECT RAISE(ABORT, 'case_activities is append-only; UPDATE is prohibited');
            END;
            """
        )
        op.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_case_activities_no_delete
            BEFORE DELETE ON case_activities
            WHEN EXISTS (SELECT 1 FROM incident_cases WHERE id = OLD.case_id)
            BEGIN
                SELECT RAISE(ABORT, 'case_activities is append-only; DELETE is prohibited');
            END;
            """
        )


def downgrade() -> None:
    dialect = _dialect_name()

    if dialect == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS trg_case_activities_append_only ON case_activities")
        op.execute("DROP FUNCTION IF EXISTS vimas_case_activities_append_only()")

        op.drop_constraint(
            "case_source_links_health_incident_id_fkey",
            "case_source_links",
            type_="foreignkey",
        )
        op.create_foreign_key(
            "case_source_links_health_incident_id_fkey",
            "case_source_links",
            "device_health_incidents",
            ["health_incident_id"],
            ["id"],
            ondelete="SET NULL",
        )
        op.drop_constraint(
            "case_source_links_event_id_fkey", "case_source_links", type_="foreignkey"
        )
        op.create_foreign_key(
            "case_source_links_event_id_fkey",
            "case_source_links",
            "events",
            ["event_id"],
            ["id"],
            ondelete="SET NULL",
        )
        op.drop_constraint(
            "case_source_links_vehicle_sighting_id_fkey",
            "case_source_links",
            type_="foreignkey",
        )
        op.drop_constraint(
            "uq_case_source_links_case_sighting", "case_source_links", type_="unique"
        )
        op.drop_index(
            "ix_case_source_links_vehicle_sighting_id", table_name="case_source_links"
        )
        op.drop_column("case_source_links", "vehicle_sighting_id")
    else:
        op.execute("DROP TRIGGER IF EXISTS trg_case_activities_no_delete")
        op.execute("DROP TRIGGER IF EXISTS trg_case_activities_no_update")
        with op.batch_alter_table("case_source_links", recreate="always") as batch_op:
            batch_op.drop_constraint(
                "fk_case_source_links_vehicle_sighting", type_="foreignkey"
            )
            batch_op.drop_constraint("uq_case_source_links_case_sighting", type_="unique")
            batch_op.drop_index("ix_case_source_links_vehicle_sighting_id")
            batch_op.drop_column("vehicle_sighting_id")
