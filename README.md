# Информационно-аналитическая система анализа алертов мониторинга на базе LLM

Практическая часть магистерской диссертации: «Исследование и разработка информационно-аналитической системы с применением искусственного интеллекта для анализа уведомлений мониторинга в мессенджере».

Система принимает алерты от систем мониторинга (Grafana Alerting, Prometheus Alertmanager, Zabbix), обогащает их контекстом (логи, метрики, база знаний runbook'ов через RAG), прогоняет через LLM и доставляет структурированный отчёт в Telegram — всё за ≤ 240 секунд.

## Архитектура (обобщённо)

```
   Grafana / Prometheus        Zabbix
           │ webhook              │ webhook
           ▼                      ▼
     ┌──────────────────────────────────┐
     │   Webhook Ingest (FastAPI)       │
     └──────────────┬───────────────────┘
                    │ n8n trigger
                    ▼
                  n8n  ──► Context Collector (Loki + Prom + pgvector RAG)
                   │                    │
                   └──► LLM Service  ◄──┘
                         │  OpenAI structured output
                         ▼
                     PostgreSQL 16 + pgvector
                         │
                         ▼
                   Telegram Bot (aiogram 3)
                         │
                         ▼
                   Telegram channel
```

Детали: [docs/architecture.md](docs/architecture.md).

## Quick Start (5 минут)

Требования: Docker Desktop ≥ 24, Git, GNU Make (Windows — через Git Bash или WSL).

```bash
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
- В Telegram (или в `/tmp/sent.json` при DRY_RUN) появляется сообщение с гипотезами.

## Веб-интерфейсы

| Сервис       | URL                     | Доступ                    |
|--------------|-------------------------|---------------------------|
| Grafana      | http://localhost:3000   | admin / admin             |
| n8n          | http://localhost:5678   | admin / admin             |
| Prometheus   | http://localhost:9090   | —                         |
| Alertmanager | http://localhost:9093   | —                         |
| Zabbix       | http://localhost:8080   | Admin / zabbix            |
| Kibana (opt) | http://localhost:5601   | —                         |

## Чек-лист функциональных требований (§2.1.1 диплома)

| ФТ  | Описание                          | Реализация                                                 |
|-----|-----------------------------------|-----------------------------------------------------------|
| ФТ-1 | Приём webhook                    | [services/ingest](services/ingest)                        |
| ФТ-2 | Нормализация к единой модели     | [services/ingest/app/normalize.py](services/ingest/app/normalize.py) |
| ФТ-3 | Сбор контекста из ≥ 3 источников | [services/context-collector](services/context-collector)  |
| ФТ-4 | RAG по runbook'ам                | [seed/load_runbooks.py](seed/load_runbooks.py) + pgvector |
| ФТ-5 | Структурированный отчёт LLM      | [services/llm](services/llm) + [prompts/response_schema_v1.json](prompts/response_schema_v1.json) |
| ФТ-6 | Доставка в Telegram              | [services/telegram-bot](services/telegram-bot)            |

## Как защищаться

Три готовых сценария с тезисами — в [docs/demo-scenarios.md](docs/demo-scenarios.md).

## Структура репозитория

```
services/          # FastAPI-сервисы (ingest, context-collector, llm, telegram-bot) + demo-стенд
infra/             # Конфиги postgres, prometheus, alertmanager, grafana, loki, promtail, zabbix
n8n/               # Экспортированный workflow incident-pipeline
prompts/           # Системный промпт, шаблон пользовательской части, JSON Schema ответа
seed/              # 12 runbook'ов + скрипт загрузки в pgvector
docs/              # Архитектура, модель данных, prompt-engineering, demo-сценарии
tests/e2e/         # End-to-end тест полного pipeline
scripts/           # Вспомогательные bash-скрипты
```

## Разработка

```bash
make test          # pytest во всех сервисах
make lint          # ruff check
make fmt           # ruff format
make e2e           # полный end-to-end (стек должен быть запущен)
make psql          # psql в контейнере postgres
```

## Лицензия и благодарности

Проект разработан в рамках магистерской диссертации. См. файл диссертации для ссылок на использованные работы и библиотеки.
