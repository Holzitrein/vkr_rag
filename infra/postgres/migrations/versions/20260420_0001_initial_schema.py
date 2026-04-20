"""initial schema: incidents (partitioned), reports, runbooks + chunks (pgvector HNSW), outbox, audit_log

Revision ID: 0001
Revises:
Create Date: 2026-04-20
"""
from __future__ import annotations

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Extensions are created by init.sql, but make it idempotent for fresh test DBs.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    # --- incidents (range-partitioned by received_at, monthly) ---
    op.execute(
        """
        CREATE TABLE incidents (
            id              BIGSERIAL,
            fingerprint     TEXT NOT NULL,
            source          TEXT NOT NULL,
            service         TEXT NOT NULL,
            environment     TEXT NOT NULL,
            severity        TEXT NOT NULL,
            status          TEXT NOT NULL,
            summary         TEXT NOT NULL,
            description     TEXT,
            starts_at       TIMESTAMPTZ NOT NULL,
            ends_at         TIMESTAMPTZ,
            labels          JSONB NOT NULL DEFAULT '{}'::jsonb,
            annotations     JSONB NOT NULL DEFAULT '{}'::jsonb,
            source_url      TEXT,
            dashboard_url   TEXT,
            raw_payload     JSONB NOT NULL,
            received_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            processed_at    TIMESTAMPTZ,
            PRIMARY KEY (id, received_at),
            UNIQUE (fingerprint, received_at)
        ) PARTITION BY RANGE (received_at)
        """
    )
    # 12 monthly partitions starting at the previous month + default catch-all.
    op.execute(
        """
        DO $$
        DECLARE
            start_month DATE := date_trunc('month', NOW() - INTERVAL '1 month')::DATE;
            i INT;
            p_start DATE;
            p_end DATE;
            p_name TEXT;
        BEGIN
            FOR i IN 0..11 LOOP
                p_start := (start_month + (i || ' month')::INTERVAL)::DATE;
                p_end := (p_start + INTERVAL '1 month')::DATE;
                p_name := 'incidents_' || to_char(p_start, 'YYYY_MM');
                EXECUTE format(
                    'CREATE TABLE IF NOT EXISTS %I PARTITION OF incidents
                        FOR VALUES FROM (%L) TO (%L)',
                    p_name, p_start, p_end
                );
            END LOOP;
        END$$;
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS incidents_default
            PARTITION OF incidents DEFAULT
        """
    )
    op.execute("CREATE INDEX idx_incidents_service_time ON incidents (service, received_at DESC)")
    op.execute("CREATE INDEX idx_incidents_status ON incidents (status, severity)")
    op.execute("CREATE INDEX idx_incidents_fingerprint ON incidents (fingerprint)")

    # --- reports ---
    op.execute(
        """
        CREATE TABLE reports (
            id                  BIGSERIAL PRIMARY KEY,
            incident_id         BIGINT NOT NULL,
            summary             TEXT NOT NULL,
            hypotheses          JSONB NOT NULL,
            recommended_actions JSONB NOT NULL DEFAULT '[]'::jsonb,
            overall_confidence  NUMERIC(3,2) NOT NULL,
            llm_model           TEXT NOT NULL,
            prompt_version      TEXT NOT NULL,
            input_tokens        INT,
            output_tokens       INT,
            llm_failed          BOOLEAN NOT NULL DEFAULT FALSE,
            latency_ms          INT,
            created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute("CREATE INDEX idx_reports_incident ON reports (incident_id)")
    op.execute("CREATE INDEX idx_reports_created ON reports (created_at DESC)")

    # --- runbooks + runbook_chunks (RAG) ---
    op.execute(
        """
        CREATE TABLE runbooks (
            id          BIGSERIAL PRIMARY KEY,
            title       TEXT NOT NULL,
            source_path TEXT NOT NULL UNIQUE,
            tags        TEXT[] NOT NULL DEFAULT '{}',
            body        TEXT NOT NULL,
            created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE runbook_chunks (
            id          BIGSERIAL PRIMARY KEY,
            runbook_id  BIGINT NOT NULL REFERENCES runbooks(id) ON DELETE CASCADE,
            chunk_index INT NOT NULL,
            chunk_text  TEXT NOT NULL,
            embedding   vector(1536) NOT NULL,
            UNIQUE (runbook_id, chunk_index)
        )
        """
    )
    op.execute(
        """
        CREATE INDEX idx_runbook_chunks_hnsw
          ON runbook_chunks USING hnsw (embedding vector_cosine_ops)
          WITH (m = 16, ef_construction = 64)
        """
    )

    # --- outbox (transactional outbox pattern for n8n trigger) ---
    op.execute(
        """
        CREATE TABLE outbox (
            id              BIGSERIAL PRIMARY KEY,
            incident_id     BIGINT NOT NULL,
            payload         JSONB NOT NULL,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            processed_at    TIMESTAMPTZ,
            attempts        INT NOT NULL DEFAULT 0,
            last_error      TEXT
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_outbox_pending ON outbox (created_at) "
        "WHERE processed_at IS NULL"
    )

    # --- audit_log (range-partitioned by month, catch-all default) ---
    op.execute(
        """
        CREATE TABLE audit_log (
            id          BIGSERIAL,
            event_type  TEXT NOT NULL,
            incident_id BIGINT,
            actor       TEXT NOT NULL,
            payload     JSONB NOT NULL DEFAULT '{}'::jsonb,
            occurred_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (id, occurred_at)
        ) PARTITION BY RANGE (occurred_at)
        """
    )
    op.execute(
        """
        DO $$
        DECLARE
            start_month DATE := date_trunc('month', NOW() - INTERVAL '1 month')::DATE;
            i INT;
            p_start DATE;
            p_end DATE;
            p_name TEXT;
        BEGIN
            FOR i IN 0..11 LOOP
                p_start := (start_month + (i || ' month')::INTERVAL)::DATE;
                p_end := (p_start + INTERVAL '1 month')::DATE;
                p_name := 'audit_log_' || to_char(p_start, 'YYYY_MM');
                EXECUTE format(
                    'CREATE TABLE IF NOT EXISTS %I PARTITION OF audit_log
                        FOR VALUES FROM (%L) TO (%L)',
                    p_name, p_start, p_end
                );
            END LOOP;
        END$$;
        """
    )
    op.execute(
        "CREATE TABLE IF NOT EXISTS audit_log_default PARTITION OF audit_log DEFAULT"
    )
    op.execute("CREATE INDEX idx_audit_log_incident ON audit_log (incident_id, occurred_at DESC)")

    # --- demo_inventory.stock — used by the inventory demo-service (stage 3) ---
    op.execute(
        """
        CREATE TABLE demo_inventory.stock (
            sku         TEXT PRIMARY KEY,
            quantity    INT NOT NULL DEFAULT 0,
            updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute(
        """
        INSERT INTO demo_inventory.stock (sku, quantity) VALUES
            ('SKU-A', 1000), ('SKU-B', 500), ('SKU-C', 250), ('SKU-D', 100)
        ON CONFLICT (sku) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS demo_inventory.stock")
    op.execute("DROP TABLE IF EXISTS audit_log")
    op.execute("DROP TABLE IF EXISTS outbox")
    op.execute("DROP TABLE IF EXISTS runbook_chunks")
    op.execute("DROP TABLE IF EXISTS runbooks")
    op.execute("DROP TABLE IF EXISTS reports")
    op.execute("DROP TABLE IF EXISTS incidents")
