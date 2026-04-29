"""Optional Elasticsearch backend for logs.

Activated when `LOGS_BACKEND=elastic` (handled by the coordinator); when
Elasticsearch is unreachable or not configured, returns an empty list rather
than raising — the bundle should degrade gracefully.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import httpx

from ..schemas import IncidentSummary, LogLine
from ..settings import settings


async def collect_logs(client: httpx.AsyncClient, incident: IncidentSummary) -> list[LogLine]:
    """Pull last N minutes of `service:<svc>` from `logs-*` index."""
    es_url = os.environ.get("ELASTIC_URL", "http://elasticsearch:9200")
    es_index = os.environ.get("ELASTIC_INDEX", "logs-*")

    end = datetime.now(timezone.utc)
    start = end - timedelta(minutes=settings.loki_query_lookback_minutes)

    body = {
        "size": settings.loki_max_lines,
        "sort": [{"@timestamp": "desc"}],
        "query": {
            "bool": {
                "filter": [
                    {"range": {"@timestamp": {"gte": start.isoformat(), "lte": end.isoformat()}}},
                    {"term": {"service": incident.service}},
                ],
            },
        },
    }

    r = await client.post(f"{es_url}/{es_index}/_search", json=body)
    r.raise_for_status()
    payload = r.json()

    lines: list[LogLine] = []
    for hit in payload.get("hits", {}).get("hits", []):
        src = hit.get("_source", {})
        ts_str = src.get("@timestamp")
        try:
            ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
        except Exception:
            ts = datetime.now(timezone.utc)
        lines.append(
            LogLine(
                timestamp=ts,
                level=str(src.get("level", "")).lower() or None,
                service=src.get("service") or incident.service,
                line=src.get("message") or src.get("event") or str(src),
            ),
        )
    return lines
