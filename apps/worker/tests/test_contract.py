"""Fails when the queue contract in packages/shared drifts from the worker's copy."""

import re
from pathlib import Path

from worker.config import DOCUMENTS_QUEUE, PROCESS_DOCUMENT_JOB, VALIDATE_DOCUMENT_JOB
from worker.errors import DocumentErrorCode
from worker.extraction.types import DocumentKind
from worker.jobs import DocumentJob

SHARED_SRC = Path(__file__).resolve().parents[3] / "packages" / "shared" / "src"
QUEUES_TS = SHARED_SRC / "queues.ts"
DOCUMENTS_TS = SHARED_SRC / "documents.ts"


def _ts_source() -> str:
    return QUEUES_TS.read_text(encoding="utf-8")


def test_queue_name_matches_shared_contract() -> None:
    assert re.search(rf"documents:\s*'{re.escape(DOCUMENTS_QUEUE)}'", _ts_source())


def test_job_name_matches_shared_contract() -> None:
    assert re.search(rf"process:\s*'{re.escape(PROCESS_DOCUMENT_JOB)}'", _ts_source())
    assert re.search(rf"validate:\s*'{re.escape(VALIDATE_DOCUMENT_JOB)}'", _ts_source())


def test_payload_fields_match_shared_contract() -> None:
    schema = re.search(r"documentJobSchema = z\.object\(\{(?P<body>.*?)\}\)", _ts_source(), re.S)
    assert schema is not None
    ts_fields = set(re.findall(r"(\w+):", schema.group("body")))
    py_fields = {field.alias or name for name, field in DocumentJob.model_fields.items()}
    assert ts_fields == py_fields


def _documents_source() -> str:
    return DOCUMENTS_TS.read_text(encoding="utf-8")


def test_error_codes_match_shared_contract() -> None:
    block = re.search(r"DOCUMENT_ERROR_CODES = \{(?P<body>.*?)\}", _documents_source(), re.S)
    assert block is not None
    ts_codes = set(re.findall(r"'([A-Z_]+)'", block.group("body")))
    assert ts_codes == {code.value for code in DocumentErrorCode}


def test_document_kinds_match_shared_contract() -> None:
    block = re.search(r"DOCUMENT_KINDS = \[(?P<body>.*?)\]", _documents_source(), re.S)
    assert block is not None
    assert set(re.findall(r"'([A-Z_]+)'", block.group("body"))) == {k.value for k in DocumentKind}


INVOICES_TS = SHARED_SRC / "invoices.ts"


def _array(name: str) -> list[str]:
    block = re.search(rf"{name} = \[(?P<body>.*?)\]", INVOICES_TS.read_text(encoding="utf-8"), re.S)
    assert block is not None, name
    return re.findall(r"'([A-Za-z_]+)'", block.group("body"))


def test_invoice_fields_match_shared_contract() -> None:
    from worker.invoices.schema import INVOICE_FIELDS, camel

    assert _array("INVOICE_FIELDS") == [camel(name) for name in INVOICE_FIELDS]


def test_invoice_enums_match_shared_contract() -> None:
    from worker.invoices.schema import ExtractionMethod, FieldSource, FieldStatus

    assert _array("EXTRACTION_METHODS") == [m.value for m in ExtractionMethod]
    assert _array("FIELD_STATUSES") == [s.value for s in FieldStatus]
    assert _array("FIELD_SOURCES") == [s.value for s in FieldSource]


VALIDATION_TS = SHARED_SRC / "validation.ts"


def test_issue_codes_and_severities_match_shared_contract() -> None:
    from worker.validation.issues import IssueCode, Severity

    source = VALIDATION_TS.read_text(encoding="utf-8")

    def array(name: str) -> list[str]:
        block = re.search(rf"{name} = \[(?P<body>.*?)\]", source, re.S)
        assert block is not None, name
        return re.findall(r"'([a-z_]+)'", block.group("body"))

    assert array("ISSUE_CODES") == [code.value for code in IssueCode]
    assert array("ISSUE_SEVERITIES") == [severity.value for severity in Severity]
