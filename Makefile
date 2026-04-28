.PHONY: help up down restart logs ps seed demo trigger recover psql test lint fmt up-elastic e2e clean n8n-import sent zabbix-config

PROJECT       := alert-fin
COMPOSE_BASE  := docker compose -p $(PROJECT)
COMPOSE_DEMO  := docker compose -p $(PROJECT) -f docker-compose.yml -f docker-compose.demo.yml
COMPOSE_ELAST := docker compose -p $(PROJECT) -f docker-compose.yml -f docker-compose.elastic.yml

help: ## Show this help
	@awk 'BEGIN {FS = ":.*?## "} /^[a-zA-Z_-]+:.*?## / {printf "  \033[36m%-15s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

up: ## Start the base stack (postgres, n8n, ingest, grafana, prometheus, loki, zabbix, services)
	$(COMPOSE_BASE) up -d

up-elastic: ## Start base stack + Elasticsearch overlay
	$(COMPOSE_ELAST) up -d

demo: ## Start demo microservices overlay (requires base stack)
	$(COMPOSE_DEMO) up -d

down: ## Stop and remove all containers
	$(COMPOSE_DEMO) -f docker-compose.elastic.yml down

restart: down up ## Restart the base stack

logs: ## Tail logs of the base stack
	$(COMPOSE_BASE) logs -f --tail=100

ps: ## Show running containers
	$(COMPOSE_DEMO) ps

seed: ## Load runbooks into pgvector (idempotent, stub-aware)
	$(COMPOSE_BASE) --profile seed run --rm seed

trigger: ## Trigger a chaos scenario: make trigger SCENARIO=payment-5xx
	@if [ -z "$(SCENARIO)" ]; then echo "Usage: make trigger SCENARIO=<name>"; exit 1; fi
	curl -fsS -X POST http://localhost:8090/trigger/$(SCENARIO)

recover: ## Reset all chaos effects
	curl -fsS -X POST http://localhost:8090/recover

n8n-import: ## Re-import + reactivate n8n workflows from n8n/workflows/
	$(COMPOSE_BASE) restart n8n
	@echo "n8n restarted; entrypoint imports & activates everything in n8n/workflows/."

sent: ## Show last few messages the telegram-bot has 'sent' (DRY_RUN sink)
	$(COMPOSE_BASE) exec telegram-bot sh -c "cat /tmp/sent.json 2>/dev/null | tail -c 8000 || echo '[]'"

zabbix-config: ## Re-run the Zabbix bootstrapper (idempotent: media type + hosts + action)
	$(COMPOSE_BASE) up -d --force-recreate zabbix-config
	$(COMPOSE_BASE) logs --tail=80 zabbix-config

psql: ## Open psql shell inside postgres container
	$(COMPOSE_BASE) exec postgres psql -U $${POSTGRES_USER:-incident} -d $${POSTGRES_DB:-incident_db}

test: ## Run unit tests in every service
	@for s in services/ingest services/context-collector services/llm services/telegram-bot; do \
		echo "--- $$s ---"; \
		(cd $$s && uv run --frozen pytest) || exit 1; \
	done

e2e: ## Run the end-to-end test (requires stack running)
	pytest tests/e2e -v

lint: ## Ruff check across all services
	@for s in services/ingest services/context-collector services/llm services/telegram-bot; do \
		(cd $$s && uv run --frozen ruff check .) || exit 1; \
	done

fmt: ## Ruff format across all services
	@for s in services/ingest services/context-collector services/llm services/telegram-bot; do \
		(cd $$s && uv run --frozen ruff format .); \
	done

clean: ## Remove volumes and caches (DESTRUCTIVE)
	$(COMPOSE_DEMO) -f docker-compose.elastic.yml down -v
	rm -rf .ruff_cache .pytest_cache
