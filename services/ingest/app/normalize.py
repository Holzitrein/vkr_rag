from __future__ import annotations

import hashlib
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from .schemas.alert import NormalizedAlert

GRAFANA_SEVERITY_MAP = {
    "critical": "critical",
    "warning": "warning",
    "info": "info",
}

# Zabbix priorities: not_classified/0, info/1, warning/2, average/3, high/4, disaster/5
ZABBIX_SEVERITY_MAP: dict[str, str] = {
    "0": "info",
    "1": "info",
    "2": "warning",
    "3": "warning",
    "4": "critical",
    "5": "critical",
    "not_classified": "info",
    "information": "info",
    "warning": "warning",
    "average": "warning",
    "high": "critical",
    "disaster": "critical",
}


def _parse_ts(value: str | None) -> datetime:
    """Parse an ISO timestamp; fall back to 'now' if missing / unparseable."""
    if not value:
        return datetime.now(tz=UTC)
    try:
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        ts = datetime.fromisoformat(value)
    except ValueError:
        return datetime.now(tz=UTC)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return ts


def _fingerprint(source: str, service: str, alertname: str, starts_at: datetime) -> str:
    minute_bucket = starts_at.replace(second=0, microsecond=0).isoformat()
    raw = f"{source}|{service}|{alertname}|{minute_bucket}".encode()
    return hashlib.sha256(raw).hexdigest()


def normalize_grafana(payload: dict[str, Any]) -> list[NormalizedAlert]:
    """Parse the Grafana Alerting / Alertmanager-compatible webhook body.

    The payload has top-level 'alerts' array; each entry has 'labels', 'annotations',
    'status', 'startsAt', 'endsAt', 'generatorURL', etc.
    """
    alerts: Iterable[dict[str, Any]] = payload.get("alerts") or []
    result: list[NormalizedAlert] = []

    for raw in alerts:
        labels: dict[str, str] = {k: str(v) for k, v in (raw.get("labels") or {}).items()}
        annotations: dict[str, str] = {k: str(v) for k, v in (raw.get("annotations") or {}).items()}

        alertname = labels.get("alertname") or annotations.get("summary") or "UnknownAlert"
        service = (
            labels.get("service")
            or labels.get("job")
            or labels.get("container")
            or "unknown-service"
        )
        environment = labels.get("environment") or labels.get("env") or "demo"
        severity_raw = (labels.get("severity") or "warning").lower()
        severity = GRAFANA_SEVERITY_MAP.get(severity_raw, "warning")
        status = "resolved" if raw.get("status") == "resolved" else "firing"

        starts_at = _parse_ts(raw.get("startsAt"))
        # Grafana sends "0001-01-01T00:00:00Z" as a sentinel for "still firing".
        ends_at_raw = raw.get("endsAt")
        ends_at = (
            _parse_ts(ends_at_raw)
            if ends_at_raw and ends_at_raw != "0001-01-01T00:00:00Z"
            else None
        )

        summary = annotations.get("summary") or alertname
        description = annotations.get("description")

        result.append(
            NormalizedAlert(
                fingerprint=_fingerprint("grafana", service, alertname, starts_at),
                source="grafana",
                service=service,
                environment=environment,
                severity=severity,  # type: ignore[arg-type]
                status=status,  # type: ignore[arg-type]
                summary=summary,
                description=description,
                starts_at=starts_at,
                ends_at=ends_at,
                labels=labels,
                annotations=annotations,
                source_url=raw.get("generatorURL") or raw.get("silenceURL"),
                dashboard_url=annotations.get("dashboard_url") or annotations.get("runbook_url"),
                raw_payload=raw,
            )
        )

    return result


def normalize_zabbix(payload: dict[str, Any]) -> list[NormalizedAlert]:
    """Parse Zabbix webhook media-type body.

    Zabbix webhook is a single event. The media-type template in
    infra/zabbix/webhook-media.json sends a flat JSON object with keys like
    'event_id', 'host_name', 'trigger_name', 'trigger_severity',
    'trigger_status' (PROBLEM/OK), 'event_date', 'event_time',
    'trigger_description', 'trigger_url'.
    """
    host = payload.get("host_name") or payload.get("host") or "unknown-host"
    service = payload.get("service") or host
    trigger_name = payload.get("trigger_name") or "UnknownTrigger"
    severity_raw = str(payload.get("trigger_severity", "")).lower()
    severity = ZABBIX_SEVERITY_MAP.get(severity_raw, "warning")

    status_raw = (payload.get("trigger_status") or payload.get("event_value") or "").upper()
    status = "resolved" if status_raw in {"OK", "0", "RESOLVED"} else "firing"

    # Zabbix splits date/time; prefer ISO starts_at if present, else compose.
    iso = payload.get("starts_at")
    if not iso and payload.get("event_date"):
        # event_date like "2026.04.20", event_time like "12:34:56"
        date = str(payload["event_date"]).replace(".", "-")
        time = str(payload.get("event_time") or "00:00:00")
        iso = f"{date}T{time}+00:00"
    starts_at = _parse_ts(iso)

    environment = payload.get("environment") or "demo"
    summary = f"{trigger_name} on {host}"
    description = payload.get("trigger_description") or payload.get("event_name")

    labels = {
        "host": host,
        "trigger": trigger_name,
        "event_id": str(payload.get("event_id", "")),
    }
    annotations = {
        k: str(v)
        for k, v in payload.items()
        if k in {"trigger_description", "event_name", "event_tags", "item_key"} and v
    }

    return [
        NormalizedAlert(
            fingerprint=_fingerprint("zabbix", service, trigger_name, starts_at),
            source="zabbix",
            service=service,
            environment=environment,
            severity=severity,  # type: ignore[arg-type]
            status=status,  # type: ignore[arg-type]
            summary=summary,
            description=description,
            starts_at=starts_at,
            ends_at=None,
            labels=labels,
            annotations=annotations,
            source_url=payload.get("trigger_url") or payload.get("event_url"),
            dashboard_url=payload.get("dashboard_url"),
            raw_payload=payload,
        )
    ]
