from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException

from _shared.common import (
    ChaosState,
    PrometheusMiddleware,
    configure_logging,
    install_chaos_routes,
    install_default_routes,
)

SERVICE = "chaos-controller"
log = configure_logging(SERVICE)
chaos = ChaosState()  # not used, but install_chaos_routes wants a state

PAYMENT = os.environ.get("PAYMENT_URL", "http://payment-service:8000")
ORDER = os.environ.get("ORDER_URL", "http://order-service:8000")
INVENTORY = os.environ.get("INVENTORY_URL", "http://inventory-service:8000")
FRONTEND = os.environ.get("FRONTEND_URL", "http://frontend-bff:8000")
LOAD_RPS = float(os.environ.get("DEMO_LOAD_RPS", "10"))


# Each scenario is a list of (target_url, chaos_path) calls executed sequentially.
SCENARIOS: dict[str, list[tuple[str, str]]] = {
    "payment-high-latency": [(PAYMENT, "/_chaos/high-latency/1")],
    "payment-5xx":          [(PAYMENT, "/_chaos/error-rate/0.5")],
    "payment-down":         [(PAYMENT, "/_chaos/exit")],
    "order-cpu-spike":      [(ORDER, "/_chaos/cpu-spike/1")],
    "db-pool-exhausted":    [(INVENTORY, "/_chaos/db-hog/1")],
    "inventory-oom":        [(INVENTORY, "/_chaos/oom/1")],
    "cascading-failures": [
        (PAYMENT, "/_chaos/error-rate/0.7"),
        (PAYMENT, "/_chaos/high-latency/1"),
        (INVENTORY, "/_chaos/db-hog/1"),
    ],
}


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("chaos.startup", load_rps=LOAD_RPS)
    stop = asyncio.Event()
    task = asyncio.create_task(_load_generator(stop), name="load-gen")
    yield
    stop.set()
    task.cancel()
    log.info("chaos.shutdown")


async def _load_generator(stop: asyncio.Event) -> None:
    """Continuously call frontend-bff/checkout at LOAD_RPS to keep metrics alive."""
    interval = 1.0 / max(LOAD_RPS, 0.1)
    async with httpx.AsyncClient(timeout=10.0) as client:
        while not stop.is_set():
            try:
                await client.get(f"{FRONTEND}/checkout")
            except Exception:
                pass  # noqa: S110 — load generator should never crash on user-induced chaos
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except asyncio.TimeoutError:
                continue


app = FastAPI(title="chaos-controller", lifespan=lifespan)
app.add_middleware(PrometheusMiddleware, service=SERVICE)
install_default_routes(app, SERVICE)
install_chaos_routes(app, chaos, log)


@app.get("/scenarios")
async def list_scenarios() -> dict:
    return {"scenarios": sorted(SCENARIOS.keys())}


@app.post("/trigger/{scenario}")
async def trigger(scenario: str) -> dict:
    if scenario not in SCENARIOS:
        raise HTTPException(status_code=404, detail=f"unknown scenario: {scenario}")
    log.info("chaos.trigger", scenario=scenario)
    results: list[dict] = []
    async with httpx.AsyncClient(timeout=10.0) as client:
        for target, path in SCENARIOS[scenario]:
            try:
                r = await client.post(f"{target}{path}")
                results.append({"target": target, "path": path, "status": r.status_code})
            except httpx.HTTPError as exc:
                # payment-down's exit endpoint will likely not respond cleanly — that's fine.
                results.append({"target": target, "path": path, "status": "error", "detail": str(exc)})
    return {"scenario": scenario, "results": results}


@app.post("/recover")
async def recover() -> dict:
    """Reset chaos flags on every downstream service."""
    log.info("chaos.recover")
    targets = [PAYMENT, ORDER, INVENTORY, FRONTEND]
    results: list[dict] = []
    async with httpx.AsyncClient(timeout=5.0) as client:
        for target in targets:
            try:
                r = await client.post(f"{target}/_chaos/reset")
                results.append({"target": target, "status": r.status_code})
            except httpx.HTTPError as exc:
                results.append({"target": target, "status": "error", "detail": str(exc)})
    return {"recovered": True, "results": results}
