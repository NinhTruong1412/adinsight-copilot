"""`adinsight warehouse build`: run `dbt build` into a fresh DuckDB file, then swap it in.

DuckDB allows one writer per file, and the copilot reads data/warehouse.duckdb. dbt therefore
writes data/_build/warehouse.duckdb (profile target `build`); only when every model and test
passes is that file moved over data/warehouse.duckdb, so readers never see a half-built
warehouse. Both files have the same name because DuckDB names the database after the file and
dbt writes that name into the semantic manifest MetricFlow reads.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

DBT_DIR = Path("dbt")


@dataclass(frozen=True)
class Paths:
    sim_dir: Path
    build: Path
    warehouse: Path

    @classmethod
    def from_data_dir(cls, data_dir: Path) -> Paths:
        data_dir = data_dir.resolve()
        return cls(
            data_dir / "raw" / "sim",
            data_dir / "_build" / "warehouse.duckdb",
            data_dir / "warehouse.duckdb",
        )

    def env(self) -> dict[str, str]:
        """Variables dbt/profiles.yml and dbt sources read (absolute paths)."""
        return {
            "ADINSIGHT_SIM_DIR": str(self.sim_dir),
            "ADINSIGHT_WAREHOUSE_BUILD": str(self.build),
            "ADINSIGHT_WAREHOUSE": str(self.warehouse),
        }


@dataclass(frozen=True)
class BuildResult:
    ok: bool
    seconds: float
    warehouse: Path
    as_of: str


def as_of_date(sim_dir: Path) -> str:
    meta = json.loads((sim_dir / "_meta.json").read_text(encoding="utf-8"))
    return meta["as_of"]


def dbt_command(args: list[str], *, target: str, as_of: str) -> list[str]:
    exe = Path(sys.executable).with_name("dbt")
    return [
        str(exe),
        *args,
        "--project-dir",
        str(DBT_DIR),
        "--profiles-dir",
        str(DBT_DIR),
        "--target",
        target,
        "--vars",
        json.dumps({"as_of": as_of}),
    ]


def build(data_dir: Path, *, select: list[str] | None = None) -> BuildResult:
    started = time.perf_counter()
    paths = Paths.from_data_dir(data_dir)
    if not (paths.sim_dir / "_meta.json").exists():
        raise FileNotFoundError(f"{paths.sim_dir} not found: run `make data` first")
    as_of = as_of_date(paths.sim_dir)
    for stale in (paths.build, paths.build.with_name(paths.build.name + ".wal")):
        stale.unlink(missing_ok=True)
    paths.build.parent.mkdir(parents=True, exist_ok=True)
    if select and paths.warehouse.exists():
        # A partial build starts from the current warehouse, or the swap would drop the rest.
        shutil.copy2(paths.warehouse, paths.build)
    args = ["build", *(["--select", *select] if select else [])]
    proc = subprocess.run(
        dbt_command(args, target="build", as_of=as_of),
        env={**os.environ, **paths.env()},
        check=False,
    )
    ok = proc.returncode == 0
    if ok:
        paths.warehouse.with_name(paths.warehouse.name + ".wal").unlink(missing_ok=True)
        os.replace(paths.build, paths.warehouse)
    return BuildResult(ok, time.perf_counter() - started, paths.warehouse, as_of)
