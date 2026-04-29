"""Shared bits for demo microservices: structured logging, /healthz, /metrics,
chaos flags, Prometheus middleware, default HTTP request/duration metrics.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from collections.abc import Awaitable, Callable

import structlog
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from starlette.middleware.base import BaseHTTPMiddleware


def configure_logging(service: str) -> structlog.stdlib.BoundLogger:
    level = getattr(logging, os.environ.get("LOG_LEVEL", "INFO").upper(), logging.INFO)
    logging.basicConfig(level=level, stream=sys.stdout, format="%(message)s")
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )
    return structlog.get_logger().bind(service=service)


# --- Standard HTTP metrics (every demo service exports these) ---
http_requests_total = Counter(
    "http_requests_total",
    "Total HTTP requests",
    ["service", "method", "path", "status"],
)
http_request_duration_seconds = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency",
    ["service", "method", "path"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
db_pool_used = Gauge("db_pool_used", "DB pool connections in use", ["service"])
db_pool_size = Gauge("db_pool_size", "DB pool capacity", ["service"])


class PrometheusMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: FastAPI, service: str) -> None:
        super().__init__(app)
        self.service = service

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        start = time.perf_counter()
        response = await call_next(request)
        path = request.scope.get("route").path if request.scope.get("route") else request.url.path  # type: ignore[union-attr]
        duration = time.perf_counter() - start
        http_requests_total.labels(
            service=self.service, method=request.method, path=path, status=str(response.status_code)
        ).inc()
        http_request_duration_seconds.labels(service=self.service, method=request.method, path=path).observe(
            duration
        )
        return response


# --- Chaos flags: in-memory, mutated by /_chaos/* endpoints ---
class ChaosState:
    """Per-service mutable flags, controlled by chaos-controller via /_chaos/* endpoints."""

    def __init__(self) -> None:
        self.high_latency: bool = False
        self.error_rate: float = 0.0  # 0..1, fraction of requests to fail with 500
        self.cpu_spike: bool = False
        self.db_hog: bool = False
        self.oom: bool = False
        self.down: bool = False
        self._cpu_task: asyncio.Task | None = None

    def reset(self) -> None:
        self.high_latency = False
        self.error_rate = 0.0
        self.cpu_spike = False
        self.db_hog = False
        self.oom = False
        if self._cpu_task and not self._cpu_task.done():
            self._cpu_task.cancel()
            self._cpu_task = None

    def snapshot(self) -> dict[str, object]:
        return {
            "high_latency": self.high_latency,
            "error_rate": self.error_rate,
            "cpu_spike": self.cpu_spike,
            "db_hog": self.db_hog,
            "oom": self.oom,
            "down": self.down,
        }


def install_chaos_routes(app: FastAPI, state: ChaosState, log: structlog.stdlib.BoundLogger) -> None:
    """Mount /_chaos/* admin endpoints used by chaos-controller."""

    @app.get("/_chaos")
    async def chaos_status() -> dict:
        return state.snapshot()

    @app.post("/_chaos/reset")
    async def chaos_reset() -> dict:
        state.reset()
        log.info("chaos.reset")
        return state.snapshot()

    @app.post("/_chaos/high-latency/{enabled}")
    async def chaos_latency(enabled: int) -> dict:
        state.high_latency = bool(enabled)
        log.info("chaos.high_latency", enabled=state.high_latency)
        return state.snapshot()

    @app.post("/_chaos/error-rate/{rate}")
    async def chaos_error_rate(rate: float) -> dict:
        if not 0.0 <= rate <= 1.0:
            raise HTTPException(status_code=400, detail="rate must be 0..1")
        state.error_rate = rate
        log.info("chaos.error_rate", rate=rate)
        return state.snapshot()

    @app.post("/_chaos/cpu-spike/{enabled}")
    async def chaos_cpu(enabled: int) -> dict:
        if enabled and not state.cpu_spike:
            state.cpu_spike = True

            async def _busy_loop() -> None:
                while state.cpu_spike:
                    # Burn CPU but yield occasionally so /metrics stays responsive.
                    end = time.perf_counter() + 0.1
                    while time.perf_counter() < end:
                        pow(12345, 6789, 99991)
                    await asyncio.sleep(0)

            state._cpu_task = asyncio.create_task(_busy_loop())
        elif not enabled:
            state.cpu_spike = False
        log.info("chaos.cpu_spike", enabled=state.cpu_spike)
        return state.snapshot()

    @app.post("/_chaos/db-hog/{enabled}")
    async def chaos_db_hog(enabled: int) -> dict:
        state.db_hog = bool(enabled)
        log.info("chaos.db_hog", enabled=state.db_hog)
        return state.snapshot()

    @app.post("/_chaos/oom/{enabled}")
    async def chaos_oom(enabled: int) -> dict:
        # Allocate ~512MB chunk (best-effort; container memory limit will OOM-kill).
        if enabled and not state.oom:
            state.oom = True
            try:
                state._oom_blob = bytearray(512 * 1024 * 1024)  # type: ignore[attr-defined]
            except MemoryError:
                pass
        elif not enabled:
            state.oom = False
            if hasattr(state, "_oom_blob"):
                del state._oom_blob  # type: ignore[attr-defined]
        log.info("chaos.oom", enabled=state.oom)
        return state.snapshot()

    @app.post("/_chaos/exit")
    async def chaos_exit() -> dict:
        log.warning("chaos.exit_requested")

        # Schedule exit after returning the response.
        async def _exit() -> None:
            await asyncio.sleep(0.5)
            os._exit(137)

        asyncio.create_task(_exit())
        return {"exiting": True}


async def maybe_chaos_inject(state: ChaosState) -> None:
    """Call from a request handler to inject the active chaos effect (latency, 500)."""
    import random

    if state.high_latency:
        await asyncio.sleep(3.0 + random.random() * 2.0)
    if state.error_rate > 0 and random.random() < state.error_rate:
        raise HTTPException(status_code=500, detail="chaos: simulated server error")


def install_default_routes(app: FastAPI, service: str) -> None:
    @app.get("/healthz", response_class=PlainTextResponse, include_in_schema=False)
    async def healthz() -> str:
        return "ok"

    @app.get("/metrics", include_in_schema=False)
    async def metrics() -> Response:
        return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
