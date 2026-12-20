"""Indexes finished documents that have no (or not fully embedded) search passages.

That covers documents processed before search existed, ones whose embedding failed, and
ones whose indexing was interrupted (e.g. the worker stopped right after completing them).
"""

import logging
from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID

from worker.search.indexer import IndexSummary

logger = logging.getLogger(__name__)

BACKFILL_BATCH = 20


class BackfillRepository(Protocol):
    async def find_unindexed_documents(
        self, limit: int, exclude: Collection[UUID] = ()
    ) -> list[UUID]: ...


class DocumentIndexer(Protocol):
    async def run(self, document_id: UUID) -> IndexSummary: ...


@dataclass
class BackfillReport:
    indexed: int = 0
    failed: set[UUID] = field(default_factory=set)


async def backfill_pass(
    repository: BackfillRepository, indexer: DocumentIndexer, batch_size: int = BACKFILL_BATCH
) -> BackfillReport:
    """One sweep that visits every candidate at most once.

    A document that cannot be indexed now (busy, or its embedding fails) is skipped for the
    rest of the sweep, so it never holds up the documents behind it; the next sweep retries.
    """
    report = BackfillReport()
    seen: set[UUID] = set()
    while batch := await repository.find_unindexed_documents(batch_size, exclude=seen):
        for document_id in batch:
            seen.add(document_id)
            try:
                summary = await indexer.run(document_id)
            except Exception:
                logger.warning("Search backfill of %s failed", document_id, exc_info=True)
                report.failed.add(document_id)
                continue
            if summary.applied and summary.embedded:
                report.indexed += 1
            else:
                report.failed.add(document_id)
    return report
