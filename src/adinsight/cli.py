"""Command line entry point: `adinsight <command>`."""

from __future__ import annotations

import argparse
import sys

from adinsight.config import get_settings


def _doctor(args: argparse.Namespace) -> int:
    from adinsight.doctor import render, run_checks

    results = run_checks(get_settings(), ping_llm=args.ping_llm)
    print(render(results))
    return 1 if any(r.status == "fail" for r in results) else 0


def _data_list(_: argparse.Namespace) -> int:
    from adinsight.datasets import load_catalog

    for spec in load_catalog().datasets:
        flag = "verified" if spec.verified else "NOT verified"
        scope = spec.only_for_backbone
        suffix = f"  only when BACKBONE_MODE={scope}" if scope else ""
        print(f"{spec.key:20} {spec.kind:11} {spec.ref}  [{flag}]{suffix}")
    return 0


def _data_download(args: argparse.Namespace) -> int:
    from adinsight import datasets

    settings = get_settings()
    catalog = datasets.load_catalog()
    if args.only:
        specs = [catalog.get(key) for key in args.only]
    else:
        specs = [s for s in catalog.datasets if datasets.needed_for(s, settings)]
        for s in catalog.datasets:
            if s not in specs:
                print(f"[SKIP] {s.key}: only used when BACKBONE_MODE={s.only_for_backbone}")
    results = [datasets.download(spec, settings) for spec in specs]
    for r in results:
        print(f"[{'OK' if r.ok else 'FAIL':4}] {r.key}: {r.message}")
    return 0 if all(r.ok for r in results) else 1


def _sim_run(args: argparse.Namespace) -> int:
    from adinsight.sim.config import load_simulation
    from adinsight.sim.run import run

    settings = get_settings()
    cfg = load_simulation(
        seed=args.seed if args.seed is not None else settings.sim_seed,
        start_date=settings.sim_start_date,
        days=args.days or settings.sim_days,
        scale=args.scale,
    )
    print(f"Simulating {cfg.days} days from {cfg.start_date} (seed {cfg.seed}, scale {cfg.scale})")
    result = run(settings.data_dir, cfg)
    print(f"Wrote {result.files} files to {result.out_dir} in {result.seconds:.1f}s")
    for key, value in result.stats.items():
        print(f"  {key:16} {value:,}" if isinstance(value, int | float) else f"  {key:16} {value}")
    return 0


def _sim_check(_: argparse.Namespace) -> int:
    from adinsight.sim.check import render, run_checks

    checks = run_checks(get_settings().data_dir)
    print(render(checks))
    return 0 if all(c.ok for c in checks) else 1


def _warehouse_build(args: argparse.Namespace) -> int:
    from adinsight.warehouse.build import build

    result = build(get_settings().data_dir, select=args.select)
    if not result.ok:
        print("dbt build failed: data/warehouse.duckdb was left unchanged")
        return 1
    print(f"Warehouse as of {result.as_of} ready: {result.warehouse} ({result.seconds:.1f}s)")
    return 0


def _warehouse_anomalies(_: argparse.Namespace) -> int:
    from adinsight.sim.config import load_anomalies
    from adinsight.warehouse.anomaly_check import check_anomalies, render
    from adinsight.warehouse.build import Paths

    warehouse = Paths.from_data_dir(get_settings().data_dir).warehouse
    results = check_anomalies(warehouse, load_anomalies())
    print(render(results))
    return 0 if all(r.ok for r in results) else 1


def _warehouse_catalog(_: argparse.Namespace) -> int:
    from adinsight.warehouse.catalog import export_catalog

    result = export_catalog(get_settings().data_dir)
    for problem in result.problems:
        print(f"[FAIL] {problem}")
    print(f"Catalog: {result.metrics} metrics, {result.dimensions} group-bys -> {result.out_dir}")
    return 1 if result.problems else 0


def _warehouse_parity(_: argparse.Namespace) -> int:
    from adinsight.warehouse.parity import check_parity, render

    results = check_parity(get_settings().data_dir)
    print(render(results))
    return 0 if all(r.ok for r in results) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="adinsight", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    doctor = sub.add_parser("doctor", help="check environment, services and configuration")
    doctor.add_argument(
        "--ping-llm",
        action="store_true",
        help="send tiny requests to each configured model, including one JSON request",
    )
    doctor.set_defaults(func=_doctor)

    data = sub.add_parser("data", help="public datasets")
    data_sub = data.add_subparsers(dest="data_command", required=True)
    data_sub.add_parser("list", help="show the dataset catalog").set_defaults(func=_data_list)
    dl = data_sub.add_parser("download", help="download datasets from Kaggle")
    dl.add_argument("--only", nargs="+", metavar="KEY", help="download only these keys")
    dl.set_defaults(func=_data_download)

    sim = sub.add_parser("sim", help="simulated AdMob, Firebase, UA and ops sources")
    sim_sub = sim.add_subparsers(dest="sim_command", required=True)
    run = sim_sub.add_parser("run", help="generate data/raw/sim (replaces it atomically)")
    run.add_argument("--scale", type=float, help="multiply install volumes (default: config)")
    run.add_argument("--seed", type=int, help="random seed (default: SIM_SEED)")
    run.add_argument("--days", type=int, help="days to simulate (default: SIM_DAYS)")
    run.set_defaults(func=_sim_run)
    sim_sub.add_parser("check", help="check manifest, reconciliation, freshness").set_defaults(
        func=_sim_check
    )

    wh = sub.add_parser("warehouse", help="DuckDB warehouse built by dbt")
    wh_sub = wh.add_subparsers(dest="warehouse_command", required=True)
    wb = wh_sub.add_parser("build", help="dbt build into a new file, swap it in if all tests pass")
    wb.add_argument("--select", nargs="+", metavar="SELECTOR", help="dbt node selection")
    wb.set_defaults(func=_warehouse_build)
    wh_sub.add_parser(
        "anomalies", help="check each business anomaly is visible (|z| >= 3) in the marts"
    ).set_defaults(func=_warehouse_anomalies)
    wh_sub.add_parser(
        "catalog", help="export the metric catalog (glossary + semantic manifest) to data/catalog"
    ).set_defaults(func=_warehouse_catalog)
    wh_sub.add_parser(
        "parity", help="compare 10 MetricFlow metrics with hand-written SQL"
    ).set_defaults(func=_warehouse_parity)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
