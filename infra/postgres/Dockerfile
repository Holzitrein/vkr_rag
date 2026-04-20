# syntax=docker/dockerfile:1.6
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY pyproject.toml ./
RUN pip install --no-cache-dir \
        "alembic>=1.13" \
        "sqlalchemy>=2.0" \
        "psycopg[binary]>=3.1" \
        "pgvector>=0.3"

COPY alembic.ini env.py script.py.mako ./
COPY migrations ./migrations

CMD ["alembic", "upgrade", "head"]
