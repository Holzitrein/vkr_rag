# OOM-килл inventory-service

## Симптомы
- Алерт `ServiceDown` для `service="inventory-service"`.
- `docker compose ps inventory-service` показывает статус `Restarting` или `Exited (137)` (137 = SIGKILL от cgroup-OOM).
- В системных метриках: `container_memory_working_set_bytes{name=~".*inventory.*"}` достигает лимита, после чего сервис рестартует.
- Логи `frontend-bff`: 503 от вызовов `/reserve` (если уже падает) или ConnectError.
- Параллельно — `DBPoolExhausted` исчезает сам, потому что сервис перезапустился и закрыл все соединения.

## Причины
1. Сценарий хаоса `oom`: код в чёрный цикл выделяет 50 МБ chunks списка байтов, пока процесс не убивают.
2. Утечка памяти в боевом коде: накапливающийся global cache без eviction.
3. Большие in-memory ответы из БД: `SELECT *` без пагинации возвращает миллион строк, всё материализуется в Python objects.
4. Слишком маленький memory limit на контейнер: 256MB при реальной потребности 400MB — норма работы вызывает OOM при первом всплеске.
5. Memory fragmentation в asyncpg/SQLAlchemy после долгих uptime — редко, но в long-running демо встречается.

## Диагностика
- `docker inspect alert-fin-inventory --format='{{json .State}}' | python -m json.tool` — поля `OOMKilled`, `ExitCode` (137).
- `docker stats --no-stream alert-fin-inventory` — текущее потребление.
- В Loki: `{service="inventory-service"} |~ "(?i)memoryerror"` — может быть python-OOM (до cgroup-kill).
- `journalctl -k | grep -i "killed process"` (на хосте Linux) — OOM-Killer события.
- Если сервис уже перезапустился и работает — собрать `tracemalloc` дамп при штатной нагрузке для baseline.

## Митигация
1. **Демо:** `make recover` (сбросит chaos-флаг). Если сервис ещё не упал — `_chaos/reset` остановит цикл выделения. Если уже Exited — `docker compose up -d inventory-service`.
2. Поднять memory limit в `docker-compose.demo.yml`: `mem_limit: 1g` для inventory-service.
3. Откат деплоя, если утечка появилась после релиза.
4. Включить периодический рестарт (`restart: unless-stopped` уже стоит — Docker сам перезапустит, но это лишь костыль).
5. Долгосрочно: подключить `memray` или `objgraph` к подозреваемому коду; добавить TTL-evict в кэши.

## Связанные сценарии
Сценарий `cascading-failures` (см. chaos-controller) намеренно сочетает OOM на inventory с error-rate на payment — это типичный сторм-инцидент, отличный кейс для защиты диплома.
