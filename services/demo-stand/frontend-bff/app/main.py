from __future__ import annotations

import os
import random

import httpx
from fastapi import FastAPI, HTTPException

from _shared.common import (
    ChaosState,
    PrometheusMiddleware,
    configure_logging,
    install_chaos_routes,
    install_default_routes,
    maybe_chaos_inject,
)

SERVICE = "frontend-bff"
log = configure_logging(SERVICE)
chaos = ChaosState()

ORDER_URL = os.environ.get("ORDER_URL", "http://order-service:8000")
INVENTORY_URL = os.environ.get("INVENTORY_URL", "http://inventory-service:8000")
SKUS = ["SKU-A", "SKU-B", "SKU-C", "SKU-D"]

app = FastAPI(title="frontend-bff")
app.add_middleware(PrometheusMiddleware, service=SERVICE)
install_default_routes(app, SERVICE)
install_chaos_routes(app, chaos, log)


@app.post("/checkout")
@app.get("/checkout")
async def checkout() -> dict:
    """Single-shot checkout: pick random SKU, reserve, then create an order.

    GET is allowed too so curl/load-gen can hit it without -X POST.
    """
    await maybe_chaos_inject(chaos)
    sku = random.choice(SKUS)
    amount = round(50 + random.random() * 200, 2)

    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            r = await client.post(f"{INVENTORY_URL}/reserve", params={"sku": sku, "quantity": 1})
            r.raise_for_status()
        except httpx.HTTPStatusError as exc:
            log.warning("checkout.inventory_failed", status=exc.response.status_code, sku=sku)
            raise HTTPException(status_code=exc.response.status_code, detail="inventory failed") from exc
        except httpx.HTTPError as exc:
            raise HTTPException(status_code=503, detail=f"inventory unreachable: {exc}") from exc

        try:
            r = await client.post(f"{ORDER_URL}/orders", params={"sku": sku, "amount": amount})
            r.raise_for_status()
            return {"sku": sku, "amount": amount, **r.json()}
        except httpx.HTTPStatusError as exc:
            raise HTTPException(status_code=exc.response.status_code, detail="order failed") from exc
        except httpx.HTTPError as exc:
            raise HTTPException(status_code=503, detail=f"order unreachable: {exc}") from exc
