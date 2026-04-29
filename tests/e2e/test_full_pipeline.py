"""End-to-end pipeline assertions.

Two flavours:

    test_synthetic_webhook_to_telegram
        Posts a Grafana-shaped webhook directly to ingest. Fast and
        deterministic — exercises every service except chaos-controller
        and Prometheus alerting. This is what `make e2e` runs by default
        and what we cite in the diploma's "проверка" section.

    test_chaos_to_telegram (slow)
        Triggers a chaos scenario via chaos-controller and waits for
        Prometheus → Alertmanager → ingest → ... to fire end-to-end.
        Skipped unless E2E_RUN_CHAOS=1 because the upstream alert
        evaluation interval is ≥1 minute and the wait dominates the
        test run.

Both paths assert the same exit conditions: a row in `reports` for the
incident, and at least one new entry in the telegram-bot's dry-run sink
mentioning that incident id.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import pathlib
import time
import uuid
from typing import Any

import asyncpg
import httpx
import pytest

from .conftest import (
    CHAOS_URL,
    INGEST_URL,
    PIPELINE_TIMEOUT_SECONDS,
    TELEGRAM_URL,
)

log = logging.getLogger(__name__)
FIXTURES = pathlib.Path(__file__).parent.parent / "fixtures"


pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("wait_for_stack")]


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


async def _post_webhook_with_unique_fingerprint(client: httpx.AsyncClient, fixture_name: str) -> str:
    """Load a fixture and rewrite alertname/startsAt so each run lands a NEW
    incident (otherwise the fingerprint dedup kicks in and we see a 'duplicate'
    log line instead of a row in `incidents`)."""
    body = json.loads((FIXTURES / fixture_name).read_text(encoding="utf-8"))
    nonce = uuid.uuid4().hex[:8]
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    for alert in body.get("alerts", []):
        labels = alert.setdefault("labels", {})
        labels["alertname"] = f"{labels.get('alertname', 'TestAlert')}-{nonce}"
        alert["startsAt"] = now_iso
    r = await client.post(f"{INGEST_URL}/webhook/grafana", json=body, timeout=10.0)
    r.raise_for_status()
    return nonce


async def _wait_for_incident(pool: asyncpg.Pool, nonce: str, timeout: float) -> int:
    """Poll the incidents table until a row whose alertname contains `nonce` exists."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT id FROM incidents
                WHERE labels->>'alertname' LIKE $1
                ORDER BY id DESC
                LIMIT 1
                """,
                f"%{nonce}%",
            )
            if row:
                return int(row["id"])
        await asyncio.sleep(1.0)
    raise AssertionError(f"no incident with alertname containing {nonce!r} appeared in {timeout}s")


async def _wait_for_report(pool: asyncpg.Pool, incident_id: int, timeout: float) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT id, report::text AS report_json, llm_failed, llm_model
                FROM reports
                WHERE incident_id = $1
                ORDER BY id DESC
                LIMIT 1
                """,
                incident_id,
            )
            if row:
                payload = json.loads(row["report_json"])
                return {
                    "id": int(row["id"]),
                    "payload": payload,
                    "llm_failed": bool(row["llm_failed"]),
                    "overall_confidence": float(payload.get("overall_confidence") or 0.0),
                    "llm_model": row["llm_model"],
                }
        await asyncio.sleep(1.0)
    raise AssertionError(f"no report for incident {incident_id} in {timeout}s")


async def _wait_for_telegram_send(
    client: httpx.AsyncClient, incident_id: int, baseline: int, timeout: float
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            r = await client.get(f"{TELEGRAM_URL}/sent", timeout=5.0)
            if r.status_code == 200:
                items = r.json().get("items", [])
                # Look in the new tail only.
                for item in items[baseline:]:
                    if item.get("incident_id") == incident_id:
                        return item
        except Exception as exc:  # noqa: BLE001
            log.warning("telegram /sent fetch failed: %s", exc)
        await asyncio.sleep(1.0)
    raise AssertionError(f"no telegram dry-run entry for incident {incident_id} appeared in {timeout}s")


# ---------------------------------------------------------------------------
# tests
# ---------------------------------------------------------------------------


async def test_synthetic_webhook_to_telegram(
    db_pool: asyncpg.Pool,
    http_client: httpx.AsyncClient,
    baseline_telegram_count: int,
) -> None:
    """ingest → outbox → n8n → context-collector → llm → telegram, all in ≤ 240s."""
    nonce = await _post_webhook_with_unique_fingerprint(http_client, "grafana_alert.json")
    log.info("posted webhook with nonce=%s", nonce)

    incident_id = await _wait_for_incident(db_pool, nonce, timeout=30.0)
    log.info("incident persisted: id=%s", incident_id)

    report = await _wait_for_report(db_pool, incident_id, timeout=PIPELINE_TIMEOUT_SECONDS)
    log.info(
        "report persisted: id=%s llm_failed=%s model=%s",
        report["id"],
        report["llm_failed"],
        report["llm_model"],
    )

    payload = report["payload"]
    assert isinstance(payload.get("summary"), str) and payload["summary"], "summary must be non-empty"
    hyps = payload.get("hypotheses") or []
    assert len(hyps) >= 1, f"expected ≥1 hypothesis, got {len(hyps)}"
    for h in hyps:
        assert h.get("title"), "every hypothesis needs a title"
        assert h.get("sources"), f"every hypothesis needs ≥1 source, missing in {h.get('title')!r}"
    assert payload.get("severity_assessment") in {"sev1", "sev2", "sev3", "sev4"}, (
        f"unexpected severity: {payload.get('severity_assessment')!r}"
    )
    assert "blast_radius" in payload, "blast_radius missing"

    sent = await _wait_for_telegram_send(http_client, incident_id, baseline_telegram_count, timeout=30.0)
    log.info("telegram entry seen: mode=%s", sent.get("mode"))
    assert f"Инцидент #{incident_id}" in sent.get("html", ""), (
        "Telegram html should contain the rendered incident header"
    )


@pytest.mark.skipif(
    os.environ.get("E2E_RUN_CHAOS", "0") != "1",
    reason="long-running; set E2E_RUN_CHAOS=1 to enable",
)
async def test_chaos_to_telegram(
    db_pool: asyncpg.Pool,
    http_client: httpx.AsyncClient,
    baseline_telegram_count: int,
) -> None:
    """Realistic path: chaos → Prometheus alert → Alertmanager → ingest → ... → telegram.

    The Prometheus alert evaluation cycle adds ~1 minute on top of the pipeline budget,
    so this test gets PIPELINE_TIMEOUT_SECONDS + 90s slack.
    """
    scenario = os.environ.get("E2E_CHAOS_SCENARIO", "payment-5xx")

    # Snapshot incident count BEFORE we trigger so we know what's new.
    async with db_pool.acquire() as conn:
        baseline_incident_id = await conn.fetchval("SELECT COALESCE(MAX(id), 0) FROM incidents")

    r = await http_client.post(f"{CHAOS_URL}/trigger/{scenario}", timeout=10.0)
    r.raise_for_status()
    log.info("chaos triggered: %s", scenario)

    deadline = time.monotonic() + PIPELINE_TIMEOUT_SECONDS + 90
    incident_id: int | None = None
    while time.monotonic() < deadline and incident_id is None:
        async with db_pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT id FROM incidents WHERE id > $1 ORDER BY id DESC LIMIT 1",
                baseline_incident_id,
            )
            if row:
                incident_id = int(row["id"])
                break
        await asyncio.sleep(2.0)
    assert incident_id is not None, "no new incident from chaos trigger"

    report = await _wait_for_report(db_pool, incident_id, timeout=PIPELINE_TIMEOUT_SECONDS)
    assert report["payload"].get("summary")

    sent = await _wait_for_telegram_send(http_client, incident_id, baseline_telegram_count, timeout=30.0)
    assert sent.get("incident_id") == incident_id

    # Cleanup so the next run starts clean.
    try:
        await http_client.post(f"{CHAOS_URL}/recover", timeout=10.0)
    except Exception as exc:  # noqa: BLE001
        log.warning("chaos recover failed (non-fatal): %s", exc)
