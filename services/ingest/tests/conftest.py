from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

# Allow "from app.normalize import ..." from tests without installing the package.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures"


@pytest.fixture
def grafana_payload() -> dict:
    return json.loads((FIXTURES / "grafana_alert.json").read_text(encoding="utf-8"))


@pytest.fixture
def grafana_resolved_payload() -> dict:
    return json.loads((FIXTURES / "grafana_alert_resolved.json").read_text(encoding="utf-8"))


@pytest.fixture
def zabbix_payload() -> dict:
    return json.loads((FIXTURES / "zabbix_alert.json").read_text(encoding="utf-8"))


@pytest.fixture
def zabbix_resolved_payload() -> dict:
    return json.loads((FIXTURES / "zabbix_alert_resolved.json").read_text(encoding="utf-8"))
