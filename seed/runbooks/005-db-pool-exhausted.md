# Истощение пула соединений к БД

## Симптомы
- Алерт `DBPoolExhausted` на `service="inventory-service"` (или другом сервисе с пулом).
- `db_pool_in_use / db_pool_size > 0.8` сохраняется ≥1 минуты.
- Логи содержат `asyncpg.exceptions.TooManyConnectionsError` либо `pool timed out` (`asyncio.TimeoutError` при `pool.acquire()`).
- Запросы /reserve начинают возвращать 503/504.
- На стороне postgres: `SELECT count(*) FROM pg_stat_activity WHERE datname='incident_db' AND state='active'` приближается к `max_connections`.

## Причины
1. Сценарий хаоса `db-hog`: создаются ровно `POOL_SIZE` фоновых задач с `pg_sleep(60)`, выгребая весь пул.
2. Долгие транзакции: код забыл `await session.commit()`/`rollback()`, соединение «зависло» в idle in transaction.
3. Резкий рост нагрузки: RPS вырос в 10x, а пул не масштабирован.
4. Утечка соединений в библиотеке: исключение в обработчике не возвращает соединение в пул (отсутствует `async with`).
5. Долгий запрос в БД (плохой план EXPLAIN, lock contention) держит соединения часами.

## Диагностика
- В postgres: `SELECT pid, state, query_start, query FROM pg_stat_activity WHERE datname='incident_db' ORDER BY query_start ASC LIMIT 20` — самые старые транзакции.
- `SELECT relation::regclass, mode, granted, pid FROM pg_locks WHERE NOT granted` — есть ли blocked queries.
- В нашем сервисе: метрика `db_pool_in_use` vs `db_pool_size` в Grafana, плюс `db_query_duration_seconds_bucket` — какие запросы медленные.
- LogQL: `{service="inventory-service"} |~ "(?i)(pool|connection|timeout)"`.

## Митигация
1. **Демо:** `make recover` (вызовет `_chaos/reset` на inventory-service, который отменит фоновые `pg_sleep`).
2. **Точечно:** `SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE state='idle in transaction' AND query_start < now() - interval '5 min'`.
3. Поднять `DB_POOL_SIZE` в env сервиса и перезапустить (короткое окно — только если есть запас по `max_connections` postgres).
4. Включить statement timeout: `ALTER ROLE app_rw SET statement_timeout='5s'` — больше не будет «вечных» запросов.
5. Долгосрочно: добавить connection pooler `pgbouncer` в transaction mode перед сервисами.

## Профилактика
- Включить алерт `LongRunningTransaction` (`pg_stat_activity` запрос > 60 сек).
- Каждый PR с работой с БД должен быть проверен на `async with session.begin():` и явный commit/rollback.
- Метрика `db_pool_wait_seconds` > 0.1с — ранний сигнал, добавить отдельный алерт перед тем, как пул реально кончится.
