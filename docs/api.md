# HTTP API сервисов

Каждый Python-сервис собран на FastAPI и автоматически генерирует Swagger UI по адресу `/docs` и OpenAPI JSON по `/openapi.json`. Этот документ — индекс точек входа: что какой сервис принимает, на каком порту и где смотреть детальные схемы.

Все примеры запросов выполняются с хост-машины (Docker Desktop пробрасывает порты на `localhost`).

## ingest — приём webhook'ов

| Свойство             | Значение                                |
|----------------------|------------------------------------------|
| Контейнер            | `alert-fin-ingest`                       |
| Порт                 | `8010` (внутри сети — `ingest:8000`)     |
| Swagger              | http://localhost:8010/docs               |
| OpenAPI JSON         | http://localhost:8010/openapi.json       |
| Health               | `GET /healthz`                           |
| Метрики              | `GET /metrics` (Prometheus exposition)   |

### Эндпоинты

| Метод | Путь                  | Назначение                                      |
|------:|-----------------------|--------------------------------------------------|
| POST  | `/webhook/grafana`    | Принимает Grafana Alerting / Alertmanager webhook v1. Возвращает 202 сразу, обработка в BackgroundTasks. |
| POST  | `/webhook/zabbix`     | Принимает Zabbix media-type webhook (формат описан в [`infra/zabbix/webhook-media.json`](../infra/zabbix/webhook-media.json)). |
| GET   | `/healthz`            | Лёгкий ping; используется compose healthcheck'ами. |
| GET   | `/metrics`            | Prometheus-метрики: `ingest_requests_total{source}`, `ingest_duplicates_total{source}`, `outbox_pending`, `outbox_sent_total{status}`. |

### Пример

```bash
curl -X POST http://localhost:8010/webhook/grafana \
  -H 'content-type: application/json' \
  -d @tests/fixtures/grafana_alert.json
# → 202 Accepted
```

Если задан `WEBHOOK_SECRET` в `.env`, нужно добавить заголовок:
```
X-Signature: sha256=<hmac_sha256(body, secret)>
```

## context-collector — сбор контекста

| Свойство             | Значение                                |
|----------------------|------------------------------------------|
| Контейнер            | `alert-fin-context-collector`            |
| Порт                 | `8020` (внутри сети — `context-collector:8000`) |
| Swagger              | http://localhost:8020/docs               |
| OpenAPI JSON         | http://localhost:8020/openapi.json       |
| Health               | `GET /healthz`                           |
| Метрики              | `GET /metrics`                           |

### Эндпоинты

| Метод | Путь        | Назначение |
|------:|-------------|------------|
| POST  | `/collect`  | Принимает `{incident_id: int}`, возвращает `ContextBundle` (логи + метрики + RAG-чанки + meta). |
| GET   | `/healthz`  | Ping. |
| GET   | `/metrics`  | `context_collect_total{source,status}`, `context_collect_duration_seconds`, `context_tokens_estimated`. |

### Пример

```bash
curl -X POST http://localhost:8020/collect \
  -H 'content-type: application/json' \
  -d '{"incident_id": 1}' | jq .
```

Тюнинг через env: `LOGS_BACKEND=loki|elastic`, `LLM_PROMPT_BUDGET_TOKENS`, `RAG_TOP_K`, `LOGS_LOOKBACK_MINUTES`.

## llm — генерация отчёта

| Свойство             | Значение                                |
|----------------------|------------------------------------------|
| Контейнер            | `alert-fin-llm`                          |
| Порт                 | `8030` (внутри сети — `llm:8000`)        |
| Swagger              | http://localhost:8030/docs               |
| OpenAPI JSON         | http://localhost:8030/openapi.json       |
| Health               | `GET /healthz`                           |
| Метрики              | `GET /metrics`                           |

### Эндпоинты

| Метод | Путь        | Назначение |
|------:|-------------|------------|
| POST  | `/generate` | Принимает `{incident_id, context_bundle}`, валидирует ответ модели, сохраняет `IncidentReport` в БД, возвращает его. |
| GET   | `/healthz`  | Ping. |
| GET   | `/metrics`  | `llm_calls_total{status}`, `llm_input_tokens_total`, `llm_output_tokens_total`, `llm_latency_seconds_bucket`, `stub_mode_active{component="llm"}`. |

### Пример

```bash
curl -X POST http://localhost:8030/generate \
  -H 'content-type: application/json' \
  -d '{
        "incident_id": 1,
        "context_bundle": {
          "logs": [], "metrics": [], "rag_chunks": [],
          "collection_meta": {"errors": []}
        }
      }' | jq .
```

В стабовом режиме (`OPENAI_STUB_MODE=1`) ответ детерминирован и не идёт во внешние сети.

## telegram-bot — доставка

| Свойство             | Значение                                |
|----------------------|------------------------------------------|
| Контейнер            | `alert-fin-telegram-bot`                 |
| Порт                 | `8040` (внутри сети — `telegram-bot:8000`) |
| Swagger              | http://localhost:8040/docs               |
| OpenAPI JSON         | http://localhost:8040/openapi.json       |
| Health               | `GET /healthz`                           |
| Метрики              | `GET /metrics`                           |

### Эндпоинты

| Метод | Путь        | Назначение |
|------:|-------------|------------|
| POST  | `/send`     | Принимает `{incident_id, report}` от n8n. При `TELEGRAM_DRY_RUN=1` пишет в `/tmp/sent.json`; иначе — `bot.send_message`. |
| GET   | `/sent`     | Возвращает содержимое DRY_RUN-сосуда (`{"items": [...]}`). Удобно для e2e-теста и `make sent`. |
| GET   | `/healthz`  | Ping. |
| GET   | `/metrics`  | `telegram_send_total{status}`, `stub_mode_active{component="telegram"}`. |

Также работает Telegram-бот long-polling с командами `/start`, `/help`, `/history`, `/incident <id>` — это не HTTP API, а отдельный канал.

### Пример

```bash
curl -X POST http://localhost:8040/send \
  -H 'content-type: application/json' \
  -d '{
        "incident_id": 1,
        "report": {"summary": "Тест", "severity_assessment": "sev3",
                   "hypotheses": [], "recommended_actions": [],
                   "blast_radius": {"affected_services": [], "user_impact": "—"},
                   "overall_confidence": 0.5, "llm_failed": false}
      }'
# В DRY_RUN режиме появится строка в /tmp/sent.json
make sent | tail -1
```

## demo-стенд (опционально)

Поднимается через `make demo` (overlay `docker-compose.demo.yml`). Все эндпоинты — для имитации поломок и нагрузки.

| Сервис             | Порт | Эндпоинты                                          |
|--------------------|-----:|----------------------------------------------------|
| frontend-bff       | 8081 | `POST /checkout`, `GET /healthz`, `GET /metrics`, `POST /_chaos/<flag>` |
| order-service      | 8082 | `POST /create_order`, `/healthz`, `/metrics`, `/_chaos/<flag>` |
| payment-service    | 8083 | `POST /charge`, `/healthz`, `/metrics`, `/_chaos/<flag>` |
| inventory-service  | 8084 | `POST /reserve`, `/healthz`, `/metrics`, `/_chaos/<flag>` |
| chaos-controller   | 8090 | `POST /trigger/<scenario>`, `POST /recover`, `GET /scenarios` |

Полный список сценариев — в [`demo-scenarios.md`](demo-scenarios.md#доступные-сценарии-полный-список) или через:
```bash
curl http://localhost:8090/scenarios | jq .
```

## Инфраструктурные UI

| Сервис         | URL                       | Логин/пароль      | Назначение |
|----------------|---------------------------|-------------------|------------|
| Grafana        | http://localhost:3000     | admin / admin     | Дашборды, datasources, Grafana Alerting |
| Prometheus     | http://localhost:9090     | —                 | Tarrgets, /alerts, /graph |
| Alertmanager   | http://localhost:9093     | —                 | Routing tree, активные алерты |
| n8n            | http://localhost:5678     | admin / admin     | Workflow editor, Executions |
| Zabbix         | http://localhost:8080     | Admin / zabbix    | Hosts, Triggers, Actions |
| Kibana (opt)   | http://localhost:5601     | —                 | Discover по индексам `logs-*` |
| Loki API       | http://localhost:3100     | —                 | LogQL через `/loki/api/v1/query` |
| Elasticsearch (opt) | http://localhost:9200| —                 | REST API |

## Метрики системы (Prometheus)

Полный список собирается на http://localhost:9090/targets. Ключевые серии для дашборд:

| Метрика                              | Источник           | Значение |
|--------------------------------------|--------------------|----------|
| `ingest_requests_total{source}`      | ingest             | Счётчик webhook'ов по источнику |
| `ingest_duplicates_total{source}`    | ingest             | Сколько было отфильтровано fingerprint'ом |
| `outbox_pending`                     | ingest             | Глубина очереди в outbox |
| `outbox_sent_total{status}`          | ingest             | Доставка в n8n: `ok` / `failed` |
| `context_collect_duration_seconds`   | context-collector  | Гистограмма /collect |
| `context_collect_total{source,status}` | context-collector | Успешность каждого коллектора |
| `llm_calls_total{status}`            | llm                | `ok` / `validation_failed` / `error` / `stub` |
| `llm_input_tokens_total`             | llm                | Кумулятивные токены |
| `llm_output_tokens_total`            | llm                | Кумулятивные токены |
| `llm_latency_seconds_bucket`         | llm                | Гистограмма /generate |
| `telegram_send_total{status}`        | telegram-bot       | `ok` / `failed` |
| `stub_mode_active{component}`        | все                | 1 = в стабе, 0 = реальный режим |

Ровно по этим метрикам построены дашборды [`infra/grafana/dashboards/incident_pipeline.json`](../infra/grafana/dashboards/incident_pipeline.json) и [`llm_costs.json`](../infra/grafana/dashboards/llm_costs.json).
