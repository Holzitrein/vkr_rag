"""Fans out collectors, applies per-source timeouts, then trims to char budget.

The coordinator never raises on a single source failure: each error is recorded
in `collection_meta.errors` and the bundle continues with whatever succeeded.
This matches the §6.3 design — the LLM is expected to handle missing context.
"""

from __future__ import annotations

import asyncio
import os
import time
from datetime import datetime, timezone

import httpx

from .collectors import logs_elastic, logs_loki, metrics_prom, rag_pgvector
from .incidents import load_incident
from .observability import (
    log,
    source_calls_total,
    source_latency_seconds,
)
from .schemas import (
    CollectionMeta,
    ContextBundle,
    LogLine,
    MetricSeries,
    RagChunk,
)
from .settings import settings


def _logs_backend():
    """Pick the right log backend module based on env."""
    backend = os.environ.get("LOGS_BACKEND", "loki").lower()
    if backend == "elastic":
        return logs_elastic
    return logs_loki


async def _wrap_source(name: str, coro) -> tuple[str, object | Exception]:
    """Run `coro` with a timeout and uniform metric/log emission."""
    start = time.perf_counter()
    try:
        result = await asyncio.wait_for(coro, timeout=settings.source_timeout_seconds)
        source_calls_total.labels(source=name, status="ok").inc()
        log.info("collector.source_ok", source=name, duration_s=round(time.perf_counter() - start, 3))
        return name, result
    except asyncio.TimeoutError as exc:
        source_calls_total.labels(source=name, status="timeout").inc()
        log.warning("collector.source_timeout", source=name)
        return name, exc
    except Exception as exc:  # noqa: BLE001 — we explicitly soft-fail per source
        source_calls_total.labels(source=name, status="error").inc()
        log.warning("collector.source_error", source=name, error=str(exc))
        return name, exc
    finally:
        source_latency_seconds.labels(source=name).observe(time.perf_counter() - start)


def _apply_char_budget(
    logs: list[LogLine],
    metrics: list[MetricSeries],
    rag: list[RagChunk],
    budget: int,
) -> tuple[list[LogLine], list[MetricSeries], list[RagChunk], dict[str, bool]]:
    """Trim each list until total estimated chars fit `budget`.

    Strategy: keep RAG (top-K already small), keep metrics aggregated, drop
    oldest log lines first.
    """
    truncated = {"logs": False, "metrics": False, "rag": False}

    def total_chars() -> int:
        n = sum(len(entry.line) for entry in logs)
        n += sum(len(s.points) * 32 for s in metrics)
        n += sum(len(c.content) for c in rag)
        return n

    if total_chars() <= budget:
        return logs, metrics, rag, truncated

    # Step 1 — drop oldest log lines (they're sorted newest-first).
    while logs and total_chars() > budget:
        logs.pop()
        truncated["logs"] = True

    # Step 2 — thin out metric points to last 30.
    if total_chars() > budget:
        for s in metrics:
            if len(s.points) > 30:
                s.points = s.points[-30:]
                truncated["metrics"] = True

    # Step 3 — keep top-3 RAG chunks only.
    if total_chars() > budget and len(rag) > 3:
        del rag[3:]
        truncated["rag"] = True

    return logs, metrics, rag, truncated


async def collect_for(incident_id: int) -> ContextBundle:
    """Public entry point — used by the /collect HTTP handler."""
    started = datetime.now(timezone.utc)
    t0 = time.perf_counter()

    incident = await load_incident(incident_id)
    log.info("collector.start", incident_id=incident_id, service=incident.service)

    logs_backend = _logs_backend()
    timeout = httpx.Timeout(settings.source_timeout_seconds, connect=5.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        results = await asyncio.gather(
            _wrap_source("logs", logs_backend.collect_logs(client, incident)),
            _wrap_source("metrics", metrics_prom.collect_metrics(client, incident)),
            _wrap_source("rag", rag_pgvector.collect_rag(incident)),
        )

    by_name = dict(results)
    errors: list[dict[str, str]] = []

    def _safe(name: str, default):
        v = by_name.get(name)
        if isinstance(v, Exception):
            errors.append({"source": name, "exc": v.__class__.__name__, "msg": str(v)[:300]})
            return default
        return v

    logs: list[LogLine] = list(_safe("logs", []))
    metrics: list[MetricSeries] = list(_safe("metrics", []))
    rag: list[RagChunk] = list(_safe("rag", []))

    logs, metrics, rag, truncated = _apply_char_budget(
        logs,
        metrics,
        rag,
        settings.bundle_char_budget,
    )

    bundle = ContextBundle(
        incident=incident,
        logs=logs,
        metrics=metrics,
        rag_chunks=rag,
        collection_meta=CollectionMeta(
            requested_at=started,
            duration_seconds=round(time.perf_counter() - t0, 3),
            char_budget=settings.bundle_char_budget,
            char_used=0,  # filled below
            truncated=truncated,
            errors=errors,
        ),
    )
    bundle.collection_meta.char_used = bundle.total_chars()
    log.info(
        "collector.done",
        incident_id=incident_id,
        logs=len(logs),
        metrics=len(metrics),
        rag=len(rag),
        errors=len(errors),
        char_used=bundle.collection_meta.char_used,
        duration_s=bundle.collection_meta.duration_seconds,
    )
    return bundle
