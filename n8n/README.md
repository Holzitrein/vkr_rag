# n8n Workflows

В этой директории лежат экспортированные workflow'ы для n8n, которые автоматически импортируются
при старте контейнера через entrypoint-скрипт.

## `incident-pipeline.json`

Основной workflow анализа инцидента. Цепочка:

1. **Webhook trigger** `POST /webhook/incident` — принимает `{incident_id}` от `ingest`.
2. **HTTP Request → context-collector** `/collect` с `{incident_id}`.
3. **HTTP Request → llm** `/generate` с `{incident_id, context_bundle}`.
4. **IF** `report.llm_failed === true` — разводит на fallback-путь.
5. **HTTP Request → telegram-bot** `/send` с `{incident_id, report}`.
6. **Error trigger workflow** — отдельная цепочка для отправки ошибки в Telegram.

## Ручной импорт (если автоимпорт не сработал)

1. Открыть http://localhost:5678
2. Workflows → Import from File → выбрать `incident-pipeline.json`
3. Activate (переключатель в правом верхнем углу)
