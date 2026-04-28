from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import PlainTextResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from .api import grafana, incidents, zabbix
from .observability import PrometheusMiddleware, configure_logging, log
from .outbox import outbox_worker_loop


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    log.info("ingest.startup")

    stop_event = asyncio.Event()
    worker = asyncio.create_task(outbox_worker_loop(stop_event), name="outbox-worker")

    try:
        yield
    finally:
        log.info("ingest.shutdown")
        stop_event.set()
        try:
            await asyncio.wait_for(worker, timeout=5.0)
        except asyncio.TimeoutError:
            worker.cancel()


app = FastAPI(title="Webhook Ingest", version="0.1.0", lifespan=lifespan)
app.add_middleware(PrometheusMiddleware)
app.include_router(grafana.router)
app.include_router(zabbix.router)
app.include_router(incidents.router)


@app.get("/healthz", response_class=PlainTextResponse)
async def healthz() -> str:
    return "ok"


@app.get("/metrics")
async def metrics() -> Response:
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
