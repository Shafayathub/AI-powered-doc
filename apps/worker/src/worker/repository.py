from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol
from uuid import UUID

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from worker.errors import DocumentErrorCode
from worker.extraction.types import DocumentKind, ExtractedPage
from worker.invoices.schema import INVOICE_FIELDS, ExtractionMethod, InvoiceRecord, LineItem, camel
from worker.invoices.segments import SourcePage
from worker.llm.client import CachedResponse
from worker.search.chunks import Chunk, ChunkKind, IndexedInvoice, IndexedPage
from worker.search.indexer import IndexSource
from worker.validation.checks import StoredInvoice
from worker.validation.issues import Issue
from worker.validation.keys import duplicate_key, supplier_key
from worker.validation.validator import (
    EarlierInvoice,
    InvoiceRef,
    InvoiceValidation,
    PossibleDuplicateQuery,
    SaveGuard,
    ValidationInput,
)


@dataclass(frozen=True)
class DocumentRecord:
    id: UUID
    kind: DocumentKind
    storage_key: str


class DocumentRepository(Protocol):
    async def get_document(self, document_id: UUID) -> DocumentRecord | None: ...

    async def start_processing(self, document_id: UUID) -> bool: ...

    async def set_page_count(self, document_id: UUID, page_count: int) -> None: ...

    async def save_page(self, document_id: UUID, page: ExtractedPage) -> None: ...

    async def complete(self, document_id: UUID, status: str = "COMPLETED") -> None: ...

    async def fail(self, document_id: UUID, code: DocumentErrorCode, message: str) -> None: ...

    async def add_event(
        self,
        document_id: UUID,
        stage: str,
        status: str,
        message: str | None = None,
        duration_ms: int | None = None,
    ) -> None: ...


STALLED_MESSAGE = (
    "Processing stopped unexpectedly (the worker may have crashed or run out of memory). "
    "It can be retried later."
)


class _StaleVerdict(Exception):
    """Raised inside save_validation to roll back a verdict based on outdated data."""


def _text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _vector(values: Sequence[float] | None) -> str | None:
    """pgvector's text input format."""
    return None if values is None else "[" + ",".join(f"{x:.7g}" for x in values) + "]"


def _line_item(raw: dict[str, Any]) -> LineItem:
    def amount(key: str) -> Decimal | None:
        value = raw.get(key)
        try:
            return Decimal(value) if value is not None else None
        except (ArithmeticError, ValueError, TypeError):
            return None

    return LineItem(
        raw.get("description"), amount("quantity"), amount("unitPrice"), amount("amount")
    )


class PostgresDocumentRepository:
    """Writes processing results to the tables owned by packages/db (Prisma)."""

    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def get_document(self, document_id: UUID) -> DocumentRecord | None:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "SELECT id, kind, storage_key FROM documents WHERE id = %s", (document_id,)
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return DocumentRecord(id=row[0], kind=DocumentKind(row[1]), storage_key=row[2])

    async def start_processing(self, document_id: UUID) -> bool:
        """Claims the document and clears earlier results.

        Only a QUEUED document (or a PROCESSING one, when BullMQ retries a crashed attempt) is
        claimed. A stray job for a finished document - e.g. one queued although the API reported
        the queue as unavailable and restored the document - must not wipe reviewed data.
        """
        async with self._pool.connection() as conn, conn.transaction():
            claimed = await (
                await conn.execute(
                    "SELECT 1 FROM documents WHERE id = %s AND status IN ('QUEUED', 'PROCESSING') "
                    "FOR UPDATE",
                    (document_id,),
                )
            ).fetchone()
            if claimed is None:
                return False
            await conn.execute("DELETE FROM document_pages WHERE document_id = %s", (document_id,))
            await conn.execute("DELETE FROM invoices WHERE document_id = %s", (document_id,))
            # Old passages must not stay searchable while (or if) the new run fails.
            await conn.execute("DELETE FROM document_chunks WHERE document_id = %s", (document_id,))
            await conn.execute(
                """
                UPDATE documents
                SET status = 'PROCESSING', processing_started_at = now(),
                    processing_completed_at = NULL, error_code = NULL, error_message = NULL,
                    page_count = NULL, processed_pages = 0, extraction_warnings = '{}',
                    issues = '[]', approved_at = NULL, approval_note = NULL, updated_at = now()
                WHERE id = %s
                """,
                (document_id,),
            )
            return True

    async def set_page_count(self, document_id: UUID, page_count: int) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "UPDATE documents SET page_count = %s, updated_at = now() WHERE id = %s",
                (page_count, document_id),
            )

    async def save_page(self, document_id: UUID, page: ExtractedPage) -> None:
        async with self._pool.connection() as conn, conn.transaction():
            await conn.execute(
                """
                INSERT INTO document_pages
                  (document_id, page_number, sheet_name, method, text, table_data,
                   ocr_confidence, warnings)
                VALUES (%s, %s, %s, %s::"PageMethod", %s, %s, %s, %s)
                ON CONFLICT (document_id, page_number) DO UPDATE SET
                  sheet_name = EXCLUDED.sheet_name, method = EXCLUDED.method,
                  text = EXCLUDED.text, table_data = EXCLUDED.table_data,
                  ocr_confidence = EXCLUDED.ocr_confidence, warnings = EXCLUDED.warnings
                """,
                (
                    document_id,
                    page.page_number,
                    page.sheet_name,
                    page.method.value,
                    page.text,
                    Jsonb(page.table.to_json()) if page.table else None,
                    page.ocr_confidence,
                    page.warnings,
                ),
            )
            await conn.execute(
                """
                UPDATE documents SET processed_pages = processed_pages + 1, updated_at = now()
                WHERE id = %s AND status = 'PROCESSING'
                """,
                (document_id,),
            )

    async def complete(self, document_id: UUID, status: str = "COMPLETED") -> None:
        if status not in ("COMPLETED", "NEEDS_REVIEW"):
            raise ValueError(f"Not a final status: {status}")
        async with self._pool.connection() as conn:
            await conn.execute(
                """
                UPDATE documents
                SET status = %s::"DocumentStatus", processing_completed_at = now(),
                    updated_at = now(), error_code = NULL, error_message = NULL
                WHERE id = %s
                """,
                (status, document_id),
            )

    async def fail(self, document_id: UUID, code: DocumentErrorCode, message: str) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                """
                UPDATE documents
                SET status = 'FAILED', error_code = %s, error_message = %s,
                    processing_completed_at = now(), updated_at = now()
                WHERE id = %s
                """,
                (code.value, message, document_id),
            )

    async def add_event(
        self,
        document_id: UUID,
        stage: str,
        status: str,
        message: str | None = None,
        duration_ms: int | None = None,
    ) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                """
                INSERT INTO processing_events (document_id, stage, status, message, duration_ms)
                VALUES (%s, %s, %s::"EventStatus", %s, %s)
                """,
                (document_id, stage, status, message, duration_ms),
            )

    async def load_source_pages(self, document_id: UUID) -> list[SourcePage]:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                """
                SELECT page_number, text, sheet_name, table_data, warnings FROM document_pages
                WHERE document_id = %s ORDER BY page_number
                """,
                (document_id,),
            )
            rows = await cursor.fetchall()
        return [
            SourcePage(
                page_number=row[0],
                text=row[1],
                sheet_name=row[2],
                table_rows=(row[3] or {}).get("rows") if row[3] else None,
                warnings=tuple(row[4] or ()),
            )
            for row in rows
        ]

    async def replace_invoices(self, document_id: UUID, invoices: list[InvoiceRecord]) -> None:
        columns = ", ".join(INVOICE_FIELDS)
        placeholders = ", ".join(["%s"] * len(INVOICE_FIELDS))
        sql = f"""
            INSERT INTO invoices
              (document_id, sequence, page_start, page_end, sheet_name, source_rows, method,
               model, {columns}, line_items, field_status, warnings, supplier_key,
               duplicate_key, needs_review)
            -- needs_review stays true until validation has run: unchecked is not "fine".
            VALUES (%s, %s, %s, %s, %s, %s, %s::"ExtractionMethod", %s, {placeholders},
                    %s, %s, %s, %s, %s, true)
        """
        params = [
            (
                document_id,
                record.sequence,
                record.page_start,
                record.page_end,
                record.sheet_name,
                record.source_rows,
                record.method.value,
                record.model,
                *(record.fields.values.get(name) for name in INVOICE_FIELDS),
                Jsonb([item.to_json() for item in record.fields.line_items]),
                Jsonb({camel(k): v.to_json() for k, v in record.fields.status.items()}),
                record.fields.warnings,
                # Stored now, not only at validation, so documents processed in parallel can
                # already find this one's invoices.
                supplier_key(_text(record.fields.values.get("supplier_name"))),
                duplicate_key(
                    _text(record.fields.values.get("supplier_name")),
                    _text(record.fields.values.get("invoice_number")),
                ),
            )
            for record in invoices
        ]
        async with self._pool.connection() as conn, conn.transaction():
            await conn.execute("DELETE FROM invoices WHERE document_id = %s", (document_id,))
            if params:
                async with conn.cursor() as cursor:
                    await cursor.executemany(sql, params)

    async def save_extraction_warnings(self, document_id: UUID, warnings: list[str]) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "UPDATE documents SET extraction_warnings = %s, updated_at = now() WHERE id = %s",
                (warnings, document_id),
            )

    async def load_validation_input(self, document_id: UUID) -> ValidationInput:
        columns = ", ".join(INVOICE_FIELDS)
        async with self._pool.connection() as conn:
            document = await (
                await conn.execute(
                    "SELECT extraction_warnings, approved_at IS NOT NULL FROM documents "
                    "WHERE id = %s",
                    (document_id,),
                )
            ).fetchone()
            earlier_file = await (
                await conn.execute(
                    """
                    SELECT d.id, d.original_name FROM documents d, documents me
                    WHERE me.id = %s AND d.id <> me.id AND d.sha256 = me.sha256
                      AND (d.created_at, d.id) < (me.created_at, me.id)
                    ORDER BY d.created_at, d.id LIMIT 1
                    """,
                    (document_id,),
                )
            ).fetchone()
            rows = await (
                await conn.execute(
                    f"""
                    SELECT id, sequence, method, page_start, page_end, sheet_name, source_rows,
                           line_items, field_status, warnings, approved_at IS NOT NULL,
                           updated_at, {columns}
                    FROM invoices WHERE document_id = %s ORDER BY sequence
                    """,
                    (document_id,),
                )
            ).fetchall()
        invoices = [
            StoredInvoice(
                id=row[0],
                sequence=row[1],
                method=ExtractionMethod(row[2]),
                page_start=row[3],
                page_end=row[4],
                sheet_name=row[5],
                source_rows=list(row[6] or []),
                line_items=[_line_item(item) for item in row[7] or []],
                field_status=row[8] or {},
                warnings=list(row[9] or []),
                approved=row[10],
                version=row[11],
                values=dict(zip(INVOICE_FIELDS, row[12:], strict=True)),
            )
            for row in rows
        ]
        return ValidationInput(
            document_id=document_id,
            extraction_warnings=list(document[0] or []) if document else [],
            document_approved=bool(document[1]) if document else False,
            invoices=invoices,
            earlier_file=(
                InvoiceRef(earlier_file[0], earlier_file[0], earlier_file[1], 0)
                if earlier_file
                else None
            ),
        )

    _EARLIER_INVOICE_COLUMNS = """
        i.id, i.document_id, d.original_name, i.sequence, i.duplicate_key, i.supplier_key,
        i.invoice_number, i.total_amount, i.invoice_date, i.currency
    """
    # Documents uploaded before this one; ties on created_at are broken by id.
    _EARLIER_DOCUMENTS = """
        FROM invoices i
        JOIN documents d ON d.id = i.document_id
        JOIN documents me ON me.id = %s
        WHERE i.document_id <> me.id AND (d.created_at, d.id) < (me.created_at, me.id)
    """

    async def find_earlier_duplicates(
        self, document_id: UUID, duplicate_keys: list[str]
    ) -> list[EarlierInvoice]:
        sql = f"""
            SELECT {self._EARLIER_INVOICE_COLUMNS} {self._EARLIER_DOCUMENTS}
              AND i.duplicate_key = ANY(%s)
            ORDER BY d.created_at, d.id, i.sequence
        """
        return await self._earlier(sql, (document_id, duplicate_keys))

    async def find_earlier_lookalikes(
        self, document_id: UUID, queries: list[PossibleDuplicateQuery]
    ) -> list[EarlierInvoice]:
        sql = f"""
            SELECT {self._EARLIER_INVOICE_COLUMNS} {self._EARLIER_DOCUMENTS}
              AND (i.supplier_key, i.invoice_date, i.total_amount) IN (
                  SELECT * FROM unnest(%s::text[], %s::date[], %s::numeric[])
              )
            ORDER BY d.created_at, d.id, i.sequence
            LIMIT 1000
        """
        return await self._earlier(
            sql,
            (
                document_id,
                [q.supplier_key for q in queries],
                [q.invoice_date for q in queries],
                [q.total_amount for q in queries],
            ),
        )

    async def _earlier(self, sql: str, params: tuple[Any, ...]) -> list[EarlierInvoice]:
        async with self._pool.connection() as conn:
            rows = await (await conn.execute(sql, params)).fetchall()
        return [
            EarlierInvoice(
                ref=InvoiceRef(row[0], row[1], row[2], row[3]),
                duplicate_key=row[4],
                supplier_key=row[5],
                invoice_number=row[6],
                total_amount=row[7],
                invoice_date=row[8],
                currency=row[9],
            )
            for row in rows
        ]

    async def save_validation(
        self,
        document_id: UUID,
        results: list[InvoiceValidation],
        document_issues: list[Issue],
        guard: SaveGuard,
    ) -> bool:
        """One transaction under the document row lock the API also takes for reviewer actions.

        Returns False, saving nothing, when the document left the expected states, its approval
        changed, or any invoice was changed since validation read it (updated_at differs).
        """
        try:
            async with self._pool.connection() as conn, conn.transaction():
                document = await (
                    await conn.execute(
                        "SELECT status::text, approved_at IS NOT NULL FROM documents "
                        "WHERE id = %s FOR UPDATE",
                        (document_id,),
                    )
                ).fetchone()
                if (
                    document is None
                    or document[0] not in guard.statuses
                    or document[1] != guard.document_approved
                ):
                    return False
                current = await (
                    await conn.execute(
                        "SELECT count(*) FROM invoices WHERE document_id = %s", (document_id,)
                    )
                ).fetchone()
                if current is None or current[0] != len(results):
                    return False
                for result in results:
                    cursor = await conn.execute(
                        """
                        UPDATE invoices
                        SET issues = %s, needs_review = %s, supplier_key = %s,
                            duplicate_key = %s, updated_at = now()
                        WHERE id = %s AND document_id = %s AND updated_at = %s
                        """,
                        (
                            Jsonb([issue.to_json() for issue in result.issues]),
                            result.needs_review,
                            result.supplier_key,
                            result.duplicate_key,
                            result.invoice_id,
                            document_id,
                            result.version,
                        ),
                    )
                    if cursor.rowcount != 1:
                        raise _StaleVerdict
                await conn.execute(
                    """
                    UPDATE documents
                    SET issues = %s, status = COALESCE(%s::"DocumentStatus", status),
                        updated_at = now()
                    WHERE id = %s
                    """,
                    (
                        Jsonb([issue.to_json() for issue in document_issues]),
                        guard.final_status,
                        document_id,
                    ),
                )
                return True
        except _StaleVerdict:
            return False  # the transaction was rolled back

    async def touch(self, document_id: UUID) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "UPDATE documents SET updated_at = now() WHERE id = %s AND status = 'PROCESSING'",
                (document_id,),
            )

    async def get_llm_response(self, cache_key: str) -> CachedResponse | None:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "SELECT provider, model, response FROM llm_responses WHERE cache_key = %s",
                (cache_key,),
            )
            row = await cursor.fetchone()
        return CachedResponse(row[0], row[1], row[2]) if row else None

    async def put_llm_response(
        self,
        cache_key: str,
        provider: str,
        model: str,
        data: dict[str, Any],
        prompt_tokens: int | None,
        completion_tokens: int | None,
        latency_ms: int | None,
    ) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                """
                INSERT INTO llm_responses
                  (cache_key, provider, model, response, prompt_tokens, completion_tokens,
                   latency_ms)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (cache_key) DO NOTHING
                """,
                (
                    cache_key,
                    provider,
                    model,
                    Jsonb(data),
                    prompt_tokens,
                    completion_tokens,
                    latency_ms,
                ),
            )

    async def fail_stalled(self, older_than_seconds: int) -> list[UUID]:
        """Fails documents stuck in PROCESSING whose progress stopped (e.g. worker crash)."""
        async with self._pool.connection() as conn, conn.transaction():
            cursor = await conn.execute(
                """
                UPDATE documents
                SET status = 'FAILED', error_code = %s, error_message = %s,
                    processing_completed_at = now(), updated_at = now()
                WHERE status = 'PROCESSING'
                  AND updated_at < now() - make_interval(secs => %s)
                RETURNING id
                """,
                (DocumentErrorCode.INTERNAL_ERROR.value, STALLED_MESSAGE, older_than_seconds),
            )
            ids = [row[0] for row in await cursor.fetchall()]
            for document_id in ids:
                await conn.execute(
                    """
                    INSERT INTO processing_events (document_id, stage, status, message)
                    VALUES (%s, 'processing', 'FAILED'::"EventStatus", %s)
                    """,
                    (document_id, STALLED_MESSAGE),
                )
        return ids

    async def load_index_source(
        self, document_id: UUID, *, include_pages: bool
    ) -> IndexSource | None:
        columns = ", ".join(INVOICE_FIELDS)
        async with self._pool.connection() as conn:
            document = await (
                await conn.execute(
                    "SELECT status::text FROM documents WHERE id = %s", (document_id,)
                )
            ).fetchone()
            if document is None:
                return None
            pages: list[IndexedPage] = []
            if include_pages:
                cursor = await conn.execute(
                    "SELECT page_number, text FROM document_pages WHERE document_id = %s "
                    "ORDER BY page_number",
                    (document_id,),
                )
                pages = [IndexedPage(row[0], row[1]) for row in await cursor.fetchall()]
            cursor = await conn.execute(
                f"SELECT id, updated_at, line_items, {columns} FROM invoices "
                "WHERE document_id = %s ORDER BY sequence",
                (document_id,),
            )
            invoices = [
                IndexedInvoice(
                    id=row[0],
                    version=row[1],
                    values=dict(zip(INVOICE_FIELDS, row[3:], strict=True)),
                    line_item_descriptions=tuple(
                        item.description
                        for item in (_line_item(raw) for raw in row[2] or [])
                        if item.description
                    ),
                )
                for row in await cursor.fetchall()
            ]
        return IndexSource(status=document[0], pages=pages, invoices=invoices)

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
        # 'english' stems ("invoices" finds "invoice"); 'simple' keeps every word as written,
        # so German, French and code-like tokens (INV-0042) still match exactly.
        sql = """
            INSERT INTO document_chunks
              (document_id, invoice_id, kind, page_number, chunk_index, text, search, embedding)
            VALUES (%s, %s, %s::"ChunkKind", %s, %s, %s,
                    to_tsvector('english', %s) || to_tsvector('simple', %s), %s::vector)
        """

        def params() -> Iterator[tuple[object, ...]]:
            # Built row by row: a 1,000-page document has ~5,000 rows of ~3 KB vector text.
            for chunk, embedding in zip(chunks, embeddings, strict=True):
                yield (
                    document_id,
                    chunk.invoice_id,
                    chunk.kind.value,
                    chunk.page_number,
                    chunk.chunk_index,
                    chunk.text,
                    chunk.text,
                    chunk.text,
                    _vector(embedding),
                )

        # Same lock order as reviewer actions in the API: the document row first. Reviewers
        # wait while the rows are written: about 1.2 s for 5,000 passages (measured).
        if len(chunks) != len(embeddings):
            raise ValueError("one embedding (or None) is needed per chunk")
        async with self._pool.connection() as conn, conn.transaction():
            document = await (
                await conn.execute(
                    "SELECT status::text FROM documents WHERE id = %s FOR UPDATE", (document_id,)
                )
            ).fetchone()
            if document is None or document[0] not in statuses:
                return False
            cursor = await conn.execute(
                "SELECT id, updated_at FROM invoices WHERE document_id = %s", (document_id,)
            )
            if {row[0]: row[1] for row in await cursor.fetchall()} != invoice_versions:
                return False
            await conn.execute(
                "DELETE FROM document_chunks "
                'WHERE document_id = %s AND kind = ANY(%s::"ChunkKind"[])',
                (document_id, [kind.value for kind in kinds]),
            )
            if chunks:
                async with conn.cursor() as insert:
                    await insert.executemany(sql, params())
        return True

    async def find_unindexed_documents(
        self, limit: int, exclude: Collection[UUID] = ()
    ) -> list[UUID]:
        """Finished documents with no search chunks, or with chunks still missing embeddings."""
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                """
                SELECT d.id FROM documents d
                WHERE d.status IN ('COMPLETED', 'NEEDS_REVIEW')
                  AND NOT (d.id = ANY(%s::uuid[]))
                  AND (NOT EXISTS (SELECT 1 FROM document_chunks c WHERE c.document_id = d.id)
                       OR EXISTS (SELECT 1 FROM document_chunks c
                                  WHERE c.document_id = d.id AND c.embedding IS NULL))
                ORDER BY d.created_at DESC
                LIMIT %s
                """,
                (list(exclude), limit),
            )
            return [row[0] for row in await cursor.fetchall()]
