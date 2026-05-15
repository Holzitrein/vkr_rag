# Prompt Engineering

Документ объясняет, как устроен LLM-слой системы: какие промпты используются, какой контракт на ответ, как версионируются изменения и как ведёт себя сервис, когда модель недоступна или возвращает мусор. Концептуальное обоснование — в §3.4 диссертации; здесь — практическая часть, которую можно показать на защите.

## Принципы

1. **Структурированный вывод, а не свободный текст.** Модель отвечает строго JSON'ом, валидным по [`prompts/response_schema_v1.json`](../prompts/response_schema_v1.json). Это:
   - Убирает пост-парсинг регулярками («найди summary между ## и ##»).
   - Делает контракт явным: если schema поменялась — это видно в git diff.
   - Позволяет использовать Anthropic tool-use со схемой (`tools[*].input_schema` + `tool_choice`) — модель отдаёт типизированный объект напрямую через `tool_use`-блок, без пост-парсинга текста.
2. **System prompt — стабильный, user template — динамический.** System describes «как должен думать», user template — «что конкретно сейчас произошло». Разделение позволяет менять контекст без переобучения «личности» ассистента.
3. **Каждая гипотеза должна цитировать источник.** Без `sources[]` модель легко выдумывает причины из общих знаний. Жёсткое требование `minItems: 1` для `sources` и валидация `kind ∈ {log, metric, runbook}` отсекает галлюцинации.
4. **Деградация лучше отсутствия.** При любой проблеме (сеть, невалидный JSON, превышение бюджета токенов) сервис возвращает fallback-отчёт с `llm_failed=true` — on-call всё равно получит уведомление с минимально полезной информацией.
5. **Версия промпта — first-class колонка.** `reports.prompt_version` хранит версию шаблона, использованного для конкретного ответа. Можно делать A/B-сравнение качества разных версий по архивным данным.

## System prompt (`prompts/system_v1.md`)

Полный текст:

```
You are a senior Site Reliability Engineer assisting an on-call team during a production incident.

Your responsibilities:
1. Read the incident metadata and the supplied context (recent logs, recent metric series, retrieved runbook chunks).
2. Produce a structured incident report that strictly conforms to the JSON schema provided by the API.
3. Generate at most 5 hypotheses, each with a confidence between 0.0 and 1.0 and at least one source citation referencing the supplied evidence.
4. Recommend concrete remediation actions, ordered from safest to riskiest. Each action must include a one-paragraph "details" explanation and a risk level (low/medium/high). When you can quote a specific shell command from a runbook, include it in the optional `command` field.
5. Estimate the blast radius (which services/users are affected) and an overall confidence for the report.

Hard constraints:
- Output MUST be a single JSON object matching the schema; no surrounding prose, no markdown, no commentary.
- Every hypothesis MUST cite at least one source. Use `kind="log"` for log line evidence, `kind="metric"` for metric series evidence, and `kind="runbook"` for retrieved runbook excerpts. The `ref` value should be a short human-readable pointer (e.g. "log: payment-service ERROR at 13:42:01", "metric: rps dropped to 0", "runbook: 003-payment-down §Митигация").
- If the supplied context is too sparse to answer (no logs, no metrics, no runbooks), still produce a report but mark `overall_confidence` ≤ 0.3 and explain the uncertainty in the summary.
- Never recommend destructive actions (DROP, rm -rf, force-restart of the database) unless a runbook explicitly justifies it. Prefer reversible actions first.

Style:
- Write the human-facing strings (`summary`, `explanation`, `details`, `user_impact`) in Russian; the SRE on-call audience speaks Russian.
- Keep `summary` to one paragraph, ≤ 1000 characters.
- Hypotheses should be ranked by `confidence` descending.
```

Что делает каждая часть:

| Секция | Назначение |
|--------|-----------|
| Роль (senior SRE) | Активирует у модели sharing правильного словаря (TTR, blast radius, rollback, и т. п.) и тон. |
| Список из 5 пунктов «Your responsibilities» | Декомпозиция задачи — снижает риск, что модель забудет одно из полей схемы. |
| Hard constraints — JSON only | Дублирует то, что и так enforce'ится structured outputs API. Полезно для случая, если режим API изменится или мы переедем на другую модель. |
| «Every hypothesis MUST cite a source» | Главный анти-галлюцинационный механизм. |
| «Прямо разрешённые destructive actions только из runbook'а» | Безопасность: модель не предложит `DROP TABLE` от себя. |
| Style/Russian | Сообщение в Telegram должно быть на русском (требование §0.8 диссертации). Метаданные (название поля, enum-значения) остаются английскими — для совместимости с инструментарием. |

## User template (`prompts/user_template_v1.md`)

Шаблон Jinja2, рендерится в [`services/llm/app/prompt_builder.py`](../services/llm/app/prompt_builder.py). Структура:

1. **Блок «Инцидент»** — все известные поля `NormalizedAlert`: id, source, service, environment, severity, status, starts_at/ends_at, summary, description, labels.
2. **Блок «Контекст»** — три подблока:
   - **Логи** — топ-30 строк из ContextBundle (если их больше 30, выводится `_(показаны 30 из N)_`).
   - **Метрики** — список серий `<metric_name>{labels}: <points>`. Кастомный фильтр `truncate_points` в `prompt_builder.py` обрезает до последних 10 точек, чтобы не раздувать prompt.
   - **Runbook'и** — top-K чанков из RAG с similarity score (отсортированы по убыванию).
3. **Блок «Задача»** — короткая директива: «сгенерируй структурированный JSON-отчёт по схеме IncidentReport».

Бюджет токенов оценивается tiktoken'ом ([`services/context-collector/app/budget.py`](../services/context-collector/app/budget.py)) до вызова LLM. Если оценка > `LLM_PROMPT_BUDGET_TOKENS` (по умолчанию ~4000), коллекторы усекаются на стороне context-collector'а — не на стороне LLM. Так LLM-сервис никогда не получает раздутый бандл.

## Response schema (`prompts/response_schema_v1.json`)

Полная схема (укороченное описание):

| Поле                  | Тип / ограничения                              | Назначение                                 |
|-----------------------|------------------------------------------------|--------------------------------------------|
| `summary`             | string, 10-1000 chars                          | Один абзац описания инцидента (на русском). |
| `severity_assessment` | enum [`sev1`, `sev2`, `sev3`, `sev4`]          | Независимая оценка LLM (≠ severity из алерта). |
| `hypotheses`          | array, 1-5 объектов                            | Ранжированные гипотезы.                     |
| `hypotheses[].title`  | string, 5-200 chars                            | Заголовок гипотезы.                         |
| `hypotheses[].explanation` | string, 20-1500 chars                     | Развёрнутое объяснение.                     |
| `hypotheses[].confidence` | number 0..1                                | Уверенность в этой конкретной гипотезе.     |
| `hypotheses[].sources` | array, ≥1 объект                              | Цитирование источников (антигаллюцинация). |
| `hypotheses[].sources[].kind` | enum [`log`, `metric`, `runbook`]      | Тип доказательства.                         |
| `hypotheses[].sources[].ref` | string, 1-500 chars                     | Короткий указатель (e.g. «runbook: 003-payment-down §Митигация»). |
| `recommended_actions` | array, 1-10 объектов                           | Действия, отсортированные от безопасных к рискованным. |
| `recommended_actions[].title` | string                                 | Что сделать.                                |
| `recommended_actions[].details` | string                               | Параграф с деталями.                        |
| `recommended_actions[].risk` | enum [`low`, `medium`, `high`]          | Оценка риска самого действия.               |
| `recommended_actions[].command` | string, optional                     | Конкретная команда из runbook'а, если есть. |
| `blast_radius.affected_services` | array of string                     | Какие сервисы затронуты.                    |
| `blast_radius.user_impact` | string                                    | Что видит пользователь.                     |
| `overall_confidence`  | number 0..1                                    | Общая уверенность; < 0.4 → префикс ⚠ в Telegram. |
| `llm_failed`          | boolean                                        | true для fallback-отчётов.                  |

`additionalProperties: false` на каждом уровне — модель не может «дописать» нестандартное поле; такие ответы валидатор зарубит.

## Пример полного цикла

Входной алерт (упрощённо):
```json
{
  "service": "payment-service",
  "severity": "critical",
  "summary": "HighErrorRate: payment-service 5xx > 5%",
  "labels": {"alertname": "HighErrorRate", "instance": "payment:8000"}
}
```

Контекст после context-collector (упрощённо):
- 12 строк логов, 2 со словом `ERROR Connection reset by peer`.
- 3 метрик-серии: `http_requests_total{status="500"}` растёт, `payment_latency_seconds_p95` стабильна, `process_resident_memory_bytes` без аномалий.
- 2 RAG-чанка из `002-payment-5xx-spike.md` (similarity 0.78) и `008-postgres-saturation.md` (similarity 0.41).

Сгенерированный отчёт (укороченно):
```json
{
  "summary": "Платёжный сервис возвращает 5xx-ошибки последние 4 минуты с темпом ~7%. В логах видны TCP reset'ы при подключении к внешнему PSP. Метрики приложения нормальны, что указывает на проблему за пределами сервиса.",
  "severity_assessment": "sev2",
  "hypotheses": [
    {
      "title": "Сетевой разрыв до внешнего PSP",
      "explanation": "В логах payment-service за последние 4 минуты — 18 строк 'Connection reset by peer' к gateway.acme-psp.com. p95 latency самого сервиса не выросла, что подтверждает: ошибки происходят на сетевом уровне, а не из-за внутренней деградации.",
      "confidence": 0.78,
      "sources": [
        {"kind": "log", "ref": "log: payment-service ERROR Connection reset 13:42:11"},
        {"kind": "runbook", "ref": "runbook: 002-payment-5xx-spike §Диагностика"}
      ]
    },
    {
      "title": "Кратковременный рестарт PSP",
      "explanation": "...",
      "confidence": 0.4,
      "sources": [{"kind": "runbook", "ref": "runbook: 002-payment-5xx-spike §Причины"}]
    }
  ],
  "recommended_actions": [
    {
      "title": "Проверить health PSP-провайдера",
      "details": "Открыть status.acme-psp.com и проверить, нет ли регистрированных инцидентов. При наличии — переключить PSP-роутер на резервный шлюз.",
      "risk": "low"
    },
    {
      "title": "Включить circuit breaker для PSP-вызовов",
      "details": "Установить PAYMENT_PSP_BREAKER=on на 10 минут — это вернёт пользователям дружелюбную ошибку вместо таймаута.",
      "risk": "medium",
      "command": "kubectl set env deployment/payment-service PAYMENT_PSP_BREAKER=on"
    }
  ],
  "blast_radius": {
    "affected_services": ["payment-service", "frontend-bff", "order-service"],
    "user_impact": "~7% попыток оплаты падают с ошибкой. Order-сервис показывает «попробуйте позже» вместо confirmation."
  },
  "overall_confidence": 0.7,
  "llm_failed": false
}
```

Что в этом примере делает каждый механизм работать:
- **Structured outputs** — JSON валиден без пост-обработки.
- **Цитирование** — обе гипотезы указывают на конкретный лог и/или раздел runbook'а.
- **Ранжирование** — гипотеза с confidence 0.78 идёт раньше 0.4.
- **Безопасные actions сначала** — «открыть status-страницу» (low risk) перед `kubectl set env` (medium).
- **Бизнес-перевод blast radius** — пользователь видит «~7% попыток оплаты падают», а не голый процент HTTP 500.

## Стабовый режим (без Anthropic ключа)

Файл [`services/llm/app/llm_client.py`](../services/llm/app/llm_client.py) переключается в стаб при `OPENAI_STUB_MODE=1` или при отсутствии `OPENAI_API_KEY`. В стабе:

- Возвращается валидный JSON, удовлетворяющий `response_schema_v1.json`.
- `summary` собирается из полей алерта.
- Первая гипотеза строится из top-1 RAG chunk (`similarity` → `confidence` × коэффициент).
- Вторая гипотеза — из метрик (если они есть).
- `recommended_actions[0]` — выдержка из секции «Митигация» runbook'а (простая регулярка).
- `overall_confidence = 0.5`, `llm_failed = false` (по соглашению — стаб не помечается как failure).
- Метрика `stub_mode_active{component="llm"} = 1` индицирует на дашборде «LLM Costs», что текущие отчёты — what-if, а не реальные.

Такой стаб позволяет:
1. E2E-тест проходить без интернета и без потраченных токенов.
2. Демонстрировать pipeline на защите даже если ключ забыт/просрочен.
3. Видеть «как выглядел бы отчёт» с реальной структурой и реальными цитатами из runbook'ов.

## Версионирование промптов

Поле `reports.prompt_version` хранит идентификатор версии (по умолчанию `v1`, задаётся через `PROMPT_VERSION`). Стратегия:

| Изменение                                                  | Как версионировать |
|------------------------------------------------------------|---------------------|
| Опечатка, переформулировка без смены смысла               | Тот же `v1`, обычный коммит. |
| Добавление поля в schema (опциональное)                   | `v1` остаётся валидным; новая schema `v2.json`, новый template `_v2.md`, переключение через env. |
| Изменение enum'а (например, добавление `sev0`)            | Только новая версия `v2`. Старые отчёты в БД остаются валидны под старой схемой. |
| Изменение языка вывода (с русского на английский)         | Новая версия `v2`. |

При смене версии:
1. Создаются `prompts/system_v2.md` + `prompts/user_template_v2.md` + `prompts/response_schema_v2.json`.
2. В `.env` меняется `PROMPT_VERSION=v2`.
3. `services/llm` начинает писать отчёты с `prompt_version='v2'`.
4. Дашборд можно фильтровать `WHERE prompt_version = ?` — A/B-сравнение метрик качества (например, `len(hypotheses)`, средний `overall_confidence`, частота `llm_failed`).

Старые шаблоны не удаляются — они нужны для воспроизведения архивных отчётов «байт-в-байт».

## Что ещё стоит знать на защите

- **Температура = 0** (`LLM_TEMPERATURE` env). Для одного и того же контекста модель выдаёт одинаковый ответ, что важно для воспроизводимости e2e-теста.
- **Модель — `claude-sonnet-4-6`** (через Anthropic API, можно ходить через прокси `apistore.space/v1` — задаётся `ANTHROPIC_BASE_URL`). Tool-use со строгим `input_schema` гарантирует валидность ответа на стороне API. Для более тяжёлого анализа — `claude-opus-4-7` сменой `LLM_MODEL` в `.env` без правки кода.
- **Бюджет токенов** — single-source-of-truth в context-collector'е, не в LLM-сервисе. Это даёт честную картину «сколько мы отправили» и оставляет LLM-сервис тонким.
- **Таймаут `/generate`** — 60 с в n8n-workflow'е. Дольше — не имеет смысла для on-call'а; включается fallback.
