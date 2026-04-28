# Сервис payment-service полностью недоступен

## Симптомы
- Алерт `ServiceDown` для `service="payment-service"`. Метрика `up{job="demo-payment"} == 0` в течение ≥1 минуты.
- В Alertmanager / Grafana появляется critical-алерт; receiver уже отправил webhook в ingest.
- В логах `frontend-bff` — `httpx.ConnectError: All connection attempts failed` или `RemoteProtocolError`.
- Пользователи checkout получают 503 от BFF.
- В дашборде «Service up/down» плитка `payment-service` стала красной.

## Причины
1. Сценарий хаоса `payment-down` (`/_chaos/exit`) — процесс убил себя `os._exit(1)`.
2. OOM-килл: контейнер превысил memory limit, и Docker его перезапускает.
3. Падение базовой инфраструктуры: postgres недоступен, и `payment-service` не прошёл healthcheck при старте.
4. Сетевой инцидент: контейнер выпал из docker-сети `incident_net` (редко, но возможно после `docker network prune`).
5. Конфигурационная ошибка после деплоя: невалидный `.env`, сервис падает на старте — посмотреть `docker logs alert-fin-payment | head -50`.

## Диагностика
- `docker compose ps payment-service` — увидеть текущий статус (Up/Restarting/Exited).
- `docker compose logs --tail=200 payment-service` — последние строки перед смертью обычно содержат причину.
- `docker inspect alert-fin-payment --format='{{.State.OOMKilled}}'` — true означает OOM.
- В Loki: `{service="payment-service"} |~ "(?i)(error|panic|exit|killed)"` — поиск катастрофических событий.
- Проверить, есть ли свежий restart-loop: `docker events --filter container=alert-fin-payment --since 10m`.

## Митигация
1. **Демо:** `make recover` сбрасывает chaos-флаги, но если сервис уже упал — `docker compose up -d payment-service` поднимет.
2. При OOM — увеличить memory limit или починить утечку памяти (профилировать `tracemalloc` после поднятия).
3. Если падает на старте из-за БД — сначала восстановить postgres, затем перезапустить payment-service.
4. После восстановления проверить, что `outbox_pending` ingest-сервиса разгребается; webhook'и про инцидент должны были уже уйти в n8n.
5. Открыть retro-тикет: каждое падение — это сигнал; собрать timeline по логам в Loki.

## Эскалация
Сразу — Severity 1, поскольку checkout-поток сломан. Одновременно: уведомить incident commander, начать war room.
