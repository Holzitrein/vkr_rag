# Перегрузка PostgreSQL (incident_db)

## Симптомы
- Все приложения, ходящие в БД, начинают тормозить одновременно: `inventory-service`, `ingest`, `context-collector`.
- Алерты: `HighLatency` на нескольких сервисах сразу, `DBPoolExhausted`, опционально `PipelineServiceDown`.
- В Grafana панель «Service up/down» сама БД не обязательно красная (postgres контейнер жив), но все клиенты страдают.
- LogQL по нескольким сервисам показывает `asyncpg.exceptions.QueryCanceledError` (`statement_timeout`) или `OperationalError`.
- На хосте `docker stats alert-fin-postgres` показывает высокий CPU и I/O wait.

## Причины
1. Тяжёлый запрос захватил весь CPU postgres (например, неудачный seq scan по большой таблице `incidents`).
2. Долгая транзакция держит lock на таблице, остальные запросы ждут.
3. Autovacuum запустился на горячей таблице и блокирует чтения (редко с современным postgres, но возможно).
4. Чрезмерное количество соединений: каждый сервис держит большой пул, в сумме — больше `max_connections`.
5. Disk full / I/O throttling в Docker Desktop volume.

## Диагностика
- `SELECT pid, datname, state, wait_event_type, wait_event, age(clock_timestamp(), query_start) AS dur, query FROM pg_stat_activity WHERE datname='incident_db' ORDER BY dur DESC NULLS LAST LIMIT 20`.
- `SELECT relation::regclass, mode, granted, COUNT(*) FROM pg_locks GROUP BY 1,2,3` — какие лочатся объекты.
- `SELECT * FROM pg_stat_user_tables WHERE relname='incidents'` — посмотреть `last_autovacuum`/`n_dead_tup`.
- `df -h` внутри контейнера postgres — проверить место.
- В Grafana — подключить дашборд PostgreSQL exporter (если развёрнут) для `pg_stat_database`.

## Митигация
1. Идентифицировать самый «горячий» pid и `SELECT pg_terminate_backend(<pid>)`. Это последняя мера.
2. Если виноват autovacuum на партиции `incidents_y2026m04` — `VACUUM (ANALYZE) incidents` вручную в окно меньшей нагрузки.
3. Снизить нагрузку: остановить `chaos-controller` (load generator) — это уберёт ~10 RPS трафика.
4. Включить `statement_timeout` для роли `app_rw` (5 секунд), `app_ro` (30 секунд) — `ALTER ROLE ... SET ...`.
5. Если место кончилось — уменьшить retention `incidents` (DROP старых партиций), почистить `audit_log`.
6. Перезапустить только клиентов БД (а не сам postgres), чтобы пересоздать пулы.

## Профилактика
- Включить `pg_stat_statements`, выгребать TOP-10 по `total_time` еженедельно.
- Установить лимит `max_connections=200`, развести клиентов по pooler'у.
- Алерт `PostgresLongQuery` (`pg_stat_activity` запрос > 10s, в state='active' >5 минут).
