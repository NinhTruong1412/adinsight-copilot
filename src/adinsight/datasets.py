"""Catalog and download of the public datasets listed in configs/datasets.yaml."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import httpx
import yaml
from pydantic import BaseModel, model_validator

from adinsight.config import Settings

DEFAULT_CATALOG = Path("configs/datasets.yaml")
# Public datasets can be fetched without credentials; the API redirects to a signed archive URL.
ANONYMOUS_DOWNLOAD_URL = "https://www.kaggle.com/api/v1/datasets/download/{ref}"


class DatasetSpec(BaseModel):
    key: str
    kind: Literal["competition", "dataset"]
    ref: str
    dest: str
    purpose: str
    verified: bool = False
    # Download by default only when BACKBONE_MODE equals this; None means always.
    only_for_backbone: Literal["kaggle_ltv", "synthetic"] | None = None
    notes: str = ""


class DatasetCatalog(BaseModel):
    datasets: list[DatasetSpec]

    @model_validator(mode="after")
    def _unique_keys(self) -> DatasetCatalog:
        keys = [d.key for d in self.datasets]
        duplicates = sorted({k for k in keys if keys.count(k) > 1})
        if duplicates:
            raise ValueError(f"duplicate dataset keys: {duplicates}")
        return self

    def get(self, key: str) -> DatasetSpec:
        for spec in self.datasets:
            if spec.key == key:
                return spec
        raise KeyError(f"unknown dataset key {key!r}; known: {[d.key for d in self.datasets]}")


def load_catalog(path: Path = DEFAULT_CATALOG) -> DatasetCatalog:
    return DatasetCatalog.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def needed_for(spec: DatasetSpec, settings: Settings) -> bool:
    """Whether `make data-download` fetches this dataset under the current BACKBONE_MODE."""
    return spec.only_for_backbone in (None, settings.backbone_mode)


def kaggle_credentials_available(settings: Settings) -> bool:
    if settings.kaggle_username and settings.kaggle_key:
        return True
    if os.environ.get("KAGGLE_USERNAME") and os.environ.get("KAGGLE_KEY"):
        return True
    config_dir = Path(os.environ.get("KAGGLE_CONFIG_DIR") or Path.home() / ".kaggle")
    return (config_dir / "kaggle.json").exists()


def kaggle_command(spec: DatasetSpec, dest: Path) -> list[str]:
    if spec.kind == "competition":
        return ["kaggle", "competitions", "download", "-c", spec.ref, "-p", str(dest)]
    return ["kaggle", "datasets", "download", "-d", spec.ref, "-p", str(dest)]


def _hint(spec: DatasetSpec) -> str:
    if spec.kind == "competition":
        return (
            "Accept the rules first: "
            f"https://www.kaggle.com/competitions/{spec.ref}/rules (needs a Kaggle login)."
        )
    return (
        f"Check the slug on https://www.kaggle.com/datasets/{spec.ref}; see notes in the catalog."
    )


def safe_extract(archive: Path, dest: Path) -> list[Path]:
    """Extract a zip without letting any member escape `dest` (zip-slip guard)."""
    root = dest.resolve()
    extracted: list[Path] = []
    with zipfile.ZipFile(archive) as zf:
        for member in zf.infolist():
            target = (root / member.filename).resolve()
            if not target.is_relative_to(root):
                raise ValueError(f"unsafe path in {archive.name}: {member.filename}")
            zf.extract(member, root)
            if not member.is_dir():
                extracted.append(target)
    return extracted


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def write_manifest(spec: DatasetSpec, dest: Path) -> Path:
    files = sorted(p for p in dest.rglob("*") if p.is_file() and p.name != "MANIFEST.json")
    manifest = {
        "key": spec.key,
        "ref": spec.ref,
        "kind": spec.kind,
        "downloaded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "files": [
            {"path": str(p.relative_to(dest)), "bytes": p.stat().st_size, "sha256": _sha256(p)}
            for p in files
        ],
    }
    out = dest / "MANIFEST.json"
    out.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return out


@dataclass(frozen=True)
class DownloadResult:
    key: str
    ok: bool
    message: str


Runner = Callable[..., subprocess.CompletedProcess[str]]
Fetcher = Callable[[str, Path], None]


def http_fetch(url: str, out: Path) -> None:
    """Stream `url` to `out`, following the redirect to the signed storage URL."""
    with httpx.stream(
        "GET",
        url,
        follow_redirects=True,
        timeout=httpx.Timeout(30.0, read=120.0),
        headers={"User-Agent": "adinsight-copilot"},
    ) as response:
        response.raise_for_status()
        with out.open("wb") as fh:
            for chunk in response.iter_bytes(1 << 20):
                fh.write(chunk)


def download(
    spec: DatasetSpec,
    settings: Settings,
    *,
    runner: Runner = subprocess.run,
    fetch: Fetcher = http_fetch,
    credentials: bool | None = None,
) -> DownloadResult:
    """Fetch one dataset into data/<dest>, extract it and write MANIFEST.json.

    Without Kaggle credentials, public datasets come over plain HTTPS; competitions always
    need credentials (and accepted rules), so they go through the kaggle CLI.
    """
    dest = settings.data_dir / spec.dest
    has_credentials = kaggle_credentials_available(settings) if credentials is None else credentials
    if spec.kind == "dataset" and not has_credentials:
        dest.mkdir(parents=True, exist_ok=True)
        archive = dest / "archive.zip"
        try:
            fetch(ANONYMOUS_DOWNLOAD_URL.format(ref=spec.ref), archive)
        except httpx.HTTPError as err:
            archive.unlink(missing_ok=True)
            return DownloadResult(spec.key, False, f"{err} -> {_hint(spec)}")
        if not zipfile.is_zipfile(archive):
            archive.unlink(missing_ok=True)
            return DownloadResult(spec.key, False, f"response was not a zip -> {_hint(spec)}")
        return _finish(spec, dest, via="anonymous HTTPS")

    if runner is subprocess.run and shutil.which("kaggle") is None:
        return DownloadResult(spec.key, False, "kaggle CLI not found: run `uv sync --extra data`")
    dest.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    if settings.kaggle_username and settings.kaggle_key:
        env["KAGGLE_USERNAME"] = settings.kaggle_username
        env["KAGGLE_KEY"] = settings.kaggle_key.get_secret_value()
    proc = runner(kaggle_command(spec, dest), env=env, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-3:]
        return DownloadResult(spec.key, False, " | ".join(tail) + " -> " + _hint(spec))
    return _finish(spec, dest, via="kaggle CLI")


def _finish(spec: DatasetSpec, dest: Path, *, via: str) -> DownloadResult:
    for archive in sorted(dest.glob("*.zip")):
        safe_extract(archive, dest)
        archive.unlink()
    manifest = write_manifest(spec, dest)
    return DownloadResult(spec.key, True, f"saved to {dest} via {via} (manifest: {manifest.name})")
