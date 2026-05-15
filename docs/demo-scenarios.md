# Демо-сценарии для защиты

Три сценария, прогоняемые «вживую» на защите. Каждый занимает ≤ 5 минут и иллюстрирует свой кусок системы. Все три проверены на чистой установке (Docker Desktop + клон → `make up && make demo && make seed`).

Перед демо проверьте:
- `docker compose ps` — все сервисы `Up` или `Up (healthy)`.
- Открыты вкладки: Grafana ([http://localhost:3000](http://localhost:3000)), n8n ([http://localhost:5678](http://localhost:5678)), Telegram (или окно с `make sent` в watch-режиме), `psql` сессия (`make psql`).
- Если стенд только что поднят — подождите ~30 секунд, чтобы Prometheus набрал scrape-интервалы и Zabbix-config закончил bootstrap.

## Сценарий A — «Платёжный сервис лежит» (happy path)

**Что демонстрируем:** полный pipeline алерт → отчёт за < 30 секунд (в стабовом режиме) или < 60 секунд (с реальным Claude Sonnet через `ANTHROPIC_BASE_URL`).

**Шаги:**
1. В терминале:
   ```bash
   make trigger SCENARIO=payment-down
   ```
2. Параллельно открыта вкладка n8n → Executions. Через ≤ 10 секунд там появляется новое выполнение `incident-pipeline`.
3. В Telegram (или `make sent`) приходит сообщение «🔴 Инцидент #N — payment-service». Заголовок содержит severity и overall_confidence.
4. В сообщении видны:
   - Summary одним абзацем.
   - 2-3 гипотезы с цитатами на runbook `003-payment-down.md`.
   - 2-3 рекомендуемых действия от безопасного к рискованному.
   - Blast radius — `frontend-bff`, `order-service` тоже затронуты.
5. В Grafana → дашборд «Incident Pipeline» — все панели «оживают»:
   - Webhook rate скакнул на 1 RPS.
   - Outbox pending = 0 (доставка прошла).
   - LLM call outcomes показывает `status="ok"` или `status="stub"`.
6. Восстанавливаем:
   ```bash
   make recover
   ```

**Тезисы для защиты:**
- «За один webhook от Grafana мы получаем структурированный отчёт с цитатами на runbook'и, а не голую строку 'HighErrorRate firing'».
- «Pipeline transactional — outbox гарантирует, что если ingest упадёт после ответа, инцидент всё равно дойдёт до n8n».
- «Структура отчёта — JSON Schema, та же, что отправляем в Anthropic как `tools[*].input_schema`. Один контракт сверху донизу».
- «На защите я работаю в стаб-режиме, без реального ключа. Тот же код с настоящим Claude (через прокси `apistore.space`) отрабатывает за ~10 секунд дольше — это видно на дашборде LLM Costs».

**Если что-то идёт не так:**
- Сообщение в Telegram не приходит → проверь `docker compose logs telegram-bot | tail -30`. Самая частая причина — `TELEGRAM_DRY_RUN=0`, но токен пуст.
- В `incidents` появилось, в `reports` — нет → проверь `docker compose logs llm | tail -30`. Возможно, `OPENAI_API_KEY=sk-invalid` без `OPENAI_STUB_MODE=1`.
- n8n показывает execution с красной меткой → откройте execution, увидите exact node, на котором упало (Collect Context / LLM / Telegram).

## Сценарий B — «Каскадный сбой» (приоритезация и blast radius)

**Что демонстрируем:** что система видит несколько связанных алертов и не дублирует их в десяток отчётов; что отчёт корректно описывает blast radius.

**Шаги:**
1. Триггерим каскад:
   ```bash
   make trigger SCENARIO=order-cpu-spike
   sleep 5
   make trigger SCENARIO=payment-high-latency
   ```
2. Через минуту Grafana запалит 2-3 firing-алерта (HighLatency, HighErrorRate). Alertmanager отправит их на ingest.
3. В `psql`:
   ```sql
   SELECT id, service, severity, summary FROM incidents
   ORDER BY received_at DESC LIMIT 5;
   ```
   Видим отдельные строки на каждый сервис, но fingerprint не дал дубликатов внутри одной минуты.
4. В Telegram приходят два сообщения. У второго (payment) в `blast_radius.affected_services` упомянут `order-service` — модель видит, что сервисы связаны через RAG-чанки `004-order-cpu-spike.md` и `001-payment-high-latency.md`.
5. Recover:
   ```bash
   make recover
   ```

**Тезисы для защиты:**
- «Дедупликация работает на уровне fingerprint'а — sha256(source + service + alertname + минута). Это значит, что Grafana и Prometheus, которые часто шлют один и тот же алерт параллельно, не порождают двойных отчётов».
- «Каждый инцидент анализируется независимо — но RAG retrieves пересекающиеся runbook'и, поэтому модель сама склеивает картину в blast_radius».
- «Если бы мы хотели объединять связанные инциденты в один отчёт — это был бы новый компонент 'incident grouper', он не входит в текущий scope, но место для него понятно».

## Сценарий C — «LLM недоступен» (graceful degradation)

**Что демонстрируем:** система продолжает работать, когда внешний LLM-провайдер недоступен или ключ невалиден. On-call всё равно получает уведомление.

**Шаги:**
1. В `.env` поменять:
   ```
   OPENAI_API_KEY=sk-broken-on-purpose
   OPENAI_STUB_MODE=0
   ```
2. Перезапустить только LLM-сервис:
   ```bash
   docker compose up -d --force-recreate llm
   ```
3. Триггерим:
   ```bash
   make trigger SCENARIO=payment-5xx
   ```
4. В Telegram приходит сообщение с префиксом «⚠ Низкая уверенность», в теле — fallback-summary вида «LLM-анализ недоступен; ниже — сырой контекст инцидента». Гипотез — одна, синтезированная из контекста коллектора.
5. В `psql`:
   ```sql
   SELECT id, llm_failed, llm_model, latency_ms
   FROM reports ORDER BY id DESC LIMIT 1;
   ```
   `llm_failed=true`, `latency_ms` показывает время до первого error'а.
6. На дашборде «Incident Pipeline» панель «LLM call outcomes» показывает столбик `status="error"` или `status="validation_failed"`.
7. Возвращаем:
   ```
   OPENAI_API_KEY=
   OPENAI_STUB_MODE=1
   ```
   ```bash
   docker compose up -d --force-recreate llm
   ```

**Тезисы для защиты:**
- «Главное обещание системы — on-call получит сообщение даже когда LLM не работает. Это не "если время позволит", это требование с этапа 8».
- «Fallback'ы есть на трёх уровнях: (1) Anthropic-эндпоинт вернул ошибку — генерим rule-based отчёт; (2) tool_use заполнен невалидным JSON — то же самое; (3) n8n упал — error workflow подхватит и отправит минимально полезное сообщение».
- «Префикс ⚠ в Telegram — пользовательский сигнал доверия. Он ставится не только на технический failure, но и когда модель сама помечает overall_confidence < 0.4».

## Расширенный сценарий — Zabbix трига

Опционально, если есть время на демонстрации. Pipeline такой же, но triggering source — Zabbix вместо Grafana.

**Шаги:**
1. Открыть Zabbix UI ([http://localhost:8080](http://localhost:8080), Admin/zabbix), Configuration → Hosts. Должны быть видны 4 demo-хоста, добавленные `zabbix-config` бутстраппером.
2. Остановить payment-service:
   ```bash
   docker compose stop payment-service
   ```
3. Через ≤ 60 секунд (это таймер Zabbix-проверки healthz) Zabbix создаёт problem "host unreachable". Action отправляет webhook на `http://ingest:8000/webhook/zabbix`.
4. В `psql`:
   ```sql
   SELECT id, source, service, summary FROM incidents
   WHERE source = 'zabbix' ORDER BY id DESC LIMIT 1;
   ```
5. Дальше pipeline идёт как в сценарии A.
6. Возвращаем: `docker compose start payment-service`.

**Тезис:** «Один webhook-эндпоинт `/webhook/zabbix`, один media type — и Zabbix включается в pipeline без изменений в нижестоящих сервисах. Нормализация скрыта внутри ingest».

## Cheat sheet

| Что показать                  | Команда                                         | Где смотреть результат |
|-------------------------------|-------------------------------------------------|------------------------|
| Полный путь алерт→отчёт       | `make trigger SCENARIO=payment-down`            | n8n Executions, `make sent` |
| Все инциденты в БД            | `make psql` → `SELECT * FROM incidents ORDER BY id DESC LIMIT 5;` | psql                   |
| Все отчёты в БД               | `SELECT id, incident_id, llm_failed, llm_model FROM reports ORDER BY id DESC LIMIT 5;` | psql                   |
| Содержимое последнего отчёта  | `SELECT report FROM reports ORDER BY id DESC LIMIT 1;` | psql                   |
| Последние сообщения в Telegram | `make sent`                                     | stdout                 |
| Дашборд pipeline              | http://localhost:3000/d/alert-fin-pipeline      | Grafana                |
| Дашборд стоимости LLM         | http://localhost:3000/d/alert-fin-llm-costs     | Grafana                |
| Загрузка runbook'ов           | `make seed`                                     | stdout + `SELECT count(*) FROM runbook_chunks;` |
| Recovery после chaos          | `make recover`                                  | demo-сервисы стают зелёными |
| Прогон e2e теста              | `make e2e`                                      | pytest output          |

## Доступные сценарии (полный список)

`make trigger SCENARIO=...` принимает имена из [`services/demo-stand/chaos-controller/app/main.py`](../services/demo-stand/chaos-controller/app/main.py):

| Сценарий              | Что ломает                          | Какой алерт сработает |
|-----------------------|-------------------------------------|-----------------------|
| `payment-5xx`         | Payment отдаёт 500 на 30% запросов  | HighErrorRate         |
| `payment-high-latency`| Payment отвечает с задержкой 2-3s   | HighLatency           |
| `payment-down`        | Payment перестаёт принимать соединения | ServiceDown        |
| `order-cpu-spike`     | Order упирает CPU в 100%            | (визуально в метриках) |
| `db-pool-exhausted`   | Inventory держит все коннекшены БД  | DBPoolExhausted       |
| `inventory-oom`       | Inventory выжирает память до OOM    | (рестарт container'а) |
| `frontend-bff-cascade`| Frontend retry'ит весь стек         | HighErrorRate во всех |
