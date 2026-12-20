"""Runs the real processor against PostgreSQL. Skipped when no database is reachable."""

import os
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg_pool import AsyncConnectionPool

from worker.config import REPO_ROOT, to_libpq_url
from worker.extraction.ocr import RapidOcrEngine
from worker.jobs import DocumentProcessor
from worker.repository import PostgresDocumentRepository

from .factories import digital_pdf, encrypted_pdf
from .fakes import FakeJob


def _database_url() -> str | None:
    url = os.environ.get("DATABASE_URL")
    if url is None:
        env_file = REPO_ROOT / ".env"
        if env_file.is_file():
            for line in env_file.read_text(encoding="utf-8").splitlines():
                if line.startswith("DATABASE_URL="):
                    url = line.split("=", 1)[1].strip()
    return to_libpq_url(url) if url else None


def _reachable(url: str | None) -> bool:
    if not url:
        return False
    try:
        with psycopg.connect(url, connect_timeout=2) as conn:
            conn.execute("SELECT 1 FROM documents LIMIT 1")
        return True
    except psycopg.Error:
        return False


DATABASE_URL = _database_url()
pytestmark = pytest.mark.skipif(
    not _reachable(DATABASE_URL), reason="PostgreSQL with the app schema is not reachable"
)


@pytest.fixture
async def pool() -> AsyncIterator[AsyncConnectionPool]:
    assert DATABASE_URL is not None
    async with AsyncConnectionPool(
        DATABASE_URL, min_size=1, max_size=2, kwargs={"options": "-c timezone=UTC"}
    ) as pool:
        yield pool


async def _insert_document(pool: AsyncConnectionPool, kind: str, key: str) -> UUID:
    document_id = uuid4()
    async with pool.connection() as conn:
        await conn.execute(
            """
            INSERT INTO documents
              (id, original_name, mime_type, kind, size_bytes, sha256, storage_key)
            VALUES (%s, 'test.pdf', 'application/pdf', %s::"DocumentKind", 1, 'x', %s)
            """,
            (document_id, kind, key),
        )
    return document_id


async def _cleanup(pool: AsyncConnectionPool, document_id: UUID) -> None:
    async with pool.connection() as conn:
        await conn.execute("DELETE FROM documents WHERE id = %s", (document_id,))


async def test_persists_pages_progress_and_history(
    pool: AsyncConnectionPool, tmp_path: Path, ocr_engine: RapidOcrEngine
) -> None:
    (tmp_path / "documents").mkdir()
    key = f"documents/{uuid4()}.pdf"
    digital_pdf(tmp_path / key, pages=2)
    document_id = await _insert_document(pool, "PDF", key)
    try:
        processor = DocumentProcessor(PostgresDocumentRepository(pool), tmp_path, ocr_engine)
        await processor(FakeJob(data={"documentId": str(document_id)}))

        async with pool.connection() as conn:
            doc = await (
                await conn.execute(
                    "SELECT status, page_count, processed_pages, processing_completed_at "
                    "FROM documents WHERE id = %s",
                    (document_id,),
                )
            ).fetchone()
            pages = await (
                await conn.execute(
                    "SELECT page_number, method, text FROM document_pages "
                    "WHERE document_id = %s ORDER BY page_number",
                    (document_id,),
                )
            ).fetchall()
            events = await (
                await conn.execute(
                    "SELECT stage, status FROM processing_events "
                    "WHERE document_id = %s ORDER BY created_at",
                    (document_id,),
                )
            ).fetchall()

        assert doc is not None
        assert doc[:3] == ("COMPLETED", 2, 2)
        assert doc[3] is not None
        assert [(p[0], p[1]) for p in pages] == [(1, "TEXT_LAYER"), (2, "TEXT_LAYER")]
        assert "INV-2024-0042" in pages[0][2]
        assert events == [("text_extraction", "STARTED"), ("text_extraction", "SUCCEEDED")]
    finally:
        await _cleanup(pool, document_id)


async def test_records_failure_reason(
    pool: AsyncConnectionPool, tmp_path: Path, ocr_engine: RapidOcrEngine
) -> None:
    (tmp_path / "documents").mkdir()
    key = f"documents/{uuid4()}.pdf"
    encrypted_pdf(tmp_path / key)
    document_id = await _insert_document(pool, "PDF", key)
    try:
        processor = DocumentProcessor(PostgresDocumentRepository(pool), tmp_path, ocr_engine)
        await processor(FakeJob(data={"documentId": str(document_id)}))

        async with pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT status, error_code FROM documents WHERE id = %s", (document_id,)
                )
            ).fetchone()
        assert row == ("FAILED", "ENCRYPTED_FILE")
    finally:
        await _cleanup(pool, document_id)


async def test_sweeper_fails_documents_whose_progress_stopped(pool: AsyncConnectionPool) -> None:
    stalled = await _insert_document(pool, "PDF", "documents/stalled.pdf")
    active = await _insert_document(pool, "PDF", "documents/active.pdf")
    try:
        async with pool.connection() as conn:
            await conn.execute(
                "UPDATE documents SET status = 'PROCESSING', updated_at = now() - interval "
                "'1 hour' WHERE id = %s",
                (stalled,),
            )
            await conn.execute(
                "UPDATE documents SET status = 'PROCESSING', updated_at = now() WHERE id = %s",
                (active,),
            )

        failed = await PostgresDocumentRepository(pool).fail_stalled(older_than_seconds=900)

        assert stalled in failed
        assert active not in failed
        async with pool.connection() as conn:
            rows = dict(
                await (
                    await conn.execute(
                        "SELECT id, status FROM documents WHERE id = ANY(%s)", ([stalled, active],)
                    )
                ).fetchall()
            )
        assert rows == {stalled: "FAILED", active: "PROCESSING"}
    finally:
        await _cleanup(pool, stalled)
        await _cleanup(pool, active)


async def test_invoices_round_trip_and_reprocessing_clears_them(pool: AsyncConnectionPool) -> None:
    from datetime import date
    from decimal import Decimal

    from worker.invoices.grounding import ground_invoice
    from worker.invoices.schema import ExtractionMethod, FieldSource, InvoiceRecord
    from worker.invoices.segments import SourcePage  # noqa: F401  (documents the page type)

    text = (
        "ACME\nInvoice No INV-9\nDate: 3 April 2024\nDue: 03/05/2024\n"
        "Total: 1,200.50 EUR\nWidget 2 600.25 1,200.50"
    )
    fields = ground_invoice(
        {
            "invoice_number": "INV-9",
            "invoice_date": "2024-04-03",
            "due_date": "2024-05-03",
            "total_amount": 1200.5,
            "currency": "EUR",
            "line_items": [
                {"description": "Widget", "quantity": 2, "unit_price": 600.25, "amount": 1200.5}
            ],
        },
        text,
        FieldSource.LLM,
    )
    document_id = await _insert_document(pool, "PDF", "documents/x.pdf")
    repository = PostgresDocumentRepository(pool)
    try:
        record = InvoiceRecord(ExtractionMethod.LLM, fields, "gemini/m", 1, 1, sequence=1)
        await repository.replace_invoices(document_id, [record])
        await repository.replace_invoices(document_id, [record])  # idempotent

        async with pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT invoice_number, invoice_date, total_amount, currency, method, model, "
                    "line_items, field_status, warnings FROM invoices WHERE document_id = %s",
                    (document_id,),
                )
            ).fetchall()
        [row] = rows
        assert row[:6] == (
            "INV-9",
            date(2024, 4, 3),
            Decimal("1200.5000"),
            "EUR",
            "LLM",
            "gemini/m",
        )
        assert row[6] == [
            {"description": "Widget", "quantity": "2", "unitPrice": "600.25", "amount": "1200.5"}
        ]
        assert row[7]["invoiceNumber"] == {"status": "extracted", "source": "llm"}
        assert row[7]["dueDate"] == {
            "status": "ambiguous",
            "source": "llm",
            "candidates": ["2024-05-03", "2024-03-05"],
        }
        assert row[8] == []

        await repository.start_processing(document_id)
        async with pool.connection() as conn:
            left = await (
                await conn.execute(
                    "SELECT count(*) FROM invoices WHERE document_id = %s", (document_id,)
                )
            ).fetchone()
        assert left == (0,)
    finally:
        await _cleanup(pool, document_id)


async def test_model_responses_are_cached(pool: AsyncConnectionPool) -> None:
    repository = PostgresDocumentRepository(pool)
    key = f"test-{uuid4()}"
    try:
        assert await repository.get_llm_response(key) is None
        await repository.put_llm_response(key, "gemini", "m", {"invoices": []}, 10, 5, 120)
        await repository.put_llm_response(key, "other", "m2", {"x": 1}, None, None, None)
        cached = await repository.get_llm_response(key)
        assert cached is not None
        assert (cached.provider, cached.model, cached.data) == ("gemini", "m", {"invoices": []})
    finally:
        async with pool.connection() as conn:
            await conn.execute("DELETE FROM llm_responses WHERE cache_key = %s", (key,))


async def test_pages_load_back_with_their_tables(
    pool: AsyncConnectionPool, tmp_path: Path, ocr_engine: RapidOcrEngine
) -> None:
    from .factories import xlsx_workbook

    (tmp_path / "documents").mkdir()
    key = f"documents/{uuid4()}.xlsx"
    xlsx_workbook(tmp_path / key)
    document_id = await _insert_document(pool, "SPREADSHEET", key)
    try:
        processor = DocumentProcessor(PostgresDocumentRepository(pool), tmp_path, ocr_engine)
        await processor(FakeJob(data={"documentId": str(document_id)}))
        pages = await PostgresDocumentRepository(pool).load_source_pages(document_id)
        assert pages[0].sheet_name == "Invoices"
        assert pages[0].table_rows is not None
        assert pages[0].table_rows[0][0] == "invoice_number"
    finally:
        await _cleanup(pool, document_id)


async def test_validation_results_are_saved_and_earlier_invoices_found(
    pool: AsyncConnectionPool,
) -> None:
    from decimal import Decimal

    from worker.invoices.schema import (
        ExtractionMethod,
        FieldSource,
        FieldState,
        FieldStatus,
        GroundedFields,
        InvoiceRecord,
    )
    from worker.validation.validator import DocumentValidator

    def record(number: str) -> InvoiceRecord:
        values = {
            "invoice_number": number,
            "supplier_name": "ACME Ltd",
            "total_amount": Decimal("100"),
        }
        state = FieldState(FieldStatus.EXTRACTED, FieldSource.LLM)
        fields = GroundedFields(values, {k: state for k in values})
        return InvoiceRecord(ExtractionMethod.LLM, fields, "m", 1, 1, sequence=1)

    repository = PostgresDocumentRepository(pool)
    key = f"documents/{uuid4()}.pdf"
    first = await _insert_document(pool, "PDF", key)
    second = await _insert_document(pool, "PDF", key)
    try:
        async with pool.connection() as conn:  # same bytes, uploaded later
            await conn.execute(
                "UPDATE documents SET sha256 = 'same', created_at = now() - interval '1 hour' "
                "WHERE id = %s",
                (first,),
            )
            await conn.execute("UPDATE documents SET sha256 = 'same' WHERE id = %s", (second,))
            await conn.execute(  # validation runs as part of processing
                "UPDATE documents SET status = 'PROCESSING' WHERE id = ANY(%s)",
                ([first, second],),
            )
        await repository.replace_invoices(first, [record("INV-7")])
        await repository.replace_invoices(second, [record("inv 7")])
        async with pool.connection() as conn:  # keys exist before validation runs
            keys = await (
                await conn.execute(
                    "SELECT supplier_key, duplicate_key FROM invoices WHERE document_id = %s",
                    (first,),
                )
            ).fetchone()
        assert keys == ("acme", "acme|INV7")
        async with pool.connection() as conn:  # unchecked invoices count as needing review
            pending = await (
                await conn.execute(
                    "SELECT needs_review FROM invoices WHERE document_id = %s", (second,)
                )
            ).fetchone()
        assert pending == (True,)
        await repository.save_extraction_warnings(second, ["llm_unavailable"])

        validator = DocumentValidator(repository)
        assert (await validator.run(first)).status == "NEEDS_REVIEW"  # no invoice date
        summary = await validator.run(second)

        assert summary.status == "NEEDS_REVIEW"
        async with pool.connection() as conn:
            inv = await (
                await conn.execute(
                    "SELECT issues, needs_review, supplier_key, duplicate_key FROM invoices "
                    "WHERE document_id = %s",
                    (second,),
                )
            ).fetchone()
            doc = await (
                await conn.execute(
                    "SELECT issues, extraction_warnings FROM documents WHERE id = %s", (second,)
                )
            ).fetchone()
        assert inv is not None and doc is not None
        by_code = {issue["code"]: issue for issue in inv[0]}
        assert set(by_code) == {"missing_field", "duplicate_invoice"}  # date, and currency
        assert by_code["duplicate_invoice"]["details"]["duplicates"][0]["documentId"] == str(first)
        assert inv[1:] == (True, "acme", "acme|INV7")
        assert [issue["code"] for issue in doc[0]] == ["model_unavailable", "duplicate_file"]
        assert doc[1] == ["llm_unavailable"]

        await repository.complete(second, "NEEDS_REVIEW")
        assert await repository.start_processing(second) is False  # finished: not claimed
        async with pool.connection() as conn:
            await conn.execute("UPDATE documents SET status = 'QUEUED' WHERE id = %s", (second,))
        assert await repository.start_processing(second) is True  # reprocessing clears results
        async with pool.connection() as conn:
            cleared = await (
                await conn.execute(
                    "SELECT issues, extraction_warnings FROM documents WHERE id = %s", (second,)
                )
            ).fetchone()
        assert cleared == ([], [])
    finally:
        await _cleanup(pool, first)
        await _cleanup(pool, second)


async def test_lookalikes_are_found_in_sql_by_supplier_date_and_total(
    pool: AsyncConnectionPool,
) -> None:
    from datetime import date
    from decimal import Decimal

    from worker.validation.validator import PossibleDuplicateQuery

    repository = PostgresDocumentRepository(pool)
    first = await _insert_document(pool, "PDF", f"documents/{uuid4()}.pdf")
    second = await _insert_document(pool, "PDF", f"documents/{uuid4()}.pdf")
    supplier = f"lookalike {uuid4().hex}"
    try:
        async with pool.connection() as conn:
            await conn.execute(
                "UPDATE documents SET created_at = now() - interval '1 hour' WHERE id = %s",
                (first,),
            )
            for sequence, total in ((1, "100.0000"), (2, "999.0000")):
                await conn.execute(
                    """
                    INSERT INTO invoices (document_id, sequence, method, supplier_key,
                                          invoice_date, total_amount, currency)
                    VALUES (%s, %s, 'LLM', %s, '2024-05-01', %s, 'EUR')
                    """,
                    (first, sequence, supplier, total),
                )
        query = PossibleDuplicateQuery(supplier, date(2024, 5, 1), Decimal("100"))
        found = await repository.find_earlier_lookalikes(second, [query])
        assert [(m.ref.sequence, m.currency) for m in found] == [(1, "EUR")]
        assert await repository.find_earlier_lookalikes(first, [query]) == []  # not later ones
    finally:
        await _cleanup(pool, first)
        await _cleanup(pool, second)


async def test_approvals_load_and_revalidation_respects_reprocessing(
    pool: AsyncConnectionPool,
) -> None:
    from decimal import Decimal

    from worker.invoices.schema import (
        ExtractionMethod,
        FieldSource,
        FieldState,
        FieldStatus,
        GroundedFields,
        InvoiceRecord,
    )

    repository = PostgresDocumentRepository(pool)
    document_id = await _insert_document(pool, "PDF", f"documents/{uuid4()}.pdf")
    try:
        values = {"invoice_number": "A-1", "total_amount": Decimal("5")}
        state = FieldState(FieldStatus.EXTRACTED, FieldSource.LLM)
        fields = GroundedFields(values, {k: state for k in values})
        await repository.replace_invoices(
            document_id, [InvoiceRecord(ExtractionMethod.LLM, fields, "m", 1, 1, sequence=1)]
        )
        async with pool.connection() as conn:
            await conn.execute(
                "UPDATE invoices SET approved_at = now() WHERE document_id = %s", (document_id,)
            )
            await conn.execute(
                "UPDATE documents SET approved_at = now(), status = 'NEEDS_REVIEW' WHERE id = %s",
                (document_id,),
            )
        data = await repository.load_validation_input(document_id)
        assert data.document_approved is True
        assert [i.approved for i in data.invoices] == [True]

        from worker.validation.validator import DocumentValidator

        validator = DocumentValidator(repository)
        verdict = await validator.run(document_id, revalidation=True)
        assert verdict.applied and verdict.status == "COMPLETED"  # approvals respected

        # A reviewer changes the invoice after validation read it: the verdict is dropped.
        data = await repository.load_validation_input(document_id)
        async with pool.connection() as conn:
            await conn.execute(
                "UPDATE invoices SET total_amount = 6, updated_at = now() WHERE document_id = %s",
                (document_id,),
            )
        from worker.validation.validator import InvoiceValidation, SaveGuard

        stale = [InvoiceValidation(i.id, None, None, [], version=i.version) for i in data.invoices]
        guard = SaveGuard(("COMPLETED", "NEEDS_REVIEW"), True, "COMPLETED")
        assert await repository.save_validation(document_id, stale, [], guard) is False
        # ...and so is one that assumed a document approval that was withdrawn meanwhile.
        fresh = await repository.load_validation_input(document_id)
        current = [
            InvoiceValidation(i.id, None, None, [], version=i.version) for i in fresh.invoices
        ]
        withdrawn = SaveGuard(("COMPLETED", "NEEDS_REVIEW"), False, "COMPLETED")
        assert await repository.save_validation(document_id, current, [], withdrawn) is False
        # A re-validation never touches a document that is queued for reprocessing.
        async with pool.connection() as conn:
            await conn.execute(
                "UPDATE documents SET status = 'QUEUED' WHERE id = %s", (document_id,)
            )
        assert await repository.save_validation(document_id, current, [], guard) is False

        await repository.start_processing(document_id)  # reprocessing withdraws approval
        async with pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT approved_at FROM documents WHERE id = %s", (document_id,)
                )
            ).fetchone()
        assert row == (None,)
    finally:
        await _cleanup(pool, document_id)


async def _index_fixture(pool: AsyncConnectionPool) -> tuple[UUID, PostgresDocumentRepository]:
    """A COMPLETED document with two pages and one invoice."""
    from worker.extraction.types import ExtractedPage, PageMethod
    from worker.invoices.grounding import ground_invoice
    from worker.invoices.schema import ExtractionMethod, FieldSource, InvoiceRecord

    document_id = await _insert_document(pool, "PDF", "documents/search.pdf")
    repository = PostgresDocumentRepository(pool)
    await repository.save_page(
        document_id,
        ExtractedPage(1, PageMethod.TEXT_LAYER, "Rechnung INV-0042 Müller Bürobedarf Kopierpapier"),
    )
    await repository.save_page(
        document_id, ExtractedPage(2, PageMethod.TEXT_LAYER, "Delivery terms: invoices are due")
    )
    text = "Müller Bürobedarf\nInvoice INV-0042\nTotal 201.11 EUR"
    fields = ground_invoice(
        {
            "invoice_number": "INV-0042",
            "supplier_name": "Müller Bürobedarf",
            "total_amount": 201.11,
        },
        text,
        FieldSource.LLM,
    )
    record = InvoiceRecord(ExtractionMethod.LLM, fields, "gemini/m", 1, 1, sequence=1)
    await repository.replace_invoices(document_id, [record])
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE documents SET status = 'COMPLETED' WHERE id = %s", (document_id,)
        )
    return document_id, repository


async def test_search_index_round_trip(pool: AsyncConnectionPool) -> None:
    from worker.search.indexer import SearchIndexer

    from .search_fakes import FakeEmbedder, hashed_vector

    document_id, repository = await _index_fixture(pool)
    try:
        assert document_id in await repository.find_unindexed_documents(500)

        summary = await SearchIndexer(repository, FakeEmbedder()).run(document_id)
        summary_again = await SearchIndexer(repository, FakeEmbedder()).run(document_id)

        assert summary.applied and summary.embedded
        assert (summary.page_chunks, summary.invoice_chunks) == (2, 1)
        assert summary_again == summary  # replaced, not duplicated
        assert document_id not in await repository.find_unindexed_documents(500)
        async with pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT kind::text, page_number, invoice_id IS NOT NULL, text, "
                    "vector_dims(embedding), "
                    "search @@ websearch_to_tsquery('english', 'invoice'), "
                    "search @@ websearch_to_tsquery('simple', 'bürobedarf') "
                    "FROM document_chunks c WHERE document_id = %s ORDER BY c.kind, chunk_index",
                    (document_id,),
                )
            ).fetchall()
            [page_one] = await (
                await conn.execute(
                    "SELECT embedding::text FROM document_chunks "
                    "WHERE document_id = %s AND page_number = 1",
                    (document_id,),
                )
            ).fetchall()
        assert [row[:3] for row in rows] == [
            ("PAGE", 1, False),
            ("PAGE", 2, False),
            ("INVOICE", None, True),
        ]
        assert all(row[4] == 384 for row in rows)
        # 'english' stemming: "invoices" on page 2 matches the query "invoice".
        assert [row[5] for row in rows] == [False, True, True]
        assert [row[6] for row in rows] == [True, False, True]
        stored = [float(x) for x in page_one[0].strip("[]").split(",")]
        assert stored == pytest.approx(hashed_vector(rows[0][3]), abs=1e-6)

        # Reprocessing takes the old passages out of search straight away.
        async with pool.connection() as conn:
            await conn.execute(
                "UPDATE documents SET status = 'QUEUED' WHERE id = %s", (document_id,)
            )
        assert await repository.start_processing(document_id)
        async with pool.connection() as conn:
            [remaining] = await (
                await conn.execute(
                    "SELECT count(*) FROM document_chunks WHERE document_id = %s", (document_id,)
                )
            ).fetchall()
        assert remaining == (0,)
    finally:
        await _cleanup(pool, document_id)


async def test_backfill_query_skips_excluded_documents(pool: AsyncConnectionPool) -> None:
    document_id, repository = await _index_fixture(pool)
    try:
        assert document_id in await repository.find_unindexed_documents(500)
        assert document_id not in await repository.find_unindexed_documents(
            500, exclude={document_id}
        )
    finally:
        await _cleanup(pool, document_id)


async def test_search_index_write_refuses_stale_or_moved_documents(
    pool: AsyncConnectionPool,
) -> None:
    from worker.search.chunks import Chunk, ChunkKind

    document_id, repository = await _index_fixture(pool)
    chunk = Chunk(ChunkKind.PAGE, 0, "text", page_number=1)
    try:
        source = await repository.load_index_source(document_id, include_pages=False)
        assert source is not None and source.pages == []
        versions = {invoice.id: invoice.version for invoice in source.invoices}

        async def write(statuses: tuple[str, ...], versions: dict[UUID, object]) -> bool:
            return await repository.replace_chunks(
                document_id,
                [chunk],
                [None],
                kinds=(ChunkKind.PAGE,),
                statuses=statuses,
                invoice_versions=versions,
            )

        assert not await write(("PROCESSING",), versions)
        assert not await write(("COMPLETED",), {})  # an invoice the indexer never saw
        async with pool.connection() as conn:
            await conn.execute(
                "UPDATE invoices SET updated_at = now() WHERE document_id = %s", (document_id,)
            )
        assert not await write(("COMPLETED",), versions)  # a reviewer changed it meanwhile
        fresh = await repository.load_index_source(document_id, include_pages=False)
        assert fresh is not None
        assert await write(("COMPLETED",), {i.id: i.version for i in fresh.invoices})
        # Unembedded chunks are picked up again by the backfill.
        assert document_id in await repository.find_unindexed_documents(500)
    finally:
        await _cleanup(pool, document_id)


MODEL_DIR = REPO_ROOT / "storage" / "models"


@pytest.mark.skipif(not MODEL_DIR.is_dir(), reason="embedding model not downloaded")
def test_real_model_matches_meaning_across_languages() -> None:
    from worker.search.embedder import EMBEDDING_DIMENSIONS, FastEmbedder

    embedder = FastEmbedder(MODEL_DIR)
    office_de, consulting, query = embedder.embed(
        [
            "Rechnung Müller Bürobedarf: Kopierpapier A4 und Toner",
            "Consulting hours and travel expenses, Globex Corporation",
            "office supplies",
        ]
    )

    def cosine(a: list[float], b: list[float]) -> float:
        return sum(x * y for x, y in zip(a, b, strict=True))

    assert len(query) == EMBEDDING_DIMENSIONS
    assert cosine(query, query) == pytest.approx(1.0, abs=1e-5)
    assert cosine(query, office_de) > cosine(query, consulting)
