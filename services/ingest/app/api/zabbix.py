from __future__ import annotations

import json

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, status

from ..normalize import normalize_zabbix
from ..observability import ingest_parse_errors_total
from ..security import verify_hmac
from ._common import persist_alerts

router = APIRouter(tags=["webhook"])


@router.post("/webhook/zabbix", status_code=status.HTTP_202_ACCEPTED)
async def receive_zabbix(request: Request, background: BackgroundTasks) -> dict[str, str]:
    body = await request.body()
    await verify_hmac(request, body)

    try:
        payload = json.loads(body or b"{}")
    except json.JSONDecodeError as exc:
        ingest_parse_errors_total.labels(source="zabbix").inc()
        raise HTTPException(status_code=400, detail=f"invalid json: {exc}") from exc

    try:
        alerts = normalize_zabbix(payload)
    except Exception as exc:  # noqa: BLE001
        ingest_parse_errors_total.labels(source="zabbix").inc()
        raise HTTPException(status_code=400, detail=f"normalization failed: {exc}") from exc

    background.add_task(persist_alerts, alerts, "zabbix")
    return {"status": "accepted", "count": str(len(alerts))}
