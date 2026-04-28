from __future__ import annotations

from typing import Literal

from ..db import session_scope
from ..observability import ingest_duplicates_total, ingest_requests_total, log
from ..repo import enqueue_outbox, insert_incident, record_audit
from ..schemas.alert import NormalizedAlert


async def persist_alerts(
    alerts: list[NormalizedAlert], source: Literal["grafana", "zabbix"]
) -> list[int]:
    """Persist a batch of normalized alerts, enqueue outbox entries, return new incident ids."""
    new_ids: list[int] = []
    async with session_scope() as session:
        for alert in alerts:
            incident_id = await insert_incident(session, alert)
            if incident_id is None:
                ingest_duplicates_total.labels(source=source).inc()
                log.info("ingest.duplicate", fingerprint=alert.fingerprint, source=source)
                continue

            await enqueue_outbox(
                session,
                incident_id,
                {
                    "incident_id": incident_id,
                    "fingerprint": alert.fingerprint,
                    "source": alert.source,
                    "service": alert.service,
                    "severity": alert.severity,
                },
            )
            await record_audit(
                session,
                event_type="incident.received",
                incident_id=incident_id,
                actor="ingest",
                payload={"source": alert.source, "service": alert.service},
            )
            new_ids.append(incident_id)
            log.info(
                "ingest.persisted",
                incident_id=incident_id,
                service=alert.service,
                severity=alert.severity,
                status=alert.status,
            )

    ingest_requests_total.labels(source=source, status_code="202").inc()
    return new_ids
