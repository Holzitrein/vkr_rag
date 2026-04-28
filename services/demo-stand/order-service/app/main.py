from __future__ import annotations

import os
import uuid

import httpx
from fastapi import FastAPI, HTTPException
from prometheus_client import Counter

from _shared.common import (
    ChaosState,
    PrometheusMiddleware,
    configure_logging,
    install_chaos_routes,
    install_default_routes,
    maybe_chaos_inject,
)

SERVICE = "order-service"
log = configure_logging(SERVICE)
chaos = ChaosState()

PAYMENT_URL = os.environ.get("PAYMENT_URL", "http://payment-service:8000")

orders_created_total = Counter("orders_created_total", "Successfully created orders")
orders_failed_total = Counter("orders_failed_total", "Failed order attempts", ["reason"])

app = FastAPI(title="order-service")
app.add_middleware(PrometheusMiddleware, service=SERVICE)
install_default_routes(app, SERVICE)
install_chaos_routes(app, chaos, log)


@app.post("/orders")
async def create_order(sku: str = "SKU-A", amount: float = 100.0) -> dict:
    await maybe_chaos_inject(chaos)
    order_id = uuid.uuid4().hex[:12]
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.post(f"{PAYMENT_URL}/pay", params={"amount": amount, "order_id": order_id})
            r.raise_for_status()
    except httpx.HTTPStatusError as exc:
        orders_failed_total.labels(reason=f"payment_{exc.response.status_code}").inc()
        log.warning("order.payment_failed", order_id=order_id, status=exc.response.status_code)
        raise HTTPException(status_code=502, detail="payment failed") from exc
    except httpx.HTTPError as exc:
        orders_failed_total.labels(reason="payment_unreachable").inc()
        log.warning("order.payment_unreachable", order_id=order_id, error=str(exc))
        raise HTTPException(status_code=503, detail="payment unreachable") from exc

    orders_created_total.inc()
    log.info("order.created", order_id=order_id, sku=sku, amount=amount)
    return {"order_id": order_id, "sku": sku, "amount": amount, "status": "ok"}
