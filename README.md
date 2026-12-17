# AdInsight Copilot

A question-answering copilot for the marketing and product teams of an ad-monetized mobile app
publisher. It answers metric questions through a semantic layer (Text-to-SQL), answers "how do we
do X" from internal documents (hybrid RAG with citations), and diagnoses why revenue moved
(an agent over warehouse tools).

This is a **portfolio project** built on public datasets plus a documented simulation layer: see
[DATA.md](DATA.md) for what is real and what is simulated. Everything runs locally; no cloud account
is needed.

**Status:** Phases 0 (foundations) and 1 (data and warehouse) are done; Phase 2 (metric
questions) is next. Progress, gates and decisions are tracked in [PROGRESS.md](PROGRESS.md).

## Stack (local-first)

| Concern | Choice |
| --- | --- |
| Warehouse | DuckDB + dbt Core + MetricFlow semantic layer (Phase 1) |
| Vector + full-text store | Postgres 17 + pgvector + unaccent, in Docker |
| Orchestration | LangGraph (Phase 2), Airflow standalone for the daily pipeline (Phase 4) |
| LLM | Local Ollama by default (`qwen3.5:9b` large, `qwen3.5:4b` small); any OpenAI-compatible endpoint via `.env` |
| Embeddings / reranker | `BAAI/bge-m3` (1024 dims) / `BAAI/bge-reranker-v2-m3`, run locally |
| Tracing | Arize Phoenix, in Docker |
| Tooling | Python 3.12, uv, ruff, pytest, pre-commit |

## Quickstart

Needs Docker Desktop, [uv](https://docs.astral.sh/uv/) and [Ollama](https://ollama.com)
(`brew install ollama`). The default models need about 10 GB of disk and run on 16 GB of RAM.

```bash
make setup      # Python 3.12 + deps, .env from .env.example, git hooks
make up         # Postgres+pgvector (port 5433) and Phoenix (http://localhost:6006)
make llm-pull   # pull the Ollama models named in .env (starts nothing; run `ollama serve`)
make doctor     # check environment, services and configuration
make ci         # lint + unit + integration tests
uv run adinsight doctor --ping-llm   # one real request to each model
```

To use a hosted API instead, set `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_LARGE` and `LLM_SMALL` in
`.env`.

Public datasets download from Kaggle without an account (see [DATA.md](DATA.md) for licences):

```bash
uv run adinsight data list
make data-download
```

## Data and warehouse

```bash
make data       # public datasets + simulated sources in data/raw/sim (about 30 s)
make dbt        # dbt build into DuckDB (data/warehouse.duckdb) + metric catalog (about 10 s)
make anomalies  # each labelled business anomaly is visible in the marts (|z| >= 3)
make parity     # 10 MetricFlow metrics equal hand-written SQL
```

The warehouse has `staging`, `intermediate` and `marts` schemas (38 dbt models, 115 tests); the
copilot reads `marts` only. Metrics are defined once in the MetricFlow semantic layer
(`dbt/models/semantic/`), with Vietnamese names and synonyms in `semantic/glossary.yaml`. To
query them by hand:

```bash
cd dbt
export DBT_PROFILES_DIR=$PWD ADINSIGHT_WAREHOUSE=$PWD/../data/warehouse.duckdb \
       ADINSIGHT_SIM_DIR=$PWD/../data/raw/sim
uv run mf query --metrics ad_revenue,ecpm,arpdau --group-by metric_time__month,app
uv run mf query --metrics retention_d1,roas_d30 --group-by campaign__channel
```

`dbt build` writes a new file in `data/_build/`; it replaces `data/warehouse.duckdb` only when
every model and test passes.

## Layout

```
configs/            dataset catalog, simulation parameters, labelled anomalies
dbt/                dbt project: staging, intermediate, marts, semantic models and metrics
semantic/           glossary.yaml: Vietnamese metric names and synonyms
infra/postgres/     database init scripts
src/adinsight/      Python package: config, llm/, embeddings/, datasets, doctor, cli,
                    sim/ (generator), warehouse/ (build, catalog, anomaly and parity checks)
tests/unit/         fast tests, no services
tests/integration/  tests against the docker compose services
tests/warehouse/    small simulation + dbt build end to end (no services)
data/               downloaded and generated data, warehouse.duckdb (git-ignored)
```
