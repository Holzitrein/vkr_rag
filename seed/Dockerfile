# Lightweight one-shot image for loading runbooks into the RAG store.
# Built on `make seed`, executed via `docker compose run --rm seed`.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# psycopg = sync driver (matches what the loader expects).
# openai is optional at runtime — guarded import — but we ship it so real
# embeddings work the moment a key is provided.
RUN pip install --no-cache-dir \
        "psycopg[binary]>=3.1,<4" \
        "openai>=1.40,<2"

# Loader code + 12 runbook markdowns.
COPY __init__.py embeddings.py load_runbooks.py ./seed/
COPY runbooks ./seed/runbooks

# Make `seed.*` importable (we copy into ./seed and CWD is /app).
ENV PYTHONPATH=/app

CMD ["python", "-m", "seed.load_runbooks", "--root", "/app/seed/runbooks"]
