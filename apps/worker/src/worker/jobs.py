import asyncio
import contextlib
import logging
import time
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

from bullmq import UnrecoverableError
from pydantic import BaseModel, ConfigDict, Field

from worker.config import PROCESS_DOCUMENT_JOB, VALIDATE_DOCUMENT_JOB, S3Settings
from worker.errors import DocumentErrorCode, DocumentProcessingError
from worker.extraction.ocr import OcrEngine
from worker.extraction.pipeline import open_reader
from worker.extraction.text import meaningful_length
from worker.extraction.types import DocumentKind, DocumentReader, ExtractedPage
from worker.invoices.extractor import InvoiceExtractor
from worker.repository import DocumentRepository
from worker.search.indexer import SearchIndexer
from worker.storage import open_storage_file
from worker.validation.validator import COMPLETED, DocumentValidator

logger = logging.getLogger(__name__)

EXTRACTION_STAGE = "text_extraction"
INVOICE_STAGE = "invoice_extraction"
VALIDATION_STAGE = "validation"
INDEXING_STAGE = "search_indexing"
_END = object()


class UnknownJobError(UnrecoverableError):  # type: ignore[misc]  # bullmq ships no types
    pass


class DocumentJob(BaseModel):
    """Mirrors documentJobSchema in packages/shared/src/queues.ts."""

    model_config = ConfigDict(populate_by_name=True, frozen=True)

    document_id: UUID = Field(alias="documentId")


class JobLike(Protocol):
    id: str | None
    name: str
    data: dict[str, Any]
    attemptsMade: int
    opts: dict[str, Any]


@dataclass(frozen=True)
class HttpJob:
    """Adapter for invoking DocumentProcessor from an HTTP/Modal webhook."""

    name: str
    data: dict[str, Any]
    id: str | None = None
    attemptsMade: int = 0
    opts: dict[str, Any] = field(default_factory=lambda: {"attempts": 1})


ReaderFactory = Callable[[Path, DocumentKind], DocumentReader]


def _is_final_attempt(job: JobLike) -> bool:
    return job.attemptsMade + 1 >= int(job.opts.get("attempts") or 1)


def _summarise(pages: Counter[str], total: int) -> str:
    methods = ", ".join(f"{count} {method.lower()}" for method, count in sorted(pages.items()))
    return f"{total} page(s) extracted ({methods})"


class DocumentProcessor:
    """Turns an uploaded file into per-page text and tables, recording progress as it goes."""

    def __init__(
        self,
        repository: DocumentRepository,
        storage_dir: Path,
        engine: OcrEngine,
        ocr_dpi: int = 200,
        reader_factory: ReaderFactory | None = None,
        invoice_extractor: InvoiceExtractor | None = None,
        validator: DocumentValidator | None = None,
        indexer: SearchIndexer | None = None,
        s3: S3Settings | None = None,
    ) -> None:
        self._repository = repository
        self._indexer = indexer
        self._invoice_extractor = invoice_extractor
        self._validator = validator
        self._storage_dir = storage_dir
        self._s3 = s3
        self._open_reader: ReaderFactory = reader_factory or (
            lambda path, kind: open_reader(path, kind, engine, ocr_dpi)
        )

    async def __call__(self, job: JobLike, _token: str | None = None) -> dict[str, Any]:
        if job.name not in (PROCESS_DOCUMENT_JOB, VALIDATE_DOCUMENT_JOB):
            raise UnknownJobError(f"Unexpected job name {job.name!r} on the documents queue")
        try:
            payload = DocumentJob.model_validate(job.data)
        except ValueError as error:
            raise UnknownJobError(f"Invalid job payload: {error}") from error

        document = await self._repository.get_document(payload.document_id)
        if document is None:
            raise UnknownJobError(f"Document {payload.document_id} does not exist")

        if job.name == VALIDATE_DOCUMENT_JOB:
            return await self._revalidate(document.id)

        document_id = document.id
        stage = EXTRACTION_STAGE
        started = time.perf_counter()

        def elapsed_ms() -> int:
            return round((time.perf_counter() - started) * 1000)

        if not await self._repository.start_processing(document_id):
            logger.warning("Skipping job for document %s: it is not queued", document_id)
            return {"documentId": str(document_id), "status": "SKIPPED"}

        try:
            await self._record_event(document_id, stage, "STARTED")
            async with open_storage_file(
                self._storage_dir, document.storage_key, self._s3
            ) as path:
                summary = await self._extract(document_id, path, document.kind)
            await self._record_event(document_id, stage, "SUCCEEDED", summary, elapsed_ms())

            if self._invoice_extractor is not None:
                stage, started = INVOICE_STAGE, time.perf_counter()
                await self._record_event(document_id, stage, "STARTED")
                result = await self._invoice_extractor.run(document_id)
                await self._record_event(
                    document_id, stage, "SUCCEEDED", result.message, elapsed_ms()
                )

            final_status = COMPLETED
            if self._validator is not None:
                stage, started = VALIDATION_STAGE, time.perf_counter()
                await self._record_event(document_id, stage, "STARTED")
                verdict = await self._validator.run(document_id)
                if not verdict.applied:  # e.g. the stall sweeper failed it meanwhile
                    await self._record_event(
                        document_id, stage, "FAILED", "document no longer processing", elapsed_ms()
                    )
                    return {"documentId": str(document_id), "status": "SKIPPED"}
                final_status = verdict.status
                await self._record_event(
                    document_id, stage, "SUCCEEDED", verdict.message, elapsed_ms()
                )
        except DocumentProcessingError as error:
            logger.info("Document %s failed: %s (%s)", document_id, error.message, error.code)
            await self._repository.fail(document_id, error.code, error.message)
            await self._record_event(
                document_id, stage, "FAILED", f"{error.code}: {error.message}", elapsed_ms()
            )
            return {"documentId": str(document_id), "status": "FAILED", "errorCode": error.code}
        except Exception as error:
            logger.exception("Unexpected error processing document %s", document_id)
            if _is_final_attempt(job):
                with contextlib.suppress(Exception):
                    await self._repository.fail(
                        document_id,
                        DocumentErrorCode.INTERNAL_ERROR,
                        "Processing failed after several attempts. It can be retried later.",
                    )
            await self._record_event(
                document_id,
                stage,
                "FAILED",
                f"Unexpected error: {type(error).__name__}",
                elapsed_ms(),
            )
            raise

        await self._repository.complete(document_id, final_status)
        # After completing, so results are usable without waiting for the index.
        await self._index(document_id, include_pages=True)
        return {"documentId": str(document_id), "status": final_status}

    async def _revalidate(self, document_id: UUID) -> dict[str, Any]:
        """Validation only, after a correction; the extracted data is left as it is."""
        if self._validator is None:
            raise UnknownJobError("Validation is not configured in this worker")
        started = time.perf_counter()
        await self._record_event(document_id, VALIDATION_STAGE, "STARTED", "after a correction")
        try:
            verdict = await self._validator.run(document_id, revalidation=True)
        except Exception as error:
            logger.exception("Re-validation of document %s failed", document_id)
            await self._record_event(
                document_id,
                VALIDATION_STAGE,
                "FAILED",
                f"Unexpected error: {type(error).__name__}",
                round((time.perf_counter() - started) * 1000),
            )
            raise
        skipped = "skipped: the document changed meanwhile; a newer check or the reviewer wins"
        await self._record_event(
            document_id,
            VALIDATION_STAGE,
            "SUCCEEDED",
            verdict.message if verdict.applied else skipped,
            round((time.perf_counter() - started) * 1000),
        )
        # Corrected values must be findable; page text did not change.
        await self._index(document_id, include_pages=False)
        return {
            "documentId": str(document_id),
            "status": verdict.status,
            "applied": verdict.applied,
        }

    async def _index(self, document_id: UUID, *, include_pages: bool) -> None:
        """Best-effort: a document stays usable (and listed) when indexing fails."""
        if self._indexer is None:
            return
        started = time.perf_counter()
        await self._record_event(document_id, INDEXING_STAGE, "STARTED")
        try:
            summary = await self._indexer.run(document_id, include_pages=include_pages)
        except Exception as error:
            logger.exception("Search indexing of document %s failed", document_id)
            await self._record_event(
                document_id,
                INDEXING_STAGE,
                "FAILED",
                f"Unexpected error: {type(error).__name__}",
                round((time.perf_counter() - started) * 1000),
            )
            return
        await self._record_event(
            document_id,
            INDEXING_STAGE,
            "SUCCEEDED",
            summary.message,
            round((time.perf_counter() - started) * 1000),
        )

    async def _record_event(
        self,
        document_id: UUID,
        stage: str,
        status: str,
        message: str | None = None,
        duration_ms: int | None = None,
    ) -> None:
        # History is best-effort: failing to record it must never change the outcome.
        try:
            await self._repository.add_event(document_id, stage, status, message, duration_ms)
        except Exception:
            logger.warning("Could not record %s event for %s", status, document_id, exc_info=True)

    async def _extract(self, document_id: UUID, path: Path, kind: DocumentKind) -> str:
        # Parsing and OCR are CPU-bound; running them in a thread keeps the event loop free
        # so BullMQ can keep renewing the job lock during long documents.
        reader = await asyncio.to_thread(self._open_reader, path, kind)
        try:
            await self._repository.set_page_count(document_id, reader.page_count)
            pages: Iterator[ExtractedPage] = reader.pages()
            methods: Counter[str] = Counter()
            text_chars = 0
            while (page := await asyncio.to_thread(next, pages, _END)) is not _END:
                assert isinstance(page, ExtractedPage)
                await self._repository.save_page(document_id, page)
                methods[page.method.value] += 1
                text_chars += meaningful_length(page.text)
        finally:
            await asyncio.to_thread(reader.close)

        if text_chars == 0:
            raise DocumentProcessingError(
                DocumentErrorCode.EMPTY_DOCUMENT, "No readable text was found in the document."
            )
        return _summarise(methods, sum(methods.values()))
