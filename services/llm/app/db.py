"""asyncpg pool for the llm-service — INSERTs into the reports table."""

from __future__ import annotations

import asyncpg

from .settings import settings

_POOL: asyncpg.Pool | None = None


def _strip_driver(url: str) -> str:
    for prefix in ("postgresql+asyncpg://", "postgresql+psycopg://"):
        if url.startswith(prefix):
            return "postgresql://" + url[len(prefix) :]
    return url


async def get_pool() -> asyncpg.Pool:
    global _POOL
    if _POOL is None:
        _POOL = await asyncpg.create_pool(
            dsn=_strip_driver(settings.database_url),
            min_size=1,
            max_size=5,
            command_timeout=10.0,
        )
    return _POOL


async def close_pool() -> None:
    global _POOL
    if _POOL is not None:
        await _POOL.close()
        _POOL = None
