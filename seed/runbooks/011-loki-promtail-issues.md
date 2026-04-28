# Проблемы со сбором логов: Loki / Promtail

## Симптомы
- В Grafana Explore запрос `{logging="promtail"}` пустой или возвращает данные только за вчера.
- Дашборд «Demo overview», панель «Warnings & errors» пустая.
- Context-collector в `collection_meta.errors` содержит элементы вроде `{"source":"loki","exc":"connect timeout"}`.
- В алертах LLM-отчёта секция «Логи» пустая или говорит «недоступно».
- На демо-стенде это снижает качество отчётов, но не ломает пайплайн (RAG и метрики обычно остаются доступны).

## Причины
1. Loki-контейнер не поднялся / упал из-за отсутствия диска под `/loki`.
2. Promtail не видит контейнеры: лейбл `logging=promtail` не выставлен (новый сервис забыли пометить).
3. Docker socket недоступен (на Windows + Docker Desktop путь `/var/run/docker.sock` маппится корректно только при правильной настройке WSL2 backend).
4. Промтайл успешно собирает, но Loki rejects: `entry too far behind` (часы хоста ушли вперёд).
5. Превышены limits в `loki-config.yml` (`ingestion_rate_mb`) — часть строк дропается.

## Диагностика
- `docker compose ps loki promtail` — оба должны быть Up.
- `docker compose logs --tail=100 loki` — искать `level=error`. Типичное: `unable to write chunks` или `permission denied`.
- `docker compose logs --tail=100 promtail` — должно быть много `level=info caller=client.go entry=...`.
- В Loki HTTP: `curl http://localhost:3100/ready` возвращает `ready`.
- `curl 'http://localhost:3100/loki/api/v1/labels'` — должны быть лейблы `service`, `container`, `level`, `logging`.
- В Grafana Explore: `{job="docker"}` — увидеть все источники без фильтра.

## Митигация
1. Поднять заново: `docker compose up -d loki promtail`.
2. Если у Loki проблема с диском: `docker volume rm alert-fin_loki_data` (теряем историю), пересоздать.
3. На сервисе без логов добавить лейбл в compose: `labels: { logging: "promtail", service: "<name>" }` и рестарт.
4. Перезапустить promtail после правки конфига: `docker compose restart promtail` (через `--config.file` он перечитает только при старте).
5. Если время хоста ушло — синхронизировать NTP (`w32tm /resync` на Windows).
6. Поднять `ingestion_rate_mb` в `loki-config.yml` если действительно много логов (для демо это никогда не нужно).

## Профилактика
- Алерт `LokiUnreachable`: `up{job="loki"} == 0` ≥2 минуты.
- Self-monitoring: метрика `loki_distributor_lines_received_total` в Grafana — упала в ноль = что-то сломалось.
