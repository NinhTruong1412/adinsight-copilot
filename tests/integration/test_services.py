"""Checks against the docker compose services. Run `make up` first, then `make test-int`."""

from __future__ import annotations

import psycopg
import pytest

from adinsight.config import Settings
from adinsight.doctor import check_phoenix, check_postgres
from adinsight.embeddings import HashEmbedder

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def settings() -> Settings:
    return Settings()  # reads .env, so it tests the configuration you actually run


@pytest.fixture
def conn(settings: Settings):
    with psycopg.connect(settings.pg_dsn, connect_timeout=3) as connection:
        yield connection


def _vec(values: list[float]) -> str:
    return "[" + ",".join(f"{v:.6f}" for v in values) + "]"


def test_postgres_has_required_extensions(settings: Settings) -> None:
    result = check_postgres(settings)
    assert result.status == "ok", result.detail


def test_pgvector_nearest_neighbour(conn: psycopg.Connection) -> None:
    docs = [
        "Interstitial show rate dropped after release 3.2",
        "Weekly TikTok UA budget review",
        "Rewarded video eCPM benchmark by country tier",
    ]
    embedder = HashEmbedder(dim=128)
    conn.execute("CREATE TEMP TABLE probe (id int, body text, embedding vector(128))")
    with conn.cursor() as cur:
        for i, (body, vec) in enumerate(zip(docs, embedder.embed(docs), strict=True)):
            cur.execute("INSERT INTO probe VALUES (%s, %s, %s::vector)", (i, body, _vec(vec)))
    [query] = embedder.embed(["why did the interstitial show rate drop"])
    top = conn.execute(
        "SELECT body FROM probe ORDER BY embedding <=> %s::vector LIMIT 1", (_vec(query),)
    ).fetchone()
    assert top is not None and top[0] == docs[0]


def test_unaccent_handles_vietnamese(conn: psycopg.Connection) -> None:
    row = conn.execute("SELECT unaccent('Doanh thu quảng cáo giảm mạnh')").fetchone()
    assert row is not None and row[0] == "Doanh thu quang cao giam manh"


def test_phoenix_is_up(settings: Settings) -> None:
    result = check_phoenix(settings)
    assert result.status == "ok", result.detail
