from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import text

from ..db import session_scope
from ..observability import log
from ..repo import enqueue_outbox, get_incident, record_audit

router = APIRouter(prefix="/incidents", tags=["incidents"])


@router.get("/{incident_id}")
async def fetch_incident(incident_id: int) -> dict:
    async with session_scope() as session:
        incident = await get_incident(session, incident_id)
    if not incident:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="incident not found")
    return {k: v for k, v in incident.items()}


@router.post("/{incident_id}/replay", status_code=status.HTTP_202_ACCEPTED)
async def replay_incident(incident_id: int) -> dict[str, str]:
    """Re-emit an outbox entry for an existing incident. Used when downstream pipeline failed."""
    async with session_scope() as session:
        incident = await session.execute(
            text("SELECT id, fingerprint, source, service, severity FROM incidents WHERE id = :id"),
            {"id": incident_id},
        )
        row = incident.mappings().first()
        if not row:
            raise HTTPException(status_code=404, detail="incident not found")

        await enqueue_outbox(session, incident_id, dict(row))
        await record_audit(
            session,
            event_type="incident.replay",
            incident_id=incident_id,
            actor="ingest",
        )
    log.info("ingest.replay", incident_id=incident_id)
    return {"status": "queued", "incident_id": str(incident_id)}
