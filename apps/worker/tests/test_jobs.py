from dataclasses import dataclass, field
from typing import Any

import pytest
from pydantic import ValidationError

from worker.config import PROCESS_DOCUMENT_JOB
from worker.jobs import UnknownJobError, process_document

DOCUMENT_ID = "7f2c1a4e-9b3d-4c8a-a1f0-2d6e5b8c9a10"


@dataclass
class FakeJob:
    data: dict[str, Any] = field(default_factory=dict)
    name: str = PROCESS_DOCUMENT_JOB
    id: str | None = "1"


async def test_accepts_a_valid_document_job() -> None:
    result = await process_document(FakeJob(data={"documentId": DOCUMENT_ID}))
    assert result == {"documentId": DOCUMENT_ID, "status": "accepted"}


async def test_rejects_a_job_without_a_valid_document_id() -> None:
    with pytest.raises(ValidationError):
        await process_document(FakeJob(data={"documentId": "not-a-uuid"}))


async def test_rejects_an_unknown_job_name() -> None:
    with pytest.raises(UnknownJobError):
        await process_document(FakeJob(data={"documentId": DOCUMENT_ID}, name="something-else"))
