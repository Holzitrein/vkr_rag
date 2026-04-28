# Проблемы с приёмом алертов от Zabbix

## Симптомы
- Zabbix UI показывает срабатывание триггера, но в нашей таблице `incidents WHERE source='zabbix'` записи нет.
- В Zabbix → Reports → Action log media type `webhook_ingest` — статус Failed либо повторные попытки.
- В логах ingest-сервиса нет записей `webhook.zabbix.received`; либо есть, но `normalize.zabbix.failed`.
- Параллельно — Grafana алерты приходят корректно (т.е. webhook от Alertmanager работает), значит, проблема локализована в Zabbix-пути.

## Причины
1. Action не привязан к нужному триггеру (severity ниже Warning, или специфический host group исключён).
2. Webhook media-type содержит синтаксическую ошибку JS-скрипта (Zabbix custom webhooks — это JavaScript внутри media type).
3. URL в media-type указывает на `localhost:8010` вместо `http://ingest:8000/webhook/zabbix` — внутри docker-сети localhost = сам контейнер zabbix.
4. Ingest-сервис не понимает payload: формат полей `{ALERT.SUBJECT}` отличается между версиями Zabbix.
5. Сетевая изоляция: zabbix-server и ingest в разных compose-проектах (если запускали раздельно) — нет резолва имён.
6. WEBHOOK_SECRET выставлен на ingest, но webhook media-type не считает HMAC — ingest отвергает запрос с 401.

## Диагностика
- В Zabbix UI: Administration → Media types → выбрать `webhook_ingest` → вкладка «Test» с реальными подстановками макросов. Видно payload и ответ ingest.
- В Loki: `{service="ingest"} | json | endpoint="/webhook/zabbix"` — какие реквесты доходили.
- `make psql` → `SELECT * FROM incidents WHERE source='zabbix' ORDER BY received_at DESC LIMIT 5`.
- `docker exec alert-fin-zabbix-server curl -v http://ingest:8000/healthz` — проверка связности.
- Сравнить нормализатор `services/ingest/app/normalize.py:normalize_zabbix` с реальным payload (минимум: `event.name`, `event.severity`, `host.host`).

## Митигация
1. Поправить Action: trigger severity ≥ Warning + host group `Demo Stack`.
2. В media-type — запустить «Test» на конкретном алерте и сверить вывод с ожиданием ingest.
3. Поправить URL: использовать имя сервиса `ingest`, не `localhost`.
4. Если ingest отвергает по схеме: расширить `normalize_zabbix` — добавить fallback'и для отсутствующих полей.
5. Временно отключить `WEBHOOK_SECRET` для пути zabbix (или реализовать HMAC внутри webhook-скрипта Zabbix — пример в `infra/zabbix/webhook-media.json`).
6. Для срочной отправки: вручную создать инцидент через `INSERT INTO incidents (...) VALUES (...)`, чтобы пайплайн отработал, и параллельно чинить webhook.

## Профилактика
- Хелсчек webhook раз в 15 минут: triggered alert на dummy host → проверка наличия в `incidents`.
- Документировать payload contract в `docs/api.md` отдельным разделом «Zabbix webhook».
