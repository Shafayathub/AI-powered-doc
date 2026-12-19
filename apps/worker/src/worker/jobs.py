import logging
from typing import Any, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from worker.config import PROCESS_DOCUMENT_JOB

logger = logging.getLogger(__name__)


class UnknownJobError(ValueError):
    pass


class DocumentJob(BaseModel):
    """Mirrors documentJobSchema in packages/shared/src/queues.ts."""

    model_config = ConfigDict(populate_by_name=True, frozen=True)

    document_id: UUID = Field(alias="documentId")


class JobLike(Protocol):
    id: str | None
    name: str
    data: dict[str, Any]


async def process_document(job: JobLike, _token: str | None = None) -> dict[str, str]:
    if job.name != PROCESS_DOCUMENT_JOB:
        raise UnknownJobError(f"Unexpected job name {job.name!r} on the documents queue")
    payload = DocumentJob.model_validate(job.data)
    logger.info("Received document job %s for document %s", job.id, payload.document_id)
    # Processing pipeline (parse -> OCR -> extract -> validate) arrives in later milestones.
    return {"documentId": str(payload.document_id), "status": "accepted"}
