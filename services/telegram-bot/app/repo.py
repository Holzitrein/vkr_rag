"""SELECT helpers for SRE-facing /history and /incident commands."""

from __future__ import annotations

import json

from .db import get_pool

HISTORY_SQL = """
SELECT
    i.id, i.service, i.severity, i.status, i.summary, i.starts_at,
    r.id AS report_id, r.llm_failed, r.created_at AS report_created_at
FROM incidents i
LEFT JOIN LATERAL (
    SELECT id, llm_failed, created_at
    FROM reports
    WHERE incident_id = i.id
    ORDER BY created_at DESC
    LIMIT 1
) r ON true
ORDER BY i.id DESC
LIMIT $1
"""

INCIDENT_SQL = """
SELECT
    id, fingerprint, source, service, environment, severity, status,
    summary, description, starts_at, ends_at,
    COALESCE(labels::text, '{}') AS labels_json,
    COALESCE(annotations::text, '{}') AS annotations_json,
    received_at
FROM incidents
WHERE id = $1
"""

LATEST_REPORT_SQL = """
SELECT id, report::text AS report_json, llm_model, llm_failed, created_at, latency_ms
FROM reports
WHERE incident_id = $1
ORDER BY created_at DESC
LIMIT 1
"""


async def list_recent_incidents(limit: int = 10) -> list[dict]:
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(HISTORY_SQL, limit)
    return [dict(r) for r in rows]


async def get_incident(incident_id: int) -> dict | None:
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(INCIDENT_SQL, incident_id)
    if row is None:
        return None
    out = dict(row)
    out["labels"] = json.loads(out.pop("labels_json")) or {}
    out["annotations"] = json.loads(out.pop("annotations_json")) or {}
    return out


async def get_latest_report(incident_id: int) -> dict | None:
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(LATEST_REPORT_SQL, incident_id)
    if row is None:
        return None
    out = dict(row)
    out["report"] = json.loads(out.pop("report_json"))
    return out
