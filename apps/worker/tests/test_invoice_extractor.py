from decimal import Decimal
from typing import Any
from uuid import uuid4

import httpx

from worker.invoices.extractor import InvoiceExtractor
from worker.invoices.schema import ExtractionMethod, FieldSource, FieldStatus, InvoiceRecord
from worker.invoices.segments import SourcePage
from worker.llm.client import LlmClient

from .factories import INVOICE_LINES
from .fakes import FakeInvoiceRepository
from .llm_fakes import FakeEndpoint, MemoryCache, chat_response, make_client

INVOICE_TEXT = "\n".join(INVOICE_LINES)
EMPTY_FIELDS = {
    "invoice_number": None,
    "invoice_date": None,
    "due_date": None,
    "supplier_name": None,
    "supplier_address": None,
    "supplier_tax_id": None,
    "customer_name": None,
    "customer_address": None,
    "po_number": None,
    "currency": None,
    "subtotal": None,
    "tax_amount": None,
    "total_amount": None,
    "line_items": [],
}


def answer(document_id: str, is_invoice: bool = True, **fields: Any) -> dict[str, Any]:
    return {"document_id": document_id, "is_invoice": is_invoice, **EMPTY_FIELDS, **fields}


def batch(*invoices: dict[str, Any]) -> httpx.Response:
    return chat_response({"invoices": list(invoices)})


async def _run(
    pages: list[SourcePage], llm: LlmClient | None, max_calls: int = 50
) -> tuple[list[InvoiceRecord], Any]:
    repository = FakeInvoiceRepository(pages)
    summary = await InvoiceExtractor(repository, llm, max_calls).run(uuid4())
    assert repository.saved is not None
    summary.touches = repository.touches
    return repository.saved, summary


async def test_model_values_are_verified_and_wrong_ones_replaced_from_rules() -> None:
    endpoint = FakeEndpoint()
    endpoint.queue(
        "alpha",
        batch(
            answer(
                "D1",
                invoice_number="INV-2024-0042",
                supplier_name="ACME Supplies Ltd",
                total_amount=1250.0,  # not in the document
                due_date="2024-04-15",  # not in the document
            )
        ),
    )
    [invoice], summary = await _run([SourcePage(1, INVOICE_TEXT)], make_client(endpoint))

    assert invoice.method is ExtractionMethod.LLM
    assert invoice.model == "alpha/alpha-model"
    fields = invoice.fields
    assert fields.values["supplier_name"] == "ACME Supplies Ltd"
    assert fields.status["due_date"].status is FieldStatus.REJECTED
    # The invented total is discarded; the printed one is recovered by the rules.
    assert fields.values["total_amount"] == Decimal("1200.00")
    assert fields.status["total_amount"].source is FieldSource.RULES
    assert summary.rejected_values == 2
    assert summary.llm_calls == 1


async def test_rules_take_over_when_no_model_is_configured() -> None:
    [invoice], summary = await _run([SourcePage(1, INVOICE_TEXT)], llm=None)
    assert invoice.method is ExtractionMethod.RULES
    assert invoice.model is None
    assert invoice.fields.values["invoice_number"] == "INV-2024-0042"
    assert "llm_not_configured" in summary.warnings


async def test_rules_take_over_when_every_provider_fails() -> None:
    endpoint = FakeEndpoint()  # nothing queued: every call returns HTTP 500
    [invoice], summary = await _run([SourcePage(1, INVOICE_TEXT)], make_client(endpoint))
    assert invoice.method is ExtractionMethod.RULES
    assert "llm_unavailable" in summary.warnings


async def test_spreadsheets_with_known_headers_need_no_model() -> None:
    endpoint = FakeEndpoint()
    rows: list[list[object]] = [
        ["Invoice No", "Supplier", "Total"],
        ["A-1", "ACME", 10],
        ["B-2", "Initech", 20],
    ]
    invoices, summary = await _run(
        [SourcePage(1, "Invoice No | Supplier | Total", "Sheet1", rows)], make_client(endpoint)
    )
    assert [i.method for i in invoices] == [ExtractionMethod.TABLE] * 2
    assert [i.sequence for i in invoices] == [1, 2]
    assert endpoint.requests == []
    assert summary.methods == {"TABLE": 2}


async def test_several_invoices_share_one_model_call() -> None:
    endpoint = FakeEndpoint()
    endpoint.queue(
        "alpha",
        batch(
            answer("D2", invoice_number="B-7", total_amount=5.0),
            answer("D1", invoice_number="A-1", total_amount=10.0),
        ),
    )
    pages = [
        SourcePage(1, "ACME\nInvoice No A-1\nTotal 10.00"),
        SourcePage(2, "Globex\nInvoice No B-7\nTotal 5.00"),
    ]
    invoices, summary = await _run(pages, make_client(endpoint))
    assert [i.fields.values["invoice_number"] for i in invoices] == ["A-1", "B-7"]
    assert [i.page_start for i in invoices] == [1, 2]
    assert summary.llm_calls == 1
    assert len(endpoint.requests) == 1


async def test_values_from_one_invoice_cannot_leak_into_another() -> None:
    endpoint = FakeEndpoint()
    endpoint.queue(
        "alpha",
        batch(answer("D1", invoice_number="B-7"), answer("D2", invoice_number="B-7")),
    )
    pages = [SourcePage(1, "Invoice No A-1"), SourcePage(2, "Invoice No B-7")]
    invoices, _ = await _run(pages, make_client(endpoint))
    first = invoices[0].fields
    assert first.status["invoice_number"].status in (FieldStatus.EXTRACTED,)
    assert first.values["invoice_number"] == "A-1"  # the model's B-7 is rejected, rules recover A-1


async def test_a_missing_answer_falls_back_to_rules_for_that_invoice() -> None:
    endpoint = FakeEndpoint()
    endpoint.queue("alpha", batch(answer("D1", invoice_number="A-1")))
    pages = [SourcePage(1, "Invoice No A-1"), SourcePage(2, "Invoice No B-7\nTotal 5.00")]
    invoices, summary = await _run(pages, make_client(endpoint))
    assert [i.method for i in invoices] == [ExtractionMethod.LLM, ExtractionMethod.RULES]
    assert "llm_missing_result" in summary.warnings


async def test_pages_that_are_not_invoices_are_skipped() -> None:
    endpoint = FakeEndpoint()
    endpoint.queue("alpha", batch(answer("D1", is_invoice=False)))
    invoices, summary = await _run(
        [SourcePage(1, "Dear customer, our office moves in May.")], make_client(endpoint)
    )
    assert invoices == []
    assert summary.warnings == ["not_an_invoice:pages_1-1", "no_invoice_found"]


async def test_a_skipped_page_that_still_looks_like_an_invoice_is_marked_for_review() -> None:
    endpoint = FakeEndpoint()
    endpoint.queue("alpha", batch(answer("D1", is_invoice=False)))
    _, summary = await _run(
        [SourcePage(1, "BILL TO Hooli ... Amount due 4?.00 (smudged)")], make_client(endpoint)
    )
    assert "possible_invoice_skipped:pages_1-1" in summary.warnings


async def test_the_per_document_model_budget_is_respected() -> None:
    endpoint = FakeEndpoint()
    endpoint.queue(
        "alpha", batch(*(answer(f"D{i}", invoice_number=f"N-{i:03d}") for i in range(1, 9)))
    )
    pages = [SourcePage(i, f"Invoice No N-{i:03d}\nTotal {i}.00") for i in range(1, 11)]
    invoices, summary = await _run(pages, make_client(endpoint), max_calls=1)
    assert len(invoices) == 10
    assert [i.method for i in invoices].count(ExtractionMethod.RULES) == 2
    assert "llm_budget_exhausted" in summary.warnings


async def test_reprocessing_reuses_cached_answers() -> None:
    endpoint = FakeEndpoint()
    endpoint.queue("alpha", batch(answer("D1", invoice_number="INV-2024-0042")))
    cache = MemoryCache()
    pages = [SourcePage(1, INVOICE_TEXT)]
    await _run(pages, make_client(endpoint, cache=cache))
    _, summary = await _run(pages, make_client(endpoint, cache=cache))
    assert summary.cached_calls == 1 and summary.llm_calls == 0
    assert len(endpoint.requests) == 1


async def test_a_line_items_sheet_is_attached_to_its_invoices() -> None:
    invoices_sheet: list[list[object]] = [
        ["invoice_number", "supplier", "total"],
        ["INV-1", "ACME", 1000],
        ["INV-2", "Initech", 5],
    ]
    lines_sheet: list[list[object]] = [
        ["invoice_number", "description", "qty", "unit_price"],
        ["INV-1", "Widgets", 10, 100],
        ["INV-9", "Orphan", 1, 1],
    ]
    invoices, _ = await _run(
        [
            SourcePage(1, "invoices", "Invoices", invoices_sheet),
            SourcePage(2, "lines", "Line items", lines_sheet),
        ],
        llm=None,
    )
    numbers = [i.fields.values["invoice_number"] for i in invoices]
    assert numbers == ["INV-1", "INV-2", "INV-9"]  # an unmatched line stays visible
    assert [item.description for item in invoices[0].fields.line_items] == ["Widgets"]
    assert "line_items_from_sheet:Line items" in invoices[0].fields.warnings


async def test_progress_is_signalled_after_every_model_batch() -> None:
    _, summary = await _run(
        [SourcePage(i, f"Invoice No N-{i:03d}") for i in range(1, 10)], llm=None
    )
    assert summary.touches == 2  # 9 segments: a batch of 8, then 1


async def test_an_invoice_the_model_left_empty_is_not_stored() -> None:
    endpoint = FakeEndpoint()
    endpoint.queue("alpha", batch(answer("D1")))
    invoices, summary = await _run(
        [SourcePage(1, "Terms and conditions apply.")], make_client(endpoint)
    )
    assert invoices == []
    assert "possible_invoice_skipped:pages_1-1" in summary.warnings  # the model called it one


async def test_truncation_is_reported_for_the_document() -> None:
    long_page = SourcePage(1, "Invoice No 77\n" + "item line\n" * 3000 + "Total 9.00")
    sheet = SourcePage(
        2, "x", "Big", [["Invoice No", "Total"], ["A", 1]], ("truncated_to_5000_rows",)
    )
    _, summary = await _run([long_page, sheet], llm=None)
    assert "text_truncated:pages_1-1" in summary.warnings
    assert "sheet_truncated:Big" in summary.warnings
