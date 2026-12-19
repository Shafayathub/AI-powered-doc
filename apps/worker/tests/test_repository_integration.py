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
