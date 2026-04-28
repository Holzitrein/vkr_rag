from __future__ import annotations

import asyncio
import random
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from prometheus_client import Counter, Histogram

from _shared.common import (
    ChaosState,
    PrometheusMiddleware,
    configure_logging,
    install_chaos_routes,
    install_default_routes,
    maybe_chaos_inject,
)

SERVICE = "payment-service"
log = configure_logging(SERVICE)
chaos = ChaosState()

# --- business metrics ---
payments_total = Counter("payments_total", "Total payment attempts", ["status"])
payment_latency_seconds = Histogram(
    "payment_latency_seconds",
    "End-to-end payment processing latency",
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
payment_errors_total = Counter("payment_errors_total", "Failed payments", ["reason"])


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("payment.startup")
    yield
    log.info("payment.shutdown")


app = FastAPI(title="payment-service", lifespan=lifespan)
app.add_middleware(PrometheusMiddleware, service=SERVICE)
install_default_routes(app, SERVICE)
install_chaos_routes(app, chaos, log)


async def _emulate_bank_call() -> None:
    """Pretend to talk to an external bank gateway. Naturally slow (50-150ms)."""
    await asyncio.sleep(0.05 + random.random() * 0.1)


@app.post("/pay")
async def pay(amount: float = 100.0, order_id: str = "unknown") -> dict:
    start = time.perf_counter()
    try:
        await maybe_chaos_inject(chaos)
        await _emulate_bank_call()
        # Random small natural error rate to keep dashboards interesting
        if random.random() < 0.01:
            payment_errors_total.labels(reason="bank_declined").inc()
            payments_total.labels(status="declined").inc()
            raise HTTPException(status_code=402, detail="bank declined")
        payments_total.labels(status="ok").inc()
        return {"status": "ok", "order_id": order_id, "amount": amount}
    except HTTPException as exc:
        if exc.status_code >= 500:
            payment_errors_total.labels(reason=f"http_{exc.status_code}").inc()
            payments_total.labels(status="failed").inc()
        raise
    finally:
        payment_latency_seconds.observe(time.perf_counter() - start)
