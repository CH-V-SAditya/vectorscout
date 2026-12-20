"""Local embeddings with fastembed (BAAI/bge-small-en-v1.5, 384 dimensions, no GPU).

The model is loaded on first use, or ahead of time in a background thread
when the shell starts and the database already holds chunks. The first load
downloads the model files once (about 70 MB) into `<home>/models`. If the
model cannot be loaded, search still works with keyword matching only.
"""

from __future__ import annotations

import threading
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path
from typing import Protocol

MODEL_NAME = "BAAI/bge-small-en-v1.5"
DIMENSIONS = 384


class EmbeddingUnavailable(RuntimeError):
    """The embedding model could not be loaded."""


class Embedder(Protocol):
    name: str
    dimensions: int

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class FastEmbedder:
    name = MODEL_NAME
    dimensions = DIMENSIONS

    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = cache_dir
        self._model = None
        self._error: Exception | None = None
        self._lock = threading.Lock()
        self._preloading: threading.Thread | None = None

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def _load(self):
        with self._lock:
            if self._model is not None:
                return self._model
            if self._error is not None:
                raise EmbeddingUnavailable(str(self._error))
            try:
                from fastembed import TextEmbedding

                self.cache_dir.mkdir(parents=True, exist_ok=True)
                self._model = TextEmbedding(MODEL_NAME, cache_dir=str(self.cache_dir))
            except Exception as exc:  # download or runtime problems: fall back to keyword search
                self._error = exc
                raise EmbeddingUnavailable(f"{type(exc).__name__}: {exc}") from exc
            return self._model

    def preload(self) -> threading.Thread:
        """Load the model in the background so the first search does not wait for it."""

        def run() -> None:
            with suppress(EmbeddingUnavailable):
                self._load()

        with self._lock:
            if self._preloading is None or not self._preloading.is_alive():
                self._preloading = threading.Thread(target=run, name="embedding-preload", daemon=True)
                self._preloading.start()
            return self._preloading

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        model = self._load()
        return [vec.tolist() for vec in model.passage_embed(list(texts))]

    def embed_query(self, text: str) -> list[float]:
        model = self._load()
        return next(iter(model.query_embed(text))).tolist()
