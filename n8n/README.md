# n8n Workflows

Workflow'ы автоматически импортируются и активируются на каждом старте контейнера
скриптом [`entrypoint.sh`](./entrypoint.sh) (`n8n import:workflow` + `n8n update --all --active=true`).
Файлы из `n8n/workflows/` смонтированы read-only в `/workflows`.

UI: <http://localhost:5678> · логин/пароль из `.env` (`N8N_BASIC_AUTH_USER` / `..._PASSWORD`, по умолчанию `admin/admin`).

## `incident-pipeline.json`

Основной workflow анализа инцидента — это **канонический оркестратор пайплайна**.
LLM-сервис умеет звать telegram-bot напрямую (env `TELEGRAM_SEND_ENABLED`), но в compose
эта опция выключена по умолчанию, чтобы избежать дубликатов: владелец доставки — n8n.

```text
Webhook (POST /webhook/incident, 202 immediately)
    ↓
Collect Context  (HTTP → context-collector:8000/collect, 35s budget)
    ↓
LLM Generate     (HTTP → llm:8000/generate, 60s budget)
    ↓
IF llm_failed
    ├─ true  → Telegram (Fallback)  — отдельный путь под будущую эскалацию
    └─ false → Telegram (Happy)
```

`Telegram (Fallback)` и `Telegram (Happy)` сегодня вызывают один и тот же `/send` —
форматирование `⚠ Низкая уверенность` уже зашито в `formatters.render_report`, когда
`report.llm_failed=true`. Раздельные узлы оставлены как точка расширения (PagerDuty,
SMS, Slack по тяжёлым кейсам).

## `incident-pipeline-errors.json`

Error-handler workflow. Срабатывает по `ErrorTrigger`, когда любой workflow с
`settings.errorWorkflow="incident-pipeline-errors"` падает. Code-node собирает
синтетический `IncidentReport` с `llm_failed=true` и отправляет в тот же `/send`,
чтобы оператор получил уведомление о сбое самого пайплайна.

## Ручной тест webhook'а

```bash
curl -fsS -X POST http://localhost:5678/webhook/incident \
  -H 'Content-Type: application/json' \
  -d '{"incident_id": 1, "fingerprint": "manual-test", "source": "manual", "service": "payment-service", "severity": "warning"}'
# → 202 Accepted

# через ~5–10s проверяем результат:
docker compose -p alert-fin exec telegram-bot sh -c "tail -c 4000 /tmp/sent.json"
# или make sent
```

В UI n8n: Executions → последний запуск incident-pipeline должен быть зелёным,
все 4 HTTP-узла — успешны.

## Если автоимпорт не сработал

```bash
# смотрим, что произошло
docker compose -p alert-fin logs --tail=80 n8n | grep entrypoint

# принудительный реимпорт
make n8n-import   # = docker compose restart n8n

# совсем ручной путь:
# 1. http://localhost:5678 → Workflows → Import from File
# 2. выбрать n8n/workflows/incident-pipeline.json
# 3. справа сверху переключатель Active
```
