"""Read the incident row from Postgres and project it into the bundle."""

from __future__ import annotations

import json

from .db import get_pool
from .schemas import IncidentSummary

LOAD_SQL = """
SELECT
    id, fingerprint, source, service, environment, severity, status,
    summary, description, starts_at, ends_at,
    COALESCE(labels::text, '{}') AS labels_json,
    COALESCE(annotations::text, '{}') AS annotations_json,
    received_at
FROM incidents
WHERE id = $1
LIMIT 1
"""


async def load_incident(incident_id: int) -> IncidentSummary:
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(LOAD_SQL, incident_id)
    if row is None:
        raise LookupError(f"incident {incident_id} not found")
    return IncidentSummary(
        id=row["id"],
        fingerprint=row["fingerprint"],
        source=row["source"],
        service=row["service"],
        environment=row["environment"],
        severity=row["severity"],
        status=row["status"],
        summary=row["summary"],
        description=row["description"],
        starts_at=row["starts_at"],
        ends_at=row["ends_at"],
        labels=json.loads(row["labels_json"]) or {},
        annotations=json.loads(row["annotations_json"]) or {},
    )
