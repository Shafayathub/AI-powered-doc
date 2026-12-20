"""Checks on a single invoice: required fields, arithmetic, dates and extraction quality.

Pure functions over stored values, so they can run again after a manual correction.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from worker.invoices.schema import ExtractionMethod, FieldValue, LineItem, camel
from worker.validation.issues import Issue, IssueCode, error, warning

REQUIRED_FIELDS = ("invoice_number", "invoice_date", "supplier_name", "total_amount")
RECOMMENDED_FIELDS = ("currency",)
# Totals are printed to the cent; allow for per-line tax rounding.
TOTAL_TOLERANCE = Decimal("0.02")
LINE_TOLERANCE_PER_ITEM = Decimal("0.01")
MAX_PLAUSIBLE_TAX_RATE = Decimal("0.30")
EARLIEST_PLAUSIBLE_DATE = date(2000, 1, 1)

_LABELS = {
    "invoice_number": "invoice number",
    "invoice_date": "invoice date",
    "due_date": "due date",
    "supplier_name": "supplier name",
    "supplier_address": "supplier address",
    "supplier_tax_id": "supplier tax ID",
    "customer_name": "customer name",
    "customer_address": "customer address",
    "po_number": "PO number",
    "currency": "currency",
    "subtotal": "subtotal",
    "tax_amount": "tax amount",
    "total_amount": "total amount",
}


@dataclass
class StoredInvoice:
    id: UUID
    sequence: int
    method: ExtractionMethod
    values: dict[str, FieldValue]
    line_items: list[LineItem] = field(default_factory=list)
    field_status: dict[str, dict[str, Any]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    page_start: int | None = None
    page_end: int | None = None
    sheet_name: str | None = None
    source_rows: list[int] = field(default_factory=list)
    approved: bool = False  # a reviewer accepted it as it is
    version: object = None  # updated_at when read; the verdict is saved only if unchanged

    def amount(self, name: str) -> Decimal | None:
        value = self.values.get(name)
        return value if isinstance(value, Decimal) else None

    def day(self, name: str) -> date | None:
        value = self.values.get(name)
        return value if isinstance(value, date) else None

    @property
    def location(self) -> str:
        if self.sheet_name:
            rows = f", row {self.source_rows[0]}" if self.source_rows else ""
            return f"sheet {self.sheet_name}{rows}"
        if self.page_start is None:
            return f"invoice {self.sequence}"
        if self.page_end in (None, self.page_start):
            return f"page {self.page_start}"
        return f"pages {self.page_start}-{self.page_end}"


def money(value: Decimal) -> str:
    return f"{value:,.2f}"


def _field_issues(invoice: StoredInvoice) -> list[Issue]:
    issues: list[Issue] = []
    for name, label in _LABELS.items():
        state = invoice.field_status.get(camel(name), {})
        status = state.get("status")
        if status == "ambiguous":
            candidates = state.get("candidates", [])
            issues.append(
                error(
                    IssueCode.AMBIGUOUS_FIELD,
                    f"The {label} can be read more than one way ({' or '.join(candidates)}); "
                    "choose the right one.",
                    camel(name),
                    candidates=candidates,
                )
            )
        elif status == "rejected":
            issues.append(
                warning(
                    IssueCode.UNVERIFIED_VALUE,
                    f"A proposed {label} ({state.get('rejectedValue')!r}) was not found in the "
                    "document and was discarded.",
                    camel(name),
                    rejectedValue=state.get("rejectedValue"),
                )
            )
        if invoice.values.get(name) is None and status != "ambiguous":
            if name in REQUIRED_FIELDS:
                issues.append(
                    error(IssueCode.MISSING_FIELD, f"The {label} is missing.", camel(name))
                )
            elif name in RECOMMENDED_FIELDS:
                issues.append(
                    warning(IssueCode.MISSING_FIELD, f"The {label} is missing.", camel(name))
                )
    return issues


def _arithmetic_issues(invoice: StoredInvoice) -> list[Issue]:
    issues: list[Issue] = []
    subtotal = invoice.amount("subtotal")
    tax = invoice.amount("tax_amount")
    total = invoice.amount("total_amount")

    if (
        subtotal is not None
        and tax is None
        and total is not None
        and abs(total - subtotal) > TOTAL_TOLERANCE
    ):
        issues.append(
            warning(
                IssueCode.TOTAL_MISMATCH,
                f"The total {money(total)} differs from the subtotal {money(subtotal)} by "
                f"{money(total - subtotal)}, and no tax amount was found to explain it.",
                "totalAmount",
                expected=str(subtotal),
                actual=str(total),
                difference=str(total - subtotal),
            )
        )

    signs = {
        name: v > 0
        for name, v in (("subtotal", subtotal), ("tax", tax), ("total", total))
        if v is not None and v != 0
    }
    if len(set(signs.values())) > 1:
        negative = [name for name, positive in signs.items() if not positive]
        issues.append(
            error(
                IssueCode.SIGN_MISMATCH,
                f"The amounts disagree in sign: {', '.join(negative)} negative, the rest "
                "positive. Check whether this is a credit note.",
                "totalAmount",
                negative=negative,
            )
        )

    if subtotal is not None and tax is not None and total is not None:
        expected = subtotal + tax
        if abs(expected - total) > TOTAL_TOLERANCE:
            issues.append(
                error(
                    IssueCode.TOTAL_MISMATCH,
                    f"Subtotal {money(subtotal)} + tax {money(tax)} = {money(expected)}, "
                    f"but the total is {money(total)} (difference {money(total - expected)}).",
                    "totalAmount",
                    expected=str(expected),
                    actual=str(total),
                    difference=str(total - expected),
                )
            )

    if subtotal is not None and tax is not None and subtotal > 0 and tax > 0:
        if tax > subtotal:
            issues.append(
                error(
                    IssueCode.TAX_EXCEEDS_SUBTOTAL,
                    f"Tax {money(tax)} is larger than the subtotal {money(subtotal)}.",
                    "taxAmount",
                )
            )
        elif tax / subtotal > MAX_PLAUSIBLE_TAX_RATE:
            rate = (tax / subtotal * 100).quantize(Decimal("0.1"))
            issues.append(
                warning(
                    IssueCode.UNUSUAL_TAX_RATE,
                    f"Tax is {rate}% of the subtotal, which is unusually high.",
                    "taxAmount",
                    rate=str(rate),
                )
            )

    if total is not None and total < 0:
        issues.append(
            warning(
                IssueCode.NEGATIVE_TOTAL,
                f"The total is negative ({money(total)}); this may be a credit note.",
                "totalAmount",
            )
        )

    issues.extend(_line_item_issues(invoice, subtotal, tax, total))
    return issues


def _line_item_issues(
    invoice: StoredInvoice, subtotal: Decimal | None, tax: Decimal | None, total: Decimal | None
) -> list[Issue]:
    issues: list[Issue] = []
    items = invoice.line_items
    for number, item in enumerate(items, start=1):
        if item.quantity is None or item.unit_price is None or item.amount is None:
            continue
        expected = item.quantity * item.unit_price
        tolerance = max(TOTAL_TOLERANCE, abs(item.amount) * Decimal("0.005"))
        if abs(expected - item.amount) > tolerance:
            issues.append(
                warning(
                    IssueCode.LINE_AMOUNT_MISMATCH,
                    f"Line {number} ({item.description or 'no description'}): "
                    f"{item.quantity} x {money(item.unit_price)} = {money(expected)}, "
                    f"but the line amount is {money(item.amount)}.",
                    "lineItems",
                    line=number,
                    expected=str(expected),
                    actual=str(item.amount),
                )
            )

    amounts = [item.amount for item in items]
    if not items or any(a is None for a in amounts):
        return issues  # an incomplete item list cannot be summed
    line_sum = sum((a for a in amounts if a is not None), Decimal(0))
    tolerance = TOTAL_TOLERANCE + LINE_TOLERANCE_PER_ITEM * len(items)
    if subtotal is not None:
        target, label, strict = subtotal, "subtotal", True
    elif total is not None and not tax:
        # Without a subtotal, lines may legitimately leave out shipping or fees.
        target, label, strict = total, "total", False
    elif total is not None and tax is not None:
        line_sum += tax
        target, label, strict = total, "total", False
    else:
        return issues
    plus_tax = " plus tax" if subtotal is None and tax else ""
    if abs(line_sum - target) > tolerance:
        make = error if strict else warning
        issues.append(
            make(
                IssueCode.LINE_ITEMS_MISMATCH,
                f"The {len(items)} line item(s){plus_tax} add up to {money(line_sum)}, "
                f"but the {label} is {money(target)} (difference {money(target - line_sum)}).",
                "lineItems",
                expected=str(target),
                actual=str(line_sum),
                difference=str(target - line_sum),
            )
        )
    return issues


def _date_issues(invoice: StoredInvoice, today: date) -> list[Issue]:
    issues: list[Issue] = []
    issued = invoice.day("invoice_date")
    due = invoice.day("due_date")
    if issued is not None and due is not None and due < issued:
        issues.append(
            error(
                IssueCode.DUE_BEFORE_INVOICE_DATE,
                f"The due date {due.isoformat()} is before the invoice date {issued.isoformat()}.",
                "dueDate",
            )
        )
    if issued is not None and issued > today + timedelta(days=1):
        issues.append(
            error(
                IssueCode.FUTURE_INVOICE_DATE,
                f"The invoice date {issued.isoformat()} is in the future.",
                "invoiceDate",
            )
        )
    if issued is not None and issued < EARLIEST_PLAUSIBLE_DATE:
        issues.append(
            warning(
                IssueCode.OLD_INVOICE_DATE,
                f"The invoice date {issued.isoformat()} is unusually old.",
                "invoiceDate",
            )
        )
    return issues


def _quality_issues(invoice: StoredInvoice) -> list[Issue]:
    issues: list[Issue] = []
    if invoice.method is ExtractionMethod.RULES:
        issues.append(
            warning(
                IssueCode.EXTRACTED_WITHOUT_MODEL,
                "Extracted with label rules only (no language model was available); "
                "fields without a clear label may be missing.",
            )
        )
    if "text_truncated" in invoice.warnings:
        issues.append(
            warning(
                IssueCode.TEXT_TRUNCATED,
                "The invoice text was too long to read in full; the middle part was skipped.",
            )
        )
    dropped = [w for w in invoice.warnings if w.startswith("line_items_dropped:")]
    if dropped:
        count = int(dropped[0].split(":", 1)[1])
        issues.append(
            warning(
                IssueCode.UNVERIFIED_VALUE,
                f"{count} proposed line item(s) could not be found in the document and were "
                "discarded.",
                "lineItems",
                count=count,
            )
        )
    return issues


def check_invoice(invoice: StoredInvoice, today: date) -> list[Issue]:
    return [
        *_field_issues(invoice),
        *_arithmetic_issues(invoice),
        *_date_issues(invoice, today),
        *_quality_issues(invoice),
    ]
