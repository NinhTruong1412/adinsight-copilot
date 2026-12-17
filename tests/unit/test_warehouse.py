"""Warehouse checks that need no dbt run: anomaly z-scores, parity comparison, catalog."""

from __future__ import annotations

import math
from datetime import date, timedelta
from pathlib import Path

import duckdb

from adinsight.sim.config import Anomaly, AnomalyCatalog, AnomalyScope
from adinsight.warehouse.anomaly_check import _overlaps, z_score
from adinsight.warehouse.catalog import load_glossary, metric_linkables
from adinsight.warehouse.parity import ParityCase, compare

ROOT = Path(__file__).resolve().parents[2]


def _anomaly(id_: str, type_: str, start: date, days: int = 5, **scope) -> Anomaly:
    return Anomaly(
        id=id_,
        type=type_,
        app="app_puzzle",
        scope=AnomalyScope(**scope),
        start=start,
        end=start + timedelta(days=days - 1),
        expected_cause="test",
        detectable_metrics=["installs"] if type_ != "seasonality" else [],
        split="dev",
    )


def test_overlap_needs_every_scope_field_to_intersect() -> None:
    d = date(2026, 6, 1)
    t1 = _anomaly("A", "floor_too_high", d, countries=["US", "GB"], format="interstitial")
    t1_banner = _anomaly("B", "floor_too_high", d, countries=["US"], format="banner")
    app_wide = _anomaly("C", "serving_restriction", d)
    assert not _overlaps(t1, t1_banner)
    assert _overlaps(t1, app_wide)
    other_app = app_wide.model_copy(update={"app": "app_qr"})
    assert not _overlaps(t1, other_app)


def _ua_warehouse(path: Path, spike_day: date, baseline_noise: list[int]) -> None:
    con = duckdb.connect(str(path))
    con.execute("create schema marts")
    con.execute(
        "create table marts.fct_ua_spend_daily (spend_date date, app_id varchar, "
        "campaign_id varchar, country_code varchar, installs int, paid_installs int, "
        "cost_usd double)"
    )
    start = spike_day - timedelta(days=28)
    for i in range(35):
        d = start + timedelta(days=i)
        installs = 400 if spike_day <= d < spike_day + timedelta(days=5) else 100
        installs += baseline_noise[i % len(baseline_noise)]
        con.execute(
            "insert into marts.fct_ua_spend_daily values (?, 'app_puzzle', 'c1', 'VN', ?, ?, ?)",
            [d, installs, installs, installs * 0.06],
        )
    con.close()


def test_z_score_flags_a_spike_and_ignores_blocked_baseline_days(tmp_path) -> None:
    spike = date(2026, 6, 29)
    _ua_warehouse(tmp_path / "w.duckdb", spike, [0, 3, -2, 5, -4, 1, -3])
    target = _anomaly("T", "traffic_shift_low_tier", spike)
    con = duckdb.connect(str(tmp_path / "w.duckdb"), read_only=True)
    result = z_score(con, target, "installs", AnomalyCatalog(anomalies=[target]))
    assert result.ok and result.z > 30
    assert result.baseline_days == 28
    # another install surge inside the baseline is kept out of it
    earlier = _anomaly("E", "traffic_shift_low_tier", spike - timedelta(days=20), days=3)
    blocked = z_score(con, target, "installs", AnomalyCatalog(anomalies=[target, earlier]))
    tail = 14  # traffic shifts keep their effect for two weeks
    assert blocked.baseline_days == 28 - min(3 + tail, 20)


def test_parity_compare_reports_value_and_key_mismatches() -> None:
    case = ParityCase("m", ["app"], "select 1")
    same = compare(case, {("a",): 1.0, ("b",): math.nan}, {("a",): 1.0 + 1e-12, ("b",): math.nan})
    assert same.ok
    diff = compare(case, {("a",): 1.0, ("c",): 2.0}, {("a",): 1.01, ("b",): 2.0})
    assert not diff.ok
    assert len(diff.mismatches) == 3


def test_glossary_is_valid_and_large_enough() -> None:
    glossary = load_glossary(ROOT / "semantic" / "glossary.yaml")
    assert len(glossary.metrics) >= 20
    assert "ecpm" in glossary.metrics and "ad_unit__format" in glossary.dimensions
    assert glossary.dimensions["ad_unit__format"].values["interstitial"]


def _manifest() -> dict:
    def sm(name, alias, primary_entity=None, entities=(), dims=(), measures=()):
        return {
            "name": name,
            "node_relation": {"schema_name": "marts", "alias": alias},
            "primary_entity": primary_entity,
            "entities": [{"name": e, "type": t, "expr": None} for e, t in entities],
            "dimensions": [{"name": d, "type": t, "expr": None} for d, t in dims],
            "measures": [
                {"name": m, "agg": "sum", "expr": m, "create_metric": False} for m in measures
            ],
        }

    simple = lambda name, measure: {  # noqa: E731
        "name": name,
        "type": "simple",
        "type_params": {"measure": {"name": measure}, "input_measures": [{"name": measure}]},
    }
    return {
        "semantic_models": [
            sm("apps", "dim_app", entities=[("app", "primary")], dims=[("genre", "categorical")]),
            sm(
                "countries",
                "dim_country",
                entities=[("country", "primary")],
                dims=[("tier", "categorical")],
            ),
            sm(
                "network",
                "fct_net",
                "net_row",
                [("app", "foreign"), ("country", "foreign")],
                [("report_date", "time"), ("platform", "categorical")],
                ["rev", "imps"],
            ),
            sm(
                "daily",
                "fct_daily",
                "daily_row",
                [("app", "foreign")],
                [("activity_date", "time")],
                ["dau"],
            ),
        ],
        "metrics": [
            simple("ad_revenue", "rev"),
            simple("dau", "dau"),
            {
                "name": "arpdau",
                "type": "derived",
                "type_params": {
                    "expr": "ad_revenue / dau",
                    "input_measures": [{"name": "rev"}, {"name": "dau"}],
                },
            },
        ],
    }


def test_group_bys_follow_metricflow_naming_and_intersect_across_models() -> None:
    allowed = metric_linkables(_manifest())
    assert set(allowed["ad_revenue"]) == {
        "metric_time",
        "app",
        "app__genre",
        "country",
        "country__tier",
        "net_row__report_date",
        "net_row__platform",
    }
    # derived across two models: only what both reach
    assert set(allowed["arpdau"]) == {"metric_time", "app", "app__genre"}
