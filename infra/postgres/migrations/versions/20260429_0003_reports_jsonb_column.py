"""reshape `reports`: collapse summary+hypotheses+recommended_actions+overall_confidence
into a single `report` JSONB column matching what services/llm/app/persistence.py
actually writes (and services/telegram-bot/app/repo.py reads).

The original DDL in 0001 split the IncidentReport across typed columns, but during
implementation of stages 8-9 the services converged on storing the full report as
one JSONB blob (matches the JSON Schema contract verbatim, simpler audit, single
source of truth for n8n's IF condition). This migration realigns the schema with
the code without touching any other tables.

We backfill `report` from the legacy columns first (no-op on a fresh install,
useful if anyone runs this against a populated DB) and drop the now-redundant
columns. Telemetry columns (llm_model, prompt_version, *_tokens, latency_ms,
llm_failed) stay — those are useful as first-class typed columns for dashboards.

Revision ID: 0003
Revises: 0002
Create Date: 2026-04-29
"""
from __future__ import annotations

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE reports
        ADD COLUMN IF NOT EXISTS report JSONB NOT NULL DEFAULT '{}'::jsonb
        """
    )

    # Backfill any existing rows from the legacy split columns into the new blob.
    # This is a defensive no-op for a fresh demo install (table is empty), but
    # makes the migration replay-safe on a developer's seeded environment.
    op.execute(
        """
        UPDATE reports
        SET report = jsonb_build_object(
            'summary',             COALESCE(summary, ''),
            'severity_assessment', 'sev2',
            'hypotheses',          COALESCE(hypotheses, '[]'::jsonb),
            'recommended_actions', COALESCE(recommended_actions, '[]'::jsonb),
            'blast_radius',        jsonb_build_object('affected_services', '[]'::jsonb, 'user_impact', ''),
            'overall_confidence',  COALESCE(overall_confidence, 0)::float,
            'llm_failed',          COALESCE(llm_failed, false)
        )
        WHERE report = '{}'::jsonb
        """
    )

    # Drop the legacy columns. Telemetry stays.
    for col in ("summary", "hypotheses", "recommended_actions", "overall_confidence"):
        op.execute(f"ALTER TABLE reports DROP COLUMN IF EXISTS {col}")


def downgrade() -> None:
    op.execute("ALTER TABLE reports ADD COLUMN IF NOT EXISTS summary TEXT")
    op.execute("ALTER TABLE reports ADD COLUMN IF NOT EXISTS hypotheses JSONB")
    op.execute("ALTER TABLE reports ADD COLUMN IF NOT EXISTS recommended_actions JSONB")
    op.execute("ALTER TABLE reports ADD COLUMN IF NOT EXISTS overall_confidence NUMERIC(3,2)")

    # Best-effort restoration from the JSONB blob.
    op.execute(
        """
        UPDATE reports
        SET summary             = report->>'summary',
            hypotheses          = COALESCE(report->'hypotheses', '[]'::jsonb),
            recommended_actions = COALESCE(report->'recommended_actions', '[]'::jsonb),
            overall_confidence  = COALESCE((report->>'overall_confidence')::numeric, 0)
        """
    )
    op.execute("ALTER TABLE reports DROP COLUMN IF EXISTS report")
