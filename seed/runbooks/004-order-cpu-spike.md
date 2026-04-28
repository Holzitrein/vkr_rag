# Скачок CPU на order-service

## Симптомы
- Алерт `HighLatency` для `service="order-service"` (p95 `http_request_duration_seconds` > 1с).
- Параллельно — алерт `HighErrorRate`, если по таймауту рутятся 504/500.
- В метриках контейнера `container_cpu_usage_seconds_total{container="alert-fin-order"}` — устойчивые 95–100%.
- Event loop заметно тормозит: метрика `asyncio_loop_lag_seconds` (если включена) растёт.
- Логи показывают `order.create.slow` или, при таймаутах, исключения `asyncio.CancelledError` в обработчиках.

## Причины
1. Сценарий хаоса `cpu-spike` запускает фоновую задачу с busy-loop, отъедающую целое ядро.
2. N+1 запрос: код выполняет `for order in orders: await fetch_payment(order.id)` вместо batch — внезапный рост таблицы вызывает квадратичную сложность.
3. Регрессия после деплоя: добавлен синхронный CPU-bound вызов в обработчике без `run_in_executor`.
4. Тяжёлая JSON-сериализация: ответ /orders раздулся до сотен KB, `json.dumps` блокирует loop.
5. Garbage collection после утечки: высокий RSS приводит к долгим GC-паузам.

## Диагностика
- `docker stats alert-fin-order` — видно реальное использование CPU.
- В Grafana: панель CPU usage по контейнерам; сравнить с другими сервисами.
- В Loki: `{service="order-service"} | json | duration_ms > 500` — какие именно эндпоинты медленные.
- `_chaos/state` — проверить активные флаги (для демо).
- Если есть возможность зайти в контейнер: `docker exec -it alert-fin-order py-spy dump --pid 1` (если py-spy установлен) — даст flame trace.

## Митигация
1. **Демо:** `curl -X POST http://order-service:8000/_chaos/reset` или `make recover`.
2. Снять нагрузку: уменьшить `DEMO_LOAD_RPS` в chaos-controller через рестарт с новым env.
3. Откатить деплой, если CPU-spike начался ровно в момент релиза.
4. Если виноват N+1 — временный workaround: добавить кэш на 60 секунд в LRU перед оптимизацией кода.
5. Поднять реплики `order-service` для горизонтального размазывания нагрузки.
6. Долгосрочно: вынести тяжёлую сериализацию в отдельный воркер, использовать `orjson`.

## Связанные алерты
Часто параллельно срабатывает `DBPoolExhausted` на `inventory-service` (order-service долго держит соединения). Расследовать вместе.
