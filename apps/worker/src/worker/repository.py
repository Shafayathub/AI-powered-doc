from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from worker.errors import DocumentErrorCode
from worker.extraction.types import DocumentKind, ExtractedPage
from worker.invoices.schema import INVOICE_FIELDS, InvoiceRecord, camel
from worker.invoices.segments import SourcePage
from worker.llm.client import CachedResponse


@dataclass(frozen=True)
class DocumentRecord:
    id: UUID
    kind: DocumentKind
    storage_key: str


class DocumentRepository(Protocol):
    async def get_document(self, document_id: UUID) -> DocumentRecord | None: ...

    async def start_processing(self, document_id: UUID) -> None: ...

    async def set_page_count(self, document_id: UUID, page_count: int) -> None: ...

    async def save_page(self, document_id: UUID, page: ExtractedPage) -> None: ...

    async def complete(self, document_id: UUID) -> None: ...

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

    async def start_processing(self, document_id: UUID) -> None:
        async with self._pool.connection() as conn, conn.transaction():
            await conn.execute("DELETE FROM document_pages WHERE document_id = %s", (document_id,))
            await conn.execute("DELETE FROM invoices WHERE document_id = %s", (document_id,))
            await conn.execute(
                """
                UPDATE documents
                SET status = 'PROCESSING', processing_started_at = now(),
                    processing_completed_at = NULL, error_code = NULL, error_message = NULL,
                    page_count = NULL, processed_pages = 0, updated_at = now()
                WHERE id = %s
                """,
                (document_id,),
            )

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

    async def complete(self, document_id: UUID) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                """
                UPDATE documents
                SET status = 'COMPLETED', processing_completed_at = now(), updated_at = now(),
                    error_code = NULL, error_message = NULL
                WHERE id = %s
                """,
                (document_id,),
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
               model, {columns}, line_items, field_status, warnings)
            VALUES (%s, %s, %s, %s, %s, %s, %s::"ExtractionMethod", %s, {placeholders},
                    %s, %s, %s)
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
            )
            for record in invoices
        ]
        async with self._pool.connection() as conn, conn.transaction():
            await conn.execute("DELETE FROM invoices WHERE document_id = %s", (document_id,))
            if params:
                async with conn.cursor() as cursor:
                    await cursor.executemany(sql, params)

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
