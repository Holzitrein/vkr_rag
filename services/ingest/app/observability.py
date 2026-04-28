from __future__ import annotations

import logging
import sys
import time

import structlog
from fastapi import Request, Response
from prometheus_client import Counter, Gauge, Histogram
from starlette.middleware.base import BaseHTTPMiddleware

from .settings import settings


def configure_logging() -> None:
    level = getattr(logging, settings.log_level.upper(), logging.INFO)
    logging.basicConfig(level=level, stream=sys.stdout, format="%(message)s")
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )


log = structlog.get_logger()


# --- Prometheus metrics ---
ingest_requests_total = Counter(
    "ingest_requests_total",
    "Webhook requests received",
    ["source", "status_code"],
)
ingest_duplicates_total = Counter(
    "ingest_duplicates_total",
    "Webhook requests whose fingerprint already existed",
    ["source"],
)
ingest_parse_errors_total = Counter(
    "ingest_parse_errors_total",
    "Webhook bodies that failed to parse",
    ["source"],
)
outbox_pending = Gauge(
    "ingest_outbox_pending",
    "Outbox rows with processed_at IS NULL",
)
outbox_sent_total = Counter(
    "ingest_outbox_sent_total",
    "Outbox rows successfully delivered",
    ["status"],
)
http_request_duration_seconds = Histogram(
    "http_request_duration_seconds",
    "HTTP handler latency",
    ["method", "path", "status"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
)


class PrometheusMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:  # type: ignore[override]
        start = time.perf_counter()
        response = await call_next(request)
        duration = time.perf_counter() - start
        path = request.scope.get("route").path if request.scope.get("route") else request.url.path  # type: ignore[union-attr]
        http_request_duration_seconds.labels(
            method=request.method,
            path=path,
            status=str(response.status_code),
        ).observe(duration)
        return response
