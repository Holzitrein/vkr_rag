"""Pull recent log lines for the affected service from Loki."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx

from ..schemas import IncidentSummary, LogLine
from ..settings import settings


async def collect_logs(client: httpx.AsyncClient, incident: IncidentSummary) -> list[LogLine]:
    """Query Loki for the last N minutes of logs for `incident.service`.

    LogQL: `{service="<svc>"}`. We accept both JSON-structured (structlog) and
    plain text lines — best-effort extraction of `level` from the parsed JSON.
    """
    end = datetime.now(timezone.utc)
    start = end - timedelta(minutes=settings.loki_query_lookback_minutes)
    params = {
        "query": f'{{service="{incident.service}"}}',
        "start": str(int(start.timestamp() * 1e9)),
        "end": str(int(end.timestamp() * 1e9)),
        "limit": str(settings.loki_max_lines),
        "direction": "backward",
    }
    r = await client.get(f"{settings.loki_url}/loki/api/v1/query_range", params=params)
    r.raise_for_status()
    body = r.json()

    lines: list[LogLine] = []
    for stream in body.get("data", {}).get("result", []):
        labels = stream.get("stream", {})
        for ts_ns, raw_line in stream.get("values", []):
            ts = datetime.fromtimestamp(int(ts_ns) / 1e9, tz=timezone.utc)
            level = labels.get("level")
            # Best-effort parse of structlog-formatted JSON.
            if not level and raw_line.startswith("{"):
                try:
                    import json

                    parsed = json.loads(raw_line)
                    level = parsed.get("level") or parsed.get("levelname")
                except Exception:
                    level = None
            lines.append(
                LogLine(
                    timestamp=ts,
                    level=str(level).lower() if level else None,
                    service=incident.service,
                    line=raw_line,
                ),
            )

    # Return newest-first for "what just happened" emphasis.
    lines.sort(key=lambda x: x.timestamp, reverse=True)
    return lines
