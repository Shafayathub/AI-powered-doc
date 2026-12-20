from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

from worker.config import PROCESS_DOCUMENT_JOB
from worker.errors import DocumentErrorCode
from worker.extraction.types import DocumentKind, ExtractedPage
from worker.invoices.schema import InvoiceRecord
from worker.invoices.segments import SourcePage
from worker.repository import DocumentRecord
from worker.validation.checks import StoredInvoice
from worker.validation.issues import Issue
from worker.validation.validator import (
    EarlierInvoice,
    InvoiceValidation,
    PossibleDuplicateQuery,
    SaveGuard,
    ValidationInput,
)


@dataclass
class FakeJob:
    data: dict[str, Any]
    name: str = PROCESS_DOCUMENT_JOB
    id: str | None = "1"
    attemptsMade: int = 0
    opts: dict[str, Any] = field(default_factory=lambda: {"attempts": 3})


@dataclass
class FakeDocumentState:
    record: DocumentRecord
    status: str = "QUEUED"
    page_count: int | None = None
    pages: dict[int, ExtractedPage] = field(default_factory=dict)
    error: tuple[DocumentErrorCode, str] | None = None
    events: list[tuple[str, str, str | None]] = field(default_factory=list)
    invoices: list[InvoiceRecord] = field(default_factory=list)
    extraction_warnings: list[str] = field(default_factory=list)
    validations: list[InvoiceValidation] = field(default_factory=list)
    document_issues: list[Issue] = field(default_factory=list)


def stored(record: InvoiceRecord, invoice_id: UUID | None = None) -> StoredInvoice:
    """The invoice as validation reads it back from the database."""
    from worker.invoices.schema import camel

    return StoredInvoice(
        id=invoice_id or uuid4(),
        sequence=record.sequence,
        method=record.method,
        values=dict(record.fields.values),
        line_items=list(record.fields.line_items),
        field_status={camel(k): v.to_json() for k, v in record.fields.status.items()},
        warnings=list(record.fields.warnings),
        page_start=record.page_start,
        page_end=record.page_end,
        sheet_name=record.sheet_name,
        source_rows=list(record.source_rows),
    )


class FakeRepository:
    def __init__(self) -> None:
        self.documents: dict[UUID, FakeDocumentState] = {}

    def add(self, document_id: UUID, kind: DocumentKind, storage_key: str) -> FakeDocumentState:
        state = FakeDocumentState(DocumentRecord(document_id, kind, storage_key))
        self.documents[document_id] = state
        return state

    async def get_document(self, document_id: UUID) -> DocumentRecord | None:
        state = self.documents.get(document_id)
        return state.record if state else None

    async def start_processing(self, document_id: UUID) -> bool:
        state = self.documents[document_id]
        if state.status not in ("QUEUED", "PROCESSING"):
            return False
        state.status, state.pages, state.error, state.page_count = "PROCESSING", {}, None, None
        state.invoices, state.extraction_warnings = [], []
        state.validations, state.document_issues = [], []
        return True

    async def set_page_count(self, document_id: UUID, page_count: int) -> None:
        self.documents[document_id].page_count = page_count

    async def save_page(self, document_id: UUID, page: ExtractedPage) -> None:
        self.documents[document_id].pages[page.page_number] = page

    async def complete(self, document_id: UUID, status: str = "COMPLETED") -> None:
        self.documents[document_id].status = status

    async def fail(self, document_id: UUID, code: DocumentErrorCode, message: str) -> None:
        state = self.documents[document_id]
        state.status, state.error = "FAILED", (code, message)

    async def add_event(
        self,
        document_id: UUID,
        stage: str,
        status: str,
        message: str | None = None,
        duration_ms: int | None = None,
    ) -> None:
        self.documents[document_id].events.append((stage, status, message))

    async def load_source_pages(self, document_id: UUID) -> list[SourcePage]:
        pages = sorted(self.documents[document_id].pages.values(), key=lambda p: p.page_number)
        return [
            SourcePage(
                p.page_number,
                p.text,
                p.sheet_name,
                p.table.rows if p.table else None,
                tuple(p.warnings),
            )
            for p in pages
        ]

    async def replace_invoices(self, document_id: UUID, invoices: list[InvoiceRecord]) -> None:
        self.documents[document_id].invoices = list(invoices)

    async def touch(self, document_id: UUID) -> None:
        return None

    async def save_extraction_warnings(self, document_id: UUID, warnings: list[str]) -> None:
        self.documents[document_id].extraction_warnings = list(warnings)

    async def load_validation_input(self, document_id: UUID) -> ValidationInput:
        state = self.documents[document_id]
        return ValidationInput(
            document_id, list(state.extraction_warnings), [stored(r) for r in state.invoices]
        )

    async def find_earlier_duplicates(
        self, document_id: UUID, duplicate_keys: list[str]
    ) -> list[EarlierInvoice]:
        return []

    async def find_earlier_lookalikes(
        self, document_id: UUID, queries: list[PossibleDuplicateQuery]
    ) -> list[EarlierInvoice]:
        return []

    async def save_validation(
        self,
        document_id: UUID,
        results: list[InvoiceValidation],
        document_issues: list[Issue],
        guard: SaveGuard,
    ) -> bool:
        state = self.documents[document_id]
        if state.status not in guard.statuses:
            return False
        state.validations, state.document_issues = list(results), list(document_issues)
        if guard.final_status is not None:
            state.status = guard.final_status
        return True


@dataclass
class FakeInvoiceRepository:
    pages: list[SourcePage]
    saved: list[InvoiceRecord] | None = None
    touches: int = 0

    async def load_source_pages(self, document_id: UUID) -> list[SourcePage]:
        return self.pages

    async def replace_invoices(self, document_id: UUID, invoices: list[InvoiceRecord]) -> None:
        self.saved = list(invoices)

    warnings: list[str] | None = None

    async def touch(self, document_id: UUID) -> None:
        self.touches += 1

    async def save_extraction_warnings(self, document_id: UUID, warnings: list[str]) -> None:
        self.warnings = list(warnings)


@dataclass
class FakeValidationRepository:
    """Holds one document's invoices plus invoices from earlier uploads."""

    invoices: list[StoredInvoice]
    extraction_warnings: list[str] = field(default_factory=list)
    earlier: list[EarlierInvoice] = field(default_factory=list)
    earlier_file: Any = None
    document_approved: bool = False
    guards: list[SaveGuard] = field(default_factory=list)
    results: list[InvoiceValidation] | None = None
    document_issues: list[Issue] | None = None
    duplicate_queries: list[list[str]] = field(default_factory=list)
    lookalike_queries: list[list[PossibleDuplicateQuery]] = field(default_factory=list)

    async def load_validation_input(self, document_id: UUID) -> ValidationInput:
        return ValidationInput(
            document_id,
            self.extraction_warnings,
            self.invoices,
            self.earlier_file,
            self.document_approved,
        )

    async def find_earlier_duplicates(
        self, document_id: UUID, duplicate_keys: list[str]
    ) -> list[EarlierInvoice]:
        self.duplicate_queries.append(duplicate_keys)
        return [e for e in self.earlier if e.duplicate_key in duplicate_keys]

    async def find_earlier_lookalikes(
        self, document_id: UUID, queries: list[PossibleDuplicateQuery]
    ) -> list[EarlierInvoice]:
        self.lookalike_queries.append(queries)
        wanted = {(q.supplier_key, q.invoice_date, q.total_amount) for q in queries}
        return [
            e for e in self.earlier if (e.supplier_key, e.invoice_date, e.total_amount) in wanted
        ]

    async def save_validation(
        self,
        document_id: UUID,
        results: list[InvoiceValidation],
        document_issues: list[Issue],
        guard: SaveGuard,
    ) -> bool:
        self.guards.append(guard)
        self.results, self.document_issues = list(results), list(document_issues)
        return True
