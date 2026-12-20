from worker.invoices.segments import MAX_SEGMENT_CHARS, SourcePage, segment_pages


def _spans(pages: list[SourcePage]) -> list[tuple[int, int, str | None]]:
    return [(s.page_start, s.page_end, s.invoice_number) for s in segment_pages(pages)]


def test_new_invoice_numbers_start_new_segments_and_continuations_join() -> None:
    pages = [
        SourcePage(1, "ACME\nINVOICE NO: A-1\nTotal 10.00"),
        SourcePage(2, "Terms and conditions, page 2 of 2"),
        SourcePage(3, "Globex\nInvoice # B-7"),
        SourcePage(4, "Invoice # B-7 (continued)\nTotal 5.00"),
    ]
    assert _spans(pages) == [(1, 2, "A-1"), (3, 4, "B-7")]


def test_documents_without_numbers_are_one_segment() -> None:
    pages = [SourcePage(1, "Receipt\nCoffee 3.50"), SourcePage(2, "Total 3.50")]
    assert _spans(pages) == [(1, 2, None)]


def test_sheets_never_share_a_segment() -> None:
    pages = [SourcePage(1, "a 1", sheet_name="One"), SourcePage(2, "b 2", sheet_name="Two")]
    assert len(_spans(pages)) == 2


def test_blank_pages_are_skipped() -> None:
    assert _spans([SourcePage(1, "  "), SourcePage(2, "Invoice No 12345")]) == [(2, 2, "12345")]


def test_long_segments_keep_the_start_and_the_end() -> None:
    body = "Invoice No 1001\n" + "line item\n" * 3000 + "Grand Total 999.00"
    [segment] = segment_pages([SourcePage(1, body)])
    text = segment.text
    assert len(text) <= MAX_SEGMENT_CHARS
    assert text.startswith("Invoice No 1001")
    assert text.endswith("Grand Total 999.00")
    assert segment.truncated
