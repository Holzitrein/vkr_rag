from __future__ import annotations

from datetime import datetime, timezone

from app.coordinator import _apply_char_budget
from app.schemas import LogLine, MetricSeries, RagChunk


def _line(text: str) -> LogLine:
    return LogLine(timestamp=datetime.now(timezone.utc), level="info", service="x", line=text)


def _chunk(text: str, idx: int = 0) -> RagChunk:
    return RagChunk(
        runbook_id=1,
        title="t",
        source_path="seed/runbooks/test.md",
        chunk_index=idx,
        similarity=0.9,
        content=text,
    )


def _series(n_points: int) -> MetricSeries:
    return MetricSeries(
        metric="rps",
        labels={"service": "x"},
        points=[(float(i), float(i)) for i in range(n_points)],
    )


def test_budget_under_limit_passes_through():
    logs = [_line("a" * 50) for _ in range(3)]
    metrics = [_series(5)]
    rag = [_chunk("rag" * 10)]
    out_logs, out_metrics, out_rag, truncated = _apply_char_budget(
        list(logs),
        list(metrics),
        list(rag),
        budget=100_000,
    )
    assert len(out_logs) == 3
    assert len(out_metrics) == 1
    assert len(out_rag) == 1
    assert truncated == {"logs": False, "metrics": False, "rag": False}


def test_budget_drops_oldest_logs_first():
    # Newest-first input. Should drop tail (oldest) entries.
    logs = [_line("X" * 1000) for _ in range(10)]
    out_logs, _, _, truncated = _apply_char_budget(list(logs), [], [], budget=3000)
    assert truncated["logs"] is True
    assert len(out_logs) < 10


def test_budget_thins_metric_points():
    metrics = [_series(200)]  # 200 * 32 = 6400 chars
    _, out_metrics, _, truncated = _apply_char_budget([], list(metrics), [], budget=2000)
    assert truncated["metrics"] is True
    assert len(out_metrics[0].points) == 30


def test_budget_truncates_rag_to_three():
    rag = [_chunk("y" * 4000, i) for i in range(8)]
    _, _, out_rag, truncated = _apply_char_budget([], [], list(rag), budget=15_000)
    assert truncated["rag"] is True
    assert len(out_rag) == 3
