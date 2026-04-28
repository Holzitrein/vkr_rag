# syntax=docker/dockerfile:1.6
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY pyproject.toml ./
RUN pip install --no-cache-dir \
        "fastapi>=0.115" \
        "uvicorn[standard]>=0.32" \
        "pydantic>=2.8" \
        "pydantic-settings>=2.5" \
        "structlog>=24.4" \
        "prometheus-client>=0.21" \
        "asyncpg>=0.29" \
        "openai>=1.40" \
        "jinja2>=3.1" \
        "jsonschema>=4.23" \
        "orjson>=3.10"

COPY app ./app
# Prompts and the response JSON Schema are mounted at /app/prompts via
# docker-compose. We deliberately do NOT bake them into the image so that
# template edits land without a rebuild (just `docker compose restart llm`).
RUN mkdir -p /app/prompts

EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=3s --retries=6 --start-period=10s \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/healthz',timeout=2).status==200 else 1)" || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--no-access-log"]
