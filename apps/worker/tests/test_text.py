from worker.extraction.text import clean_text, meaningful_length


def test_normalises_whitespace_and_blank_lines() -> None:
    assert clean_text("  Total:\t 1,200.00  \r\n\r\n\r\n\r\nPaid ") == "Total: 1,200.00\n\nPaid"


def test_removes_nul_characters_postgres_cannot_store() -> None:
    assert clean_text("INV\x00-42") == "INV-42"


def test_meaningful_length_counts_only_letters_and_digits() -> None:
    assert meaningful_length(" - | 12 ab \n") == 4


def test_keeps_wide_gaps_between_layout_columns() -> None:
    assert clean_text("Total:        1,200.00   USD") == "Total:    1,200.00    USD"
