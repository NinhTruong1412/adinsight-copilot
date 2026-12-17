"""Metric catalog (`export_catalog` in the spec): what the copilot may ask the semantic layer.

Reads dbt/target/semantic_manifest.json and semantic/glossary.yaml and writes, in
data/catalog/:

- catalog.json: metrics (type, formula, unit, allowed group-bys, synonyms) and dimensions
  (synonyms, real values read from the warehouse). Phase 2 validates every MetricQuery
  against it.
- metric_definitions.jsonl: one document per metric (doc_type = metric_definition) for the
  retrieval index in Phase 3.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import reduce
from pathlib import Path
from typing import Literal

import duckdb
import yaml
from pydantic import BaseModel

from adinsight.warehouse.build import DBT_DIR

GLOSSARY = Path("semantic/glossary.yaml")
MANIFEST = DBT_DIR / "target" / "semantic_manifest.json"
MAX_VALUES = 200
TIME_GRAINS = ["day", "week", "month", "quarter", "year"]


class MetricGloss(BaseModel):
    vi: str
    synonyms: list[str] = []
    unit: Literal["usd", "count", "ratio", "usd_per_1000"]
    better: Literal["up", "down", "none"]
    notes: str | None = None


class DimensionGloss(BaseModel):
    vi: str
    synonyms: list[str] = []
    values: dict[str, list[str]] = {}


class Glossary(BaseModel):
    metrics: dict[str, MetricGloss]
    dimensions: dict[str, DimensionGloss]


def load_glossary(path: Path = GLOSSARY) -> Glossary:
    return Glossary.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


@dataclass(frozen=True)
class Linkable:
    """Where a group-by name reads from: table and column (None for metric_time)."""

    name: str
    kind: Literal["time", "categorical", "entity"]
    table: str | None
    column: str | None


def _primary(sm: dict) -> str | None:
    if sm.get("primary_entity"):
        return sm["primary_entity"]
    return next((e["name"] for e in sm["entities"] if e["type"] == "primary"), None)


def _table(sm: dict) -> str:
    rel = sm["node_relation"]
    return f"{rel['schema_name']}.{rel['alias']}"


def linkables_by_model(manifest: dict) -> dict[str, dict[str, Linkable]]:
    """Group-by items each semantic model can reach, the way MetricFlow names them:
    its own dimensions (prefixed by its primary entity), its foreign entities, the
    dimensions of the models those entities point to, and metric_time."""
    by_primary = {_primary(sm): sm for sm in manifest["semantic_models"] if _primary(sm)}
    out: dict[str, dict[str, Linkable]] = {}
    for sm in manifest["semantic_models"]:
        items = {"metric_time": Linkable("metric_time", "time", None, None)}
        primary = _primary(sm)
        for d in sm["dimensions"]:
            name = f"{primary}__{d['name']}"
            kind = "time" if d["type"] == "time" else "categorical"
            items[name] = Linkable(name, kind, _table(sm), d["expr"] or d["name"])
        for e in sm["entities"]:
            if e["type"] != "foreign":
                continue
            target = by_primary.get(e["name"])
            if target is None:
                continue
            items[e["name"]] = Linkable(e["name"], "entity", _table(sm), e["expr"] or e["name"])
            for d in target["dimensions"]:
                name = f"{e['name']}__{d['name']}"
                items[name] = Linkable(name, "categorical", _table(target), d["expr"] or d["name"])
        out[sm["name"]] = items
    return out


def metric_linkables(manifest: dict) -> dict[str, dict[str, Linkable]]:
    """Group-bys allowed for each metric: common to every semantic model it reads."""
    model_of_measure = {
        m["name"]: sm["name"] for sm in manifest["semantic_models"] for m in sm["measures"]
    }
    by_model = linkables_by_model(manifest)
    out = {}
    for metric in manifest["metrics"]:
        models = {model_of_measure[m["name"]] for m in metric["type_params"]["input_measures"]}
        common = reduce(lambda a, b: a & b, (set(by_model[m]) for m in models))
        first = by_model[next(iter(sorted(models)))]
        out[metric["name"]] = {name: first[name] for name in sorted(common)}
    return out


def formula(metric: dict, manifest: dict) -> str:
    tp = metric["type_params"]
    if metric["type"] == "ratio":
        return f"{tp['numerator']['name']} / {tp['denominator']['name']}"
    if metric["type"] == "derived":
        return tp["expr"]
    measure = tp["measure"]["name"]
    for sm in manifest["semantic_models"]:
        for m in sm["measures"]:
            if m["name"] == measure:
                return f"{m['agg']}({m['expr'] or m['name']}) from {_table(sm)}"
    return measure


def distinct_values(
    con: duckdb.DuckDBPyConnection, link: Linkable, limit: int = MAX_VALUES
) -> list[str] | None:
    if link.kind == "time" or link.table is None:
        return None
    rows = con.execute(
        f"select distinct {link.column}::varchar from {link.table} "
        f"where {link.column} is not null order by 1 limit {limit + 1}"
    ).fetchall()
    return None if len(rows) > limit else [r[0] for r in rows]


@dataclass(frozen=True)
class CatalogResult:
    metrics: int
    dimensions: int
    out_dir: Path
    problems: list[str]


def build_catalog(manifest: dict, glossary: Glossary, warehouse: Path) -> tuple[dict, list[str]]:
    problems = []
    by_name = {m["name"]: m for m in manifest["metrics"]}
    allowed = metric_linkables(manifest)
    for name in glossary.metrics:
        if name not in by_name:
            problems.append(f"glossary metric {name!r} is not in the semantic manifest")
    # Every public metric needs synonyms. Component metrics (made by `create_metric: true` for
    # ratio parts) are simple metrics named exactly like their measure; public ones never are.
    components = {
        m["name"]
        for m in manifest["metrics"]
        if m["type"] == "simple" and m["type_params"]["measure"]["name"] == m["name"]
    }
    for name in sorted(set(by_name) - set(glossary.metrics) - components):
        problems.append(f"metric {name!r} is missing from the glossary")

    all_links = {k: v for links in allowed.values() for k, v in links.items()}
    for name in glossary.dimensions:
        if name not in all_links:
            problems.append(f"glossary dimension {name!r} is not a group-by of any metric")

    con = duckdb.connect(str(warehouse), read_only=True)
    try:
        dimensions = {}
        for name, link in sorted(all_links.items()):
            gloss = glossary.dimensions.get(name)
            values = distinct_values(con, link)
            if gloss and values is not None:
                unknown = set(gloss.values) - set(values)
                if unknown:
                    problems.append(f"glossary values {sorted(unknown)} not found in {name}")
            dimensions[name] = {
                "kind": link.kind,
                "vi": gloss.vi if gloss else None,
                "synonyms": gloss.synonyms if gloss else [],
                "values": values,
                "value_synonyms": gloss.values if gloss else {},
                **({"grains": TIME_GRAINS} if name == "metric_time" else {}),
            }
    finally:
        con.close()

    metrics = {}
    for name, gloss in glossary.metrics.items():
        if name not in by_name:
            continue
        m = by_name[name]
        metrics[name] = {
            "label": m.get("label") or name,
            "vi": gloss.vi,
            "description": m.get("description") or "",
            "type": m["type"],
            "formula": formula(m, manifest),
            "unit": gloss.unit,
            "better": gloss.better,
            "notes": gloss.notes,
            "synonyms": gloss.synonyms,
            "group_by": sorted(allowed[name]),
        }
    return {"metrics": metrics, "dimensions": dimensions}, problems


def metric_documents(catalog: dict) -> list[dict]:
    """One retrieval document per metric (doc_type = metric_definition)."""
    docs = []
    for name, m in catalog["metrics"].items():
        dims = [d for d in m["group_by"] if d != "metric_time"]
        lines = [
            f"Metric `{name}`: {m['vi']} ({m['label']}).",
            m["description"],
            f"Công thức: {m['formula']}. Đơn vị: {m['unit']}.",
            f"Tên gọi khác: {', '.join(m['synonyms'])}." if m["synonyms"] else "",
            f"Có thể chia theo: metric_time (ngày, tuần, tháng...), {', '.join(dims)}.",
            f"Lưu ý: {m['notes']}" if m["notes"] else "",
        ]
        docs.append(
            {
                "doc_id": f"metric_definition:{name}",
                "doc_type": "metric_definition",
                "title": f"{m['vi']} ({name})",
                "text": "\n".join(line for line in lines if line),
                "metadata": {"metric": name, "unit": m["unit"], "type": m["type"]},
            }
        )
    return docs


def export_catalog(
    data_dir: Path,
    *,
    manifest_path: Path = MANIFEST,
    glossary_path: Path = GLOSSARY,
    warehouse: Path | None = None,
) -> CatalogResult:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    warehouse = warehouse or data_dir / "warehouse.duckdb"
    catalog, problems = build_catalog(manifest, load_glossary(glossary_path), warehouse)
    out_dir = data_dir / "catalog"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "catalog.json").write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with (out_dir / "metric_definitions.jsonl").open("w", encoding="utf-8") as fh:
        for doc in metric_documents(catalog):
            fh.write(json.dumps(doc, ensure_ascii=False) + "\n")
    return CatalogResult(len(catalog["metrics"]), len(catalog["dimensions"]), out_dir, problems)
