# One-shot configurator that authenticates against the Zabbix API and creates
# the webhook media type, demo hosts, and the routing action. Idempotent — runs
# on every `docker compose up -d`; safe to re-run.

FROM python:3.12-alpine

WORKDIR /app

RUN pip install --no-cache-dir requests==2.32.3

COPY configure.py /app/configure.py

# The 'config' bind mount is wired in compose.
ENV CONFIG_DIR=/config

ENTRYPOINT ["python", "/app/configure.py"]
