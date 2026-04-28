from __future__ import annotations

import asyncio
import os
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from prometheus_client import Gauge, Histogram
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from _shared.common import (
    ChaosState,
    PrometheusMiddleware,
    configure_logging,
    db_pool_size,
    db_pool_used,
    install_chaos_routes,
    install_default_routes,
    maybe_chaos_inject,
)

SERVICE = "inventory-service"
log = configure_logging(SERVICE)
chaos = ChaosState()

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql+asyncpg://incident:incident@postgres:5432/incident_db"
)
POOL_SIZE = int(os.environ.get("DB_POOL_SIZE", "5"))

engine = create_async_engine(
    DATABASE_URL,
    pool_size=POOL_SIZE,
    max_overflow=0,
    pool_pre_ping=True,
)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

stock_level = Gauge("stock_level", "Current stock per SKU", ["sku"])
db_query_duration_seconds = Histogram(
    "db_query_duration_seconds",
    "Duration of inventory DB queries",
    ["op"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5),
)

# Hold-on-to-pool tasks for chaos: db-hog
_hog_tasks: list[asyncio.Task] = []


async def _refresh_stock_metrics() -> None:
    """Refresh stock_level gauge from DB. Called by /reserve and on startup."""
    async with SessionLocal() as session:
        rows = (await session.execute(text("SELECT sku, quantity FROM demo_inventory.stock"))).all()
        for sku, qty in rows:
            stock_level.labels(sku=sku).set(float(qty))


@asynccontextmanager
async def lifespan(app: FastAPI):
    db_pool_size.labels(service=SERVICE).set(POOL_SIZE)
    log.info("inventory.startup", pool_size=POOL_SIZE)
    try:
        await _refresh_stock_metrics()
    except Exception as exc:  # noqa: BLE001 — service must come up even if DB warmup fails
        log.warning("inventory.startup_metric_refresh_failed", error=str(exc))
    yield
    for t in _hog_tasks:
        t.cancel()
    await engine.dispose()
    log.info("inventory.shutdown")


app = FastAPI(title="inventory-service", lifespan=lifespan)
app.add_middleware(PrometheusMiddleware, service=SERVICE)
install_default_routes(app, SERVICE)
install_chaos_routes(app, chaos, log)


@app.post("/reserve")
async def reserve(sku: str = "SKU-A", quantity: int = 1) -> dict:
    await maybe_chaos_inject(chaos)

    if chaos.db_hog and not _hog_tasks:
        # Spawn POOL_SIZE tasks each holding a connection open for 60s.
        async def _hog() -> None:
            try:
                async with SessionLocal() as session:
                    await session.execute(text("SELECT pg_sleep(60)"))
            except Exception:
                pass

        for _ in range(POOL_SIZE):
            _hog_tasks.append(asyncio.create_task(_hog()))

    start = time.perf_counter()
    try:
        async with SessionLocal() as session:
            db_pool_used.labels(service=SERVICE).set(float(engine.pool.checkedout()))
            row = (
                await session.execute(
                    text(
                        """
                        UPDATE demo_inventory.stock
                        SET quantity = quantity - :q, updated_at = NOW()
                        WHERE sku = :sku AND quantity >= :q
                        RETURNING quantity
                        """
                    ),
                    {"sku": sku, "q": quantity},
                )
            ).first()
            await session.commit()
            if not row:
                raise HTTPException(status_code=409, detail=f"insufficient stock for {sku}")
            stock_level.labels(sku=sku).set(float(row[0]))
            log.info("inventory.reserved", sku=sku, quantity=quantity, remaining=row[0])
            return {"sku": sku, "reserved": quantity, "remaining": int(row[0])}
    finally:
        db_query_duration_seconds.labels(op="reserve").observe(time.perf_counter() - start)
