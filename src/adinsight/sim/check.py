"""`adinsight sim check`: sanity checks on data/raw/sim before dbt reads it.

Checks that files match the manifest, that sources reconcile with each other the way the
real ones do (AdMob earnings vs Firebase ad revenue, MMP installs vs `first_open`), and that
every source is fresh as of the simulated date.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import duckdb

REVENUE_TOLERANCE = 0.01  # AdMob vs Firebase, per app over the whole period
REQUIRED = [
    "admob/network_report.parquet",
    "admob/mediation_report.parquet",
    "ua/mmp_installs.parquet",
    "ua/google_ads_spend.parquet",
    "ops/app_releases.parquet",
    "ops/change_log.parquet",
    "crash/crash_daily.parquet",
    "play/reviews.parquet",
    "exp/experiment_results.parquet",
    "ref/apps.parquet",
    "firebase/_export_log.parquet",
]


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def check_manifest(sim_dir: Path) -> Check:
    manifest = json.loads((sim_dir / "MANIFEST.json").read_text(encoding="utf-8"))
    bad = [p for p, m in manifest.items() if _sha256(sim_dir / p) != m["sha256"]]
    missing = [p for p in REQUIRED if p not in manifest]
    extra = [
        str(p.relative_to(sim_dir))
        for p in sim_dir.rglob("*")
        if p.is_file() and p.name != "MANIFEST.json" and str(p.relative_to(sim_dir)) not in manifest
    ]
    ok = not (bad or missing or extra)
    detail = (
        f"{len(manifest)} files" if ok else f"changed={bad[:3]} missing={missing} extra={extra[:3]}"
    )
    return Check("manifest", ok, detail)


def run_checks(data_dir: Path) -> list[Check]:
    sim = data_dir / "raw" / "sim"
    if not (sim / "MANIFEST.json").exists():
        return [Check("exists", False, f"{sim} not found: run `adinsight sim run`")]
    meta = json.loads((sim / "_meta.json").read_text(encoding="utf-8"))
    start, end = date.fromisoformat(meta["start_date"]), date.fromisoformat(meta["end_date"])
    as_of = datetime.combine(date.fromisoformat(meta["as_of"]), datetime.min.time(), tzinfo=UTC)
    out = [check_manifest(sim)]

    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    p = str(sim)
    con.execute(
        f"CREATE VIEW ev AS SELECT * FROM read_parquet('{p}/firebase/app_*/events_*.parquet')"
    )
    con.execute(
        f"""CREATE VIEW net AS SELECT * FROM read_parquet('{p}/admob/network_report.parquet')
        QUALIFY _snapshot = max(_snapshot) OVER (PARTITION BY DATE, APP, AD_UNIT, COUNTRY,
            PLATFORM, APP_VERSION_NAME, GMA_SDK_VERSION, SERVING_RESTRICTION)"""
    )
    con.execute(f"CREATE VIEW apps AS SELECT * FROM read_parquet('{p}/ref/apps.parquet')")

    rows = con.execute(
        """
        WITH fb AS (
            SELECT app_info.id AS bundle_id,
                   sum(list_filter(event_params, lambda x: x.key = 'value')[1].value.double_value)
                       AS revenue
            FROM ev WHERE event_name = 'ad_impression' GROUP BY 1
        ), am AS (
            SELECT APP AS admob_app_id, sum(ESTIMATED_EARNINGS) / 1e6 AS revenue FROM net GROUP BY 1
        )
        SELECT a.app_id, fb.revenue, am.revenue
        FROM apps a JOIN fb USING (bundle_id) JOIN am USING (admob_app_id) ORDER BY 1
        """
    ).fetchall()
    n_apps = con.execute("SELECT count(*) FROM apps").fetchone()[0]
    worst = max(abs(am / fb - 1) for _, fb, am in rows) if rows else 1.0
    out.append(
        Check(
            "admob vs firebase revenue",
            len(rows) == n_apps and worst <= REVENUE_TOLERANCE,
            f"max gap {worst:.2%} over {len(rows)} apps (tolerance {REVENUE_TOLERANCE:.0%})",
        )
    )

    fo, mmp = con.execute(
        f"""SELECT (SELECT count(*) FROM ev WHERE event_name = 'first_open'),
                   (SELECT count(*) FROM read_parquet('{p}/ua/mmp_installs.parquet'))"""
    ).fetchone()
    out.append(Check("mmp installs = first_open", fo == mmp, f"first_open={fo:,} mmp={mmp:,}"))

    days = (end - start).days + 1
    tables = con.execute(
        f"SELECT count(*) FROM read_parquet('{p}/firebase/_export_log.parquet')"
    ).fetchone()[0]
    out.append(
        Check(
            "firebase tables", tables == days * n_apps, f"{tables} of {days} days x {n_apps} apps"
        )
    )

    fresh = []
    sources = {  # name: (file, loaded-at column, last-day expression as YYYYMMDD)
        "admob": ("admob/network_report", "_loaded_at", "max(DATE)"),
        "firebase": ("firebase/_export_log", "loaded_at", "max(table_suffix)"),
        "mmp": ("ua/mmp_installs", "_loaded_at", "strftime(max(install_time), '%Y%m%d')"),
        "google_ads": (
            "ua/google_ads_spend",
            "_loaded_at",
            "strftime(max(segments_date::DATE), '%Y%m%d')",
        ),
    }
    for name, (file, loaded_col, last_expr) in sources.items():
        loaded, last = con.execute(
            f"SELECT max({loaded_col}), {last_expr} FROM read_parquet('{p}/{file}.parquet')"
        ).fetchone()
        ok = loaded <= as_of + timedelta(hours=12) and last == end.strftime("%Y%m%d")
        fresh.append(ok)
        if not ok:
            out.append(Check(f"fresh: {name}", False, f"loaded {loaded}, last day {last}"))
    out.append(Check("freshness as of " + meta["as_of"], all(fresh), f"{len(fresh)} sources"))

    exp = con.execute(
        "SELECT count(DISTINCT experiment_id) "
        f"FROM read_parquet('{p}/exp/experiment_results.parquet')"
    ).fetchone()[0]
    out.append(Check("experiments", exp >= 1, f"{exp} experiments"))
    return out


def render(checks: list[Check]) -> str:
    return "\n".join(f"[{'OK' if c.ok else 'FAIL':4}] {c.name}: {c.detail}" for c in checks)
