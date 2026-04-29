"""Raw-SQL repository helpers. We skip ORM mapping to stay close to the explicit DDL
(including partitioned tables, where SQLAlchemy's ORM gets awkward).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .schemas.alert import NormalizedAlert

INSERT_INCIDENT_SQL = text(
    """
    INSERT INTO incidents (
        fingerprint, source, service, environment, severity, status,
        summary, description, starts_at, ends_at,
        labels, annotations, source_url, dashboard_url, raw_payload
    ) VALUES (
        :fingerprint, :source, :service, :environment, :severity, :status,
        :summary, :description, :starts_at, :ends_at,
        CAST(:labels AS jsonb), CAST(:annotations AS jsonb),
        :source_url, :dashboard_url, CAST(:raw_payload AS jsonb)
    )
    ON CONFLICT (fingerprint, received_at) DO NOTHING
    RETURNING id
    """
)


INSERT_OUTBOX_SQL = text(
    """
    INSERT INTO outbox (incident_id, payload)
    VALUES (:incident_id, CAST(:payload AS jsonb))
    RETURNING id
    """
)


INSERT_AUDIT_SQL = text(
    """
    INSERT INTO audit_log (event_type, incident_id, actor, payload)
    VALUES (:event_type, :incident_id, :actor, CAST(:payload AS jsonb))
    """
)


async def insert_incident(session: AsyncSession, alert: NormalizedAlert) -> int | None:
    """Insert an incident; return its id, or None if a duplicate (fingerprint hit)."""
    import json

    result = await session.execute(
        INSERT_INCIDENT_SQL,
        {
            "fingerprint": alert.fingerprint,
            "source": alert.source,
            "service": alert.service,
            "environment": alert.environment,
            "severity": alert.severity,
            "status": alert.status,
            "summary": alert.summary,
            "description": alert.description,
            "starts_at": alert.starts_at,
            "ends_at": alert.ends_at,
            "labels": json.dumps(alert.labels),
            "annotations": json.dumps(alert.annotations),
            "source_url": alert.source_url,
            "dashboard_url": alert.dashboard_url,
            "raw_payload": json.dumps(alert.raw_payload, default=str),
        },
    )
    row = result.first()
    return int(row[0]) if row else None


async def enqueue_outbox(session: AsyncSession, incident_id: int, payload: dict[str, Any]) -> int:
    import json

    result = await session.execute(
        INSERT_OUTBOX_SQL,
        {"incident_id": incident_id, "payload": json.dumps(payload)},
    )
    return int(result.scalar_one())


async def record_audit(
    session: AsyncSession,
    *,
    event_type: str,
    incident_id: int | None,
    actor: str,
    payload: dict[str, Any] | None = None,
) -> None:
    import json

    await session.execute(
        INSERT_AUDIT_SQL,
        {
            "event_type": event_type,
            "incident_id": incident_id,
            "actor": actor,
            "payload": json.dumps(payload or {}),
        },
    )


FETCH_INCIDENT_SQL = text(
    """
    SELECT id, fingerprint, source, service, environment, severity, status,
           summary, description, starts_at, ends_at,
           labels, annotations, source_url, dashboard_url,
           received_at, processed_at
    FROM incidents
    WHERE id = :id
    ORDER BY received_at DESC
    LIMIT 1
    """
)


async def get_incident(session: AsyncSession, incident_id: int) -> dict[str, Any] | None:
    result = await session.execute(FETCH_INCIDENT_SQL, {"id": incident_id})
    row = result.mappings().first()
    return dict(row) if row else None
