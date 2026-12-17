from __future__ import annotations

import json
import subprocess
import zipfile
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from adinsight.config import Settings
from adinsight.datasets import (
    ANONYMOUS_DOWNLOAD_URL,
    DatasetCatalog,
    DatasetSpec,
    download,
    kaggle_command,
    kaggle_credentials_available,
    load_catalog,
    needed_for,
    safe_extract,
)

COMPETITION = DatasetSpec(
    key="ltv", kind="competition", ref="some-competition", dest="raw/ltv", purpose="test"
)
DATASET = DatasetSpec(key="cc", kind="dataset", ref="owner/slug", dest="raw/cc", purpose="test")


def test_repo_catalog_loads(repo_root: Path) -> None:
    catalog = load_catalog(repo_root / "configs" / "datasets.yaml")
    assert {d.key for d in catalog.datasets} == {"kaggle_ltv", "cookie_cats", "play_store_reviews"}
    assert all(d.dest.startswith("raw/") for d in catalog.datasets)
    assert catalog.get("kaggle_ltv").kind == "competition"


def test_catalog_rejects_duplicate_keys() -> None:
    with pytest.raises(ValidationError, match="duplicate"):
        DatasetCatalog(datasets=[DATASET, DATASET])


def test_catalog_get_unknown_key() -> None:
    with pytest.raises(KeyError):
        DatasetCatalog(datasets=[DATASET]).get("missing")


def test_kaggle_command(tmp_path: Path) -> None:
    assert kaggle_command(COMPETITION, tmp_path)[:4] == ["kaggle", "competitions", "download", "-c"]
    assert kaggle_command(DATASET, tmp_path)[:4] == ["kaggle", "datasets", "download", "-d"]
    assert kaggle_command(DATASET, tmp_path)[-1] == str(tmp_path)


def test_safe_extract_blocks_path_traversal(tmp_path: Path) -> None:
    archive = tmp_path / "evil.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("../escaped.txt", "nope")
    with pytest.raises(ValueError, match="unsafe path"):
        safe_extract(archive, tmp_path / "out")
    assert not (tmp_path / "escaped.txt").exists()


def _fake_kaggle(files: dict[str, str], returncode: int = 0, stderr: str = ""):
    calls: list[dict] = []

    def runner(cmd, **kwargs) -> subprocess.CompletedProcess[str]:
        calls.append({"cmd": cmd, "env": kwargs.get("env", {})})
        if returncode == 0:
            dest = Path(cmd[cmd.index("-p") + 1])
            with zipfile.ZipFile(dest / "bundle.zip", "w") as zf:
                for name, content in files.items():
                    zf.writestr(name, content)
        return subprocess.CompletedProcess(cmd, returncode, stdout="", stderr=stderr)

    return runner, calls


def test_download_extracts_and_writes_manifest(settings: Settings) -> None:
    runner, _ = _fake_kaggle({"train.csv": "user_id,ltv\n1,0.5\n", "docs/readme.txt": "hi"})
    result = download(COMPETITION, settings, runner=runner)

    dest = settings.data_dir / "raw/ltv"
    assert result.ok, result.message
    assert not list(dest.glob("*.zip"))
    manifest = json.loads((dest / "MANIFEST.json").read_text())
    assert manifest["ref"] == "some-competition"
    assert {f["path"] for f in manifest["files"]} == {"train.csv", "docs/readme.txt"}
    assert all(len(f["sha256"]) == 64 for f in manifest["files"])


def test_download_failure_explains_next_step(settings: Settings) -> None:
    runner, _ = _fake_kaggle({}, returncode=1, stderr="403 - Forbidden")
    result = download(COMPETITION, settings, runner=runner)
    assert not result.ok
    assert "403" in result.message and "/rules" in result.message


def test_download_passes_credentials_from_settings(tmp_path: Path) -> None:
    s = Settings(_env_file=None, data_dir=tmp_path, kaggle_username="someone", kaggle_key="k-123")
    runner, calls = _fake_kaggle({"a.csv": "x"})
    download(DATASET, s, runner=runner)
    assert calls[0]["env"]["KAGGLE_USERNAME"] == "someone"
    assert calls[0]["env"]["KAGGLE_KEY"] == "k-123"


def _fake_fetch(files: dict[str, str] | None = None, error: Exception | None = None):
    urls: list[str] = []

    def fetch(url: str, out: Path) -> None:
        urls.append(url)
        if error is not None:
            out.write_bytes(b"partial")
            raise error
        if files is None:
            out.write_text("<html>not a zip</html>")
            return
        with zipfile.ZipFile(out, "w") as zf:
            for name, content in files.items():
                zf.writestr(name, content)

    return fetch, urls


def _no_runner(*_args, **_kwargs):
    raise AssertionError("the kaggle CLI must not run for an anonymous download")


def test_public_dataset_downloads_anonymously_without_credentials(settings: Settings) -> None:
    fetch, urls = _fake_fetch({"cookie_cats.csv": "userid,version\n1,gate_30\n"})
    result = download(DATASET, settings, runner=_no_runner, fetch=fetch, credentials=False)

    dest = settings.data_dir / "raw/cc"
    assert result.ok, result.message
    assert "anonymous" in result.message
    assert urls == [ANONYMOUS_DOWNLOAD_URL.format(ref="owner/slug")]
    assert not list(dest.glob("*.zip"))
    manifest = json.loads((dest / "MANIFEST.json").read_text())
    assert [f["path"] for f in manifest["files"]] == ["cookie_cats.csv"]


def test_anonymous_download_failure_cleans_up(settings: Settings) -> None:
    fetch, _ = _fake_fetch(error=httpx.ConnectError("offline"))
    result = download(DATASET, settings, runner=_no_runner, fetch=fetch, credentials=False)
    assert not result.ok and "offline" in result.message
    assert not (settings.data_dir / "raw/cc/archive.zip").exists()


def test_anonymous_download_rejects_non_zip(settings: Settings) -> None:
    fetch, _ = _fake_fetch(files=None)
    result = download(DATASET, settings, runner=_no_runner, fetch=fetch, credentials=False)
    assert not result.ok and "not a zip" in result.message
    assert not (settings.data_dir / "raw/cc/archive.zip").exists()


def test_competition_never_downloads_anonymously(settings: Settings) -> None:
    fetch, urls = _fake_fetch({"a.csv": "x"})
    runner, calls = _fake_kaggle({}, returncode=1, stderr="401 - Unauthorized")
    result = download(COMPETITION, settings, runner=runner, fetch=fetch, credentials=False)
    assert not result.ok and urls == [] and len(calls) == 1


def test_credentials_from_settings_env_or_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KAGGLE_CONFIG_DIR", str(tmp_path))
    bare = Settings(_env_file=None)
    assert not kaggle_credentials_available(bare)
    assert kaggle_credentials_available(
        Settings(_env_file=None, kaggle_username="someone", kaggle_key="k")
    )
    (tmp_path / "kaggle.json").write_text("{}")
    assert kaggle_credentials_available(bare)


def test_needed_for_follows_backbone_mode() -> None:
    ltv = COMPETITION.model_copy(update={"only_for_backbone": "kaggle_ltv"})
    synthetic = Settings(_env_file=None, backbone_mode="synthetic")
    kaggle = Settings(_env_file=None, backbone_mode="kaggle_ltv")
    assert not needed_for(ltv, synthetic) and needed_for(ltv, kaggle)
    assert needed_for(DATASET, synthetic) and needed_for(DATASET, kaggle)


def test_repo_catalog_scopes_competition_to_its_backbone(repo_root: Path) -> None:
    catalog = load_catalog(repo_root / "configs" / "datasets.yaml")
    assert catalog.get("kaggle_ltv").only_for_backbone == "kaggle_ltv"
    assert catalog.get("cookie_cats").only_for_backbone is None
