"""create app_rw / app_ro roles and grant appropriate privileges

Revision ID: 0002
Revises: 0001
Create Date: 2026-04-20
"""
from __future__ import annotations

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


APP_TABLES_RW = [
    "incidents",
    "reports",
    "runbooks",
    "runbook_chunks",
    "outbox",
    "audit_log",
]


def upgrade() -> None:
    # Least-privilege roles per §2.1.3 of the thesis:
    #   app_rw — full DML on incident tables (used by ingest, llm, bot)
    #   app_ro — read-only on incident tables (used by context-collector, UI tools)
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_rw') THEN
                CREATE ROLE app_rw NOLOGIN;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_ro') THEN
                CREATE ROLE app_ro NOLOGIN;
            END IF;
        END$$;
        """
    )

    for table in APP_TABLES_RW:
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {table} TO app_rw")
        op.execute(f"GRANT SELECT ON TABLE {table} TO app_ro")

    op.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO app_rw")
    op.execute("GRANT USAGE ON SCHEMA public TO app_ro")

    # The inventory demo schema is RW for the inventory-service only.
    op.execute("GRANT USAGE ON SCHEMA demo_inventory TO app_rw, app_ro")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA demo_inventory TO app_rw")
    op.execute("GRANT SELECT ON ALL TABLES IN SCHEMA demo_inventory TO app_ro")
    op.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA demo_inventory TO app_rw")

    # Default privileges so future tables inherit the grants.
    op.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO app_rw"
    )
    op.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO app_ro"
    )

    # For simplicity of the demo, grant the primary app user both roles.
    # Production would create dedicated logins per service.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'incident') THEN
                GRANT app_rw, app_ro TO incident;
            END IF;
        END$$;
        """
    )


def downgrade() -> None:
    for table in APP_TABLES_RW:
        op.execute(f"REVOKE ALL ON TABLE {table} FROM app_rw, app_ro")
    op.execute("REVOKE ALL ON SCHEMA demo_inventory FROM app_rw, app_ro")
    op.execute("DROP ROLE IF EXISTS app_rw")
    op.execute("DROP ROLE IF EXISTS app_ro")
