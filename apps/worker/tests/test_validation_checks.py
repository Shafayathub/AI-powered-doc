from datetime import date
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest

from worker.invoices.schema import ExtractionMethod, LineItem, camel
from worker.validation.checks import StoredInvoice, check_invoice
from worker.validation.issues import IssueCode, Severity

TODAY = date(2024, 6, 1)
COMPLETE = {
    "invoice_number": "INV-1",
    "invoice_date": date(2024, 5, 1),
    "supplier_name": "ACME Ltd",
    "currency": "EUR",
}


def invoice(
    method: ExtractionMethod = ExtractionMethod.LLM,
    lines: list[LineItem] | None = None,
    status: dict[str, dict[str, Any]] | None = None,
    warnings: list[str] | None = None,
    **values: Any,
) -> StoredInvoice:
    merged: dict[str, Any] = {**COMPLETE, "total_amount": Decimal("120.00"), **values}
    return StoredInvoice(
        id=uuid4(),
        sequence=1,
        method=method,
        values={
            k: (Decimal(v) if isinstance(v, str) and k.endswith(("amount", "subtotal")) else v)
            for k, v in merged.items()
        },
        line_items=lines or [],
        field_status=status or {},
        warnings=warnings or [],
        page_start=1,
    )


def line(amount: str, quantity: str | None = None, price: str | None = None) -> LineItem:
    return LineItem(
        "Item",
        Decimal(quantity) if quantity else None,
        Decimal(price) if price else None,
        Decimal(amount),
    )


def codes(inv: StoredInvoice) -> dict[IssueCode, Severity]:
    return {issue.code: issue.severity for issue in check_invoice(inv, TODAY)}


def test_a_complete_consistent_invoice_has_no_issues() -> None:
    inv = invoice(
        subtotal="100.00",
        tax_amount="20.00",
        lines=[line("60.00", "2", "30.00"), line("40.00", "1", "40.00")],
    )
    assert check_invoice(inv, TODAY) == []


@pytest.mark.parametrize(
    "name", ["invoice_number", "invoice_date", "supplier_name", "total_amount"]
)
def test_each_required_field_is_an_error_when_missing(name: str) -> None:
    issues = check_invoice(invoice(**{name: None}), TODAY)
    assert [(i.code, i.severity, i.field) for i in issues] == [
        (IssueCode.MISSING_FIELD, Severity.ERROR, camel(name))
    ]


def test_a_missing_currency_is_only_a_warning() -> None:
    assert codes(invoice(currency=None)) == {IssueCode.MISSING_FIELD: Severity.WARNING}


def test_an_ambiguous_field_is_an_error_that_lists_the_candidates() -> None:
    status = {"invoiceDate": {"status": "ambiguous", "candidates": ["2024-04-03", "2024-03-04"]}}
    issues = check_invoice(invoice(invoice_date=None, status=status), TODAY)
    assert len(issues) == 1  # not also reported as missing
    assert issues[0].code is IssueCode.AMBIGUOUS_FIELD and issues[0].is_error
    assert issues[0].details == {"candidates": ["2024-04-03", "2024-03-04"]}
    assert "2024-04-03 or 2024-03-04" in issues[0].message


def test_a_discarded_value_is_reported_alongside_the_missing_field() -> None:
    status = {"totalAmount": {"status": "rejected", "rejectedValue": "99999"}}
    assert codes(invoice(total_amount=None, status=status)) == {
        IssueCode.UNVERIFIED_VALUE: Severity.WARNING,
        IssueCode.MISSING_FIELD: Severity.ERROR,
    }


def test_subtotal_plus_tax_must_equal_the_total() -> None:
    issues = check_invoice(
        invoice(subtotal="100.00", tax_amount="20.00", total_amount="125.00"), TODAY
    )
    assert [i.code for i in issues] == [IssueCode.TOTAL_MISMATCH]
    assert issues[0].details == {"expected": "120.00", "actual": "125.00", "difference": "5.00"}


def test_a_cent_of_rounding_is_tolerated() -> None:
    assert codes(invoice(subtotal="100.00", tax_amount="19.99", total_amount="120.00")) == {}


def test_tax_larger_than_the_subtotal_is_an_error() -> None:
    found = codes(invoice(subtotal="10.00", tax_amount="20.00", total_amount="30.00"))
    assert found == {IssueCode.TAX_EXCEEDS_SUBTOTAL: Severity.ERROR}


def test_an_unusually_high_tax_rate_is_a_warning() -> None:
    found = codes(invoice(subtotal="100.00", tax_amount="45.00", total_amount="145.00"))
    assert found == {IssueCode.UNUSUAL_TAX_RATE: Severity.WARNING}


def test_line_items_must_add_up_to_the_subtotal() -> None:
    inv = invoice(subtotal="100.00", tax_amount="20.00", lines=[line("60.00"), line("30.00")])
    issues = check_invoice(inv, TODAY)
    assert [(i.code, i.severity) for i in issues] == [
        (IssueCode.LINE_ITEMS_MISMATCH, Severity.ERROR)
    ]
    assert issues[0].details["difference"] == "10.00"


def test_without_a_subtotal_lines_are_compared_to_the_total_leniently() -> None:
    inv = invoice(total_amount="105.00", lines=[line("100.00")])  # e.g. unlisted shipping
    assert codes(inv) == {IssueCode.LINE_ITEMS_MISMATCH: Severity.WARNING}


def test_lines_with_a_missing_amount_are_not_summed() -> None:
    lines = [line("60.00"), LineItem("Other", None, None, None)]
    assert codes(invoice(subtotal="100.00", tax_amount="20.00", lines=lines)) == {}


def test_quantity_times_price_must_match_the_line_amount() -> None:
    inv = invoice(subtotal="70.00", tax_amount="50.00", lines=[line("70.00", "2", "30.00")])
    issues = [i for i in check_invoice(inv, TODAY) if i.code is IssueCode.LINE_AMOUNT_MISMATCH]
    assert len(issues) == 1 and issues[0].details["line"] == 1


def test_a_negative_total_is_flagged_as_a_possible_credit_note() -> None:
    assert codes(invoice(total_amount="-50.00")) == {IssueCode.NEGATIVE_TOTAL: Severity.WARNING}


def test_date_checks() -> None:
    assert codes(invoice(due_date=date(2024, 4, 1))) == {
        IssueCode.DUE_BEFORE_INVOICE_DATE: Severity.ERROR
    }
    assert codes(invoice(invoice_date=date(2024, 7, 1))) == {
        IssueCode.FUTURE_INVOICE_DATE: Severity.ERROR
    }
    assert codes(invoice(invoice_date=date(1999, 1, 1))) == {
        IssueCode.OLD_INVOICE_DATE: Severity.WARNING
    }


def test_extraction_quality_is_reported_as_warnings() -> None:
    inv = invoice(ExtractionMethod.RULES, warnings=["text_truncated", "line_items_dropped:2"])
    found = check_invoice(inv, TODAY)
    assert [(i.code, i.severity) for i in found] == [
        (IssueCode.EXTRACTED_WITHOUT_MODEL, Severity.WARNING),
        (IssueCode.TEXT_TRUNCATED, Severity.WARNING),
        (IssueCode.UNVERIFIED_VALUE, Severity.WARNING),
    ]
    assert found[2].details == {"count": 2}


def test_issue_json_matches_the_shared_contract() -> None:
    issue = check_invoice(invoice(supplier_name=None), TODAY)[0]
    assert issue.to_json() == {
        "code": "missing_field",
        "severity": "error",
        "field": "supplierName",
        "message": "The supplier name is missing.",
        "details": {},
    }


def test_a_total_far_from_the_subtotal_without_any_tax_is_a_warning() -> None:
    issues = check_invoice(invoice(subtotal="100.00", total_amount="500.00"), TODAY)
    assert [(i.code, i.severity) for i in issues] == [(IssueCode.TOTAL_MISMATCH, Severity.WARNING)]
    assert "no tax amount" in issues[0].message
    assert codes(invoice(subtotal="120.00", total_amount="120.00")) == {}


def test_amounts_with_opposite_signs_are_an_error() -> None:
    found = codes(invoice(subtotal="100.00", tax_amount="-20.00", total_amount="80.00"))
    assert found[IssueCode.SIGN_MISMATCH] is Severity.ERROR


def test_a_credit_note_with_consistent_signs_is_only_a_warning() -> None:
    found = codes(invoice(subtotal="-100.00", tax_amount="-20.00", total_amount="-120.00"))
    assert found == {IssueCode.NEGATIVE_TOTAL: Severity.WARNING}


def test_without_a_subtotal_lines_plus_tax_are_compared_to_the_total() -> None:
    ok = invoice(tax_amount="20.00", total_amount="120.00", lines=[line("100.00")])
    assert codes(ok) == {}
    off = invoice(tax_amount="20.00", total_amount="150.00", lines=[line("100.00")])
    [issue] = check_invoice(off, TODAY)
    assert (issue.code, issue.severity) == (IssueCode.LINE_ITEMS_MISMATCH, Severity.WARNING)
    assert "plus tax add up to 120.00, but the total is 150.00" in issue.message
