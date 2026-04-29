"""Insert the generated report into the `reports` table and return its id."""

from __future__ import annotations

import json

from .db import get_pool

INSERT_SQL = """
INSERT INTO reports (
    incident_id, report, llm_model, prompt_version,
    input_tokens, output_tokens, latency_ms, llm_failed
)
VALUES ($1, $2::jsonb, $3, $4, $5, $6, $7, $8)
RETURNING id, created_at
"""


async def save_report(
    *,
    incident_id: int,
    report: dict,
    llm_model: str,
    prompt_version: str,
    input_tokens: int,
    output_tokens: int,
    latency_ms: int,
    llm_failed: bool,
) -> tuple[int, str]:
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            INSERT_SQL,
            incident_id,
            json.dumps(report, ensure_ascii=False),
            llm_model,
            prompt_version,
            input_tokens,
            output_tokens,
            latency_ms,
            llm_failed,
        )
    return int(row["id"]), row["created_at"].isoformat()
