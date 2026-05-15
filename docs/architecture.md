# Архитектура системы

Документ описывает фактическую реализацию ИАС: какие сервисы крутятся в `docker compose`, кто кого зовёт, какие у них контракты и где в репозитории искать соответствующий код. Концептуальное обоснование выбора компонентов — в §2 диссертации; здесь — техническая «карта местности».

## Общая картина

```mermaid
flowchart TD
    subgraph Sources["Источники алертов"]
        Graf["Grafana Alerting<br/>(8.x → webhook)"]
        AM["Alertmanager<br/>(Prometheus rules)"]
        Zbx["Zabbix 7.0<br/>(media type webhook)"]
    end

    subgraph Core["Core pipeline"]
        Ing["ingest:8010<br/>FastAPI<br/>services/ingest"]
        Out["outbox<br/>(PG table + worker)"]
        N8N["n8n:5678<br/>workflow"]
        CC["context-collector:8020<br/>FastAPI<br/>services/context-collector"]
        LLM["llm:8030<br/>FastAPI + Anthropic<br/>services/llm"]
        TG["telegram-bot:8040<br/>aiogram + FastAPI<br/>services/telegram-bot"]
    end

    subgraph Data["Хранилища"]
        PG[("postgres:5432<br/>incident_db<br/>+ pgvector")]
        Loki[("loki:3100<br/>логи")]
        Prom[("prometheus:9090<br/>метрики")]
        ES[("elasticsearch:9200<br/>опц., overlay")]
    end

    subgraph Demo["Демо-стенд (overlay)"]
        FE["frontend-bff:8081"]
        Order["order-service:8082"]
        Pay["payment-service:8083"]
        Inv["inventory-service:8084"]
        Chaos["chaos-controller:8090"]
    end

    Graf -->|POST /webhook/grafana| Ing
    AM -->|POST /webhook/grafana| Ing
    Zbx -->|POST /webhook/zabbix| Ing

    Ing -->|INSERT| PG
    Ing -->|enqueue| Out
    Out -->|POST /webhook/incident| N8N

    N8N -->|POST /collect| CC
    N8N -->|POST /generate| LLM
    N8N -->|POST /send| TG

    CC -->|LogQL| Loki
    CC -->|PromQL| Prom
    CC -->|pgvector ANN| PG
    CC -.->|опционально| ES

    LLM -->|messages.create<br/>+ tool input_schema| Claude(("Anthropic<br/>claude-sonnet-4-6"))
    LLM -->|INSERT report| PG

    TG -->|sendMessage| TGAPI(("Telegram Bot API"))
    TG -->|/tmp/sent.json| Sink["DRY_RUN sink"]

    Demo -.->|/metrics| Prom
    Demo -.->|stdout| Loki
    Demo -.->|stdout| ES
    Chaos -->|HTTP /_chaos/*| Demo
```

Жирные стрелки — путь алерта в happy path. Пунктирные — мониторинг/наблюдаемость.

## Поток данных «от webhook до Telegram»

Для одного инцидента pipeline проходит 7 чётко выделимых шагов. Бюджет от webhook до сообщения в Telegram — **≤ 240 секунд** (см. §6.5 диссертации); в стабовом режиме на ноутбуке укладывается в 8–15 секунд.

### Шаг 1 — Приём webhook
- Входная точка: [`services/ingest/app/api/grafana.py`](../services/ingest/app/api/grafana.py), [`services/ingest/app/api/zabbix.py`](../services/ingest/app/api/zabbix.py).
- HTTP `POST /webhook/{grafana|zabbix}` → ранний `202 Accepted`. Парсинг и запись в БД делаются в `BackgroundTasks`, чтобы upstream-получатель никогда не таймаутил.
- Опциональная HMAC-проверка тела: если задан `WEBHOOK_SECRET`, заголовок `X-Signature: sha256=…` обязателен.

### Шаг 2 — Нормализация и дедупликация
- [`services/ingest/app/normalize.py`](../services/ingest/app/normalize.py) приводит и Grafana-формат `alerts[]`, и Zabbix-формат media-type к единой Pydantic-модели `NormalizedAlert` (см. [`schemas/alert.py`](../services/ingest/app/schemas/alert.py)).
- Fingerprint = `sha256(source + service + alertname + starts_at_minute)` — стабильный идентификатор; повторный POST за ту же минуту не создаёт дубликатов в `incidents` (UNIQUE constraint `(fingerprint, received_at)`).

### Шаг 3 — Persist + outbox
- INSERT в партицированную таблицу `incidents` (см. [`docs/data-model.md`](data-model.md)).
- В той же транзакции INSERT в `outbox` — реализация transactional outbox, чтобы отправка в n8n никогда не «потерялась», даже если ingest упадёт сразу после ответа клиенту.
- Фоновый воркер [`services/ingest/app/outbox.py`](../services/ingest/app/outbox.py) опрашивает `outbox` каждую секунду, POST'ит на `N8N_WEBHOOK_URL`, помечает `processed_at` или инкрементит `attempts` с экспоненциальным backoff'ом (до 60 с).

### Шаг 4 — n8n как оркестратор
- Workflow [`n8n/workflows/incident-pipeline.json`](../n8n/workflows/incident-pipeline.json):
  1. `Webhook` — принимает `{incident_id}` от outbox-воркера, отдаёт `202` сразу.
  2. `Collect Context` — HTTP-нода в `http://context-collector:8000/collect` с бюджетом 35 с.
  3. `LLM Generate` — HTTP-нода в `http://llm:8000/generate` с бюджетом 60 с, тело собирается через `JSON.stringify($json.bundle)`.
  4. `IF llm_failed` — ветвление на «happy path» или «fallback».
  5. `Telegram (Happy)` / `Telegram (Fallback)` — HTTP-нода в `http://telegram-bot:8000/send`.
- При любой непойманной ошибке срабатывает `errorWorkflow: "incident-pipeline-errors"` ([`incident-pipeline-errors.json`](../n8n/workflows/incident-pipeline-errors.json)) — синтезирует fallback-отчёт и шлёт его в Telegram, чтобы on-call всё равно получил уведомление.
- Workflow'ы импортируются автоматически на старте через [`n8n/entrypoint.sh`](../n8n/entrypoint.sh) — операция идемпотентна (n8n upsert'ит по id).

### Шаг 5 — Сбор контекста
- [`services/context-collector/app/coordinator.py`](../services/context-collector/app/coordinator.py) запускает `asyncio.gather(return_exceptions=True)` по всем коллекторам:
  - `collectors/logs_loki.py` — LogQL `{service="<svc>"}` за окно `[starts_at-5m, starts_at+1m]`.
  - `collectors/logs_elastic.py` — альтернатива через ES, активируется при `LOGS_BACKEND=elastic`.
  - `collectors/metrics_prom.py` — набор PromQL-запросов по сервису (RPS, error rate, p95, CPU, mem).
  - `collectors/rag_pgvector.py` — top-K поиск по `runbook_chunks` с `vector_cosine_ops` (HNSW).
- Каждый коллектор обёрнут в `asyncio.wait_for(timeout=30)`. Падение одного коллектора не валит всю операцию: ошибка пишется в `collection_meta.errors` и pipeline продолжается с тем, что собрали.
- Бюджет токенов: tiktoken-оценка суммарного бандла; при превышении логи усекаются (берутся последние строки), метрики — последние N точек, RAG — top-3.

### Шаг 6 — Генерация отчёта LLM
- [`services/llm/app/prompt_builder.py`](../services/llm/app/prompt_builder.py) рендерит [`prompts/system_v1.md`](../prompts/system_v1.md) + [`prompts/user_template_v1.md`](../prompts/user_template_v1.md) (Jinja2) с подставленным `ContextBundle`.
- [`llm_client.py`](../services/llm/app/llm_client.py) вызывает `messages.create(...)` с одним инструментом `submit_incident_report`, чьё `input_schema` = [`prompts/response_schema_v1.json`](../prompts/response_schema_v1.json), и `tool_choice` форсит модель его вызвать. Структурированный объект читается из `tool_use` блока — никакого пост-парсинга.
- `ANTHROPIC_BASE_URL` позволяет указать любой Anthropic-совместимый прокси (например `https://apistore.space/v1`); пусто — официальный `api.anthropic.com`.
- Если `OPENAI_STUB_MODE=1` или ключ пуст — возвращается детерминированно сгенерированный валидный JSON (top-1 RAG chunk → первая гипотеза, summary из алерта). Метрика `stub_mode_active{component="llm"}=1` индицирует, что мы в стабе.
- [`validator.py`](../services/llm/app/validator.py) повторно валидирует ответ через `jsonschema` + бизнес-правила. При невалидности — fallback-отчёт с `llm_failed=true`.
- [`persistence.py`](../services/llm/app/persistence.py) сохраняет JSONB в `reports` вместе с телеметрией (`prompt_version`, `input_tokens`, `output_tokens`, `latency_ms`, `llm_model`).

### Шаг 7 — Доставка в Telegram
- [`services/telegram-bot/app/api/send.py`](../services/telegram-bot/app/api/send.py) принимает `{incident_id, report}` от n8n.
- [`formatters.py`](../services/telegram-bot/app/formatters.py) рендерит HTML-сообщение: эмодзи по severity, префикс `⚠ Низкая уверенность` при `llm_failed=true` или `overall_confidence < 0.4`.
- При `TELEGRAM_DRY_RUN=1` — append-запись в `/tmp/sent.json` (виден через `make sent`); иначе — реальный `bot.send_message` через aiogram 3.
- Бот параллельно держит long-polling: команды `/start`, `/help`, `/history`, `/incident <id>` — для on-call'а смотреть последние отчёты.

## Соответствие 7 интеграциям (§2.1.4 диссертации)

| #  | Интеграция                              | Где реализована                                                                                       | Контракт                                              |
|----|-----------------------------------------|-------------------------------------------------------------------------------------------------------|-------------------------------------------------------|
| 1  | Grafana / Alertmanager → ingest         | [`services/ingest/app/api/grafana.py`](../services/ingest/app/api/grafana.py)                         | Webhook v1, JSON `{alerts:[...]}`                     |
| 2  | Zabbix → ingest                         | [`services/ingest/app/api/zabbix.py`](../services/ingest/app/api/zabbix.py) + [`infra/zabbix/webhook-media.json`](../infra/zabbix/webhook-media.json) | Media type webhook (HTTPS POST с macros) |
| 3  | ingest → n8n                            | [`services/ingest/app/outbox.py`](../services/ingest/app/outbox.py) → [`n8n/workflows/incident-pipeline.json`](../n8n/workflows/incident-pipeline.json) | POST `{incident_id}` (transactional outbox) |
| 4  | n8n → context-collector                 | [`incident-pipeline.json`](../n8n/workflows/incident-pipeline.json) (нода Collect Context)            | POST `/collect {incident_id}` → `ContextBundle`       |
| 5  | context-collector → Loki / Prometheus / pgvector | [`services/context-collector/app/collectors/`](../services/context-collector/app/collectors/) | LogQL, PromQL, SQL `<=>` (cosine distance)   |
| 6  | n8n → llm                               | Нода LLM Generate → [`services/llm`](../services/llm)                                                 | POST `/generate {incident_id, context_bundle}` → `IncidentReport` |
| 7  | n8n → telegram-bot                      | Ноды Telegram (Happy/Fallback) → [`services/telegram-bot/app/api/send.py`](../services/telegram-bot/app/api/send.py) | POST `/send {incident_id, report}`     |

## Стек и обоснование (кратко)

| Слой                      | Технология                                          | Почему именно эта (краткая мотивация) |
|---------------------------|-----------------------------------------------------|---------------------------------------|
| Webhook + бизнес-логика   | Python 3.12 + FastAPI + Pydantic 2                  | Async-IO, OpenAPI «из коробки», валидация — стандартная для DS/SRE-инструментов в РФ. |
| ORM / БД                  | SQLAlchemy 2.x (async) + asyncpg + Alembic          | Полная поддержка async, миграции версионируются. |
| Хранилище                 | PostgreSQL 16 + pgvector + pg_trgm                  | Один движок и под транзакционные данные, и под векторный поиск runbook'ов — никаких отдельных Pinecone/Weaviate. |
| Очередь между ingest и n8n | Transactional outbox (PG-таблица + worker)         | Не нужен отдельный Kafka/RabbitMQ для ≤ 50 сообщений/мин. Гарантирует at-least-once. |
| Оркестрация               | n8n 1.68                                            | Визуальный workflow editor — критично для защиты: можно показать пайплайн «как граф», а не как код. |
| LLM                       | Anthropic Claude Sonnet 4.6 + tool-use structured output | Tool input_schema даёт строго типизированный JSON без пост-парсинга; запросы маршрутизируются через `ANTHROPIC_BASE_URL` → можно ходить через прокси (`https://apistore.space/v1`). |
| RAG                       | text-embedding-3-small + pgvector HNSW              | 1536-мерные эмбеддинги, HNSW даёт sub-ms поиск на 10k чанках. |
| Метрики                   | Prometheus 2.55 + prometheus_client (Python)        | Дефакто-стандарт; уже используется и в Grafana, и в Alertmanager. |
| Логи                      | Loki 3.2 + Promtail 3.2 (с опциональным ES 8.15)    | Loki — экономный по ресурсам (только индекс лейблов); ES — overlay для тех, кто хочет полнотекстовый Discover. |
| Алертинг                  | Prometheus rules + Alertmanager + Grafana Alerting  | Параллельные источники намеренно — fingerprint дедуплицирует. |
| Доставка пользователю     | aiogram 3 (Telegram Bot API)                        | Async-нативная, корректно работает в одном event loop с FastAPI. |

## Сетевые границы и порты

| Контейнер             | Внутренний порт | Опубликовано на host | Назначение                       |
|-----------------------|-----------------|----------------------|----------------------------------|
| postgres              | 5432            | 5432                 | psql, debugging                  |
| ingest                | 8000            | 8010                 | webhook эндпоинты, /metrics      |
| context-collector     | 8000            | 8020                 | /collect, /metrics               |
| llm                   | 8000            | 8030                 | /generate, /metrics              |
| telegram-bot          | 8000            | 8040                 | /send, /sent (DRY_RUN), /metrics |
| n8n                   | 5678            | 5678                 | UI + webhook                     |
| prometheus            | 9090            | 9090                 | UI                               |
| alertmanager          | 9093            | 9093                 | UI                               |
| grafana               | 3000            | 3000                 | UI + provisioning                |
| loki                  | 3100            | 3100                 | API                              |
| zabbix-web            | 8080            | 8080                 | UI                               |
| zabbix-server         | 10051           | 10051                | агенты подключаются              |
| elasticsearch (opt)   | 9200            | 9200                 | API                              |
| kibana (opt)          | 5601            | 5601                 | UI                               |
| frontend-bff (demo)   | 8000            | 8081                 | /checkout                        |
| order-service (demo)  | 8000            | 8082                 | /create_order                    |
| payment-service (demo)| 8000            | 8083                 | /charge                          |
| inventory-service (demo)| 8000          | 8084                 | /reserve                         |
| chaos-controller (demo)| 8000           | 8090                 | /trigger/<scenario>, /recover    |

Все контейнеры в одной user-defined bridge-сети `incident_net` — DNS-резолв по имени контейнера.

## Дальше

- [`data-model.md`](data-model.md) — схема БД, индексы, партицирование.
- [`prompt-engineering.md`](prompt-engineering.md) — system/user промпты, JSON Schema, версионирование.
- [`demo-scenarios.md`](demo-scenarios.md) — три готовых сценария для защиты.
- [`api.md`](api.md) — эндпоинты сервисов и ссылки на интерактивный Swagger.
