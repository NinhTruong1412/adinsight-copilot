from __future__ import annotations

import math

import pytest

from adinsight.config import Settings
from adinsight.embeddings import HashEmbedder, SentenceTransformerEmbedder, build_embedder


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_hash_embedder_shape_norm_and_determinism() -> None:
    embedder = HashEmbedder(dim=64)
    first, second = embedder.embed(["eCPM giảm ở US", "eCPM giảm ở US"])
    assert len(first) == 64
    assert math.isclose(math.sqrt(sum(v * v for v in first)), 1.0)
    assert first == second


def test_hash_embedder_overlap_scores_higher() -> None:
    query, close, far = HashEmbedder(dim=256).embed(
        [
            "interstitial show rate dropped after release",
            "show rate of interstitial dropped",
            "weekly marketing budget for tiktok",
        ]
    )
    assert _cosine(query, close) > _cosine(query, far)


def test_hash_embedder_empty_text_is_zero_vector() -> None:
    assert HashEmbedder(dim=8).embed([""]) == [[0.0] * 8]


def test_hash_embedder_rejects_bad_dim() -> None:
    with pytest.raises(ValueError):
        HashEmbedder(dim=0)


def test_build_embedder_is_lazy_for_local_model() -> None:
    stub = build_embedder(Settings(_env_file=None, embed_provider="hash", embed_dim=32))
    assert isinstance(stub, HashEmbedder) and stub.dim == 32

    local = build_embedder(Settings(_env_file=None))
    assert isinstance(local, SentenceTransformerEmbedder)
    assert local.model_name == "BAAI/bge-m3" and local.dim == 1024
    assert local._model is None  # nothing downloaded until the first embed() call
