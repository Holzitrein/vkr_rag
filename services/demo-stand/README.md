# Demo-стенд

Синтетическая микросервисная система для воспроизведения инцидентов на защите диплома.

## Сервисы

| Сервис              | Порт  | Роль                                                    |
|---------------------|-------|---------------------------------------------------------|
| `frontend-bff`      | 8081  | принимает запросы пользователя, зовёт order + inventory |
| `order-service`     | 8082  | создаёт заказы, зовёт payment                           |
| `payment-service`   | 8083  | списывает оплату, эмуляция внешнего банка               |
| `inventory-service` | 8084  | резервирует товары, пишет в свою schema в Postgres      |
| `chaos-controller`  | 8090  | API для активации сценариев сбоев                       |

Все сервисы экспортируют `/healthz`, `/metrics` (prometheus_client) и пишут JSON-логи в stdout.

## Сценарии сбоев

| POST endpoint                         | Эффект                                        |
|---------------------------------------|-----------------------------------------------|
| `/trigger/payment-high-latency`       | payment отвечает с задержкой 3-5s             |
| `/trigger/payment-5xx`                | payment возвращает 500 на 50% запросов        |
| `/trigger/order-cpu-spike`            | order грузит CPU (фоновый busy-loop)          |
| `/trigger/db-pool-exhausted`          | inventory забирает все коннекшены из пула     |
| `/trigger/payment-down`               | payment полностью падает (uvicorn.exit)       |
| `/trigger/inventory-oom`              | inventory аллоцирует много памяти             |
| `/recover`                            | сбрасывает все эффекты                        |

## Генератор нагрузки

`chaos-controller` держит фоновый asyncio.Task, который бомбит `frontend-bff/checkout` со скоростью
`DEMO_LOAD_RPS` (по умолчанию 10 RPS). Это нужно, чтобы метрики и логи были «живыми» постоянно —
иначе Prometheus rate() = 0 и алерты не срабатывают.
