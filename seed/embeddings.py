"""Embedding helpers shared between seed loader and RAG collector.

The pipeline must work without an OpenAI API key (см. план §"Режим без ключей").
When stub mode is active we emit a deterministic pseudo-vector derived from
SHA-256 of the chunk text — same input always yields the same vector, so
nearest-neighbor retrieval across the seed and the query path stays consistent.
"""

from __future__ import annotations

import hashlib
import logging
import math
import os
from collections.abc import Iterable

LOG = logging.getLogger(__name__)

EMBEDDING_DIM = 1536  # matches text-embedding-3-small and the runbook_chunks column.
DEFAULT_MODEL = "text-embedding-3-small"


def stub_mode_active() -> bool:
    """True if we should generate deterministic pseudo-embeddings."""
    if os.environ.get("OPENAI_STUB_MODE", "").lower() in {"1", "true", "yes"}:
        return True
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key or key in {"sk-stub", "stub", "dummy"}:
        return True
    return False


def _hash_to_vector(text: str, dim: int = EMBEDDING_DIM) -> list[float]:
    """Deterministically map text -> unit vector in R^dim.

    We chain SHA-256 hashes (h_i = SHA256(text || i)) and turn each output byte
    into a centred float in [-0.5, 0.5]. Then L2-normalise to the unit sphere
    so cosine distance behaves sanely.
    """
    bytes_needed = dim
    parts: list[bytes] = []
    seed = text.encode("utf-8")
    counter = 0
    while sum(len(p) for p in parts) < bytes_needed:
        h = hashlib.sha256(seed + counter.to_bytes(4, "big")).digest()
        parts.append(h)
        counter += 1
    raw = b"".join(parts)[:bytes_needed]
    vec = [(b / 255.0) - 0.5 for b in raw]
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def embed_text(text: str) -> list[float]:
    """Single-text embedding wrapper (stub-aware)."""
    return embed_batch([text])[0]


def embed_batch(texts: list[str], *, model: str = DEFAULT_MODEL) -> list[list[float]]:
    """Batch-embed `texts`. Returns one vector per input.

    Uses real OpenAI when a key is present and OPENAI_STUB_MODE is unset;
    otherwise falls back to deterministic pseudo-vectors with a WARNING log.
    """
    if stub_mode_active():
        LOG.warning(
            "embeddings.stub_mode active — using deterministic hash-vectors "
            "(set OPENAI_API_KEY and OPENAI_STUB_MODE=0 for real embeddings)",
        )
        return [_hash_to_vector(t) for t in texts]

    # Real OpenAI path. Imported lazily so the loader can run without the SDK
    # in stub-only environments (e.g. CI without the dependency).
    try:
        from openai import OpenAI  # type: ignore
    except ImportError:  # pragma: no cover — only hit in misconfigured envs
        LOG.error("openai SDK not installed but stub mode is off — falling back to stub")
        return [_hash_to_vector(t) for t in texts]

    base_url = os.environ.get("OPENAI_BASE_URL") or None
    client = OpenAI(base_url=base_url) if base_url else OpenAI()
    response = client.embeddings.create(model=model, input=texts)
    return [item.embedding for item in response.data]


def chunk_text(text: str, *, max_chars: int = 2000, overlap: int = 200) -> list[str]:
    """Naive character-window chunker. ~500 tokens per chunk for English/Russian mix.

    Splitting by characters (not tokens) keeps the loader free of tiktoken dep
    while staying deterministic. The 200-char overlap reduces «lost-in-middle»
    when a section header straddles a chunk boundary.
    """
    text = text.strip()
    if len(text) <= max_chars:
        return [text]
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + max_chars, len(text))
        chunks.append(text[start:end])
        if end == len(text):
            break
        start = end - overlap
    return chunks


def iter_runbook_files(root: str) -> Iterable[tuple[str, str]]:
    """Yield (relative_path, content) for every numbered runbook under `root`.

    We deliberately pick `[0-9]*.md` and not `*.md` to skip meta files like
    `README.md` that document the directory itself.
    """
    import pathlib

    base = pathlib.Path(root)
    for path in sorted(base.glob("[0-9]*.md")):
        yield path.name, path.read_text(encoding="utf-8")
