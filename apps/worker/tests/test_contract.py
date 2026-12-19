"""Fails when the queue contract in packages/shared drifts from the worker's copy."""

import re
from pathlib import Path

from worker.config import DOCUMENTS_QUEUE, PROCESS_DOCUMENT_JOB
from worker.jobs import DocumentJob

QUEUES_TS = Path(__file__).resolve().parents[3] / "packages" / "shared" / "src" / "queues.ts"


def _ts_source() -> str:
    return QUEUES_TS.read_text(encoding="utf-8")


def test_queue_name_matches_shared_contract() -> None:
    assert re.search(rf"documents:\s*'{re.escape(DOCUMENTS_QUEUE)}'", _ts_source())


def test_job_name_matches_shared_contract() -> None:
    assert re.search(rf"process:\s*'{re.escape(PROCESS_DOCUMENT_JOB)}'", _ts_source())


def test_payload_fields_match_shared_contract() -> None:
    schema = re.search(r"documentJobSchema = z\.object\(\{(?P<body>.*?)\}\)", _ts_source(), re.S)
    assert schema is not None
    ts_fields = set(re.findall(r"(\w+):", schema.group("body")))
    py_fields = {field.alias or name for name, field in DocumentJob.model_fields.items()}
    assert ts_fields == py_fields
