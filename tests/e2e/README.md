# End-to-end pipeline tests

Cross-service tests that exercise the actual ingest → outbox → n8n →
context-collector → llm → telegram-bot path against a running stack. They are
the closest thing to "проверка ФТ" from the diploma's verification matrix.

## Prerequisites

```bash
# 1. Bring everything up (postgres, ingest, llm, ..., n8n, zabbix, demo services)
make up
make demo

# 2. Wait until /healthz is green everywhere (about 1 minute on cold cache)
bash scripts/wait_for_services.sh

# 3. Seed runbooks once (provides the RAG inputs the LLM stub uses for hypothesis #1)
make seed
```

## Run the suite

```bash
make e2e
# or directly:
pytest tests/e2e -v
```

Default behaviour: only `test_synthetic_webhook_to_telegram` runs. It:

1. POSTs `tests/fixtures/grafana_alert.json` (with a randomised alertname so
   the fingerprint dedup doesn't kick in) to `ingest:8010/webhook/grafana`.
2. Waits for a row in `incidents` (≤30s).
3. Waits for a row in `reports` for that incident (≤240s — covers OpenAI call
   or stub).
4. Asserts the report has a non-empty summary, ≥1 hypothesis with sources, a
   valid severity, and a blast_radius block.
5. Polls the telegram-bot's `/sent` endpoint for the dry-run entry and
   asserts the rendered HTML contains the incident header.

Expect ~10s wall time when the LLM is in stub mode (the default).

## Long-running chaos test

```bash
E2E_RUN_CHAOS=1 make e2e
```

Adds `test_chaos_to_telegram` which goes through the *real* alerting path:
chaos-controller → demo service starts misbehaving → Prometheus rule fires →
Alertmanager routes to ingest → outbox → n8n → ... . The Prometheus
evaluation interval pushes total wall time to 2-4 minutes.

Override the scenario with `E2E_CHAOS_SCENARIO=order-latency`, see
`services/demo-stand/chaos-controller/app/main.py` for the full list.

## Tunables (env vars)

| Var | Default | Notes |
|-----|---------|-------|
| `E2E_INGEST_URL` | `http://localhost:8010` | …and `_LLM_URL`, `_COLLECTOR_URL`, `_TELEGRAM_URL`, `_CHAOS_URL` |
| `E2E_DATABASE_URL` | `postgresql://incident:incident@localhost:5432/incident_db` | asyncpg-style URL (no driver prefix) |
| `E2E_WAIT_HEALTH_SECONDS` | `180` | Per-service healthz wait at session start |
| `E2E_PIPELINE_TIMEOUT_SECONDS` | `240` | How long to wait for a report to land |
| `E2E_RUN_CHAOS` | `0` | Set to `1` to opt into the slow chaos path |
| `E2E_CHAOS_SCENARIO` | `payment-5xx` | Any scenario the chaos-controller knows |

## Failure modes & where to look

| Symptom | Probable cause | Where to look |
|---------|----------------|---------------|
| `wait_for_stack` times out | Stack not running or healthz failing | `docker compose -p alert-fin ps`, `docker compose logs <service>` |
| Incident appears, no report after 240s | LLM service stuck or OpenAI key broken with stub disabled | `docker compose logs llm`, expect `llm.startup` then `/generate` lines |
| Report exists but no telegram entry | n8n workflow inactive, or telegram-bot crashed | n8n UI http://localhost:5678 → Executions; `docker compose logs telegram-bot` |
| `report.llm_failed=true` and you didn't expect it | Validation failed, fallback report swapped in | `docker compose logs llm \| grep validation_failed` |
