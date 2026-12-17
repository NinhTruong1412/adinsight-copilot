"""Local embedding model (default BAAI/bge-m3), loaded lazily on first use."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any


class SentenceTransformerEmbedder:
    def __init__(self, model_name: str, dim: int, device: str | None = None) -> None:
        self.model_name = model_name
        self.dim = dim
        self._device = device
        self._model: Any = None

    def _load(self) -> Any:
        if self._model is None:
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as err:
                raise RuntimeError(
                    "Local embeddings need the extra: `uv sync --extra data --extra embeddings`"
                ) from err
            model = SentenceTransformer(self.model_name, device=self._device)
            actual = model.get_sentence_embedding_dimension()
            if actual != self.dim:
                raise ValueError(
                    f"{self.model_name} outputs {actual} dims but EMBED_DIM={self.dim}"
                )
            self._model = model
        return self._model

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors = self._load().encode(
            list(texts), normalize_embeddings=True, batch_size=32, show_progress_bar=False
        )
        return [vector.tolist() for vector in vectors]
