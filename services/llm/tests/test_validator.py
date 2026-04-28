from __future__ import annotations

import pytest

from app.validator import validate


def _valid_report() -> dict:
    return {
        "summary": "Test summary that is at least ten characters long.",
        "severity_assessment": "sev2",
        "hypotheses": [
            {
                "title": "Possible cause one",
                "explanation": "A reasonably long explanation for the hypothesis covering details.",
                "confidence": 0.7,
                "sources": [{"kind": "log", "ref": "log: error 502 at 13:42"}],
            },
        ],
        "recommended_actions": [
            {
                "title": "Restart the affected service",
                "details": "Restart in a controlled fashion via docker compose up.",
                "risk": "low",
            },
        ],
        "blast_radius": {
            "affected_services": ["payment-service"],
            "user_impact": "Some checkout requests may fail.",
        },
        "overall_confidence": 0.6,
        "llm_failed": False,
    }


def test_valid_report_passes():
    assert validate(_valid_report()) == []


def test_missing_required_field():
    r = _valid_report()
    del r["summary"]
    errs = validate(r)
    assert any("summary" in e for e in errs)


def test_hypothesis_without_sources_fails():
    r = _valid_report()
    r["hypotheses"][0]["sources"] = []
    errs = validate(r)
    assert any("sources" in e for e in errs)


def test_severity_enum_constrained():
    r = _valid_report()
    r["severity_assessment"] = "critical"
    errs = validate(r)
    assert any("severity_assessment" in e for e in errs)


def test_overall_confidence_far_above_max_h_flagged():
    r = _valid_report()
    r["hypotheses"][0]["confidence"] = 0.1
    r["overall_confidence"] = 0.9
    errs = validate(r)
    assert any("overall_confidence" in e for e in errs)


@pytest.mark.parametrize("bad_conf", [-0.1, 1.5, "high"])
def test_confidence_out_of_range(bad_conf):
    r = _valid_report()
    r["hypotheses"][0]["confidence"] = bad_conf
    errs = validate(r)
    assert errs  # any error
