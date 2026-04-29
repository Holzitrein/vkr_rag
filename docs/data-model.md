# Модель данных

База — PostgreSQL 16 с расширениями `pgvector` (для RAG) и `pg_trgm` (для будущего fuzzy-поиска по runbook'ам). Все DDL — в Alembic-миграциях [`infra/postgres/migrations/versions/`](../infra/postgres/migrations/versions/), миграции применяются one-shot контейнером `migrator`. Изменения в схеме делаются только через новые миграции — никакого «прибежал в psql и поправил».

Концептуально модель описана в §2.1.3 диссертации. Здесь — техническая сводка: какие таблицы есть, как они связаны, какие индексы и почему именно такие.

## ER-диаграмма

```mermaid
erDiagram
    incidents ||--o{ reports : "incident_id"
    incidents ||--o{ outbox : "incident_id (no FK)"
    incidents ||--o{ audit_log : "incident_id (nullable)"
    runbooks  ||--o{ runbook_chunks : "runbook_id"

    incidents {
        bigserial id PK
        text fingerprint
        text source
        text service
        text environment
        text severity
        text status
        text summary
        text description
        timestamptz starts_at
        timestamptz ends_at
        jsonb labels
        jsonb annotations
        text source_url
        text dashboard_url
        jsonb raw_payload
        timestamptz received_at PK "partition key"
        timestamptz processed_at
    }

    reports {
        bigserial id PK
        bigint incident_id FK
        jsonb report "IncidentReport JSON"
        text llm_model
        text prompt_version
        int input_tokens
        int output_tokens
        int latency_ms
        boolean llm_failed
        timestamptz created_at
    }

    runbooks {
        bigserial id PK
        text title
        text source_path "UNIQUE"
        text[] tags
        text body
        timestamptz created_at
        timestamptz updated_at
    }

    runbook_chunks {
        bigserial id PK
        bigint runbook_id FK
        int chunk_index
        text chunk_text
        vector_1536 embedding
    }

    outbox {
        bigserial id PK
        bigint incident_id
        jsonb payload
        timestamptz created_at
        timestamptz processed_at "NULL = pending"
        int attempts
        text last_error
    }

    audit_log {
        bigserial id PK
        text event_type
        bigint incident_id
        text actor
        jsonb payload
        timestamptz occurred_at PK "partition key"
    }
```

## Таблицы

### `incidents` — нормализованный поток алертов
- **Партицирование:** RANGE по `received_at`, по 1 партиции в месяц на год вперёд + `incidents_default` как catch-all. Создаётся одной DO-блоком в [миграции 0001](../infra/postgres/migrations/versions/20260420_0001_initial_schema.py). Партицирование по `received_at` (а не по `starts_at`) выбрано осознанно: писатель всегда знает «сейчас», и партиция целевой записи всегда существует.
- **Дедупликация:** `UNIQUE (fingerprint, received_at)`. Поскольку `received_at` входит в ключ партиции, уникальность работает поверх всех партиций без глобального индекса.
- **JSONB-поля:** `labels`, `annotations` — ключ-значение из источника; `raw_payload` — полный исходный webhook (на случай, если позже захотим переиграть нормализацию).
- **Индексы:**
  - `idx_incidents_service_time (service, received_at DESC)` — для запроса «последние 100 инцидентов сервиса X».
  - `idx_incidents_status (status, severity)` — для дашборда firing/resolved.
  - `idx_incidents_fingerprint (fingerprint)` — для outbox-воркера и debug'а.

### `reports` — структурированный анализ от LLM
- **`report` JSONB** — целиком объект `IncidentReport` (см. [`prompts/response_schema_v1.json`](../prompts/response_schema_v1.json)). Решение «один JSONB вместо колонок per-поле» было принято на этапе 12 (см. [миграция 0003](../infra/postgres/migrations/versions/20260429_0003_reports_jsonb_column.py)) после того, как стало ясно: схема ответа эволюционирует чаще, чем DDL миграции. JSONB позволяет:
  - Менять prompt_version → схему без новой миграции на каждый чих.
  - Telegram-боту читать report одним SELECT'ом и сразу рендерить.
  - Postgres'у индексировать произвольные пути через GIN при необходимости (пока не нужно).
- **Телеметрия в plain-колонках:** `llm_model`, `prompt_version`, `input_tokens`, `output_tokens`, `latency_ms`, `llm_failed` — то, что нужно для дашборда «LLM Costs» (см. [`infra/grafana/dashboards/llm_costs.json`](../infra/grafana/dashboards/llm_costs.json)). Эти поля дёргаются Prometheus'ом косвенно через метрики, но иметь их в БД удобно для оффлайн-аналитики.
- **Индексы:**
  - `idx_reports_incident (incident_id)` — джойн с `incidents`.
  - `idx_reports_created (created_at DESC)` — `/history` Telegram-команда.

### `runbooks` + `runbook_chunks` — RAG-база
- `runbooks` — markdown-файлы из [`seed/runbooks/`](../seed/runbooks/). `source_path UNIQUE` нужен для идемпотентного `seed/load_runbooks.py` (`ON CONFLICT (source_path) DO UPDATE`).
- `runbook_chunks` — нарезка по ~2000 символов с overlap 200, по чанку — embedding 1536-мерный (`text-embedding-3-small`).
- **HNSW-индекс:** `USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)`. Это даёт O(log N) ANN на десятках тысяч чанков; на 12 runbook'ах × ~10 чанков (≈120 строк) разница с brute-force seq scan не видна, но индекс там, чтобы соответствовать §2.1.3 и не нужно было пересоздавать при росте корпуса.
- **Stub-режим эмбеддингов:** при `OPENAI_STUB_MODE=1` (или пустом ключе) `seed/load_runbooks.py` генерирует детерминированный псевдо-вектор из `sha256(chunk_text)`, нормализованный на единичную сферу. Качество поиска страдает, но индекс заполнен и весь pipeline работает без интернета. Семантика консистентна между seed и query — один и тот же fallback в обоих местах.

### `outbox` — transactional outbox
- Назначение: гарантировать доставку «инцидент создан → n8n получил» даже если ingest упадёт сразу после ответа клиенту.
- Поток: ingest в одной транзакции INSERT'ит и в `incidents`, и в `outbox`. Фоновый воркер ([`services/ingest/app/outbox.py`](../services/ingest/app/outbox.py)) опрашивает `WHERE processed_at IS NULL`, POST'ит, помечает `processed_at` либо инкрементит `attempts`+`last_error`.
- **Частичный индекс** `idx_outbox_pending (created_at) WHERE processed_at IS NULL` — воркер сканирует только pending-строки. Размер индекса в стабильном состоянии стремится к нулю, что и видно на дашборде «Incident Pipeline» (`outbox_pending`).

### `audit_log` — аудит действий
- Партицирована так же, как `incidents` (RANGE по `occurred_at`, по месяцу).
- Используется для записи событий вроде «отчёт сгенерирован», «отчёт отправлен в Telegram», «n8n workflow упал». Не критично для основного pipeline, но полезно для post-mortem'ов и compliance.

### `demo_inventory.stock` — состояние demo-стенда
- Отдельная **схема** (а не отдельная база) в `incident_db` — экономия ресурсов: один Postgres-контейнер вместо двух.
- Используется только `inventory-service` для демонстрации db-saturation сценария.

## Роли

[`migration 0002`](../infra/postgres/migrations/versions/20260420_0002_roles.py) создаёт две роли:
- `app_rw` — с DML-правами на все application-таблицы. Используется ingest, context-collector, llm, telegram-bot.
- `app_ro` — read-only. Под Grafana datasource или ad-hoc отладку.

В demo-сетапе сервисы подключаются под суперюзером `incident` (упрощение; в проде — обязательно `app_rw` с минимальным GRANT'ом).

## Размер и retention

Проект ориентирован на демо/диплом, не на прод. Грубые оценки на проектной нагрузке (~10 RPS demo + ~1 алерт/мин):

| Таблица          | Строки/месяц | Размер/месяц     | Стратегия retention                       |
|------------------|-------------:|------------------|-------------------------------------------|
| `incidents`      | ~40k         | ~200 MB (с raw_payload) | Drop старых партиций через `pg_partman` (вне scope диплома). |
| `reports`        | ~40k         | ~80 MB           | Hand-crafted: `DELETE WHERE created_at < NOW() - INTERVAL '90 days'`. |
| `outbox`         | ≈ 0 (стабильно) | < 1 MB         | `processed_at IS NOT NULL` чистится cron'ом. |
| `audit_log`      | ~200k        | ~50 MB           | Drop старых партиций. |
| `runbook_chunks` | растёт только при `make seed` | ~5 MB на 12 runbook'ов | Полный truncate перед перезаливкой. |

Если систему пускают в прод — добавить `pg_partman` для авто-создания/удаления партиций и `autovacuum` тюнинг под JSONB.

## Ссылки

- Концептуальное описание: §2.1.3 диссертации.
- DDL: [`infra/postgres/migrations/versions/`](../infra/postgres/migrations/versions/).
- Pydantic-схемы Python-уровня: [`services/ingest/app/schemas/alert.py`](../services/ingest/app/schemas/alert.py), [`services/llm/app/models.py`](../services/llm/app/models.py).
