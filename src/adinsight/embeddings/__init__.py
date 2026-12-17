"""Embeddings: a local sentence-transformers model, or a hashing stub for tests."""

from __future__ import annotations

from adinsight.config import Settings, get_settings
from adinsight.embeddings.base import Embedder
from adinsight.embeddings.hashing import HashEmbedder
from adinsight.embeddings.local import SentenceTransformerEmbedder


def build_embedder(settings: Settings | None = None) -> Embedder:
    s = settings or get_settings()
    if s.embed_provider == "hash":
        return HashEmbedder(dim=s.embed_dim)
    return SentenceTransformerEmbedder(model_name=s.embed_model, dim=s.embed_dim)


__all__ = ["Embedder", "HashEmbedder", "SentenceTransformerEmbedder", "build_embedder"]
