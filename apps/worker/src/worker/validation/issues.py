"""Validation issues. Mirrors packages/shared/src/validation.ts (see tests/test_contract.py)."""

from dataclasses import dataclass
from dataclasses import field as dataclass_field
from enum import StrEnum
from typing import Any


class Severity(StrEnum):
    ERROR = "error"
    WARNING = "warning"


class IssueCode(StrEnum):
    MISSING_FIELD = "missing_field"
    AMBIGUOUS_FIELD = "ambiguous_field"
    UNVERIFIED_VALUE = "unverified_value"
    TOTAL_MISMATCH = "total_mismatch"
    LINE_ITEMS_MISMATCH = "line_items_mismatch"
    LINE_AMOUNT_MISMATCH = "line_amount_mismatch"
    TAX_EXCEEDS_SUBTOTAL = "tax_exceeds_subtotal"
    UNUSUAL_TAX_RATE = "unusual_tax_rate"
    NEGATIVE_TOTAL = "negative_total"
    SIGN_MISMATCH = "sign_mismatch"
    DUE_BEFORE_INVOICE_DATE = "due_before_invoice_date"
    FUTURE_INVOICE_DATE = "future_invoice_date"
    OLD_INVOICE_DATE = "old_invoice_date"
    DUPLICATE_INVOICE = "duplicate_invoice"
    DUPLICATE_IN_DOCUMENT = "duplicate_in_document"
    POSSIBLE_DUPLICATE = "possible_duplicate"
    DUPLICATE_FILE = "duplicate_file"
    EXTRACTED_WITHOUT_MODEL = "extracted_without_model"
    TEXT_TRUNCATED = "text_truncated"
    SHEET_TRUNCATED = "sheet_truncated"
    NO_INVOICE_FOUND = "no_invoice_found"
    PAGES_SKIPPED = "pages_skipped"
    MODEL_UNAVAILABLE = "model_unavailable"


@dataclass(frozen=True)
class Issue:
    code: IssueCode
    severity: Severity
    message: str
    field: str | None = None
    details: dict[str, Any] = dataclass_field(default_factory=dict)

    @property
    def is_error(self) -> bool:
        return self.severity is Severity.ERROR

    def to_json(self) -> dict[str, Any]:
        return {
            "code": self.code.value,
            "severity": self.severity.value,
            "field": self.field,
            "message": self.message,
            "details": self.details,
        }


def error(code: IssueCode, message: str, field: str | None = None, **details: Any) -> Issue:
    return Issue(code, Severity.ERROR, message, field, details)


def warning(code: IssueCode, message: str, field: str | None = None, **details: Any) -> Issue:
    return Issue(code, Severity.WARNING, message, field, details)
