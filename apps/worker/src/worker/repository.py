from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from worker.errors import DocumentErrorCode
from worker.extraction.types import DocumentKind, ExtractedPage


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
                SET status = 'COMPLETED', processing_completed_at = now(), updated_at = now()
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
                    VALUES (%s, 'text_extraction', 'FAILED'::"EventStatus", %s)
                    """,
                    (document_id, STALLED_MESSAGE),
                )
        return ids
