from collections.abc import Iterator
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from worker.errors import DocumentErrorCode
from worker.extraction.ocr import RapidOcrEngine
from worker.extraction.types import DocumentKind, DocumentReader, ExtractedPage
from worker.jobs import DocumentProcessor, UnknownJobError

from .factories import digital_pdf, encrypted_pdf, invoice_image, save_image, xlsx_workbook
from .fakes import FakeJob, FakeRepository


@pytest.fixture
def storage(tmp_path: Path) -> Path:
    (tmp_path / "documents").mkdir()
    return tmp_path


def _setup(
    repository: FakeRepository, storage: Path, kind: DocumentKind, filename: str
) -> tuple[UUID, Path]:
    document_id = uuid4()
    key = f"documents/{document_id}-{filename}"
    repository.add(document_id, kind, key)
    return document_id, storage / key


@pytest.mark.parametrize(
    ("kind", "filename", "make", "expected_pages"),
    [
        (DocumentKind.PDF, "a.pdf", lambda p: digital_pdf(p, pages=2), 2),
        (DocumentKind.IMAGE, "a.png", lambda p: save_image(invoice_image(), p), 1),
        (DocumentKind.SPREADSHEET, "a.xlsx", xlsx_workbook, 3),
    ],
)
async def test_extracts_pages_and_completes(
    storage: Path,
    ocr_engine: RapidOcrEngine,
    kind: DocumentKind,
    filename: str,
    make: object,
    expected_pages: int,
) -> None:
    repository = FakeRepository()
    document_id, path = _setup(repository, storage, kind, filename)
    make(path)  # type: ignore[operator]

    result = await DocumentProcessor(repository, storage, ocr_engine)(
        FakeJob(data={"documentId": str(document_id)})
    )

    state = repository.documents[document_id]
    assert result == {"documentId": str(document_id), "status": "COMPLETED"}
    assert state.status == "COMPLETED"
    assert state.page_count == expected_pages
    assert sorted(state.pages) == list(range(1, expected_pages + 1))
    assert "INV-2024-0042" in state.pages[1].text
    assert [(stage, status) for stage, status, _ in state.events] == [
        ("text_extraction", "STARTED"),
        ("text_extraction", "SUCCEEDED"),
    ]


async def test_unprocessable_file_fails_with_a_reason_and_is_not_retried(
    storage: Path, ocr_engine: RapidOcrEngine
) -> None:
    repository = FakeRepository()
    document_id, path = _setup(repository, storage, DocumentKind.PDF, "locked.pdf")
    encrypted_pdf(path)

    result = await DocumentProcessor(repository, storage, ocr_engine)(
        FakeJob(data={"documentId": str(document_id)})
    )

    state = repository.documents[document_id]
    assert result["status"] == "FAILED"
    assert state.status == "FAILED"
    assert state.error is not None and state.error[0] is DocumentErrorCode.ENCRYPTED_FILE
    assert state.events[-1][1] == "FAILED"


async def test_missing_file_fails_cleanly(storage: Path, ocr_engine: RapidOcrEngine) -> None:
    repository = FakeRepository()
    document_id, _ = _setup(repository, storage, DocumentKind.PDF, "gone.pdf")

    await DocumentProcessor(repository, storage, ocr_engine)(
        FakeJob(data={"documentId": str(document_id)})
    )

    error = repository.documents[document_id].error
    assert error is not None and error[0] is DocumentErrorCode.FILE_MISSING


class ExplodingReader:
    page_count = 2

    def pages(self) -> Iterator[ExtractedPage]:
        raise RuntimeError("disk on fire")
        yield  # pragma: no cover

    def close(self) -> None:
        pass


@pytest.mark.parametrize(("attempts_made", "marks_failed"), [(0, False), (2, True)])
async def test_unexpected_errors_are_retried_and_only_final_attempt_marks_failure(
    storage: Path, ocr_engine: RapidOcrEngine, attempts_made: int, marks_failed: bool
) -> None:
    repository = FakeRepository()
    document_id, _ = _setup(repository, storage, DocumentKind.PDF, "a.pdf")

    def reader_factory(path: Path, kind: DocumentKind) -> DocumentReader:
        return ExplodingReader()

    processor = DocumentProcessor(repository, storage, ocr_engine, reader_factory=reader_factory)
    with pytest.raises(RuntimeError):
        await processor(FakeJob(data={"documentId": str(document_id)}, attemptsMade=attempts_made))

    state = repository.documents[document_id]
    assert (state.status == "FAILED") is marks_failed
    if marks_failed:
        assert state.error is not None and state.error[0] is DocumentErrorCode.INTERNAL_ERROR


async def test_document_without_any_text_is_reported_empty(
    storage: Path, ocr_engine: RapidOcrEngine
) -> None:
    from PIL import Image

    repository = FakeRepository()
    document_id, path = _setup(repository, storage, DocumentKind.IMAGE, "blank.png")
    save_image(Image.new("RGB", (600, 400), "white"), path)

    await DocumentProcessor(repository, storage, ocr_engine)(
        FakeJob(data={"documentId": str(document_id)})
    )

    error = repository.documents[document_id].error
    assert error is not None and error[0] is DocumentErrorCode.EMPTY_DOCUMENT


async def test_rejects_unknown_job_names(storage: Path, ocr_engine: RapidOcrEngine) -> None:
    processor = DocumentProcessor(FakeRepository(), storage, ocr_engine)
    with pytest.raises(UnknownJobError):
        await processor(FakeJob(data={"documentId": str(uuid4())}, name="something-else"))


async def test_rejects_invalid_payloads(storage: Path, ocr_engine: RapidOcrEngine) -> None:
    processor = DocumentProcessor(FakeRepository(), storage, ocr_engine)
    with pytest.raises(UnknownJobError):
        await processor(FakeJob(data={"documentId": "not-a-uuid"}))


async def test_rejects_jobs_for_unknown_documents(
    storage: Path, ocr_engine: RapidOcrEngine
) -> None:
    processor = DocumentProcessor(FakeRepository(), storage, ocr_engine)
    with pytest.raises(UnknownJobError):
        await processor(FakeJob(data={"documentId": str(uuid4())}))


class BrokenHistoryRepository(FakeRepository):
    async def add_event(self, *args: object, **kwargs: object) -> None:
        raise ConnectionError("events table unavailable")


async def test_failing_history_writes_never_hide_the_outcome(
    storage: Path, ocr_engine: RapidOcrEngine
) -> None:
    repository = BrokenHistoryRepository()
    document_id, path = _setup(repository, storage, DocumentKind.PDF, "locked.pdf")
    encrypted_pdf(path)

    result = await DocumentProcessor(repository, storage, ocr_engine)(
        FakeJob(data={"documentId": str(document_id)})
    )

    assert result["status"] == "FAILED"
    assert repository.documents[document_id].status == "FAILED"


async def test_invoices_are_extracted_after_the_text(
    storage: Path, ocr_engine: RapidOcrEngine
) -> None:
    from worker.invoices.extractor import InvoiceExtractor
    from worker.invoices.schema import ExtractionMethod

    repository = FakeRepository()
    document_id, path = _setup(repository, storage, DocumentKind.PDF, "invoice.pdf")
    digital_pdf(path, pages=1)
    processor = DocumentProcessor(
        repository, storage, ocr_engine, invoice_extractor=InvoiceExtractor(repository, llm=None)
    )

    result = await processor(FakeJob(data={"documentId": str(document_id)}))

    state = repository.documents[document_id]
    assert result["status"] == "COMPLETED"
    [invoice] = state.invoices
    assert invoice.method is ExtractionMethod.RULES
    assert invoice.fields.values["invoice_number"] == "INV-2024-0042"
    stages = [(stage, status) for stage, status, _ in state.events]
    assert stages == [
        ("text_extraction", "STARTED"),
        ("text_extraction", "SUCCEEDED"),
        ("invoice_extraction", "STARTED"),
        ("invoice_extraction", "SUCCEEDED"),
    ]
    assert "1 invoice(s) (1 rules)" in (state.events[-1][2] or "")


async def test_an_invoice_stage_crash_is_recorded_against_that_stage(
    storage: Path, ocr_engine: RapidOcrEngine
) -> None:
    class Exploding:
        async def run(self, document_id: UUID) -> None:
            raise RuntimeError("boom")

    repository = FakeRepository()
    document_id, path = _setup(repository, storage, DocumentKind.PDF, "invoice.pdf")
    digital_pdf(path, pages=1)
    processor = DocumentProcessor(
        repository,
        storage,
        ocr_engine,
        invoice_extractor=Exploding(),  # type: ignore[arg-type]
    )
    with pytest.raises(RuntimeError):
        await processor(FakeJob(data={"documentId": str(document_id)}))
    assert repository.documents[document_id].events[-1][:2] == ("invoice_extraction", "FAILED")


async def test_validation_decides_the_final_status(
    storage: Path, ocr_engine: RapidOcrEngine
) -> None:
    from worker.invoices.extractor import InvoiceExtractor
    from worker.validation.issues import IssueCode
    from worker.validation.validator import DocumentValidator

    repository = FakeRepository()
    document_id, path = _setup(repository, storage, DocumentKind.PDF, "invoice.pdf")
    digital_pdf(path, pages=1)
    processor = DocumentProcessor(
        repository,
        storage,
        ocr_engine,
        invoice_extractor=InvoiceExtractor(repository, llm=None),
        validator=DocumentValidator(repository),
    )

    result = await processor(FakeJob(data={"documentId": str(document_id)}))

    state = repository.documents[document_id]
    [validation] = state.validations
    codes = {issue.code for issue in validation.issues}
    # The sample has no supplier label, and rules-only extraction is flagged.
    assert IssueCode.EXTRACTED_WITHOUT_MODEL in codes
    expected = "NEEDS_REVIEW" if validation.needs_review else "COMPLETED"
    assert result["status"] == state.status == expected
    assert [d.code for d in state.document_issues] == [IssueCode.MODEL_UNAVAILABLE]
    assert state.events[-1][:2] == ("validation", "SUCCEEDED")
    assert state.events[-2][:2] == ("validation", "STARTED")


async def test_a_validate_job_revalidates_without_touching_the_extraction(
    storage: Path, ocr_engine: RapidOcrEngine
) -> None:
    from worker.config import VALIDATE_DOCUMENT_JOB
    from worker.invoices.extractor import InvoiceExtractor
    from worker.validation.validator import DocumentValidator

    repository = FakeRepository()
    document_id, path = _setup(repository, storage, DocumentKind.PDF, "invoice.pdf")
    digital_pdf(path, pages=1)
    processor = DocumentProcessor(
        repository,
        storage,
        ocr_engine,
        invoice_extractor=InvoiceExtractor(repository, llm=None),
        validator=DocumentValidator(repository),
    )
    await processor(FakeJob(data={"documentId": str(document_id)}))
    state = repository.documents[document_id]
    pages, invoices = dict(state.pages), list(state.invoices)
    events_before = len(state.events)

    result = await processor(
        FakeJob(data={"documentId": str(document_id)}, name=VALIDATE_DOCUMENT_JOB)
    )

    assert result["applied"] is True and result["status"] == state.status
    assert state.pages == pages and state.invoices == invoices  # nothing re-extracted
    assert [(s, st) for s, st, _ in state.events[events_before:]] == [
        ("validation", "STARTED"),
        ("validation", "SUCCEEDED"),
    ]


async def test_a_validate_job_does_not_override_a_document_being_reprocessed(
    storage: Path, ocr_engine: RapidOcrEngine
) -> None:
    from worker.config import VALIDATE_DOCUMENT_JOB
    from worker.validation.validator import DocumentValidator

    repository = FakeRepository()
    document_id, _ = _setup(repository, storage, DocumentKind.PDF, "invoice.pdf")
    repository.documents[document_id].status = "QUEUED"
    processor = DocumentProcessor(
        repository, storage, ocr_engine, validator=DocumentValidator(repository)
    )
    result = await processor(
        FakeJob(data={"documentId": str(document_id)}, name=VALIDATE_DOCUMENT_JOB)
    )
    assert result["applied"] is False
    assert repository.documents[document_id].status == "QUEUED"
    assert "skipped" in (repository.documents[document_id].events[-1][2] or "")


async def test_a_job_for_a_finished_document_does_not_wipe_it(
    storage: Path, ocr_engine: RapidOcrEngine
) -> None:
    repository = FakeRepository()
    document_id, path = _setup(repository, storage, DocumentKind.PDF, "invoice.pdf")
    digital_pdf(path, pages=1)
    repository.documents[document_id].status = "COMPLETED"
    result = await DocumentProcessor(repository, storage, ocr_engine)(
        FakeJob(data={"documentId": str(document_id)})
    )
    assert result["status"] == "SKIPPED"
    assert repository.documents[document_id].status == "COMPLETED"
    assert repository.documents[document_id].pages == {}  # nothing was extracted


class FakeIndexer:
    def __init__(self, *, crash: bool = False) -> None:
        self.crash = crash
        self.runs: list[tuple[UUID, bool]] = []

    async def run(self, document_id: UUID, *, include_pages: bool = True) -> object:
        from worker.search.indexer import IndexSummary

        self.runs.append((document_id, include_pages))
        if self.crash:
            raise RuntimeError("disk full")
        return IndexSummary(applied=True, page_chunks=1, invoice_chunks=0, embedded=True)


async def test_finished_documents_are_indexed_for_search(
    storage: Path, ocr_engine: RapidOcrEngine
) -> None:
    repository = FakeRepository()
    document_id, path = _setup(repository, storage, DocumentKind.PDF, "invoice.pdf")
    digital_pdf(path, pages=1)
    indexer = FakeIndexer()

    result = await DocumentProcessor(
        repository,
        storage,
        ocr_engine,
        indexer=indexer,  # type: ignore[arg-type]
    )(FakeJob(data={"documentId": str(document_id)}))

    assert result["status"] == "COMPLETED"
    assert indexer.runs == [(document_id, True)]
    state = repository.documents[document_id]
    assert [(s, st) for s, st, _ in state.events[-2:]] == [
        ("search_indexing", "STARTED"),
        ("search_indexing", "SUCCEEDED"),
    ]


async def test_an_indexing_crash_never_fails_or_retries_the_document(
    storage: Path, ocr_engine: RapidOcrEngine
) -> None:
    repository = FakeRepository()
    document_id, path = _setup(repository, storage, DocumentKind.PDF, "invoice.pdf")
    digital_pdf(path, pages=1)

    result = await DocumentProcessor(
        repository,
        storage,
        ocr_engine,
        indexer=FakeIndexer(crash=True),  # type: ignore[arg-type]
    )(FakeJob(data={"documentId": str(document_id)}))

    state = repository.documents[document_id]
    assert result["status"] == state.status == "COMPLETED"
    assert state.events[-1] == ("search_indexing", "FAILED", "Unexpected error: RuntimeError")


async def test_a_correction_reindexes_only_the_invoices(
    storage: Path, ocr_engine: RapidOcrEngine
) -> None:
    from worker.config import VALIDATE_DOCUMENT_JOB
    from worker.invoices.extractor import InvoiceExtractor
    from worker.validation.validator import DocumentValidator

    repository = FakeRepository()
    document_id, path = _setup(repository, storage, DocumentKind.PDF, "invoice.pdf")
    digital_pdf(path, pages=1)
    indexer = FakeIndexer()
    processor = DocumentProcessor(
        repository,
        storage,
        ocr_engine,
        invoice_extractor=InvoiceExtractor(repository, llm=None),
        validator=DocumentValidator(repository),
        indexer=indexer,  # type: ignore[arg-type]
    )
    await processor(FakeJob(data={"documentId": str(document_id)}))

    await processor(FakeJob(data={"documentId": str(document_id)}, name=VALIDATE_DOCUMENT_JOB))

    assert indexer.runs == [(document_id, True), (document_id, False)]
