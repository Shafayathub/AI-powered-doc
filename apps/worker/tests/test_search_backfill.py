from collections.abc import Collection
from uuid import UUID, uuid4

from worker.search.backfill import backfill_pass
from worker.search.indexer import IndexSummary


class Repository:
    """Returns pending documents, newest first, as the SQL query does."""

    def __init__(self, pending: list[UUID]) -> None:
        self.pending = pending
        self.queries = 0

    async def find_unindexed_documents(
        self, limit: int, exclude: Collection[UUID] = ()
    ) -> list[UUID]:
        self.queries += 1
        return [d for d in self.pending if d not in exclude][:limit]


class Indexer:
    def __init__(self, repository: Repository, outcomes: dict[UUID, object]) -> None:
        self.repository = repository
        self.outcomes = outcomes
        self.runs: list[UUID] = []

    async def run(self, document_id: UUID) -> IndexSummary:
        self.runs.append(document_id)
        outcome = self.outcomes.get(document_id, "ok")
        if outcome == "crash":
            raise RuntimeError("tokenizer exploded")
        if outcome == "ok":
            self.repository.pending.remove(document_id)
            return IndexSummary(applied=True, page_chunks=1, embedded=True)
        if outcome == "still-listed":  # e.g. a document with no text: indexed, yet listed again
            return IndexSummary(applied=True, embedded=True)
        assert isinstance(outcome, IndexSummary)
        return outcome


async def test_a_failing_document_does_not_hold_up_the_ones_behind_it() -> None:
    docs = [uuid4() for _ in range(7)]
    repository = Repository(list(docs))
    indexer = Indexer(
        repository,
        {
            docs[0]: "crash",
            docs[1]: IndexSummary(applied=True, page_chunks=1, embedded=False),  # model failing
            docs[2]: IndexSummary(applied=False),  # busy: being reprocessed
            docs[3]: "still-listed",
        },
    )

    report = await backfill_pass(repository, indexer, batch_size=2)

    assert sorted(indexer.runs) == sorted(docs)  # every document tried exactly once
    assert report.indexed == 4  # docs[3..6]
    assert report.failed == {docs[0], docs[1], docs[2]}
    assert repository.pending == docs[:4]  # retried by the next sweep


async def test_nothing_pending_means_one_query() -> None:
    repository = Repository([])
    report = await backfill_pass(repository, Indexer(repository, {}))
    assert (report.indexed, report.failed, repository.queries) == (0, set(), 1)
