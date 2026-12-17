SHELL := /bin/bash
.DEFAULT_GOAL := help

UV ?= uv
COMPOSE ?= docker compose
RUN := $(UV) run

.PHONY: help setup up down ps logs doctor llm-pull lint fmt test test-int test-wh ci data-download \
	sim data dbt anomalies parity gate1 clean

help: ## List targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

setup: ## Install Python 3.12 + deps, create .env, install git hooks
	$(UV) sync --extra data
	@test -f .env || (cp .env.example .env && echo "Created .env from .env.example")
	$(RUN) pre-commit install

up: ## Start Postgres+pgvector and Phoenix, wait until ready
	$(COMPOSE) up -d --wait

down: ## Stop services (data volumes are kept)
	$(COMPOSE) down

ps: ## Show service status
	$(COMPOSE) ps

logs: ## Follow service logs
	$(COMPOSE) logs -f --tail=100

doctor: ## Check environment, services and configuration
	$(RUN) adinsight doctor

llm-pull: ## Pull the Ollama models named in .env (LLM_LARGE, LLM_SMALL)
	@set -a; . ./.env; set +a; \
	for m in "$$LLM_LARGE" "$$LLM_SMALL"; do \
		if [ -n "$$m" ]; then ollama pull "$$m" || exit 1; fi; \
	done

lint: ## Ruff lint + format check
	$(RUN) ruff check .
	$(RUN) ruff format --check .

fmt: ## Auto-fix lint issues and format
	$(RUN) ruff check --fix .
	$(RUN) ruff format .

test: ## Unit tests (no services needed)
	$(RUN) pytest -m "not integration and not warehouse"

test-int: ## Integration tests (run `make up` first)
	$(RUN) pytest -m integration

test-wh: ## Warehouse test: small simulation + dbt build in a temp dir (no services needed)
	$(RUN) pytest -m warehouse

ci: lint test test-int test-wh ## Lint + all tests: what every phase gate requires

data-download: ## Download public datasets (no Kaggle account needed in synthetic mode)
	$(RUN) adinsight data download

sim: ## Generate the simulated sources into data/raw/sim and check them
	$(RUN) adinsight sim run
	$(RUN) adinsight sim check

data: data-download sim ## Public datasets + simulated sources: everything dbt reads

dbt: ## dbt build into DuckDB (swapped in only if all tests pass) + export the metric catalog
	$(RUN) adinsight warehouse build
	$(RUN) adinsight warehouse catalog

anomalies: ## Every business anomaly visible in the marts (|z| >= 3 on its metrics)
	$(RUN) adinsight warehouse anomalies

parity: ## 10 MetricFlow metrics equal hand-written SQL
	$(RUN) adinsight warehouse parity

gate1: data dbt anomalies parity ## Phase 1 gate, from whatever DATA_DIR points to

clean: ## Remove caches (keeps data/ and docker volumes)
	rm -rf .pytest_cache .ruff_cache
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
