from __future__ import annotations

import pytest

from app.normalize import normalize_grafana, normalize_zabbix


def test_grafana_firing_basic(grafana_payload: dict) -> None:
    alerts = normalize_grafana(grafana_payload)
    assert len(alerts) == 1
    a = alerts[0]
    assert a.source == "grafana"
    assert a.service == "payment-service"
    assert a.severity == "critical"
    assert a.status == "firing"
    assert a.environment == "demo"
    assert a.summary.startswith("HighErrorRate")
    assert a.ends_at is None  # 0001-01-01 is treated as "no end"
    assert a.fingerprint and len(a.fingerprint) == 64
    assert a.labels["alertname"] == "HighErrorRate"


def test_grafana_resolved(grafana_resolved_payload: dict) -> None:
    alerts = normalize_grafana(grafana_resolved_payload)
    assert alerts[0].status == "resolved"
    assert alerts[0].ends_at is not None


def test_grafana_fingerprint_deterministic(grafana_payload: dict) -> None:
    a1 = normalize_grafana(grafana_payload)[0]
    a2 = normalize_grafana(grafana_payload)[0]
    assert a1.fingerprint == a2.fingerprint


def test_grafana_empty_alerts() -> None:
    assert normalize_grafana({"alerts": []}) == []
    assert normalize_grafana({}) == []


def test_grafana_unknown_severity_defaults_to_warning() -> None:
    payload = {
        "alerts": [
            {
                "status": "firing",
                "labels": {"alertname": "X", "service": "foo", "severity": "super-bad"},
                "annotations": {"summary": "X"},
                "startsAt": "2026-04-20T12:00:00Z",
            }
        ]
    }
    a = normalize_grafana(payload)[0]
    assert a.severity == "warning"


def test_zabbix_firing_disaster(zabbix_payload: dict) -> None:
    alerts = normalize_zabbix(zabbix_payload)
    assert len(alerts) == 1
    a = alerts[0]
    assert a.source == "zabbix"
    assert a.service == "payment-service"
    assert a.severity == "critical"  # disaster → critical
    assert a.status == "firing"
    assert a.labels["host"] == "payment-service"
    assert a.fingerprint and len(a.fingerprint) == 64


def test_zabbix_resolved(zabbix_resolved_payload: dict) -> None:
    a = normalize_zabbix(zabbix_resolved_payload)[0]
    assert a.status == "resolved"


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("information", "info"),
        ("warning", "warning"),
        ("average", "warning"),
        ("high", "critical"),
        ("disaster", "critical"),
        ("not_classified", "info"),
    ],
)
def test_zabbix_severity_map(raw: str, expected: str) -> None:
    payload = {
        "event_id": "1",
        "trigger_name": "T",
        "trigger_severity": raw,
        "trigger_status": "PROBLEM",
        "event_date": "2026.04.20",
        "event_time": "12:00:00",
        "host_name": "h",
    }
    assert normalize_zabbix(payload)[0].severity == expected


def test_zabbix_fingerprint_differs_per_host() -> None:
    make = lambda host: {  # noqa: E731
        "event_id": "1",
        "trigger_name": "Same",
        "trigger_severity": "high",
        "trigger_status": "PROBLEM",
        "event_date": "2026.04.20",
        "event_time": "12:00:00",
        "host_name": host,
    }
    a = normalize_zabbix(make("host-a"))[0]
    b = normalize_zabbix(make("host-b"))[0]
    assert a.fingerprint != b.fingerprint


def test_fingerprint_bucket_ignores_seconds() -> None:
    """Two alerts within the same minute must collapse to one fingerprint."""
    base = {
        "alerts": [
            {
                "status": "firing",
                "labels": {"alertname": "A", "service": "s", "severity": "warning"},
                "annotations": {},
                "startsAt": "2026-04-20T12:30:15Z",
            }
        ]
    }
    base2 = {
        "alerts": [
            {
                "status": "firing",
                "labels": {"alertname": "A", "service": "s", "severity": "warning"},
                "annotations": {},
                "startsAt": "2026-04-20T12:30:58Z",
            }
        ]
    }
    assert normalize_grafana(base)[0].fingerprint == normalize_grafana(base2)[0].fingerprint
