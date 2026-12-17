"""End to end on a small simulation: dbt build, catalog export, MetricFlow parity.

Runs in a temp data dir (no services, no Kaggle data). `make test-wh`.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from adinsight.sim.config import load_simulation
from adinsight.sim.run import run
from adinsight.warehouse.build import build
from adinsight.warehouse.catalog import export_catalog
from adinsight.warehouse.parity import CASES, check_parity

pytestmark = pytest.mark.warehouse
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def data_dir(tmp_path_factory) -> Path:
    data = tmp_path_factory.mktemp("data")
    mp = pytest.MonkeyPatch()
    mp.chdir(ROOT)
    run(data, load_simulation(scale=0.05))
    result = build(data)
    mp.undo()
    assert result.ok, "dbt build failed (see the dbt output above)"
    return data


def test_warehouse_has_every_mart(data_dir: Path) -> None:
    con = duckdb.connect(str(data_dir / "warehouse.duckdb"), read_only=True)
    tables = {
        r[0]
        for r in con.execute(
            "select table_name from information_schema.tables where table_schema = 'marts'"
        ).fetchall()
    }
    expected = {
        "fct_admob_network_daily",
        "fct_admob_mediation_daily",
        "fct_app_daily",
        "fct_ua_spend_daily",
        "fct_cohort_ltv",
        "fct_experiment_results",
        "fct_change_events",
        "dim_app",
        "dim_country",
        "dim_calendar",
        "metricflow_time_spine",
    }
    assert expected <= tables
    assert not (data_dir / "_build" / "warehouse.duckdb").exists()


def test_catalog_exports_without_problems(data_dir: Path, monkeypatch) -> None:
    monkeypatch.chdir(ROOT)
    result = export_catalog(data_dir)
    assert result.problems == []
    assert result.metrics >= 20
    assert (data_dir / "catalog" / "metric_definitions.jsonl").read_text().count(
        "\n"
    ) == result.metrics


def test_metricflow_matches_sql_on_two_metrics(data_dir: Path, monkeypatch) -> None:
    monkeypatch.chdir(ROOT)
    cases = [c for c in CASES if c.metric in ("ad_revenue", "arpdau")]
    results = check_parity(data_dir, cases)
    assert all(r.ok for r in results), [r for r in results if not r.ok]
