from __future__ import annotations

import pytest

from app.formatters import render_report


def _report(**overrides) -> dict:
    base = {
        "summary": "Сводка инцидента: 5xx на payment-service.",
        "severity_assessment": "sev1",
        "hypotheses": [
            {
                "title": "Деградация банка-эквайера",
                "explanation": "Внешний шлюз отвечает 5xx; видно по логам.",
                "confidence": 0.7,
                "sources": [{"kind": "log", "ref": "payment-service ERROR 13:42"}],
            },
        ],
        "recommended_actions": [
            {
                "title": "Снять chaos флаги",
                "details": "POST /_chaos/reset на payment-service.",
                "risk": "low",
                "command": "curl -X POST http://payment-service:8000/_chaos/reset",
            },
        ],
        "blast_radius": {
            "affected_services": ["payment-service", "frontend-bff"],
            "user_impact": "Падение конверсии checkout.",
        },
        "overall_confidence": 0.65,
        "llm_failed": False,
    }
    base.update(overrides)
    return base


def test_severity_emoji_sev1():
    text = render_report(42, _report())
    assert "🔴" in text
    assert "#42" in text
    assert "SEV1" in text


def test_llm_failed_adds_warning_prefix():
    text = render_report(7, _report(llm_failed=True))
    assert text.startswith("⚠")
    assert "Низкая уверенность" in text


def test_html_escapes_user_text():
    bad = _report(summary="<script>alert(1)</script>")
    text = render_report(1, bad)
    assert "<script>" not in text
    assert "&lt;script&gt;" in text


def test_includes_command_block_when_present():
    text = render_report(1, _report())
    assert "<code>" in text
    assert "/_chaos/reset" in text


def test_blast_radius_section_listed():
    text = render_report(1, _report())
    assert "Зона поражения" in text
    assert "payment-service" in text
    assert "frontend-bff" in text


@pytest.mark.parametrize("sev,expected", [("sev1", "🔴"), ("sev2", "🟠"), ("sev3", "🟡"), ("sev4", "🟢")])
def test_severity_emoji_mapping(sev, expected):
    text = render_report(1, _report(severity_assessment=sev))
    assert expected in text
