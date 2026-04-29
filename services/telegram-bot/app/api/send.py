"""HTTP /send endpoint that the LLM service calls after persisting a report."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..observability import log
from ..sender import send_report

router = APIRouter()


class SendRequest(BaseModel):
    incident_id: int = Field(..., gt=0)
    report: dict


@router.post("/send")
async def send(req: SendRequest, request: Request) -> dict:
    """Render `req.report` and dispatch to Telegram (or DRY_RUN sink)."""
    bot = getattr(request.app.state, "bot", None)
    try:
        meta = await send_report(req.incident_id, req.report, bot=bot)
    except Exception as exc:  # noqa: BLE001 — surface a 502 so callers can retry
        log.error("api.send_failed", incident_id=req.incident_id, error=str(exc))
        raise HTTPException(status_code=502, detail=f"send failed: {exc}") from exc
    return {"ok": True, "incident_id": req.incident_id, **meta}


@router.get("/sent")
async def sent_log() -> dict:
    """Inspect the DRY_RUN sink (debug aid; harmless when DRY_RUN=0)."""
    from ..sender import read_dry_run_log

    return {"items": await read_dry_run_log()}
