"""Keeps the search index (document_chunks) in step with a document's pages and invoices."""

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from worker.search.chunks import (
    Chunk,
    ChunkKind,
    IndexedInvoice,
    IndexedPage,
    invoice_chunks,
    page_chunks,
)
from worker.search.embedder import Embedder

logger = logging.getLogger(__name__)

# Reviewer actions (corrections, approvals) can change invoices while a document is being
# indexed; each such change makes the write stale, and we re-read and try again.
INDEX_ATTEMPTS = 3
# Model calls per thread hop: small enough that a search query is never stuck behind a
# whole document, large enough to keep the model busy.
EMBED_BATCH = 64
INDEXABLE_STATUSES = ("COMPLETED", "NEEDS_REVIEW")


@dataclass(frozen=True)
class IndexSource:
    status: str
    pages: Sequence[IndexedPage]
    invoices: Sequence[IndexedInvoice]


class SearchIndexRepository(Protocol):
    async def load_index_source(
        self, document_id: UUID, *, include_pages: bool
    ) -> IndexSource | None: ...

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
        """Swaps the document's chunks of these kinds in one transaction.

        Writes nothing and returns False when the document left `statuses` or any invoice
        changed (or appeared, or disappeared) since it was read.
        """
        ...


@dataclass(frozen=True)
class IndexSummary:
    applied: bool
    page_chunks: int = 0
    invoice_chunks: int = 0
    embedded: bool = False

    @property
    def message(self) -> str:
        if not self.applied:
            return "skipped: the document changed meanwhile and will be indexed again"
        parts = []
        if self.page_chunks:
            parts.append(f"{self.page_chunks} text passage(s)")
        parts.append(f"{self.invoice_chunks} invoice summary(ies)")
        searchable = "keyword and semantic" if self.embedded else "keyword only (no embeddings)"
        return f"Indexed {' and '.join(parts)} for {searchable} search"


class SearchIndexer:
    def __init__(self, repository: SearchIndexRepository, embedder: Embedder | None) -> None:
        self._repository = repository
        self._embedder = embedder

    async def run(
        self,
        document_id: UUID,
        *,
        include_pages: bool = True,
        statuses: tuple[str, ...] = INDEXABLE_STATUSES,
    ) -> IndexSummary:
        kinds = (ChunkKind.PAGE, ChunkKind.INVOICE) if include_pages else (ChunkKind.INVOICE,)
        cache: dict[str, list[float]] = {}
        for _ in range(INDEX_ATTEMPTS):
            source = await self._repository.load_index_source(
                document_id, include_pages=include_pages
            )
            if source is None or source.status not in statuses:
                return IndexSummary(applied=False)
            pages = page_chunks(source.pages) if include_pages else []
            invoices = invoice_chunks(source.invoices)
            chunks = [*pages, *invoices]
            embeddings, embedded = await self._embed(
                [chunk.embedding_text for chunk in chunks], cache
            )
            written = await self._repository.replace_chunks(
                document_id,
                chunks,
                embeddings,
                kinds=kinds,
                statuses=statuses,
                invoice_versions={invoice.id: invoice.version for invoice in source.invoices},
            )
            if written:
                # Nothing to embed (no text at all) counts as fully indexed.
                return IndexSummary(True, len(pages), len(invoices), embedded)
        return IndexSummary(applied=False)

    async def _embed(
        self, texts: list[str], cache: dict[str, list[float]]
    ) -> tuple[list[list[float] | None], bool]:
        """Embeddings for texts not seen before; all None if the model is unavailable."""
        if not texts:
            return [], True
        if self._embedder is None:
            return [None] * len(texts), False
        missing = list(dict.fromkeys(text for text in texts if text not in cache))
        try:
            for start in range(0, len(missing), EMBED_BATCH):
                batch = missing[start : start + EMBED_BATCH]
                vectors = await asyncio.to_thread(self._embedder.embed, batch)
                cache.update(zip(batch, vectors, strict=True))
        except Exception:
            # Search still works by keyword; the backfill embeds these chunks later.
            logger.warning("Embedding failed; indexing for keyword search only", exc_info=True)
            return [None] * len(texts), False
        return [cache[text] for text in texts], True
