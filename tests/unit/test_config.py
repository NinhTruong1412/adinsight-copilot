from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from adinsight.config import Settings


def test_defaults_match_docker_compose_and_spec() -> None:
    s = Settings(_env_file=None)
    assert s.backbone_mode == "synthetic"
    assert s.sim_start_date == date(2026, 5, 1)
    assert s.sim_days == 120
    assert s.pg_dsn.endswith("@localhost:5433/adinsight")
    assert s.embed_dim == 1024


def test_environment_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BACKBONE_MODE", "kaggle_ltv")
    monkeypatch.setenv("SIM_DAYS", "90")
    s = Settings(_env_file=None)
    assert s.backbone_mode == "kaggle_ltv"
    assert s.sim_days == 90


def test_empty_values_mean_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "")
    assert Settings(_env_file=None).llm_api_key is None


def test_secret_is_not_printed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "sk-very-secret")
    assert "sk-very-secret" not in repr(Settings(_env_file=None))


@pytest.mark.parametrize(
    ("name", "value"),
    [("BACKBONE_MODE", "flood_it"), ("SIM_DAYS", "7"), ("LLM_PROVIDER", "magic")],
)
def test_invalid_values_rejected(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_env_example_is_valid(repo_root) -> None:
    s = Settings(_env_file=repo_root / ".env.example")
    assert s.llm_api_key is None  # the example ships without secrets
    assert s.kaggle_key is None
