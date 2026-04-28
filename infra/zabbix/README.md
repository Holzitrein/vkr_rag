# Zabbix integration

Zabbix is the second alert source after Grafana/Alertmanager. It runs in
docker-compose alongside everything else and is auto-configured on every
`docker compose up -d` to monitor the demo microservices and forward firing
problems to the ingest service.

## Topology

```
zabbix-agent2 ──┐
                ├──► zabbix-server ──► zabbix-db (Postgres 16)
zabbix-web ─────┘         │
                          │   problem fires (severity ≥ Warning, host group "Alert-Fin Demo")
                          ▼
                "Alert-Fin Webhook" media type (JS)
                          │ HTTP POST
                          ▼
                    ingest:8000/webhook/zabbix
                          │
                          └──► incidents (source='zabbix')
```

Containers:
- `zabbix-db` — Postgres 16 dedicated to Zabbix's own state.
- `zabbix-server` — port 10051 (agents).
- `zabbix-web` — UI + API on `http://localhost:8080` (default Admin/zabbix).
- `zabbix-agent` — self-monitoring of the server.
- `zabbix-config` — one-shot configurator (idempotent).

## What gets configured

Sources of truth in this directory:

| File | Purpose |
|------|---------|
| `webhook-media.json` | Media type definition + JS body that POSTs to `ingest:8000/webhook/zabbix`. Body keys match `services/ingest/app/normalize.py::normalize_zabbix`. |
| `hosts.json` | List of demo hosts to register, each with one HTTP-agent item on `/healthz` and a "host unreachable" trigger. |
| `autoconfig/configure.py` | Runs the API calls. Idempotent: looks up by name and `update`s if it exists, else `create`s. |

Configured artifacts (after first successful run):
1. Host group **Alert-Fin Demo**.
2. Media type **Alert-Fin Webhook** attached to the **Admin** user.
3. Hosts **payment-service**, **order-service**, **inventory-service**, **frontend-bff** — each with item `web.healthz[<host>]` (HTTP agent → status code) and trigger "*<host>* unreachable" (3 failed checks in a row, ~90s).
4. Action **Alert-Fin send to ingest** — fires on Trigger problem, severity ≥ Warning, host group = Alert-Fin Demo, sends via the webhook media. Recovery message also wired.

## Manual verification

```bash
# 1. Confirm config ran clean
docker compose -p alert-fin logs zabbix-config | tail -40
# Look for: "Zabbix configuration done."

# 2. UI: http://localhost:8080  (Admin / zabbix)
#    Configuration → Hosts → 4 demo hosts with green availability

# 3. Trigger a real failure
docker compose -p alert-fin --profile demo stop payment-service

# 4. Within ~1.5 min, expect a new row:
docker compose -p alert-fin exec postgres \
  psql -U incident -d incident_db \
  -c "SELECT id, source, service, severity, summary FROM incidents WHERE source='zabbix' ORDER BY id DESC LIMIT 5;"

# 5. Bring the service back; recovery webhook lands as status='resolved'
docker compose -p alert-fin --profile demo start payment-service
```

## Re-running the configurator

It's a separate compose service (`zabbix-config`) and `restart: "no"`, so by
default it runs once per `up -d` and exits. To force a re-run after editing
either JSON config:

```bash
docker compose -p alert-fin up -d --force-recreate zabbix-config
```

## Why a separate Postgres for Zabbix?

The main `postgres` service holds `incident_db`, owned by the Alembic
migrations under `infra/postgres/`. Mixing Zabbix's own schema in there
would mean: two schema migrators, role conflicts, and a single point of
failure across both monitoring and analysis. A dedicated `zabbix-db`
container costs ~50 MB of RAM and keeps the failure domains clean.
