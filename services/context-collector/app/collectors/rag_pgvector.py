"""Retrieve top-K runbook chunks closest to the incident summary."""

from __future__ import annotations

from ..db import get_pool
from ..embeddings import embed_text
from ..schemas import IncidentSummary, RagChunk
from ..settings import settings

# pgvector cosine distance <-> operator: lower = closer.
# Similarity = 1 - distance.
QUERY_SQL = """
SELECT
    rb.id          AS runbook_id,
    rb.title       AS title,
    rb.source_path AS source_path,
    rc.chunk_index AS chunk_index,
    1 - (rc.embedding <=> $1::vector) AS similarity,
    rc.content     AS content
FROM runbook_chunks rc
JOIN runbooks rb ON rb.id = rc.runbook_id
ORDER BY rc.embedding <=> $1::vector
LIMIT $2
"""


def _vec_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{v:.6f}" for v in vec) + "]"


def _query_text(incident: IncidentSummary) -> str:
    """Build the text we embed to search the runbook store.

    We deliberately concatenate the structured fields so the same alert
    consistently matches the same runbook regardless of the raw payload.
    """
    parts = [
        incident.summary,
        incident.description or "",
        f"service={incident.service}",
        f"severity={incident.severity}",
        f"source={incident.source}",
    ]
    for k, v in sorted(incident.labels.items()):
        parts.append(f"{k}={v}")
    return "\n".join(p for p in parts if p)


async def collect_rag(incident: IncidentSummary) -> list[RagChunk]:
    pool = await get_pool()
    query_text = _query_text(incident)
    vec = embed_text(query_text)

    async with pool.acquire() as conn:
        rows = await conn.fetch(QUERY_SQL, _vec_literal(vec), settings.rag_top_k)

    chunks: list[RagChunk] = []
    for row in rows:
        sim = float(row["similarity"])
        if sim < settings.rag_min_similarity:
            continue
        chunks.append(
            RagChunk(
                runbook_id=int(row["runbook_id"]),
                title=row["title"],
                source_path=row["source_path"],
                chunk_index=int(row["chunk_index"]),
                similarity=sim,
                content=row["content"],
            ),
        )
    return chunks
