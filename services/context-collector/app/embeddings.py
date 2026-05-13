"""Stub-aware embedding helper. Mirrors seed/embeddings.py byte-for-byte
so that vectors written during seed match vectors generated for queries.

We intentionally duplicate (not import) the shared module because each
service has its own Docker build context — keeping `app/` self-contained
avoids brittle multi-stage builds. The function is small enough to be
trivially kept in sync; if it diverges, RAG accuracy collapses.
"""

from __future__ import annotations

import hashlib
import logging
import math
import os

LOG = logging.getLogger(__name__)

EMBEDDING_DIM = 1536
DEFAULT_MODEL = "text-embedding-3-small"


def stub_mode_active() -> bool:
    if os.environ.get("OPENAI_STUB_MODE", "").lower() in {"1", "true", "yes"}:
        return True
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    return not key or key in {"sk-stub", "stub", "dummy"}


def _hash_to_vector(text: str, dim: int = EMBEDDING_DIM) -> list[float]:
    parts: list[bytes] = []
    seed = text.encode("utf-8")
    counter = 0
    while sum(len(p) for p in parts) < dim:
        h = hashlib.sha256(seed + counter.to_bytes(4, "big")).digest()
        parts.append(h)
        counter += 1
    raw = b"".join(parts)[:dim]
    vec = [(b / 255.0) - 0.5 for b in raw]
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def embed_text(text: str, *, model: str = DEFAULT_MODEL) -> list[float]:
    if stub_mode_active():
        LOG.warning("embeddings.stub_mode active — query vector is a hash")
        return _hash_to_vector(text)
    try:
        from openai import OpenAI
    except ImportError:
        LOG.error("openai SDK missing while stub mode is off — falling back to stub")
        return _hash_to_vector(text)
    base_url = os.environ.get("OPENAI_BASE_URL") or None
    client = OpenAI(base_url=base_url) if base_url else OpenAI()
    return client.embeddings.create(model=model, input=[text]).data[0].embedding
