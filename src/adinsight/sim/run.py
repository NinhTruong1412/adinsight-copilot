"""`adinsight sim run`: generate every raw source into data/raw/sim/ in one atomic step."""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from adinsight.sim import admob, ops, ua
from adinsight.sim.config import (
    ANOMALIES_CONFIG,
    SIMULATION_CONFIG,
    SimulationConfig,
    load_anomalies,
    load_simulation,
)
from adinsight.sim.firebase import FirebaseWriter
from adinsight.sim.world import build_world


@dataclass(frozen=True)
class RunResult:
    out_dir: Path
    files: int
    seconds: float
    stats: dict[str, int | float | str]


def _write(table: pa.Table, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path, compression="zstd")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def as_of(cfg: SimulationConfig):
    """The simulated 'today': the morning after the last simulated day."""
    return cfg.end_date + timedelta(days=1)


def run(
    data_dir: Path,
    cfg: SimulationConfig | None = None,
    *,
    anomalies_path: Path = ANOMALIES_CONFIG,
    simulation_path: Path = SIMULATION_CONFIG,
) -> RunResult:
    started = time.perf_counter()
    cfg = cfg or load_simulation(simulation_path)
    catalog = load_anomalies(anomalies_path)
    world = build_world(cfg, catalog)
    raw_dir = data_dir / "raw"
    final_dir = raw_dir / "sim"
    tmp_dir = raw_dir / "sim.tmp"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True)

    rng = {
        name: np.random.default_rng([cfg.seed, 100 + i])
        for i, name in enumerate(
            ["network", "mediation", "mmp", "gads", "changes", "crash", "reviews", "experiments"]
        )
    }
    late = {}
    for a in catalog.anomalies:
        if a.type == "data_late" and a.scope.source == "firebase":
            late[(a.app, (a.start - cfg.start_date).days)] = int(a.params["delay_days"])
    export_log = FirebaseWriter(world).write(tmp_dir / "firebase", late=late)
    _write(pa.Table.from_pylist(export_log), tmp_dir / "firebase" / "_export_log.parquet")

    _write(
        admob.network_report(world, rng["network"]), tmp_dir / "admob" / "network_report.parquet"
    )
    _write(
        admob.mediation_report(world, rng["mediation"]),
        tmp_dir / "admob" / "mediation_report.parquet",
    )
    _write(ua.mmp_installs(world, rng["mmp"]), tmp_dir / "ua" / "mmp_installs.parquet")
    _write(ua.google_ads_spend(world, rng["gads"]), tmp_dir / "ua" / "google_ads_spend.parquet")
    _write(ops.releases_table(world), tmp_dir / "ops" / "app_releases.parquet")
    _write(ops.change_log(world, rng["changes"]), tmp_dir / "ops" / "change_log.parquet")
    _write(ops.crash_daily(world, rng["crash"]), tmp_dir / "crash" / "crash_daily.parquet")
    reviews, review_source = ops.reviews(world, rng["reviews"], raw_dir)
    _write(reviews, tmp_dir / "play" / "reviews.parquet")
    _write(
        ops.experiments(world, rng["experiments"], raw_dir),
        tmp_dir / "exp" / "experiment_results.parquet",
    )
    for name, table in ops.reference_tables(world).items():
        _write(table, tmp_dir / "ref" / f"{name}.parquet")

    stats: dict[str, int | float | str] = {
        "installs": int((world.u_install_day >= 0).sum()),
        "users_seen": len(world.u_app),
        "user_days": len(world.ud_user),
        "sessions": len(world.s_ud),
        "ad_impressions": len(world.imp_row),
        "ad_revenue_usd": round(int(world.src_earn_micros.sum()) / 1e6, 2),
        "reviews": reviews.num_rows,
        "review_source": review_source,
    }
    meta = {
        "seed": cfg.seed,
        "scale": cfg.scale,
        "start_date": cfg.start_date.isoformat(),
        "end_date": cfg.end_date.isoformat(),
        "as_of": as_of(cfg).isoformat(),
        "anomalies": len(catalog.anomalies),
        "stats": stats,
    }
    (tmp_dir / "_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    files = sorted(p for p in tmp_dir.rglob("*") if p.is_file())
    manifest = {
        str(p.relative_to(tmp_dir)): {"bytes": p.stat().st_size, "sha256": _sha256(p)}
        for p in files
    }
    (tmp_dir / "MANIFEST.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    if final_dir.exists():
        shutil.rmtree(final_dir)
    tmp_dir.rename(final_dir)
    return RunResult(final_dir, len(files) + 1, time.perf_counter() - started, stats)
