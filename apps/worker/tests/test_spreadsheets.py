from pathlib import Path

import pytest

from worker.errors import DocumentErrorCode, DocumentProcessingError
from worker.extraction import spreadsheets
from worker.extraction.spreadsheets import XlsReader, XlsxReader, build_table
from worker.extraction.types import PageMethod

from .factories import empty_xlsx, xls_workbook, xlsx_workbook


def test_reads_every_sheet_of_an_xlsx_workbook(tmp_path: Path) -> None:
    reader = XlsxReader(xlsx_workbook(tmp_path / "book.xlsx"))
    pages = list(reader.pages())
    reader.close()

    assert reader.page_count == 3
    assert [p.sheet_name for p in pages] == ["Invoices", "Line items", "Notes"]
    assert all(p.method is PageMethod.SPREADSHEET for p in pages)
    invoices = pages[0].table
    assert invoices is not None
    assert invoices.rows[1] == ["INV-2024-0042", "2024-03-15T00:00:00", "ACME Supplies Ltd", 1200.0]
    assert "INV-2024-0043 | 2024-03-18T00:00:00 | Initech | 85.5" in pages[0].text
    assert pages[2].warnings == ["empty_sheet"]


def test_reads_legacy_xls_with_dates(tmp_path: Path) -> None:
    reader = XlsReader(xls_workbook(tmp_path / "ledger.xls"))
    pages = list(reader.pages())

    assert [p.sheet_name for p in pages] == ["Ledger", "Summary"]
    assert pages[0].table is not None
    assert pages[0].table.rows[1] == ["INV-2024-0042", "2024-03-15T00:00:00", 1200.0]


def test_workbook_without_data_yields_empty_sheets(tmp_path: Path) -> None:
    reader = XlsxReader(empty_xlsx(tmp_path / "empty.xlsx"))
    [page] = list(reader.pages())
    reader.close()
    assert page.text == ""
    assert page.warnings == ["empty_sheet"]


def test_zip_bomb_workbooks_are_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(spreadsheets, "MAX_XLSX_UNCOMPRESSED_BYTES", 1_000)
    with pytest.raises(DocumentProcessingError) as error:
        XlsxReader(xlsx_workbook(tmp_path / "book.xlsx"))
    assert error.value.code is DocumentErrorCode.FILE_TOO_LARGE


def test_workbooks_with_too_many_sheets_are_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(spreadsheets, "MAX_SHEETS", 2)
    with pytest.raises(DocumentProcessingError) as error:
        XlsxReader(xlsx_workbook(tmp_path / "book.xlsx"))
    assert error.value.code is DocumentErrorCode.FILE_TOO_LARGE


def test_nul_characters_are_removed_from_cells_and_sheet_names() -> None:
    page = spreadsheets.sheet_page(1, "Sheet\x001", build_table([["IN\x00V-1", 5]]))
    assert page.sheet_name == "Sheet1"
    assert page.table is not None and page.table.rows == [["INV-1", 5]]


@pytest.mark.parametrize(
    ("reader", "name", "content"),
    [
        (XlsxReader, "bad.xlsx", b"PK\x03\x04" + b"\x00" * 200),
        (XlsxReader, "notbook.xlsx", None),
        (XlsReader, "bad.xls", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 600),
    ],
)
def test_damaged_workbooks_are_reported_as_corrupted(
    tmp_path: Path, reader: type, name: str, content: bytes | None
) -> None:
    path = tmp_path / name
    if content is None:  # a valid zip that is not a workbook
        import zipfile

        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("readme.txt", "hello")
    else:
        path.write_bytes(content)
    with pytest.raises(DocumentProcessingError) as error:
        reader(path)
    assert error.value.code is DocumentErrorCode.CORRUPTED_FILE


def test_build_table_trims_empty_edges() -> None:
    table = build_table([["a", None, None], [None, "b", ""], [None, None, None]])
    assert table.rows == [["a", None], [None, "b"]]


def test_very_large_sheets_are_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(spreadsheets, "MAX_ROWS", 3)
    table = build_table([[i] for i in range(10)])
    assert len(table.rows) == 3
    assert table.truncated
