"""Environment checks behind `adinsight doctor`."""

from __future__ import annotations

import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import httpx
import psycopg
from pydantic import BaseModel

from adinsight.config import Settings
from adinsight.llm.base import LLMClient

Status = Literal["ok", "warn", "fail"]
REQUIRED_EXTENSIONS = ("vector", "unaccent")


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: Status
    detail: str


def check_python() -> CheckResult:
    version = ".".join(map(str, sys.version_info[:3]))
    if sys.version_info[:2] == (3, 12):
        return CheckResult("python", "ok", version)
    return CheckResult("python", "fail", f"{version}; the project pins 3.12 (run `make setup`)")


def check_env_file(path: Path = Path(".env")) -> CheckResult:
    if path.exists():
        return CheckResult(".env", "ok", "found")
    return CheckResult(".env", "warn", "missing; `make setup` copies .env.example")


def check_data_dir(settings: Settings) -> CheckResult:
    path = settings.data_dir
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".doctor_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as err:
        return CheckResult("data dir", "fail", f"{path}: {err}")
    return CheckResult("data dir", "ok", f"{path.resolve()}")


def check_postgres(settings: Settings) -> CheckResult:
    try:
        with psycopg.connect(settings.pg_dsn, connect_timeout=3) as conn:
            rows = conn.execute(
                "SELECT extname, extversion FROM pg_extension WHERE extname = ANY(%s)",
                (list(REQUIRED_EXTENSIONS),),
            ).fetchall()
            server = conn.info.server_version
    except psycopg.Error as err:
        return CheckResult(
            "postgres", "fail", f"cannot connect ({err.__class__.__name__}); `make up`"
        )
    found = {name: version for name, version in rows}
    missing = [ext for ext in REQUIRED_EXTENSIONS if ext not in found]
    if missing:
        return CheckResult("postgres", "fail", f"missing extensions: {', '.join(missing)}")
    major, minor = divmod(server, 10000)
    return CheckResult(
        "postgres", "ok", f"server {major}.{minor}, pgvector {found['vector']}, unaccent"
    )


def check_phoenix(settings: Settings) -> CheckResult:
    try:
        response = httpx.get(settings.phoenix_url, timeout=3)
    except httpx.HTTPError as err:
        return CheckResult(
            "phoenix", "fail", f"{settings.phoenix_url} unreachable ({err}); `make up`"
        )
    if response.status_code >= 500:
        return CheckResult("phoenix", "fail", f"HTTP {response.status_code}")
    return CheckResult("phoenix", "ok", f"{settings.phoenix_url} (HTTP {response.status_code})")


def check_llm_config(settings: Settings) -> CheckResult:
    if settings.llm_provider == "fake":
        return CheckResult("llm config", "warn", "LLM_PROVIDER=fake (tests only)")
    missing = [name for name in ("LLM_LARGE", "LLM_SMALL") if not getattr(settings, name.lower())]
    if missing:
        return CheckResult(
            "llm config", "warn", f"{', '.join(missing)} empty; choose a provider and models"
        )
    return CheckResult(
        "llm config",
        "ok",
        f"{settings.llm_base_url} large={settings.llm_large} small={settings.llm_small} "
        f"reasoning_effort={settings.llm_reasoning_effort or 'provider default'}",
    )


class PingReply(BaseModel):
    status: Literal["ok"]
    sum: int


def _ping_models(settings: Settings) -> list[tuple[str, str]]:
    """(role, model) pairs to ping; one entry when LARGE and SMALL are the same model."""
    pairs = [("large", settings.llm_large), ("small", settings.llm_small)]
    if settings.llm_large and settings.llm_large == settings.llm_small:
        return [("large+small", settings.llm_large)]
    return [(role, model) for role, model in pairs if model]


def check_llm_ping(settings: Settings, client: LLMClient | None = None) -> list[CheckResult]:
    """One plain request per configured model, then one schema-constrained JSON request."""
    from adinsight.llm import Message, build_llm, complete_structured

    pairs = _ping_models(settings)
    if not pairs:
        return [CheckResult("llm ping", "fail", "no model configured (LLM_LARGE, LLM_SMALL)")]
    llm = client or build_llm(settings)
    results: list[CheckResult] = []
    for role, model in pairs:
        started = time.perf_counter()
        try:
            reply = llm.complete([Message("user", "Reply with the single word OK.")], model=model)
        except Exception as err:  # any provider or network error is reported, not raised
            results.append(
                CheckResult(f"llm {role}", "fail", f"{model}: {err.__class__.__name__}: {err}")
            )
            continue
        elapsed = time.perf_counter() - started
        results.append(
            CheckResult(
                f"llm {role}",
                "ok",
                f"{model} replied {reply.text.strip()[:20]!r} in {elapsed:.1f}s",
            )
        )

    model = settings.llm_small or settings.llm_large
    started = time.perf_counter()
    try:
        parsed = complete_structured(
            llm,
            [Message("user", 'Compute 2 + 2. Set "status" to "ok" and "sum" to the result.')],
            PingReply,
            model=model,
            native_schema=settings.llm_json_schema_mode == "native",
        )
    except Exception as err:
        results.append(CheckResult("llm json", "fail", f"{model}: {err.__class__.__name__}: {err}"))
        return results
    elapsed = time.perf_counter() - started
    mode = f"LLM_JSON_SCHEMA_MODE={settings.llm_json_schema_mode}"
    if parsed.sum != 4:
        results.append(
            CheckResult("llm json", "warn", f"{model}: valid JSON, wrong sum {parsed.sum}")
        )
    else:
        results.append(
            CheckResult("llm json", "ok", f"{model} schema-valid JSON in {elapsed:.1f}s ({mode})")
        )
    return results


def check_kaggle(settings: Settings) -> CheckResult:
    from adinsight.datasets import kaggle_credentials_available

    has_credentials = kaggle_credentials_available(settings)
    if settings.backbone_mode != "kaggle_ltv":
        detail = "credentials found" if has_credentials else "no credentials"
        return CheckResult(
            "kaggle", "ok", f"{detail}; not needed (public datasets download anonymously)"
        )
    if not has_credentials:
        return CheckResult(
            "kaggle",
            "warn",
            "BACKBONE_MODE=kaggle_ltv needs credentials "
            "(~/.kaggle/kaggle.json or KAGGLE_USERNAME/KEY)",
        )
    if shutil.which("kaggle") is None:
        return CheckResult("kaggle", "warn", "CLI missing; `uv sync --extra data`")
    return CheckResult("kaggle", "ok", "CLI and credentials found")


def run_checks(settings: Settings, *, ping_llm: bool = False) -> list[CheckResult]:
    results = [
        check_python(),
        check_env_file(),
        check_data_dir(settings),
        check_postgres(settings),
        check_phoenix(settings),
        check_llm_config(settings),
        check_kaggle(settings),
    ]
    if ping_llm:
        results.extend(check_llm_ping(settings))
    return results


def render(results: list[CheckResult]) -> str:
    width = max(len(r.name) for r in results)
    lines = [f"[{r.status.upper():4}] {r.name.ljust(width)}  {r.detail}" for r in results]
    fails = sum(r.status == "fail" for r in results)
    warns = sum(r.status == "warn" for r in results)
    lines.append(f"\n{fails} fail, {warns} warn, {len(results) - fails - warns} ok")
    return "\n".join(lines)
