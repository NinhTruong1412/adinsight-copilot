"""Check that every labelled business anomaly is visible in the warehouse.

For each anomaly and each of its `detectable_metrics`, the metric is computed per day from
the marts, over the anomaly's detection scope (app, countries, format...). Then

    z = (mean over the anomaly window - mean over the baseline) / std over the baseline

where the baseline is the 28 days before the window, minus the days of other anomalies (and
their tails) that move the same metric in an overlapping scope; when fewer than 14 clean days
remain the lookback grows to 56 days. The gate requires |z| >= 3 on every declared metric.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import duckdb

from adinsight.sim.config import Anomaly, AnomalyCatalog, AnomalyScope

Z_MIN = 3.0
BASELINE_DAYS = 28
BASELINE_MAX_DAYS = 56
MIN_CLEAN_DAYS = 14


@dataclass(frozen=True)
class MetricSpec:
    """How to compute one metric per day; `dims` maps scope fields to columns."""

    table: str
    date_col: str
    numerator: str
    denominator: str | None
    dims: dict[str, str]
    window_shift: int = 0  # retention: cohorts installed the day before reach D1 in the window
    where: str = "true"


METRICS: dict[str, MetricSpec] = {
    "ecpm": MetricSpec(
        "marts.fct_admob_network_daily",
        "report_date",
        "sum(revenue_usd) * 1000",
        "sum(impressions)",
        {"countries": "country_code", "format": "format", "version": "app_version"},
    ),
    "show_rate": MetricSpec(
        "marts.fct_admob_network_daily",
        "report_date",
        "sum(impressions)",
        "sum(matched_requests)",
        {"countries": "country_code", "format": "format", "version": "app_version"},
    ),
    "match_rate": MetricSpec(
        "marts.fct_admob_network_daily",
        "report_date",
        "sum(matched_requests)",
        "sum(ad_requests)",
        {"countries": "country_code", "format": "format", "version": "app_version"},
    ),
    "ad_impressions": MetricSpec(
        "marts.fct_admob_network_daily",
        "report_date",
        "sum(impressions)",
        None,
        {"countries": "country_code", "format": "format", "version": "app_version"},
    ),
    "impressions_by_ad_source": MetricSpec(
        "marts.fct_admob_mediation_daily",
        "report_date",
        "sum(impressions)",
        None,
        {"countries": "country_code", "format": "format", "ad_source": "ad_source_id"},
    ),
    "imps_per_dau": MetricSpec(
        "marts.fct_app_daily",
        "activity_date",
        "sum(ad_impressions)",
        "sum(dau)",
        {"countries": "country_code"},
    ),
    "retention_d1": MetricSpec(
        "marts.fct_cohort_ltv",
        "install_date",
        "sum(retained_users)",
        "sum(cohort_users)",
        {"countries": "country_code", "campaign": "campaign_id"},
        window_shift=-1,
        where="day_n = 1",
    ),
    "installs": MetricSpec(
        "marts.fct_ua_spend_daily",
        "spend_date",
        "sum(installs)",
        None,
        {"countries": "country_code", "campaign": "campaign_id"},
    ),
    "cpi": MetricSpec(
        "marts.fct_ua_spend_daily",
        "spend_date",
        "sum(cost_usd)",
        "sum(paid_installs)",
        {"countries": "country_code", "campaign": "campaign_id"},
    ),
}

# Metrics each anomaly type physically moves (wider than what it is labelled with), used to
# keep other incidents out of a baseline.
AFFECTS: dict[str, set[str]] = {
    "sdk_broken": {"show_rate", "ad_impressions", "imps_per_dau", "impressions_by_ad_source"},
    "ad_source_lost_bidding": {"impressions_by_ad_source", "ecpm"},
    "traffic_shift_low_tier": {"ecpm", "installs", "cpi", "ad_impressions"},
    "floor_too_high": {"match_rate", "ecpm", "ad_impressions", "impressions_by_ad_source"},
    "serving_restriction": {
        "ad_impressions",
        "ecpm",
        "match_rate",
        "impressions_by_ad_source",
        "imps_per_dau",
    },
    "interstitial_frequency": {
        "imps_per_dau",
        "retention_d1",
        "ad_impressions",
        "ecpm",
        "impressions_by_ad_source",
    },
    "cpi_increase": {"cpi"},
    "seasonality": {"ecpm"},
    "data_late": set(),
}
# Days an anomaly keeps moving its metrics after it ends: users slow to install the hotfix
# keep the broken SDK; users bought in a T3 push stay active and keep the eCPM mix low.
TAIL_DAYS: dict[str, int] = {"sdk_broken": 10, "traffic_shift_low_tier": 14}
# Scope fields that name something new (a version exists only from its release day): the
# window is measured on it, the baseline on the app as a whole.
WINDOW_ONLY_FIELDS = {"version"}


@dataclass(frozen=True)
class ZResult:
    anomaly_id: str
    metric: str
    z: float | None
    window_mean: float | None
    baseline_mean: float | None
    baseline_days: int
    note: str = ""

    @property
    def ok(self) -> bool:
        return self.z is not None and abs(self.z) >= Z_MIN


def _scope_values(scope: AnomalyScope, field: str) -> list[str] | None:
    value = getattr(scope, field)
    if value is None or value == []:
        return None
    return value if isinstance(value, list) else [value]


def _overlaps(a: Anomaly, b: Anomaly) -> bool:
    """Do two anomalies touch the same slice of data? Unset fields mean 'everything'."""
    if a.app is not None and b.app is not None and a.app != b.app:
        return False
    for field in ("countries", "format", "version", "ad_source", "campaign"):
        va, vb = _scope_values(a.scope, field), _scope_values(b.scope, field)
        if va is not None and vb is not None and not set(va) & set(vb):
            return False
    return True


def _days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def daily_series(
    con: duckdb.DuckDBPyConnection,
    spec: MetricSpec,
    app_id: str | None,
    scope: AnomalyScope,
    start: date,
    end: date,
    *,
    skip: set[str] = frozenset(),
) -> dict[date, float]:
    filters, params = [spec.where, f"{spec.date_col} between ? and ?"], [start, end]
    if app_id is not None:
        filters.append("app_id = ?")
        params.append(app_id)
    for field, column in spec.dims.items():
        values = _scope_values(scope, field)
        if values is None or field in skip:
            continue
        filters.append(f"{column} in ({', '.join('?' for _ in values)})")
        params.extend(values)
    value = (
        spec.numerator
        if spec.denominator is None
        else (f"{spec.numerator} / nullif({spec.denominator}, 0)")
    )
    rows = con.execute(
        f"select {spec.date_col} as d, {value} as v from {spec.table} "
        f"where {' and '.join(filters)} group by 1",
        params,
    ).fetchall()
    return {d: float(v) for d, v in rows if v is not None}


def z_score(
    con: duckdb.DuckDBPyConnection, anomaly: Anomaly, metric: str, catalog: AnomalyCatalog
) -> ZResult:
    spec = METRICS[metric]
    scope = anomaly.detect_scope if anomaly.detect_scope is not None else anomaly.scope
    shift = timedelta(days=spec.window_shift)
    w_start, w_end = anomaly.start + shift, anomaly.end + shift
    window = daily_series(con, spec, anomaly.app, scope, w_start, w_end)
    if not window:
        return ZResult(anomaly.id, metric, None, None, None, 0, "no data in window")

    blocked: set[date] = set()
    for other in catalog.anomalies:
        if other.id == anomaly.id or metric not in AFFECTS[other.type]:
            continue
        if _overlaps(other, anomaly) or _overlaps(
            other, anomaly.model_copy(update={"scope": scope})
        ):
            tail = timedelta(days=TAIL_DAYS.get(other.type, 0))
            blocked.update(_days(other.start + shift, other.end + tail + shift))

    for lookback in (BASELINE_DAYS, BASELINE_MAX_DAYS):
        b_start, b_end = w_start - timedelta(days=lookback), w_start - timedelta(days=1)
        series = daily_series(
            con, spec, anomaly.app, scope, b_start, b_end, skip=WINDOW_ONLY_FIELDS
        )
        clean = [v for d, v in series.items() if d not in blocked]
        if len(clean) >= MIN_CLEAN_DAYS:
            break
    if len(clean) < 2:
        return ZResult(anomaly.id, metric, None, None, None, len(clean), "baseline too short")

    mean_b, sd_b = statistics.fmean(clean), statistics.stdev(clean)
    mean_w = statistics.fmean(window.values())
    z = (mean_w - mean_b) / sd_b if sd_b > 0 else None
    return ZResult(anomaly.id, metric, z, mean_w, mean_b, len(clean))


def check_anomalies(warehouse: Path, catalog: AnomalyCatalog) -> list[ZResult]:
    con = duckdb.connect(str(warehouse), read_only=True)
    try:
        return [
            z_score(con, a, metric, catalog)
            for a in catalog.anomalies
            if not a.is_control
            for metric in a.detectable_metrics
        ]
    finally:
        con.close()


def render(results: list[ZResult]) -> str:
    lines = []
    for r in results:
        z = f"{r.z:+7.2f}" if r.z is not None else "    n/a"
        means = (
            f"window {r.window_mean:.4g} vs baseline {r.baseline_mean:.4g} ({r.baseline_days}d)"
            if r.window_mean is not None and r.baseline_mean is not None
            else r.note
        )
        lines.append(f"[{'OK' if r.ok else 'FAIL':4}] {r.anomaly_id} {r.metric:26} z={z}  {means}")
    anomalies = {r.anomaly_id for r in results}
    passed = {a for a in anomalies if all(r.ok for r in results if r.anomaly_id == a)}
    lines.append(
        f"{len(passed)}/{len(anomalies)} business anomalies have |z| >= {Z_MIN:g} on every "
        f"declared metric ({sum(r.ok for r in results)}/{len(results)} metric checks)"
    )
    return "\n".join(lines)
