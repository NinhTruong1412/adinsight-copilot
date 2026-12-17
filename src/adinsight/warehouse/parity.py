"""Metric parity: MetricFlow's numbers must equal hand-written SQL on the marts.

Ten metrics, each with a different shape (time grain, entity, dimension through a join,
filter, ratio, derived metric across semantic models), run through `mf query` and compared
row by row with SQL written directly against the marts.
"""

from __future__ import annotations

import csv
import math
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import duckdb

from adinsight.warehouse.build import DBT_DIR, Paths

REL_TOL = 1e-6


@dataclass(frozen=True)
class ParityCase:
    metric: str
    group_by: list[str]
    sql: str  # returns the group-by keys (dates as YYYY-MM-DD text) then the value
    where: str | None = None
    start: str = "2026-05-01"
    end: str = "2026-08-28"


CASES: list[ParityCase] = [
    ParityCase(
        "ad_revenue",
        ["metric_time__day", "app"],
        """select strftime(report_date, '%Y-%m-%d'), app_id, sum(revenue_usd)
           from marts.fct_admob_network_daily
           where report_date between '2026-05-01' and '2026-08-28' group by all""",
    ),
    ParityCase(
        "ecpm",
        ["metric_time__month", "country__tier"],
        """select strftime(date_trunc('month', report_date), '%Y-%m-%d'), c.tier,
                  sum(revenue_usd) * 1000 / sum(impressions)
           from marts.fct_admob_network_daily f join marts.dim_country c using (country_code)
           where report_date between '2026-05-01' and '2026-08-28' group by all""",
    ),
    ParityCase(
        "match_rate",
        ["metric_time__day"],
        """select strftime(f.report_date, '%Y-%m-%d'),
                  sum(matched_requests) / sum(ad_requests)
           from marts.fct_admob_network_daily f join marts.dim_ad_unit u using (ad_unit_id)
           where f.app_id = 'app_puzzle' and u.format = 'interstitial'
             and report_date between '2026-06-20' and '2026-07-10' group by all""",
        where=(
            "{{ Entity('app') }} = 'app_puzzle' "
            "and {{ Dimension('ad_unit__format') }} = 'interstitial'"
        ),
        start="2026-06-20",
        end="2026-07-10",
    ),
    ParityCase(
        "show_rate",
        ["admob_network_row__app_version"],
        """select app_version, sum(impressions) / sum(matched_requests)
           from marts.fct_admob_network_daily
           where app_id = 'app_cats' and report_date between '2026-05-01' and '2026-08-28'
           group by all""",
        where="{{ Entity('app') }} = 'app_cats'",
    ),
    ParityCase(
        "imps_per_dau",
        ["metric_time__week", "app"],
        """select strftime(date_trunc('week', activity_date), '%Y-%m-%d'), app_id,
                  sum(ad_impressions) / sum(dau)
           from marts.fct_app_daily
           where activity_date between '2026-05-01' and '2026-08-28' group by all""",
    ),
    ParityCase(
        "arpdau",
        ["metric_time__month", "app"],
        """with ad as (
               select date_trunc('month', report_date) m, app_id, sum(revenue_usd) rev
               from marts.fct_admob_network_daily
               where report_date between '2026-05-01' and '2026-08-28' group by all),
           fb as (
               select date_trunc('month', activity_date) m, app_id,
                      sum(iap_revenue_usd) iap, sum(dau) dau
               from marts.fct_app_daily
               where activity_date between '2026-05-01' and '2026-08-28' group by all)
           select strftime(m, '%Y-%m-%d'), app_id, (rev + iap) / dau
           from ad join fb using (m, app_id)""",
    ),
    ParityCase(
        "cpi",
        ["campaign__channel"],
        """select c.channel, sum(f.cost_usd) / sum(f.paid_installs)
           from marts.fct_ua_spend_daily f join marts.dim_campaign c using (campaign_id)
           where spend_date between '2026-05-01' and '2026-08-28' and c.is_paid group by all""",
        where="{{ Dimension('campaign__is_paid') }}",
    ),
    ParityCase(
        "retention_d1",
        ["metric_time__month", "app"],
        """select strftime(date_trunc('month', install_date), '%Y-%m-%d'), app_id,
                  sum(retained_users) / sum(cohort_users)
           from marts.fct_cohort_ltv
           where day_n = 1 and install_date between '2026-05-01' and '2026-08-28' group by all""",
    ),
    ParityCase(
        "roas_d7",
        ["campaign"],
        """select campaign_id, sum(cum_revenue_usd) / sum(cohort_cost_usd)
           from marts.fct_cohort_ltv
           where day_n = 7 and app_id = 'app_puzzle' and channel <> 'organic'
             and install_date between '2026-05-01' and '2026-08-28'
           group by all""",
        where="{{ Entity('app') }} = 'app_puzzle' and {{ Dimension('campaign__is_paid') }}",
    ),
    ParityCase(
        "profit",
        ["metric_time__month"],
        """with ad as (
               select date_trunc('month', report_date) m, sum(revenue_usd) v
               from marts.fct_admob_network_daily
               where report_date between '2026-05-01' and '2026-08-28' group by all),
           iap as (
               select date_trunc('month', activity_date) m, sum(iap_revenue_usd) v
               from marts.fct_app_daily
               where activity_date between '2026-05-01' and '2026-08-28' group by all),
           cost as (
               select date_trunc('month', spend_date) m, sum(cost_usd) v
               from marts.fct_ua_spend_daily
               where spend_date between '2026-05-01' and '2026-08-28' group by all)
           select strftime(m, '%Y-%m-%d'), ad.v + iap.v - cost.v
           from ad join iap using (m) join cost using (m)""",
    ),
]


@dataclass(frozen=True)
class ParityResult:
    metric: str
    rows: int
    mismatches: list[str]

    @property
    def ok(self) -> bool:
        return self.rows > 0 and not self.mismatches


def _key(value: str) -> str:
    """MetricFlow prints times as '2026-05-01 00:00:00' (or with a T); keep the date."""
    text = str(value)
    return text[:10] if len(text) >= 10 and text[4] == "-" and text[7] == "-" else text


def run_mf(case: ParityCase, paths: Paths) -> dict[tuple[str, ...], float]:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "result.csv"
        cmd = [
            str(Path(sys.executable).with_name("mf")),
            "query",
            "--metrics",
            case.metric,
            "--group-by",
            ",".join(case.group_by),
            "--start-time",
            case.start,
            "--end-time",
            case.end,
            "--csv",
            str(out),
        ]
        if case.where:
            cmd += ["--where", case.where]
        env = {**os.environ, **paths.env(), "DBT_PROFILES_DIR": str(DBT_DIR.resolve())}
        proc = subprocess.run(
            cmd, cwd=DBT_DIR, env=env, capture_output=True, text=True, check=False
        )
        if proc.returncode != 0 or not out.exists():
            raise RuntimeError(f"mf query {case.metric} failed:\n{proc.stdout}\n{proc.stderr}")
        with out.open(newline="") as fh:
            rows = list(csv.DictReader(fh))
    result = {}
    for row in rows:
        key = tuple(_key(row[g]) for g in case.group_by)
        value = row[case.metric]
        result[key] = float(value) if value not in ("", "None") else math.nan
    return result


def run_sql(con: duckdb.DuckDBPyConnection, case: ParityCase) -> dict[tuple[str, ...], float]:
    out = {}
    for row in con.execute(case.sql).fetchall():
        *keys, value = row
        out[tuple(str(k) for k in keys)] = float(value) if value is not None else math.nan
    return out


def compare(case: ParityCase, mf: dict, sql: dict) -> ParityResult:
    mismatches = []
    for key in sorted(set(mf) | set(sql)):
        a, b = mf.get(key), sql.get(key)
        if a is None or b is None:
            mismatches.append(f"{key}: only in {'SQL' if a is None else 'MetricFlow'}")
        elif not (
            (math.isnan(a) and math.isnan(b)) or math.isclose(a, b, rel_tol=REL_TOL, abs_tol=1e-9)
        ):
            mismatches.append(f"{key}: MetricFlow {a!r} vs SQL {b!r}")
    return ParityResult(case.metric, len(sql), mismatches)


def check_parity(data_dir: Path, cases: list[ParityCase] = CASES) -> list[ParityResult]:
    paths = Paths.from_data_dir(data_dir)
    con = duckdb.connect(str(paths.warehouse), read_only=True)
    try:
        sql_results = [run_sql(con, case) for case in cases]
    finally:
        con.close()  # MetricFlow opens the same file
    return [
        compare(case, run_mf(case, paths), sql)
        for case, sql in zip(cases, sql_results, strict=True)
    ]


def render(results: list[ParityResult]) -> str:
    lines = []
    for r in results:
        lines.append(f"[{'OK' if r.ok else 'FAIL':4}] {r.metric:14} {r.rows} rows")
        lines += [f"       {m}" for m in r.mismatches[:5]]
    lines.append(f"{sum(r.ok for r in results)}/{len(results)} metrics match hand-written SQL")
    return "\n".join(lines)
