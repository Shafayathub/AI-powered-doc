from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from worker.invoices.schema import ExtractionMethod
from worker.validation.checks import StoredInvoice
from worker.validation.issues import IssueCode
from worker.validation.keys import duplicate_key, supplier_key
from worker.validation.validator import (
    COMPLETED,
    NEEDS_REVIEW,
    DocumentValidator,
    EarlierInvoice,
    InvoiceRef,
)

from .fakes import FakeValidationRepository

TODAY = date(2024, 6, 1)


def inv(sequence: int = 1, **values: Any) -> StoredInvoice:
    base: dict[str, Any] = {
        "invoice_number": f"INV-{sequence}",
        "invoice_date": date(2024, 5, 1),
        "supplier_name": "ACME Ltd",
        "currency": "EUR",
        "total_amount": Decimal("100.00"),
    }
    return StoredInvoice(
        uuid4(), sequence, ExtractionMethod.LLM, {**base, **values}, page_start=sequence
    )


def earlier(
    number: str | None = "INV-1",
    supplier: str = "Acme Limited",
    total: str = "100.00",
    day: date = date(2024, 5, 1),
) -> EarlierInvoice:
    return EarlierInvoice(
        ref=InvoiceRef(uuid4(), uuid4(), "march.pdf", 3),
        duplicate_key=duplicate_key(supplier, number),
        supplier_key=supplier_key(supplier),
        invoice_number=number,
        total_amount=Decimal(total),
        invoice_date=day,
    )


async def validate(repo: FakeValidationRepository):  # type: ignore[no-untyped-def]
    summary = await DocumentValidator(repo, today=TODAY).run(uuid4())
    assert repo.results is not None and repo.document_issues is not None
    issues = {r.invoice_id: [i.code for i in r.issues] for r in repo.results}
    return summary, issues


async def test_clean_invoices_complete_without_review() -> None:
    repo = FakeValidationRepository([inv(1), inv(2)])
    summary, issues = await validate(repo)
    assert summary.status == COMPLETED
    assert (
        summary.message == "passed: 2 invoice(s) checked, 0 need review (0 error(s), 0 warning(s))"
    )
    assert all(codes == [] for codes in issues.values())
    assert repo.results is not None
    assert [r.duplicate_key for r in repo.results] == ["acme|INV1", "acme|INV2"]
    assert repo.duplicate_queries == [["acme|INV1", "acme|INV2"]]
    assert [len(q) for q in repo.lookalike_queries] == [1]  # same supplier, date and total


async def test_an_error_on_any_invoice_sends_the_document_to_review() -> None:
    bad = inv(2, total_amount=None)
    repo = FakeValidationRepository([inv(1), bad])
    summary, issues = await validate(repo)
    assert summary.status == NEEDS_REVIEW and summary.needs_review == 1
    assert issues[bad.id] == [IssueCode.MISSING_FIELD]
    assert repo.results is not None and [r.needs_review for r in repo.results] == [False, True]


async def test_warnings_alone_do_not_require_review() -> None:
    summary, _ = await validate(FakeValidationRepository([inv(1, currency=None)]))
    assert summary.status == COMPLETED and summary.warnings == 1


async def test_the_same_invoice_twice_in_one_document_flags_the_second() -> None:
    first, again = inv(1), inv(2, invoice_number="inv 1", supplier_name="ACME Limited")
    summary, issues = await validate(FakeValidationRepository([first, again]))
    assert issues[first.id] == []
    assert issues[again.id] == [IssueCode.DUPLICATE_IN_DOCUMENT]
    assert summary.status == NEEDS_REVIEW


async def test_an_invoice_received_before_is_a_duplicate() -> None:
    current = inv(1)
    repo = FakeValidationRepository([current], earlier=[earlier()])
    summary, issues = await validate(repo)
    assert issues[current.id] == [IssueCode.DUPLICATE_INVOICE]
    assert repo.results is not None
    issue = repo.results[0].issues[0]
    assert issue.details["duplicates"][0]["documentName"] == "march.pdf"
    assert "march.pdf" in issue.message
    assert summary.status == NEEDS_REVIEW


async def test_same_supplier_date_and_total_without_a_number_is_a_possible_duplicate() -> None:
    current = inv(1, invoice_number=None)
    repo = FakeValidationRepository([current], earlier=[earlier()])
    _, issues = await validate(repo)
    assert IssueCode.POSSIBLE_DUPLICATE in issues[current.id]


async def test_different_invoice_numbers_are_different_invoices_even_with_equal_totals() -> None:
    current = inv(2)
    _, issues = await validate(FakeValidationRepository([current], earlier=[earlier("INV-1")]))
    assert issues[current.id] == []


async def test_document_level_issues() -> None:
    ref = InvoiceRef(UUID(int=1), UUID(int=1), "first-upload.pdf", 0)
    repo = FakeValidationRepository(
        [],
        extraction_warnings=[
            "possible_invoice_skipped:pages_2-2",
            "not_an_invoice:pages_1-1",
            "no_invoice_found",
            "llm_unavailable",
            "sheet_truncated:Data",
        ],
        earlier_file=ref,
    )
    summary, _ = await validate(repo)
    assert repo.document_issues is not None
    assert [(i.code, i.severity.value) for i in repo.document_issues][:2] == [
        (IssueCode.NO_INVOICE_FOUND, "error"),
        (IssueCode.MODEL_UNAVAILABLE, "warning"),
    ]
    skipped = [i for i in repo.document_issues if i.code is IssueCode.PAGES_SKIPPED]
    assert [(i.severity.value, i.details) for i in skipped] == [
        ("error", {"pages": ["2-2"]}),
        ("warning", {"pages": ["1-1"]}),
    ]
    assert [i.code for i in repo.document_issues] == [
        IssueCode.NO_INVOICE_FOUND,
        IssueCode.MODEL_UNAVAILABLE,
        IssueCode.PAGES_SKIPPED,
        IssueCode.PAGES_SKIPPED,
        IssueCode.SHEET_TRUNCATED,
        IssueCode.DUPLICATE_FILE,
    ]
    assert summary.status == NEEDS_REVIEW  # no invoice found is an error
    assert repo.duplicate_queries == repo.lookalike_queries == []  # nothing to compare


async def test_a_skipped_page_that_looks_like_an_invoice_sends_the_document_to_review() -> None:
    repo = FakeValidationRepository(
        [inv(1)], extraction_warnings=["possible_invoice_skipped:pages_3-3"]
    )
    summary, _ = await validate(repo)
    assert summary.status == NEEDS_REVIEW


async def test_a_lookalike_in_a_different_currency_is_not_a_possible_duplicate() -> None:
    current = inv(1, invoice_number=None, currency="USD")
    match = earlier()
    match = EarlierInvoice(
        match.ref,
        match.duplicate_key,
        match.supplier_key,
        None,
        match.total_amount,
        match.invoice_date,
        "EUR",
    )
    _, issues = await validate(FakeValidationRepository([current], earlier=[match]))
    assert IssueCode.POSSIBLE_DUPLICATE not in issues[current.id]


async def test_lookalikes_within_one_document_are_flagged() -> None:
    first, second = inv(1), inv(2, invoice_number=None)
    _, issues = await validate(FakeValidationRepository([first, second]))
    assert issues[first.id] == []
    assert IssueCode.POSSIBLE_DUPLICATE in issues[second.id]


async def test_an_earlier_invoice_found_by_both_lookups_is_reported_once() -> None:
    current = inv(1)
    _, _ = await validate(repo := FakeValidationRepository([current], earlier=[earlier()]))
    assert repo.results is not None
    [issue] = repo.results[0].issues
    assert len(issue.details["duplicates"]) == 1


async def test_an_approved_invoice_keeps_its_issues_but_needs_no_review() -> None:
    approved = inv(1, total_amount=None)
    approved.approved = True
    repo = FakeValidationRepository([approved])
    summary, issues = await validate(repo)
    assert issues[approved.id] == [IssueCode.MISSING_FIELD]  # still shown
    assert repo.results is not None and repo.results[0].needs_review is False
    assert summary.status == COMPLETED


async def test_an_approved_document_accepts_its_document_level_errors() -> None:
    repo = FakeValidationRepository([], extraction_warnings=["no_invoice_found"])
    repo.document_approved = True
    summary, _ = await validate(repo)
    assert summary.status == COMPLETED


async def test_a_first_run_saves_during_processing_and_a_revalidation_sets_the_status() -> None:
    repo = FakeValidationRepository([inv(1)])
    await DocumentValidator(repo, today=TODAY).run(uuid4())
    await DocumentValidator(repo, today=TODAY).run(uuid4(), revalidation=True)
    first, second = repo.guards
    assert (first.statuses, first.final_status) == (("PROCESSING",), None)
    assert (second.statuses, second.final_status) == (("COMPLETED", "NEEDS_REVIEW"), "COMPLETED")
