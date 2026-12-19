from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from worker.config import PROCESS_DOCUMENT_JOB
from worker.errors import DocumentErrorCode
from worker.extraction.types import DocumentKind, ExtractedPage
from worker.repository import DocumentRecord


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

    async def start_processing(self, document_id: UUID) -> None:
        state = self.documents[document_id]
        state.status, state.pages, state.error, state.page_count = "PROCESSING", {}, None, None

    async def set_page_count(self, document_id: UUID, page_count: int) -> None:
        self.documents[document_id].page_count = page_count

    async def save_page(self, document_id: UUID, page: ExtractedPage) -> None:
        self.documents[document_id].pages[page.page_number] = page

    async def complete(self, document_id: UUID) -> None:
        self.documents[document_id].status = "COMPLETED"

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
