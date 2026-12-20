"""Invoice data model. Mirrors packages/shared/src/invoices.ts (see tests/test_contract.py)."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Any


class ExtractionMethod(StrEnum):
    LLM = "LLM"
    RULES = "RULES"
    TABLE = "TABLE"


class FieldStatus(StrEnum):
    EXTRACTED = "extracted"
    MISSING = "missing"
    REJECTED = "rejected"
    AMBIGUOUS = "ambiguous"
    CORRECTED = "corrected"


class FieldSource(StrEnum):
    LLM = "llm"
    RULES = "rules"
    TABLE = "table"
    MANUAL = "manual"


TEXT_FIELDS = (
    "invoice_number",
    "supplier_name",
    "supplier_address",
    "supplier_tax_id",
    "customer_name",
    "customer_address",
    "po_number",
)
DATE_FIELDS = ("invoice_date", "due_date")
AMOUNT_FIELDS = ("subtotal", "tax_amount", "total_amount")
CURRENCY_FIELD = "currency"

# Display order, matching INVOICE_FIELDS in the shared TypeScript contract.
INVOICE_FIELDS = (
    "invoice_number",
    "invoice_date",
    "due_date",
    "supplier_name",
    "supplier_address",
    "supplier_tax_id",
    "customer_name",
    "customer_address",
    "po_number",
    "currency",
    "subtotal",
    "tax_amount",
    "total_amount",
)

FieldValue = str | date | Decimal | None


def camel(name: str) -> str:
    head, *rest = name.split("_")
    return head + "".join(part.title() for part in rest)


def _amount_json(value: Decimal | None) -> str | None:
    """Exact decimal text without float artefacts: 12.0 -> "12", 4.50 -> "4.5"."""
    return None if value is None else format(value.normalize(), "f")


@dataclass(frozen=True)
class FieldState:
    status: FieldStatus
    source: FieldSource | None = None
    rejected_value: str | None = None
    candidates: tuple[str, ...] = ()

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {"status": self.status.value}
        if self.source is not None:
            data["source"] = self.source.value
        if self.rejected_value is not None:
            data["rejectedValue"] = self.rejected_value
        if self.candidates:
            data["candidates"] = list(self.candidates)
        return data


@dataclass(frozen=True)
class LineItem:
    description: str | None
    quantity: Decimal | None
    unit_price: Decimal | None
    amount: Decimal | None

    def to_json(self) -> dict[str, Any]:
        return {
            "description": self.description,
            "quantity": _amount_json(self.quantity),
            "unitPrice": _amount_json(self.unit_price),
            "amount": _amount_json(self.amount),
        }


@dataclass
class GroundedFields:
    """Values that survived checking against the source, with a status for every field."""

    values: dict[str, FieldValue] = field(default_factory=dict)
    status: dict[str, FieldState] = field(default_factory=dict)
    line_items: list[LineItem] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def extracted(self, name: str) -> bool:
        state = self.status.get(name)
        return state is not None and state.status is FieldStatus.EXTRACTED

    def core_field_count(self) -> int:
        return sum(
            self.extracted(name)
            for name in ("invoice_number", "invoice_date", "supplier_name", "total_amount")
        )


@dataclass
class InvoiceRecord:
    method: ExtractionMethod
    fields: GroundedFields
    model: str | None = None
    page_start: int | None = None
    page_end: int | None = None
    sheet_name: str | None = None
    source_rows: list[int] = field(default_factory=list)
    sequence: int = 0

    def sort_key(self) -> tuple[int, int]:
        return (self.page_start or 0, self.source_rows[0] if self.source_rows else 0)
