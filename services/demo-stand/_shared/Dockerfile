# syntax=docker/dockerfile:1.6
# Used by every demo microservice. Build context = services/demo-stand/, build-arg SERVICE
# selects which subdir to copy as the app.
FROM python:3.12-slim

ARG SERVICE
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    SERVICE_NAME=${SERVICE}

WORKDIR /app

RUN pip install --no-cache-dir \
        "fastapi>=0.115" \
        "uvicorn[standard]>=0.32" \
        "httpx>=0.27" \
        "structlog>=24.4" \
        "prometheus-client>=0.21" \
        "asyncpg>=0.29" \
        "sqlalchemy>=2.0"

COPY _shared ./_shared
COPY ${SERVICE}/app ./app

EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --retries=6 --start-period=15s \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/healthz',timeout=2).status==200 else 1)" || exit 1

# Make _shared importable as a top-level package.
ENV PYTHONPATH=/app

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
