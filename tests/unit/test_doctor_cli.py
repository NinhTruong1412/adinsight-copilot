from __future__ import annotations

from pathlib import Path

import pytest

from adinsight import cli
from adinsight.config import Settings
from adinsight.doctor import (
    CheckResult,
    check_data_dir,
    check_env_file,
    check_llm_config,
    check_postgres,
    render,
)


def test_render_summarises_statuses() -> None:
    text = render(
        [
            CheckResult("python", "ok", "3.12"),
            CheckResult("llm", "warn", "no model"),
            CheckResult("postgres", "fail", "down"),
        ]
    )
    assert "[FAIL] postgres" in text
    assert text.endswith("1 fail, 1 warn, 1 ok")


def test_llm_config_states() -> None:
    assert check_llm_config(Settings(_env_file=None)).status == "warn"
    assert check_llm_config(Settings(_env_file=None, llm_provider="fake")).status == "warn"
    ready = Settings(_env_file=None, llm_large="big-model", llm_small="small-model")
    assert check_llm_config(ready).status == "ok"


def test_env_file_and_data_dir(tmp_path: Path, settings: Settings) -> None:
    assert check_env_file(tmp_path / ".env").status == "warn"
    (tmp_path / ".env").write_text("SIM_SEED=1\n")
    assert check_env_file(tmp_path / ".env").status == "ok"
    assert check_data_dir(settings).status == "ok"
    assert settings.data_dir.is_dir()


def test_postgres_unreachable_is_a_failure_not_an_exception() -> None:
    s = Settings(_env_file=None, pg_dsn="postgresql://u:p@127.0.0.1:1/db")
    result = check_postgres(s)
    assert result.status == "fail" and "make up" in result.detail


def test_cli_data_list(
    repo_root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(repo_root)
    assert cli.main(["data", "list"]) == 0
    out = capsys.readouterr().out
    assert "kaggle_ltv" in out and "NOT verified" in out


def test_cli_requires_a_command() -> None:
    with pytest.raises(SystemExit):
        cli.main([])


def test_cli_data_download_skips_other_backbone(
    repo_root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from adinsight import datasets

    monkeypatch.chdir(repo_root)
    monkeypatch.setenv("BACKBONE_MODE", "synthetic")
    fetched: list[str] = []

    def fake_download(spec, _settings):
        fetched.append(spec.key)
        return datasets.DownloadResult(spec.key, True, "fake")

    monkeypatch.setattr(datasets, "download", fake_download)
    assert cli.main(["data", "download"]) == 0
    assert fetched == ["cookie_cats", "play_store_reviews"]
    assert "[SKIP] kaggle_ltv" in capsys.readouterr().out


def test_kaggle_check_ok_without_credentials_in_synthetic_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from adinsight.doctor import check_kaggle

    monkeypatch.setenv("KAGGLE_CONFIG_DIR", str(tmp_path))
    assert check_kaggle(Settings(_env_file=None, backbone_mode="synthetic")).status == "ok"
    result = check_kaggle(Settings(_env_file=None, backbone_mode="kaggle_ltv"))
    assert result.status == "warn" and "credentials" in result.detail


def test_llm_ping_covers_both_models_and_json() -> None:
    from adinsight.doctor import check_llm_ping
    from adinsight.llm import FakeLLMClient

    s = Settings(_env_file=None, llm_large="big", llm_small="small")
    fake = FakeLLMClient(["OK", "OK", '{"status": "ok", "sum": 4}'])
    results = check_llm_ping(s, client=fake)
    assert [(r.name, r.status) for r in results] == [
        ("llm large", "ok"),
        ("llm small", "ok"),
        ("llm json", "ok"),
    ]
    assert [c.model for c in fake.calls] == ["big", "small", "small"]
    assert fake.calls[-1].json_schema is not None


def test_llm_ping_reports_errors_without_raising() -> None:
    from adinsight.doctor import check_llm_ping

    class Broken:
        def complete(self, *_args, **_kwargs):
            raise ConnectionError("connection refused")

    s = Settings(_env_file=None, llm_large="same", llm_small="same")
    results = check_llm_ping(s, client=Broken())
    assert [(r.name, r.status) for r in results] == [
        ("llm large+small", "fail"),
        ("llm json", "fail"),
    ]
    assert "connection refused" in results[0].detail


def test_llm_ping_without_models_fails() -> None:
    from adinsight.doctor import check_llm_ping

    results = check_llm_ping(Settings(_env_file=None))
    assert len(results) == 1 and results[0].status == "fail"
