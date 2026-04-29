"""Shared fixtures for the end-to-end suite.

Conventions:
    * The suite assumes the base + demo stacks are already running. If you
      forgot, the wait_for_stack fixture surfaces that within ~10 seconds
      and aborts the session with a hint.
    * Database access goes through asyncpg directly — no SQLAlchemy ORM —
      because we're querying state owned by other services and don't want
      to drag their schema definitions in.
    * All tests are async; pytest-asyncio's "auto" mode (set in
      pyproject.toml) means every async test is automatically wrapped.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator

import asyncpg
import httpx
import pytest

# Hosts use localhost because the e2e suite runs OUTSIDE docker (on the host
# that brought the stack up). Inside-container service-to-service calls use
# docker DNS names, which is the unit tests' / production code's concern.
INGEST_URL = os.environ.get("E2E_INGEST_URL", "http://localhost:8010")
LLM_URL = os.environ.get("E2E_LLM_URL", "http://localhost:8030")
COLLECTOR_URL = os.environ.get("E2E_COLLECTOR_URL", "http://localhost:8020")
TELEGRAM_URL = os.environ.get("E2E_TELEGRAM_URL", "http://localhost:8040")
CHAOS_URL = os.environ.get("E2E_CHAOS_URL", "http://localhost:8090")
DSN = os.environ.get(
    "E2E_DATABASE_URL",
    "postgresql://incident:incident@localhost:5432/incident_db",
)

WAIT_HEALTH_SECONDS = int(os.environ.get("E2E_WAIT_HEALTH_SECONDS", "180"))
PIPELINE_TIMEOUT_SECONDS = int(os.environ.get("E2E_PIPELINE_TIMEOUT_SECONDS", "240"))


@pytest.fixture(scope="session")
def event_loop():
    """Override pytest-asyncio's per-test loop so session-scoped async fixtures work."""
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


async def _wait_one(client: httpx.AsyncClient, name: str, url: str) -> None:
    deadline = asyncio.get_event_loop().time() + WAIT_HEALTH_SECONDS
    last_err: str | None = None
    while asyncio.get_event_loop().time() < deadline:
        try:
            r = await client.get(url, timeout=3.0)
            if r.status_code == 200:
                return
            last_err = f"{r.status_code}"
        except Exception as exc:  # noqa: BLE001
            last_err = str(exc)
        await asyncio.sleep(2)
    raise RuntimeError(
        f"{name} ({url}) did not become healthy in {WAIT_HEALTH_SECONDS}s; "
        f"last_err={last_err}. Did you run `make up && make demo`?"
    )


@pytest.fixture(scope="session")
async def wait_for_stack() -> AsyncIterator[None]:
    """Block the entire session until every service is /healthz green."""
    targets = {
        "ingest": f"{INGEST_URL}/healthz",
        "llm": f"{LLM_URL}/healthz",
        "context-collector": f"{COLLECTOR_URL}/healthz",
        "telegram-bot": f"{TELEGRAM_URL}/healthz",
        "chaos-controller": f"{CHAOS_URL}/healthz",
    }
    async with httpx.AsyncClient() as client:
        await asyncio.gather(*(_wait_one(client, n, u) for n, u in targets.items()))
    yield


@pytest.fixture(scope="session")
async def db_pool() -> AsyncIterator[asyncpg.Pool]:
    pool = await asyncpg.create_pool(DSN, min_size=1, max_size=4)
    try:
        yield pool
    finally:
        await pool.close()


@pytest.fixture
async def http_client() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(timeout=15.0) as client:
        yield client


@pytest.fixture
async def baseline_telegram_count(http_client: httpx.AsyncClient) -> int:
    """Snapshot how many messages the dry-run sink already holds, so the test
    can assert 'at least one new entry appeared' without depending on a clean slate.

    The /sent endpoint returns {"items": [...]} — we count the items list."""
    try:
        r = await http_client.get(f"{TELEGRAM_URL}/sent")
        if r.status_code == 200:
            return len(r.json().get("items", []))
    except Exception as exc:  # noqa: BLE001
        # Empty sink before any test ran is fine; just log so the operator knows.
        logging.getLogger(__name__).warning("baseline_telegram_count: %s", exc)
    return 0
