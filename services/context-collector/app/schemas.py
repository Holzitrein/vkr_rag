from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


# --- Inputs ---
class CollectRequest(BaseModel):
    """Caller asks the collector to gather context for a known incident."""

    incident_id: int = Field(..., gt=0)


# --- Outputs (one ContextBundle per incident, fed into LLM service) ---
class LogLine(BaseModel):
    timestamp: datetime
    level: str | None = None
    service: str | None = None
    line: str


class MetricSeries(BaseModel):
    metric: str
    labels: dict[str, str] = Field(default_factory=dict)
    points: list[tuple[float, float]]  # (epoch_seconds, value)


class RagChunk(BaseModel):
    runbook_id: int
    title: str
    source_path: str
    chunk_index: int
    similarity: float
    content: str


class CollectionMeta(BaseModel):
    requested_at: datetime
    duration_seconds: float
    char_budget: int
    char_used: int
    truncated: dict[str, bool] = Field(default_factory=dict)
    errors: list[dict[str, str]] = Field(default_factory=list)


class IncidentSummary(BaseModel):
    """Lightweight projection of the incident row, included in the bundle."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    fingerprint: str
    source: Literal["grafana", "zabbix"]
    service: str
    environment: str
    severity: Literal["critical", "warning", "info"]
    status: Literal["firing", "resolved"]
    summary: str
    description: str | None = None
    starts_at: datetime
    ends_at: datetime | None = None
    labels: dict[str, str] = Field(default_factory=dict)
    annotations: dict[str, str] = Field(default_factory=dict)


class ContextBundle(BaseModel):
    """Everything the LLM needs to write a structured incident report."""

    incident: IncidentSummary
    logs: list[LogLine] = Field(default_factory=list)
    metrics: list[MetricSeries] = Field(default_factory=list)
    rag_chunks: list[RagChunk] = Field(default_factory=list)
    collection_meta: CollectionMeta

    def total_chars(self) -> int:
        """Cheap proxy for token count — sum of every text field length."""
        n = len(self.incident.summary) + len(self.incident.description or "")
        n += sum(len(line.line) for line in self.logs)
        n += sum(sum(1 for _ in s.points) * 32 for s in self.metrics)  # ~32 chars/point
        n += sum(len(c.content) for c in self.rag_chunks)
        return n


class CollectResponse(BaseModel):
    """API response wrapper around ContextBundle."""

    bundle: ContextBundle
    meta: dict[str, Any] = Field(default_factory=dict)
