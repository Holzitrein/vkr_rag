# Резкий рост 5xx ответов от payment-service

## Симптомы
- Алерт `HighErrorRate` срабатывает на сервисе `payment-service`.
- Метрика `sum by (service) (rate(http_requests_total{service="payment-service",status=~"5.."}[2m])) / sum by (service) (rate(http_requests_total{service="payment-service"}[2m]))` превышает 0.05.
- Логи `frontend-bff` содержат `checkout.payment_failed` с HTTP 502/503.
- В Grafana панель «5xx error ratio by service» показывает резкий скачок только у `payment-service`.
- Конверсия checkout падает; чаще всего параллельно растёт `payment_errors_total{reason="upstream_5xx"}`.

## Причины
1. Сценарий хаоса `error-rate` принудительно возвращает 500 для части запросов (демо-режим).
2. Банк-эквайер вернул серию 5xx или TCP-сбросов; наш сервис не обработал ошибки graceful.
3. Деплой свежей версии `payment-service` с регрессией: исключение в обработчике `/pay`.
4. Исчерпан внешний rate-limit платёжного шлюза, и шлюз отвечает 429 либо 503.
5. Несоответствие схемы запроса: фронт отправляет поля, которые бэк после миграции не принимает (валидационная ошибка → 500 при отсутствии корректной обработки).

## Диагностика
- LogQL: `{service="payment-service"} | json | level="error"` — посмотреть exception trace.
- Сравнить `rate(http_requests_total{status=~"5.."}[5m])` по разным `instance` — если только один инстанс плох, проблема в конкретной реплике.
- Проверить `_chaos/state`, если стенд тестовый.
- В Loki по correlation id (`request_id` в JSON-логе) проследить полный путь запроса frontend-bff → payment-service.
- В метрике `payment_errors_total{reason}` посмотреть распределение причин: `upstream_5xx`, `validation`, `chaos_injected`.

## Митигация
1. **Демо:** `make recover` или `curl -X POST http://payment-service:8000/_chaos/reset`.
2. Откат свежего деплоя через `docker compose up -d --no-deps payment-service` с предыдущим image tag.
3. Включить fallback-ветку: при 5xx от шлюза — поставить заказ в `pending` статус и обработать асинхронно через outbox.
4. Если виноват rate-limit шлюза — снизить RPS со стороны frontend-bff (увеличить интервал `DEMO_LOAD_RPS`), запросить временный лимит у банка.
5. Уведомить пользователей через статус-страницу, если SLO 99.5% по `payment-service` нарушен на временном окне.

## Профилактика
- Добавить интеграционный тест на «банк отвечает 500» в CI, чтобы fallback-логика всегда покрывалась.
- Включить алерт `PaymentErrorBudgetBurn` (rate of 5xx vs SLO budget) с двухступенчатым окном (1h и 6h).
