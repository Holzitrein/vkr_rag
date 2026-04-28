# Рост backlog'а в таблице outbox (ingest)

## Симптомы
- Алерт `OutboxBacklog` (`outbox_pending > 50` ≥5 минут).
- Метрика `outbox_failed_total` растёт (если включена) — webhook'и в n8n не доставляются.
- В Telegram-канале команда не получает новых отчётов про инциденты, хотя в Grafana алерты горят.
- В логах ingest повторяется `outbox.dispatch_failed` с `last_error` про connection refused / 5xx.
- `SELECT count(*) FROM outbox WHERE processed_at IS NULL` — растущая очередь.

## Причины
1. n8n упал или не успел подняться: `N8N_WEBHOOK_URL` указывает в никуда. Самый частый сценарий после `docker compose down/up`.
2. Workflow в n8n деактивирован (флаг `active=false` после ручного редактирования).
3. n8n принимает запросы, но дальше context-collector / llm возвращают 5xx — webhook завершается ошибкой, ingest продолжает retry.
4. Сетевая изоляция: ingest и n8n в разных compose-проектах, потеряли видимость.
5. Backoff экспоненциально дорастает до 60 секунд между попытками — backlog рассасывается медленно даже после восстановления.

## Диагностика
- `make psql` → `SELECT id, incident_id, attempts, last_error, age(now(), created_at) AS age FROM outbox WHERE processed_at IS NULL ORDER BY created_at LIMIT 20`.
- В Loki: `{service="ingest"} | json | event="outbox.dispatch_failed"` — точные сообщения об ошибках.
- `curl -X POST http://n8n:5678/webhook/incident -d '{"test":1}'` из контейнера ingest (через `docker exec`) — проверить связность.
- В n8n UI: выполнения за последний час, есть ли failed?
- `docker compose ps n8n` — статус контейнера.

## Митигация
1. Поднять n8n: `docker compose up -d n8n`. Дождаться, пока в логах появится `Editor is now accessible`.
2. Активировать workflow `incident-pipeline` в UI (тумблер «Active») — после ручного импорта он бывает неактивен.
3. Сбросить backoff для зависших записей: `UPDATE outbox SET last_error=NULL, attempts=0 WHERE processed_at IS NULL` — следующий тик worker'а попытается их сразу.
4. Если запись «отравлена» (всегда падает): `UPDATE outbox SET processed_at=now() WHERE id=...` чтобы вычеркнуть из очереди (с потерей одной нотификации, осознанной).
5. Долгосрочно: dead letter queue — после N=10 attempts перекладывать в `outbox_dead`, не блокировать остальные сообщения.

## Профилактика
- Алерт `OutboxStale` (`max(now() - created_at) > 10 min`).
- Healthcheck в ingest, который сам зовёт `N8N_WEBHOOK_URL/health`.
