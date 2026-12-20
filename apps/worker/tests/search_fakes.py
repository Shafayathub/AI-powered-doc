import hashlib
import random
from collections.abc import Sequence
from dataclasses import dataclass, field
from uuid import UUID

from worker.search.chunks import Chunk, ChunkKind, IndexedInvoice, IndexedPage
from worker.search.embedder import EMBEDDING_DIMENSIONS, normalise
from worker.search.indexer import IndexSource


def hashed_vector(text: str) -> list[float]:
    """Deterministic unit vector per text: identical text, identical vector."""
    seed = int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big")
    rng = random.Random(seed)
    return normalise([rng.uniform(-1, 1) for _ in range(EMBEDDING_DIMENSIONS)])


class FakeEmbedder:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[list[str]] = []

    @property
    def model_name(self) -> str:
        return "fake/hash-embedder"

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        if self.fail:
            raise RuntimeError("model file is corrupt")
        return [hashed_vector(text) for text in texts]


@dataclass
class Write:
    chunks: list[Chunk]
    embeddings: list[Sequence[float] | None]
    kinds: tuple[ChunkKind, ...]
    statuses: tuple[str, ...]


@dataclass
class FakeIndexRepository:
    status: str = "COMPLETED"
    pages: list[IndexedPage] = field(default_factory=list)
    invoices: list[IndexedInvoice] = field(default_factory=list)
    # Each entry: the result replace_chunks returns for one call (True once exhausted).
    write_results: list[bool] = field(default_factory=list)
    loads: list[bool] = field(default_factory=list)
    writes: list[Write] = field(default_factory=list)
    exists: bool = True

    async def load_index_source(
        self, document_id: UUID, *, include_pages: bool
    ) -> IndexSource | None:
        self.loads.append(include_pages)
        if not self.exists:
            return None
        return IndexSource(self.status, list(self.pages) if include_pages else [], self.invoices)

    async def replace_chunks(
        self,
        document_id: UUID,
        chunks: Sequence[Chunk],
        embeddings: Sequence[Sequence[float] | None],
        *,
        kinds: tuple[ChunkKind, ...],
        statuses: tuple[str, ...],
        invoice_versions: dict[UUID, object],
    ) -> bool:
        assert invoice_versions == {i.id: i.version for i in self.invoices}
        ok = self.write_results.pop(0) if self.write_results else True
        if ok:
            self.writes.append(Write(list(chunks), list(embeddings), kinds, statuses))
        return ok
