from uuid import uuid4

import pytest

from worker.search.chunks import ChunkKind, IndexedInvoice, IndexedPage
from worker.search.indexer import INDEX_ATTEMPTS, IndexSummary, SearchIndexer

from .search_fakes import FakeEmbedder, FakeIndexRepository, hashed_vector


def _repository(**kwargs: object) -> FakeIndexRepository:
    return FakeIndexRepository(
        pages=[IndexedPage(1, "Rechnung Kopierpapier"), IndexedPage(2, "Terms and conditions")],
        invoices=[IndexedInvoice(uuid4(), "v1", {"invoice_number": "INV-1"})],
        **kwargs,  # type: ignore[arg-type]
    )


async def test_indexes_pages_and_invoices_with_embeddings() -> None:
    repository, embedder = _repository(), FakeEmbedder()

    summary = await SearchIndexer(repository, embedder).run(uuid4())

    assert summary == IndexSummary(applied=True, page_chunks=2, invoice_chunks=1, embedded=True)
    [write] = repository.writes
    assert write.kinds == (ChunkKind.PAGE, ChunkKind.INVOICE)
    assert write.statuses == ("COMPLETED", "NEEDS_REVIEW")
    assert [c.kind for c in write.chunks] == [ChunkKind.PAGE, ChunkKind.PAGE, ChunkKind.INVOICE]
    assert write.embeddings == [hashed_vector(c.text) for c in write.chunks]
    assert summary.message == (
        "Indexed 2 text passage(s) and 1 invoice summary(ies) for keyword and semantic search"
    )


async def test_embeddings_come_from_the_semantic_text() -> None:
    invoice = IndexedInvoice(uuid4(), "v1", {"supplier_name": "Acme"}, ("Toner",))
    repository, embedder = FakeIndexRepository(invoices=[invoice]), FakeEmbedder()

    await SearchIndexer(repository, embedder).run(uuid4())

    assert embedder.calls == [["Acme: Toner"]]
    [write] = repository.writes
    assert write.chunks[0].text.startswith("Invoice from Acme")
    assert write.embeddings == [hashed_vector("Acme: Toner")]


async def test_invoice_only_reindex_leaves_pages_alone() -> None:
    repository = _repository()

    summary = await SearchIndexer(repository, FakeEmbedder()).run(uuid4(), include_pages=False)

    assert repository.loads == [False]
    [write] = repository.writes
    assert write.kinds == (ChunkKind.INVOICE,)
    assert [c.kind for c in write.chunks] == [ChunkKind.INVOICE]
    assert summary.page_chunks == 0 and summary.invoice_chunks == 1


async def test_a_failing_model_still_indexes_for_keyword_search() -> None:
    repository = _repository()

    summary = await SearchIndexer(repository, FakeEmbedder(fail=True)).run(uuid4())

    assert summary.applied and not summary.embedded
    assert repository.writes[0].embeddings == [None, None, None]
    assert "keyword only" in summary.message


async def test_without_a_model_chunks_are_written_unembedded() -> None:
    repository = _repository()
    summary = await SearchIndexer(repository, None).run(uuid4())
    assert summary.applied and not summary.embedded
    assert repository.writes[0].embeddings == [None, None, None]


async def test_a_stale_write_is_retried_without_embedding_the_same_text_twice() -> None:
    repository, embedder = _repository(write_results=[False]), FakeEmbedder()

    summary = await SearchIndexer(repository, embedder).run(uuid4())

    assert summary.applied and len(repository.loads) == 2
    assert sum(len(call) for call in embedder.calls) == 3  # cached on the second attempt


async def test_gives_up_when_the_document_keeps_changing() -> None:
    repository = _repository(write_results=[False] * INDEX_ATTEMPTS)

    summary = await SearchIndexer(repository, FakeEmbedder()).run(uuid4())

    assert summary == IndexSummary(applied=False)
    assert repository.writes == [] and len(repository.loads) == INDEX_ATTEMPTS
    assert summary.message.startswith("skipped")


@pytest.mark.parametrize("status", ["QUEUED", "PROCESSING", "FAILED"])
async def test_documents_outside_the_allowed_states_are_not_indexed(status: str) -> None:
    repository = _repository(status=status)
    summary = await SearchIndexer(repository, FakeEmbedder()).run(uuid4())
    assert not summary.applied and repository.writes == []


async def test_a_document_without_text_counts_as_fully_indexed() -> None:
    repository = FakeIndexRepository()
    summary = await SearchIndexer(repository, FakeEmbedder()).run(uuid4())
    assert summary == IndexSummary(applied=True, page_chunks=0, invoice_chunks=0, embedded=True)
    assert repository.writes[0].chunks == []


async def test_missing_documents_are_skipped() -> None:
    repository = _repository(exists=False)
    assert not (await SearchIndexer(repository, FakeEmbedder()).run(uuid4())).applied


async def test_large_documents_are_embedded_in_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    from worker.search import indexer as indexer_module

    monkeypatch.setattr(indexer_module, "EMBED_BATCH", 2)
    repository = FakeIndexRepository(pages=[IndexedPage(n, f"page {n}") for n in range(1, 6)])
    embedder = FakeEmbedder()

    await SearchIndexer(repository, embedder).run(uuid4())

    assert [len(call) for call in embedder.calls] == [2, 2, 1]
