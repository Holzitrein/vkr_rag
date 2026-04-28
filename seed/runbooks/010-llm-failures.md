# Сбои LLM-сервиса: невалидные ответы, таймауты, недоступный провайдер

## Симптомы
- В таблице `reports` появляются записи с `llm_failed=true`.
- Метрика `llm_calls_total{status="error"}` растёт; `llm_latency_seconds` с долгим хвостом или таймаутом.
- В Telegram отчёты приходят с префиксом `⚠ Низкая уверенность` — пользователи (SRE) обращают внимание, что качество просело.
- В логах llm-сервиса: `openai.APIError`, `openai.APIConnectionError`, либо `jsonschema.ValidationError` после получения ответа.
- Контекст-коллектор не виноват (его latency p95 в норме), коротко исключаем перед расследованием.

## Причины
1. Нет действительного `OPENAI_API_KEY`, либо ключ просрочен/отозван (`401 Unauthorized`).
2. Превышен rate-limit OpenAI (`429 Too Many Requests`), особенно при пиках алертов.
3. Модель вернула ответ не по JSON Schema (даже с `response_format=json_schema` — раз в пару тысяч вызовов случается). Validator отбраковывает, ставит `llm_failed=true`.
4. Сетевая проблема со стороны OpenAI (статус-страница покажет деградацию).
5. Stub-режим включён (`OPENAI_STUB_MODE=1`), и пайплайн работает на детерминированных заглушках — не «сбой», но качество отчёта ниже.
6. Превышен бюджет токенов: ContextBundle слишком большой, prompt не помещается в контекстное окно gpt-4o-mini (128k).

## Диагностика
- `make psql` → `SELECT id, incident_id, llm_failed, latency_ms, llm_model, prompt_version FROM reports ORDER BY id DESC LIMIT 20`.
- LogQL: `{service="llm"} | json | level="error"` — точные исключения.
- Метрика `llm_input_tokens_total` — посмотреть распределение по `incident_id`.
- В переменных окружения llm-контейнера: `OPENAI_STUB_MODE` (1/0), наличие `OPENAI_API_KEY`.
- На реальном инциденте: попытаться пересобрать prompt вручную (`docker exec llm python -m app.dev.prompt_dump <incident_id>`) и проверить размер.

## Митигация
1. Если 401 — заменить ключ в `.env`, `docker compose up -d --no-deps llm`.
2. Если 429 — снизить параллелизм (env `LLM_MAX_CONCURRENCY=2`), либо включить кэш на похожие инциденты.
3. Если модель шумит схемой — повысить `temperature=0`, перепроверить system prompt, при необходимости откатить `prompt_version` на стабильную.
4. При деградации OpenAI — переключить `OPENAI_STUB_MODE=1` временно: пайплайн продолжит работать, в Telegram приходят шаблонные отчёты (но не «тишина»).
5. При переполнении контекста — в context-collector жёстче резать логи (последние 50 строк), top-3 RAG чанка, агрегаты метрик вместо сырых.
6. Записать в `audit_log` фактическое решение incident commander'а — это попадёт в обучение feedback loop'а.

## Связанные сценарии
Сценарий C из `docs/demo-scenarios.md` намеренно ставит невалидный ключ — для защиты диплома показывает graceful fallback без падения пайплайна.
