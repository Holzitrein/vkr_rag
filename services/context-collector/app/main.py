from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.responses import PlainTextResponse, Response

from .coordinator import collect_for
from .db import close_pool, get_pool
from .observability import (
    PrometheusMiddleware,
    collect_requests_total,
    configure_logging,
    log,
)
from .schemas import CollectRequest, CollectResponse


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    log.info("context-collector.startup")
    await get_pool()  # warm up
    try:
        yield
    finally:
        await close_pool()
        log.info("context-collector.shutdown")


app = FastAPI(title="context-collector", lifespan=lifespan)
app.add_middleware(PrometheusMiddleware)


@app.get("/healthz", response_class=PlainTextResponse)
async def healthz() -> str:
    return "ok"


@app.get("/metrics")
async def metrics() -> Response:
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/collect", response_model=CollectResponse)
async def collect(req: CollectRequest) -> CollectResponse:
    try:
        bundle = await collect_for(req.incident_id)
    except LookupError as exc:
        collect_requests_total.labels(status="not_found").inc()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        collect_requests_total.labels(status="error").inc()
        log.error("collect.failed", incident_id=req.incident_id, error=str(exc))
        raise HTTPException(status_code=500, detail=f"collector failed: {exc}") from exc

    collect_requests_total.labels(status="ok").inc()
    return CollectResponse(
        bundle=bundle,
        meta={
            "errors": len(bundle.collection_meta.errors),
            "logs_count": len(bundle.logs),
            "metrics_count": len(bundle.metrics),
            "rag_count": len(bundle.rag_chunks),
        },
    )
