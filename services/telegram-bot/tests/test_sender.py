from __future__ import annotations

import json
import os
import pathlib

import pytest

from app.sender import read_dry_run_log, send_report
from app.settings import settings


def _report() -> dict:
    return {
        "summary": "Test summary at least ten chars long",
        "severity_assessment": "sev2",
        "hypotheses": [
            {
                "title": "Test hypothesis",
                "explanation": "Long enough explanation for the schema validator.",
                "confidence": 0.5,
                "sources": [{"kind": "log", "ref": "log: test"}],
            },
        ],
        "recommended_actions": [
            {"title": "Do nothing", "details": "Just observe", "risk": "low"},
        ],
        "blast_radius": {"affected_services": ["x"], "user_impact": "minor"},
        "overall_confidence": 0.5,
        "llm_failed": False,
    }


@pytest.fixture(autouse=True)
def _isolate_dry_run(tmp_path, monkeypatch):
    """Each test gets its own DRY_RUN file."""
    p = tmp_path / "sent.json"
    monkeypatch.setattr(settings, "dry_run_path", str(p))
    yield p


async def test_dry_run_writes_file(_isolate_dry_run):
    meta = await send_report(101, _report())
    assert meta["mode"] == "dry_run"
    assert pathlib.Path(_isolate_dry_run).exists()
    items = json.loads(pathlib.Path(_isolate_dry_run).read_text(encoding="utf-8"))
    assert len(items) == 1
    assert items[0]["incident_id"] == 101
    assert "<b>Инцидент #101</b>" in items[0]["html"]


async def test_dry_run_appends_multiple(_isolate_dry_run):
    await send_report(1, _report())
    await send_report(2, _report())
    await send_report(3, _report())
    items = await read_dry_run_log()
    assert [i["incident_id"] for i in items] == [1, 2, 3]


async def test_dry_run_caps_at_200_records(_isolate_dry_run):
    for i in range(220):
        await send_report(i + 1, _report())
    items = await read_dry_run_log()
    assert len(items) == 200
    # Newest preserved.
    assert items[-1]["incident_id"] == 220
