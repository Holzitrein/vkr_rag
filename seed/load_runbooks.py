"""Load runbook markdown files into the `runbooks` and `runbook_chunks` tables.

Idempotent: re-running upserts on `source_path` and replaces the chunks for that
runbook. Safe to run on every CI build.

Usage (inside the ingest container):
    python -m seed.load_runbooks --root /app/seed/runbooks

Outside docker (for local dev):
    DATABASE_URL_SYNC=postgresql+psycopg://... uv run python -m seed.load_runbooks
"""

from __future__ import annotations

import argparse
import logging
import os
import pathlib
import re
import sys

import psycopg
from psycopg.rows import dict_row

from seed.embeddings import (
    EMBEDDING_DIM,
    chunk_text,
    embed_batch,
    iter_runbook_files,
    stub_mode_active,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
LOG = logging.getLogger("seed.load_runbooks")

DEFAULT_ROOT = pathlib.Path(__file__).parent / "runbooks"

UPSERT_RUNBOOK_SQL = """
INSERT INTO runbooks (title, source_path, content, content_hash, updated_at)
VALUES (%(title)s, %(source_path)s, %(content)s, %(content_hash)s, now())
ON CONFLICT (source_path)
DO UPDATE SET
    title = EXCLUDED.title,
    content = EXCLUDED.content,
    content_hash = EXCLUDED.content_hash,
    updated_at = now()
RETURNING id, (xmax = 0) AS inserted;
"""

DELETE_OLD_CHUNKS_SQL = "DELETE FROM runbook_chunks WHERE runbook_id = %(runbook_id)s;"

INSERT_CHUNK_SQL = """
INSERT INTO runbook_chunks (runbook_id, chunk_index, content, embedding, token_count)
VALUES (%(runbook_id)s, %(chunk_index)s, %(content)s, %(embedding)s, %(token_count)s);
"""


def _extract_title(content: str, fallback: str) -> str:
    """Pull the first H1 from the markdown, fall back to filename without ext."""
    m = re.search(r"^#\s+(.+)$", content, re.MULTILINE)
    if m:
        return m.group(1).strip()
    return fallback.removesuffix(".md").replace("-", " ").title()


def _content_hash(content: str) -> str:
    import hashlib

    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _vector_literal(vec: list[float]) -> str:
    """pgvector accepts text literal '[v1,v2,...]'; psycopg sends as parameter."""
    return "[" + ",".join(f"{v:.6f}" for v in vec) + "]"


def _connect() -> psycopg.Connection:
    """Build a sync psycopg connection from DATABASE_URL_SYNC.

    We accept SQLAlchemy-style URLs (`postgresql+psycopg://...`) and strip the
    driver prefix, since psycopg only understands the bare scheme.
    """
    url = os.environ.get("DATABASE_URL_SYNC") or os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL_SYNC (or DATABASE_URL) must be set")
    if url.startswith("postgresql+psycopg://"):
        url = "postgresql://" + url[len("postgresql+psycopg://") :]
    elif url.startswith("postgresql+asyncpg://"):
        url = "postgresql://" + url[len("postgresql+asyncpg://") :]
    return psycopg.connect(url, autocommit=False, row_factory=dict_row)


def load(root: pathlib.Path) -> dict:
    """Load every *.md in `root` into runbooks + runbook_chunks. Returns stats."""
    if not root.exists():
        raise SystemExit(f"Runbook directory not found: {root}")

    LOG.info("seed.start", extra={"root": str(root), "stub_mode": stub_mode_active()})
    runbook_count = 0
    chunk_count = 0
    inserted = 0
    updated = 0

    with _connect() as conn:
        with conn.cursor() as cur:
            for name, content in iter_runbook_files(str(root)):
                title = _extract_title(content, name)
                source_path = f"seed/runbooks/{name}"
                params = {
                    "title": title,
                    "source_path": source_path,
                    "content": content,
                    "content_hash": _content_hash(content),
                }
                cur.execute(UPSERT_RUNBOOK_SQL, params)
                row = cur.fetchone()
                runbook_id = row["id"]
                was_inserted = bool(row["inserted"])
                inserted += int(was_inserted)
                updated += int(not was_inserted)
                runbook_count += 1

                # Replace chunks for this runbook (simple, idempotent).
                cur.execute(DELETE_OLD_CHUNKS_SQL, {"runbook_id": runbook_id})

                chunks = chunk_text(content)
                vectors = embed_batch(chunks)
                if any(len(v) != EMBEDDING_DIM for v in vectors):
                    raise RuntimeError(
                        f"embedding dim mismatch for {source_path}: "
                        f"got {len(vectors[0])}, expected {EMBEDDING_DIM}",
                    )
                for idx, (chunk, vec) in enumerate(zip(chunks, vectors)):
                    cur.execute(
                        INSERT_CHUNK_SQL,
                        {
                            "runbook_id": runbook_id,
                            "chunk_index": idx,
                            "content": chunk,
                            "embedding": _vector_literal(vec),
                            "token_count": len(chunk) // 4,  # rough char/4 heuristic
                        },
                    )
                    chunk_count += 1
                LOG.info(
                    "seed.runbook_loaded",
                    extra={
                        "title": title,
                        "source_path": source_path,
                        "chunks": len(chunks),
                        "action": "inserted" if was_inserted else "updated",
                    },
                )
        conn.commit()

    stats = {
        "runbooks_total": runbook_count,
        "runbooks_inserted": inserted,
        "runbooks_updated": updated,
        "chunks_total": chunk_count,
        "stub_mode": stub_mode_active(),
    }
    LOG.info("seed.done %s", stats)
    return stats


def main() -> int:
    parser = argparse.ArgumentParser(description="Load runbooks into Postgres + pgvector")
    parser.add_argument(
        "--root",
        type=pathlib.Path,
        default=DEFAULT_ROOT,
        help="Directory containing *.md runbook files",
    )
    args = parser.parse_args()
    load(args.root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
