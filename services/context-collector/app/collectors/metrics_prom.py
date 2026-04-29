"""Pull a small bundle of Prometheus time-series for the affected service.

The set of queries is hand-tuned for the demo stack — we want to give the LLM
a "scorecard" view: RPS, 5xx ratio, p95 latency, plus a couple of optional
service-specific metrics (DB pool, payment errors).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx

from ..schemas import IncidentSummary, MetricSeries
from ..settings import settings


def _queries_for(service: str) -> list[tuple[str, str]]:
    """Returns (metric_name, promql) pairs scoped to the incident service."""
    base = [
        (
            "rps",
            f'sum by (service) (rate(http_requests_total{{service="{service}"}}[2m]))',
        ),
        (
            "error_ratio_5xx",
            f'sum by (service) (rate(http_requests_total{{service="{service}",status=~"5.."}}[2m]))'
            f' / clamp_min(sum by (service) (rate(http_requests_total{{service="{service}"}}[2m])), 0.001)',
        ),
        (
            "latency_p95",
            "histogram_quantile(0.95, sum by (le) ("
            f'rate(http_request_duration_seconds_bucket{{service="{service}"}}[2m])))',
        ),
        ("up", f'up{{service="{service}"}}'),
    ]
    # Service-specific add-ons.
    if "inventory" in service:
        base.append(("db_pool_in_use", f'db_pool_in_use{{service="{service}"}}'))
        base.append(("db_pool_size", f'db_pool_size{{service="{service}"}}'))
    if "payment" in service:
        base.append(
            (
                "payment_errors_per_min",
                f'sum by (reason) (rate(payment_errors_total{{service="{service}"}}[2m])) * 60',
            ),
        )
    return base


async def _query_range(client: httpx.AsyncClient, query: str, start: datetime, end: datetime) -> dict:
    params = {
        "query": query,
        "start": str(start.timestamp()),
        "end": str(end.timestamp()),
        "step": str(settings.prometheus_step_seconds),
    }
    r = await client.get(f"{settings.prometheus_url}/api/v1/query_range", params=params)
    r.raise_for_status()
    return r.json()


async def collect_metrics(client: httpx.AsyncClient, incident: IncidentSummary) -> list[MetricSeries]:
    end = datetime.now(timezone.utc)
    start = end - timedelta(minutes=settings.prometheus_lookback_minutes)
    out: list[MetricSeries] = []
    for name, promql in _queries_for(incident.service):
        try:
            data = await _query_range(client, promql, start, end)
        except httpx.HTTPError:
            # Soft-fail per metric — coordinator records the source-level error.
            continue
        for series in data.get("data", {}).get("result", []):
            labels = series.get("metric", {})
            points = [(float(t), float(v)) for t, v in series.get("values", [])]
            if not points:
                continue
            out.append(MetricSeries(metric=name, labels=labels, points=points))
    return out
