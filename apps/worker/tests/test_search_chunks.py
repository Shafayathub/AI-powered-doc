from uuid import uuid4

import pytest

from worker.search import chunks as chunks_module
from worker.search.chunks import (
    OVERLAP_WORDS,
    WINDOW_WORDS,
    ChunkKind,
    IndexedInvoice,
    IndexedPage,
    invoice_chunks,
    invoice_meaning,
    invoice_summary,
    page_chunks,
    page_windows,
)


def _words(n: int) -> str:
    return " ".join(f"w{i}" for i in range(n))


def test_blank_pages_produce_no_windows() -> None:
    assert page_windows("") == []
    assert page_windows("  \n\t ") == []


def test_short_page_is_one_window_with_whitespace_collapsed() -> None:
    assert page_windows("Invoice\n\n  INV-1   total 10") == ["Invoice INV-1 total 10"]


def test_long_pages_slide_with_overlap_and_keep_the_last_word() -> None:
    windows = page_windows(_words(200))
    step = WINDOW_WORDS - OVERLAP_WORDS
    assert [w.split()[0] for w in windows] == [f"w{start}" for start in range(0, 200, step)][:3]
    assert all(len(w.split()) <= WINDOW_WORDS for w in windows)
    assert windows[-1].split()[-1] == "w199"
    # Consecutive windows share OVERLAP_WORDS words, so a phrase on the seam is still found.
    assert windows[0].split()[-OVERLAP_WORDS:] == windows[1].split()[:OVERLAP_WORDS]


def test_window_boundary_does_not_emit_a_redundant_tail() -> None:
    assert len(page_windows(_words(WINDOW_WORDS))) == 1


def test_page_chunks_number_consecutively_and_remember_their_page() -> None:
    chunks = page_chunks([IndexedPage(1, _words(100)), IndexedPage(2, ""), IndexedPage(3, "x")])
    assert [(c.kind, c.chunk_index, c.page_number) for c in chunks] == [
        (ChunkKind.PAGE, 0, 1),
        (ChunkKind.PAGE, 1, 1),
        (ChunkKind.PAGE, 2, 3),
    ]


def test_page_chunks_are_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chunks_module, "MAX_CHUNKS_PER_DOCUMENT", 3)
    assert len(page_chunks([IndexedPage(n, "a b c") for n in range(1, 10)])) == 3


def test_invoice_summary_states_every_known_fact() -> None:
    from datetime import date
    from decimal import Decimal

    invoice = IndexedInvoice(
        id=uuid4(),
        version=1,
        values={
            "invoice_number": "INV-0042",
            "supplier_name": "Müller Bürobedarf GmbH",
            "customer_name": "Globex",
            "invoice_date": date(2024, 4, 3),
            "due_date": date(2024, 5, 3),
            "total_amount": Decimal("201.11"),
            "tax_amount": Decimal("32.11"),
            "currency": "EUR",
            "po_number": "PO-7",
            "supplier_tax_id": "DE123456789",
            "supplier_address": "Hauptstr. 1, Berlin",
        },
        line_item_descriptions=("Kopierpapier A4", "Toner"),
    )
    assert invoice_summary(invoice) == (
        "Invoice INV-0042 from Müller Bürobedarf GmbH to Globex. Dated 2024-04-03, due "
        "2024-05-03. Total 201.11 EUR, Tax 32.11 EUR. Purchase order PO-7. Supplier tax ID "
        "DE123456789. Supplier address: Hauptstr. 1, Berlin. Items: Kopierpapier A4; Toner."
    )


def test_invoice_summary_skips_missing_values_and_truncates_items(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(chunks_module, "MAX_LINE_ITEMS_IN_SUMMARY", 2)
    invoice = IndexedInvoice(
        uuid4(), 1, {"invoice_number": " ", "total_amount": None}, ("a", " ", "b", "c", "d")
    )
    assert invoice_summary(invoice) == "Invoice. Items: a; b; and 2 more."


def test_invoice_chunks_point_at_their_invoice() -> None:
    first, second = (IndexedInvoice(uuid4(), 1, {"invoice_number": n}) for n in ("A", "B"))
    chunks = invoice_chunks([first, second])
    assert [(c.kind, c.chunk_index, c.invoice_id, c.page_number) for c in chunks] == [
        (ChunkKind.INVOICE, 0, first.id, None),
        (ChunkKind.INVOICE, 1, second.id, None),
    ]


def test_amounts_drop_the_column_padding() -> None:
    from decimal import Decimal

    invoice = IndexedInvoice(
        uuid4(), 1, {"total_amount": Decimal("5000.0000"), "tax_amount": Decimal("32.1100")}
    )
    assert invoice_summary(invoice) == "Invoice. Total 5000, Tax 32.11."


def test_invoices_are_embedded_by_who_sold_what() -> None:
    full = IndexedInvoice(
        uuid4(),
        1,
        {"supplier_name": "Müller Bürobedarf GmbH", "invoice_number": "RE-1", "total_amount": 1},
        ("Kopierpapier A4", "Toner"),
    )
    [chunk] = invoice_chunks([full])
    assert chunk.embedding_text == "Müller Bürobedarf GmbH: Kopierpapier A4, Toner"
    assert chunk.text.startswith("Invoice RE-1 from Müller")  # keyword text keeps every fact

    assert invoice_meaning(IndexedInvoice(uuid4(), 1, {"supplier_name": "Acme"})) == "Acme"
    assert invoice_meaning(IndexedInvoice(uuid4(), 1, {}, ("Toner",))) == "Toner"
    bare = IndexedInvoice(uuid4(), 1, {"invoice_number": "X-1"})
    assert invoice_meaning(bare) is None
    assert invoice_chunks([bare])[0].embedding_text == "Invoice X-1."
