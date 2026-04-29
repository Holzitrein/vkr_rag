"""Pydantic schemas for /generate I/O — mirrors the JSON Schema contract."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


# --- Inputs (mirrors context-collector ContextBundle) ---
class IncidentSummary(BaseModel):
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


class LogLine(BaseModel):
    timestamp: datetime
    level: str | None = None
    service: str | None = None
    line: str


class MetricSeries(BaseModel):
    metric: str
    labels: dict[str, str] = Field(default_factory=dict)
    points: list[tuple[float, float]]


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


class ContextBundle(BaseModel):
    incident: IncidentSummary
    logs: list[LogLine] = Field(default_factory=list)
    metrics: list[MetricSeries] = Field(default_factory=list)
    rag_chunks: list[RagChunk] = Field(default_factory=list)
    collection_meta: CollectionMeta


class GenerateRequest(BaseModel):
    incident_id: int
    context_bundle: ContextBundle


# --- Outputs ---
class Source(BaseModel):
    kind: Literal["log", "metric", "runbook"]
    ref: str


class Hypothesis(BaseModel):
    title: str
    explanation: str
    confidence: float = Field(..., ge=0.0, le=1.0)
    sources: list[Source]


class RecommendedAction(BaseModel):
    title: str
    details: str
    risk: Literal["low", "medium", "high"]
    command: str | None = None


class BlastRadius(BaseModel):
    affected_services: list[str]
    user_impact: str


class IncidentReport(BaseModel):
    summary: str
    severity_assessment: Literal["sev1", "sev2", "sev3", "sev4"]
    hypotheses: list[Hypothesis]
    recommended_actions: list[RecommendedAction]
    blast_radius: BlastRadius
    overall_confidence: float = Field(..., ge=0.0, le=1.0)
    llm_failed: bool = False


class GenerateResponse(BaseModel):
    report_id: int
    incident_id: int
    report: IncidentReport
    meta: dict[str, Any] = Field(default_factory=dict)
