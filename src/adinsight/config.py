"""Runtime configuration, read from environment variables and `.env`."""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,  # `LLM_API_KEY=` in .env means "not set", not ""
        extra="ignore",
    )

    # --- Data ---
    backbone_mode: Literal["kaggle_ltv", "synthetic"] = "synthetic"
    sim_start_date: date = date(2026, 5, 1)
    sim_days: int = Field(default=120, ge=28)
    sim_seed: int = 42
    data_dir: Path = Path("data")

    # --- Local services ---
    pg_dsn: str = "postgresql://adinsight:adinsight@localhost:5433/adinsight"
    phoenix_url: str = "http://localhost:6006"

    # --- LLM ---
    llm_provider: Literal["openai_compat", "fake"] = "openai_compat"
    llm_base_url: str = "http://localhost:11434/v1"
    llm_api_key: SecretStr | None = None
    llm_large: str = ""
    llm_small: str = ""
    llm_json_schema_mode: Literal["native", "prompt"] = "native"
    # Sent as `reasoning_effort` when set. Ollama thinking models: `none` turns thinking off
    # (20-30x faster for routing and JSON). Unset: the provider's default, nothing is sent.
    llm_reasoning_effort: str | None = None
    llm_timeout_s: float = Field(default=60.0, gt=0)

    # --- Embeddings and reranker ---
    embed_provider: Literal["sentence_transformers", "hash"] = "sentence_transformers"
    embed_model: str = "BAAI/bge-m3"
    embed_dim: int = Field(default=1024, gt=0)
    reranker_model: str = "BAAI/bge-reranker-v2-m3"

    # --- Kaggle (dataset download only) ---
    kaggle_username: str | None = None
    kaggle_key: SecretStr | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
