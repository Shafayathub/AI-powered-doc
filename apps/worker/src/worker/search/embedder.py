"""Local, free sentence embeddings shared by the indexer and the query-embedding endpoint."""

import math
import os
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

# Multilingual (50+ languages, so German and French invoices match English queries),
# 384 dimensions, ~220 MB, Apache-2.0. The vector(384) column depends on this choice.
EMBEDDING_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
EMBEDDING_DIMENSIONS = 384
BATCH_SIZE = 32


class Embedder(Protocol):
    @property
    def model_name(self) -> str: ...

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Unit-length vectors, one per text. Blocking: call it from a worker thread."""
        ...


def normalise(vector: Sequence[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vector))
    if norm == 0 or not math.isfinite(norm):
        raise ValueError("Cannot normalise a zero or non-finite vector")
    return [float(x) / norm for x in vector]


class FastEmbedder:
    """fastembed (ONNX Runtime) model, loaded on first use and then kept in memory.

    One lock serialises model calls: the indexer embeds in small batches, so a search query
    waits for at most one batch, not for a whole document.
    """

    def __init__(self, cache_dir: Path, model_name: str = EMBEDDING_MODEL) -> None:
        self._cache_dir = cache_dir
        self._model_name = model_name
        self._model: object | None = None
        self._lock = threading.Lock()

    @property
    def model_name(self) -> str:
        return self._model_name

    def load(self) -> None:
        with self._lock:
            self._load_locked()

    def _load_locked(self) -> object:
        if self._model is None:
            # The Hugging Face cache warns on every start on Windows without symlink rights.
            os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
            from fastembed import TextEmbedding  # heavy import, deferred until needed

            self._cache_dir.mkdir(parents=True, exist_ok=True)
            self._model = TextEmbedding(self._model_name, cache_dir=str(self._cache_dir))
        return self._model

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        with self._lock:
            model = self._load_locked()
            raw = list(model.embed(list(texts), batch_size=BATCH_SIZE))  # type: ignore[attr-defined]
        vectors = [normalise(vector.tolist()) for vector in raw]
        if any(len(vector) != EMBEDDING_DIMENSIONS for vector in vectors):
            raise ValueError(f"{self._model_name} did not return {EMBEDDING_DIMENSIONS} dimensions")
        return vectors
