# Информационно-аналитическая система анализа алертов мониторинга на базе LLM

Практическая часть магистерской диссертации: «Исследование и разработка информационно-аналитической системы с применением искусственного интеллекта для анализа уведомлений мониторинга в мессенджере».

Система принимает алерты от систем мониторинга (Grafana Alerting, Prometheus Alertmanager, Zabbix), обогащает их контекстом (логи, метрики, база знаний runbook'ов через RAG), прогоняет через LLM и доставляет структурированный отчёт в Telegram — всё за ≤ 240 секунд (на стенде в стабовом режиме укладывается в 8–15 секунд).

## Архитектура (обобщённо)

```
   Grafana / Prometheus        Zabbix
           │ webhook              │ webhook
           ▼                      ▼
     ┌──────────────────────────────────┐
     │   Webhook Ingest (FastAPI)       │  ← порт 8010
     └──────────────┬───────────────────┘
                    │ outbox → n8n trigger
                    ▼
                  n8n  ──► Context Collector (Loki + Prom + pgvector RAG)
                   │                    │     порт 8020
                   └──► LLM Service  ◄──┘
                         │  Anthropic Claude Sonnet 4.6, tool-use schema
                         ▼          порт 8030
                     PostgreSQL 16 + pgvector
                         │
                         ▼
                   Telegram Bot (aiogram 3) ← порт 8040
                         │
                         ▼
                   Telegram channel
```

Полная картина с mermaid-диаграммой и детализацией каждого шага: [docs/architecture.md](docs/architecture.md).

## Quick Start (5 минут)

Требования:
- Docker Desktop ≥ 24 (Windows: с включённой WSL2-интеграцией).
- Git.
- GNU Make. На Windows — через Git Bash или WSL; команды из `Makefile` также работают как обычные `docker compose ...`, см. сам [Makefile](Makefile).
- ≥ 8 GB RAM для Docker Desktop (если включаете elastic-overlay — желательно 12 GB).

```bash
git clone <repo> alert_fin && cd alert_fin
cp .env.example .env
# Отредактируйте ключи при необходимости (OPENAI_API_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID).
# Если ключей нет — оставьте пустыми, система запустится в stub-режиме (детерминированные
# эмбеддинги + rule-based отчёт, Telegram в DRY_RUN пишет в /tmp/sent.json).

make up            # Основной стек (postgres, n8n, prometheus, grafana, loki, zabbix, все Python-сервисы)
make seed          # Загрузить 12 runbook'ов в pgvector
make demo          # Поднять синтетические микросервисы демо-стенда
make trigger SCENARIO=payment-5xx   # Сымитировать сбой
```

Через ≤ 4 минуты:
- В Grafana загорается алерт `HighErrorRate`.
- В таблице `incidents` появляется запись.
- В `reports` появляется отчёт LLM.
- В Telegram (или в `/tmp/sent.json` при DRY_RUN — посмотреть `make sent`) появляется сообщение с гипотезами.

Восстановить демо: `make recover`.

Полный набор готовых сценариев и тезисы для защиты — в [docs/demo-scenarios.md](docs/demo-scenarios.md).

## Веб-интерфейсы

| Сервис       | URL                     | Доступ            |
|--------------|-------------------------|-------------------|
| Grafana      | http://localhost:3000   | admin / admin     |
| n8n          | http://localhost:5678   | admin / admin     |
| Prometheus   | http://localhost:9090   | —                 |
| Alertmanager | http://localhost:9093   | —                 |
| Zabbix       | http://localhost:8080   | Admin / zabbix    |
| Kibana (opt) | http://localhost:5601   | —                 |

Swagger UI у каждого Python-сервиса: `/docs` на портах 8010 (ingest), 8020 (context-collector), 8030 (llm), 8040 (telegram-bot). Полный реестр API — в [docs/api.md](docs/api.md).

## Чек-лист функциональных требований (§2.1.1 диплома)

| ФТ  | Описание                          | Реализация                                                 | Демо-сценарий |
|-----|-----------------------------------|------------------------------------------------------------|---------------|
| ФТ-1 | Приём webhook                    | [services/ingest](services/ingest)                         | A, B, C       |
| ФТ-2 | Нормализация к единой модели     | [services/ingest/app/normalize.py](services/ingest/app/normalize.py) | A + Zabbix    |
| ФТ-3 | Сбор контекста из ≥ 3 источников | [services/context-collector](services/context-collector)   | A             |
| ФТ-4 | RAG по runbook'ам                | [seed/load_runbooks.py](seed/load_runbooks.py) + [runbook_chunks с pgvector HNSW](docs/data-model.md#runbooks--runbook_chunks--rag-база) | A             |
| ФТ-5 | Структурированный отчёт LLM      | [services/llm](services/llm) + [prompts/response_schema_v1.json](prompts/response_schema_v1.json) | A, C          |
| ФТ-6 | Доставка в Telegram              | [services/telegram-bot](services/telegram-bot)             | A, B, C       |

Описание трёх демо-сценариев — в [docs/demo-scenarios.md](docs/demo-scenarios.md).

## Документация

- [docs/architecture.md](docs/architecture.md) — полная архитектура, mermaid-диаграмма, поток данных, таблица 7 интеграций, стек и обоснование выбора.
- [docs/data-model.md](docs/data-model.md) — ER-диаграмма, таблицы, индексы, партицирование, retention.
- [docs/prompt-engineering.md](docs/prompt-engineering.md) — system prompt, JSON Schema, пример полного цикла, стабовый режим, версионирование.
- [docs/demo-scenarios.md](docs/demo-scenarios.md) — три готовых сценария для защиты + cheat sheet.
- [docs/api.md](docs/api.md) — индекс HTTP-эндпоинтов всех сервисов с примерами curl.
- [tests/e2e/README.md](tests/e2e/README.md) — как гонять end-to-end-тест локально.

## Структура репозитория

```
services/          # FastAPI-сервисы (ingest, context-collector, llm, telegram-bot) + demo-стенд
infra/             # Конфиги postgres, prometheus, alertmanager, grafana, loki, promtail, zabbix
n8n/               # Экспортированный workflow incident-pipeline + автоимпорт
prompts/           # Системный промпт, шаблон пользовательской части, JSON Schema ответа
seed/              # 12 runbook'ов + скрипт загрузки в pgvector
docs/              # Архитектура, модель данных, prompt-engineering, demo-сценарии, API
tests/e2e/         # End-to-end тест полного pipeline
scripts/           # Вспомогательные bash-скрипты (wait_for_services, etc.)
```

## Разработка

```bash
make test          # pytest во всех сервисах (unit-тесты, без необходимости поднятого стека)
make lint          # ruff check
make fmt           # ruff format
make e2e           # полный end-to-end (стек должен быть запущен)
make psql          # psql-сессия в контейнере postgres
make sent          # cat /tmp/sent.json у telegram-bot (DRY_RUN)
make logs          # docker compose logs -f --tail=100 (весь стек)
```

## Запуск без ключей

Это первоклассный режим, не «когда-нибудь починим»:

| Без ключа | Что происходит |
|-----------|-----------------|
| `OPENAI_API_KEY` пуст (для эмбеддингов) | `seed/load_runbooks.py` генерирует детерминированные псевдо-вектора (`sha256` → unit-sphere). RAG работает, качество поиска страдает. У Anthropic нет embeddings API, поэтому RAG-эмбеддинги — отдельный канал. |
| `ANTHROPIC_API_KEY` пуст или `OPENAI_STUB_MODE=1` | `services/llm` собирает rule-based отчёт из top-1 RAG chunk + метрик. Метрика `stub_mode_active{component="llm"}=1`. |
| `TELEGRAM_BOT_TOKEN` пуст или `TELEGRAM_DRY_RUN=1` | `services/telegram-bot` пишет JSON в `/tmp/sent.json` вместо отправки. Команда `make sent` это показывает. |

Подробности — в [docs/prompt-engineering.md#стабовый-режим-без-anthropic-ключа](docs/prompt-engineering.md#стабовый-режим-без-anthropic-ключа).

## Что считается «прод-ready» (out of scope)

Прозрачно: на защиту делается локальный демо-стенд. Для прод-развёртывания дополнительно нужно:
- Kubernetes / Helm-чарты (сейчас — только Docker Compose).
- Secrets management (Vault / SOPS вместо `.env`).
- TLS между сервисами и mTLS на webhook'и.
- RBAC в Grafana, отдельные роли в n8n, ротация Zabbix Admin-пароля.
- `pg_partman` для авто-управления партициями `incidents` / `audit_log`.
- Horizontal scaling для context-collector и llm (сейчас single-instance).
- Полноценный observability stack: tracing (OpenTelemetry → Tempo/Jaeger), не только метрики и логи.

Эти ограничения подсвечены в §6.7 диссертации.

## Лицензия и благодарности

Проект разработан в рамках магистерской диссертации. Стек open-source-компонентов (Postgres, pgvector, FastAPI, n8n, Grafana, Prometheus, Loki, Zabbix, aiogram) — под их собственными лицензиями. Список и обоснование выбора — в §2.2 диссертации.
