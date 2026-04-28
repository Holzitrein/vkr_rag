from __future__ import annotations

from datetime import datetime, timezone

from app.prompt_builder import build_messages, estimate_tokens
from app.schemas import (
    CollectionMeta,
    ContextBundle,
    IncidentSummary,
    LogLine,
    MetricSeries,
    RagChunk,
)


def _bundle() -> ContextBundle:
    return ContextBundle(
        incident=IncidentSummary(
            id=42,
            fingerprint="z" * 64,
            source="grafana",
            service="payment-service",
            environment="demo",
            severity="critical",
            status="firing",
            summary="Payment 5xx spike",
            description="5xx ratio above 5% for 2 minutes",
            starts_at=datetime.now(timezone.utc),
            labels={"alertname": "HighErrorRate", "team": "sre"},
        ),
        logs=[
            LogLine(
                timestamp=datetime.now(timezone.utc),
                level="error",
                service="payment-service",
                line='{"level":"error","event":"upstream_5xx","status":502}',
            ),
        ],
        metrics=[
            MetricSeries(
                metric="rps",
                labels={"service": "payment-service"},
                points=[(1.0, 10.0), (2.0, 12.0), (3.0, 0.5)],
            ),
        ],
        rag_chunks=[
            RagChunk(
                runbook_id=2,
                title="Payment 5xx spike",
                source_path="seed/runbooks/002-payment-5xx-spike.md",
                chunk_index=0,
                similarity=0.82,
                content="Симптомы … Митигация … make recover.",
            ),
        ],
        collection_meta=CollectionMeta(
            requested_at=datetime.now(timezone.utc),
            duration_seconds=0.4,
            char_budget=8000,
            char_used=300,
        ),
    )


def test_build_messages_has_system_and_user():
    messages, meta = build_messages(_bundle())
    assert len(messages) == 2
    assert messages[0]["role"] == "system"
    assert messages[1]["role"] == "user"
    assert meta["prompt_version"] == "v1"
    assert meta["estimated_input_tokens"] > 0


def test_user_prompt_contains_incident_metadata():
    messages, _ = build_messages(_bundle())
    user_text = messages[1]["content"]
    assert "payment-service" in user_text
    assert "HighErrorRate" in user_text
    assert "002-payment-5xx-spike.md" in user_text


def test_system_prompt_constraints_present():
    messages, _ = build_messages(_bundle())
    sys_text = messages[0]["content"]
    assert "JSON" in sys_text
    assert "confidence" in sys_text


def test_estimate_tokens_grows_with_text():
    assert estimate_tokens("a" * 4000) > estimate_tokens("a" * 100)
