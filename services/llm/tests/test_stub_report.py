from __future__ import annotations

from datetime import datetime, timezone

from app.llm_client import _build_stub_report
from app.schemas import (
    CollectionMeta,
    ContextBundle,
    IncidentSummary,
    LogLine,
    MetricSeries,
    RagChunk,
)
from app.validator import validate


def _bundle(*, with_rag: bool = True, with_metrics: bool = True) -> ContextBundle:
    incident = IncidentSummary(
        id=1,
        fingerprint="x" * 64,
        source="grafana",
        service="payment-service",
        environment="demo",
        severity="critical",
        status="firing",
        summary="HighErrorRate firing on payment-service",
        description="5xx ratio > 5% for 2 minutes",
        starts_at=datetime.now(timezone.utc),
        labels={"alertname": "HighErrorRate"},
    )
    rag = (
        [
            RagChunk(
                runbook_id=1,
                title="Payment 5xx spike",
                source_path="seed/runbooks/002-payment-5xx-spike.md",
                chunk_index=0,
                similarity=0.82,
                content="Симптомы: рост 5xx. Митигация: make recover…" * 3,
            ),
        ]
        if with_rag
        else []
    )
    metrics = (
        [
            MetricSeries(
                metric="error_ratio_5xx",
                labels={"service": "payment-service"},
                points=[(1.0, 0.07), (2.0, 0.08)],
            ),
        ]
        if with_metrics
        else []
    )
    return ContextBundle(
        incident=incident,
        logs=[
            LogLine(
                timestamp=datetime.now(timezone.utc), level="error", service="payment-service", line="boom"
            )
        ],
        metrics=metrics,
        rag_chunks=rag,
        collection_meta=CollectionMeta(
            requested_at=datetime.now(timezone.utc),
            duration_seconds=0.42,
            char_budget=8000,
            char_used=500,
        ),
    )


def test_stub_report_validates_with_rag():
    report = _build_stub_report(_bundle())
    assert validate(report) == []
    assert report["llm_failed"] is False


def test_stub_report_validates_without_rag():
    report = _build_stub_report(_bundle(with_rag=False))
    assert validate(report) == []
    # Lower confidence when no runbook hits.
    assert report["overall_confidence"] <= 0.4


def test_stub_report_includes_recovery_command():
    report = _build_stub_report(_bundle())
    cmds = [a.get("command") for a in report["recommended_actions"] if a.get("command")]
    assert any("payment-service" in c for c in cmds)


def test_stub_report_severity_maps_correctly():
    bundle = _bundle()
    bundle.incident.severity = "warning"
    report = _build_stub_report(bundle)
    assert report["severity_assessment"] == "sev2"

    bundle.incident.severity = "info"
    assert _build_stub_report(bundle)["severity_assessment"] == "sev3"
