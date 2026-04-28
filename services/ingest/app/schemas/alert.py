from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Severity = Literal["critical", "warning", "info"]
Status = Literal["firing", "resolved"]
Source = Literal["grafana", "zabbix"]


class NormalizedAlert(BaseModel):
    """Canonical representation of an alert regardless of origin."""

    model_config = ConfigDict(str_strip_whitespace=True, frozen=False)

    fingerprint: str = Field(..., description="Stable SHA-256 used for idempotency")
    source: Source
    service: str = Field(..., min_length=1)
    environment: str = Field(default="demo")
    severity: Severity
    status: Status
    summary: str = Field(..., min_length=1)
    description: str | None = None
    starts_at: datetime
    ends_at: datetime | None = None
    labels: dict[str, str] = Field(default_factory=dict)
    annotations: dict[str, str] = Field(default_factory=dict)
    source_url: str | None = None
    dashboard_url: str | None = None
    raw_payload: dict[str, Any]


class IncidentOut(BaseModel):
    id: int
    fingerprint: str
    source: Source
    service: str
    environment: str
    severity: Severity
    status: Status
    summary: str
    description: str | None = None
    starts_at: datetime
    ends_at: datetime | None = None
    labels: dict[str, str]
    annotations: dict[str, str]
    source_url: str | None = None
    dashboard_url: str | None = None
    received_at: datetime
    processed_at: datetime | None = None
