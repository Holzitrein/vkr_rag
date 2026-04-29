from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
from sqlalchemy import text

from .db import session_scope
from .observability import log, outbox_pending, outbox_sent_total
from .settings import settings

SELECT_PENDING = text(
    """
    SELECT id, incident_id, payload, attempts
    FROM outbox
    WHERE processed_at IS NULL
      AND (last_error IS NULL OR attempts < :max_attempts)
    ORDER BY created_at ASC
    LIMIT 20
    FOR UPDATE SKIP LOCKED
    """
)

MARK_SENT = text(
    """
    UPDATE outbox SET processed_at = NOW(), last_error = NULL
    WHERE id = :id
    """
)

MARK_FAILED = text(
    """
    UPDATE outbox
    SET attempts = attempts + 1, last_error = :err
    WHERE id = :id
    """
)

COUNT_PENDING = text("SELECT COUNT(*) FROM outbox WHERE processed_at IS NULL")


async def _post_to_n8n(client: httpx.AsyncClient, payload: dict[str, Any]) -> None:
    response = await client.post(settings.n8n_webhook_url, json=payload, timeout=10.0)
    response.raise_for_status()


async def _process_batch(client: httpx.AsyncClient) -> int:
    processed = 0
    async with session_scope() as session:
        result = await session.execute(
            SELECT_PENDING, {"max_attempts": settings.outbox_max_attempts}
        )
        rows = result.mappings().all()
        for row in rows:
            payload = row["payload"]
            if not isinstance(payload, dict):
                payload = json.loads(payload)
            try:
                await _post_to_n8n(client, payload)
                await session.execute(MARK_SENT, {"id": row["id"]})
                outbox_sent_total.labels(status="ok").inc()
                processed += 1
                log.info("outbox.sent", outbox_id=row["id"], incident_id=row["incident_id"])
            except (httpx.HTTPError, httpx.TimeoutException) as exc:
                await session.execute(MARK_FAILED, {"id": row["id"], "err": str(exc)[:500]})
                outbox_sent_total.labels(status="failed").inc()
                log.warning(
                    "outbox.send_failed",
                    outbox_id=row["id"],
                    incident_id=row["incident_id"],
                    error=str(exc),
                )
    return processed


async def _update_pending_gauge() -> None:
    async with session_scope() as session:
        count = (await session.execute(COUNT_PENDING)).scalar_one()
        outbox_pending.set(float(count))


async def outbox_worker_loop(stop_event: asyncio.Event) -> None:
    """Background loop: polls outbox, delivers to n8n, updates metrics.

    Uses polling (not LISTEN/NOTIFY) to keep the stack simple; 2s interval is ample
    for a demo. In production you'd switch to NOTIFY or a proper message broker.
    """
    async with httpx.AsyncClient() as client:
        while not stop_event.is_set():
            try:
                await _process_batch(client)
                await _update_pending_gauge()
            except Exception as exc:  # noqa: BLE001 — worker must never die silently
                log.error("outbox.loop_error", error=str(exc), exc_info=True)
            try:
                await asyncio.wait_for(
                    stop_event.wait(),
                    timeout=settings.outbox_poll_interval_seconds,
                )
            except TimeoutError:
                continue
