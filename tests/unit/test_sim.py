"""Simulation: determinism, internal consistency, and that anomalies land where declared."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from adinsight.sim.check import run_checks
from adinsight.sim.config import load_anomalies, load_simulation
from adinsight.sim.releases import app_releases
from adinsight.sim.run import run
from adinsight.sim.world import build_world

ROOT = Path(__file__).resolve().parents[2]
SIM = ROOT / "configs" / "simulation.yaml"
ANOMALIES = ROOT / "configs" / "anomalies.yaml"


@pytest.fixture(scope="module")
def world():
    return build_world(load_simulation(SIM, scale=0.03), load_anomalies(ANOMALIES))


def _sdk(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in v.split("."))


def test_releases_never_downgrade_the_sdk_and_hotfix_each_broken_release() -> None:
    cfg, catalog = load_simulation(SIM), load_anomalies(ANOMALIES)
    for app in cfg.apps:
        releases = app_releases(cfg, app, catalog)
        sdks = [_sdk(r.sdk) for r in releases]
        assert sdks == sorted(sdks), app.app_id
        for a in catalog.anomalies:
            if a.type == "sdk_broken" and a.app == app.app_id:
                hotfix = next(
                    r
                    for r in releases
                    if r.is_hotfix and r.version.startswith(a.scope.version.rsplit(".", 1)[0])
                )
                assert hotfix.day == (a.end - cfg.start_date).days + 1


def test_user_days_stay_inside_the_window(world) -> None:
    assert world.ud_day.min() == 0
    assert world.ud_day.max() == world.cfg.days - 1
    installed = np.nonzero(world.u_install_day >= 0)[0]
    first_day = {(u, d) for u, d in zip(world.ud_user, world.ud_day, strict=True)}
    assert all((u, world.u_install_day[u]) in first_day for u in installed[:500])
    # warm-up users exist and come back inside the window
    assert (world.u_install_day < 0).any()


def test_ad_funnel_and_revenue_add_up(world) -> None:
    assert (world.ar_matched <= world.ar_requests).all()
    assert (world.src_matched.sum(axis=1) == world.ar_matched).all()
    assert (world.src_imps <= world.src_matched).all()
    assert (world.src_clicks <= world.src_imps).all()
    assert world.src_earn_micros.sum() == world.imp_micros.sum()
    assert len(world.imp_row) == world.src_imps.sum()


def test_lost_bidding_removes_the_source_in_scope(world) -> None:
    idx, cfg = world.index, world.cfg
    a = next(x for x in world.effects.anomalies if x.type == "ad_source_lost_bidding")
    lo, hi = (a.start - cfg.start_date).days, (a.end - cfg.start_date).days
    day = world.ud_day[world.ar_ud]
    app = world.u_app[world.ud_user[world.ar_ud]]
    country = world.u_country[world.ud_user[world.ar_ud]]
    in_scope = (
        (day >= lo)
        & (day <= hi)
        & (app == idx.apps.index(a.app))
        & np.isin(country, [idx.countries.index(c) for c in a.scope.countries])
        & (world.ar_fmt == idx.formats.index(a.scope.format))
    )
    source = idx.sources.index(a.scope.ad_source)
    assert in_scope.any()
    assert world.src_matched[in_scope, source].sum() == 0
    assert world.src_matched[~in_scope, source].sum() > 0


def test_serving_restriction_only_inside_its_windows(world) -> None:
    cfg = world.cfg
    windows = [
        (
            cfg.apps.index(cfg.app(a.app)),
            (a.start - cfg.start_date).days,
            (a.end - cfg.start_date).days,
        )
        for a in world.effects.anomalies
        if a.type == "serving_restriction"
    ]
    restricted = world.ar_restricted == 1
    day = world.ud_day[world.ar_ud[restricted]]
    app = world.u_app[world.ud_user[world.ar_ud[restricted]]]
    inside = np.zeros(len(day), dtype=bool)
    for a_idx, lo, hi in windows:
        inside |= (app == a_idx) & (day >= lo) & (day <= hi)
    assert restricted.any() and inside.all()


def test_same_seed_gives_identical_files(tmp_path) -> None:
    cfg = load_simulation(SIM, scale=0.02)
    kwargs = {"anomalies_path": ANOMALIES, "simulation_path": SIM}
    a = run(tmp_path / "a", cfg, **kwargs)
    b = run(tmp_path / "b", cfg, **kwargs)
    manifest_a = json.loads((a.out_dir / "MANIFEST.json").read_text())
    manifest_b = json.loads((b.out_dir / "MANIFEST.json").read_text())
    assert manifest_a == manifest_b
    assert len(manifest_a) > 300

    other = run(tmp_path / "c", load_simulation(SIM, scale=0.02, seed=7), **kwargs)
    manifest_c = json.loads((other.out_dir / "MANIFEST.json").read_text())
    assert manifest_c["admob/network_report.parquet"] != manifest_a["admob/network_report.parquet"]

    checks = run_checks(tmp_path / "a")
    assert all(c.ok for c in checks), [c for c in checks if not c.ok]


def test_late_firebase_export_is_logged_late(tmp_path) -> None:
    import duckdb

    cfg = load_simulation(SIM, scale=0.02)
    result = run(tmp_path, cfg, anomalies_path=ANOMALIES, simulation_path=SIM)
    late = next(
        a
        for a in load_anomalies(ANOMALIES).anomalies
        if a.type == "data_late" and a.scope.source == "firebase"
    )
    (loaded,) = duckdb.execute(
        "select loaded_at from read_parquet(?) where app_id = ? and table_suffix = ?",
        [
            str(result.out_dir / "firebase" / "_export_log.parquet"),
            late.app,
            late.start.strftime("%Y%m%d"),
        ],
    ).fetchone()
    assert (loaded.date() - late.start).days == 1 + int(late.params["delay_days"])
