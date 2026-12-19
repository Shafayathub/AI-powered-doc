from pathlib import Path

import pytest

from worker.errors import DocumentErrorCode, DocumentProcessingError
from worker.extraction.csv_files import CsvReader

from .factories import write_csv


def _rows(path: Path) -> list[list[object]]:
    [page] = list(CsvReader(path).pages())
    assert page.table is not None
    return page.table.rows


def test_detects_semicolons_and_legacy_encoding(tmp_path: Path) -> None:
    text = "Lieferant;Betrag\nMüller GmbH;1.200,00\nSchäfer AG;85,50\n"
    path = write_csv(tmp_path / "de.csv", text, encoding="cp1252")
    assert _rows(path) == [
        ["Lieferant", "Betrag"],
        ["Müller GmbH", "1.200,00"],
        ["Schäfer AG", "85,50"],
    ]


def test_strips_utf8_bom(tmp_path: Path) -> None:
    path = write_csv(tmp_path / "bom.csv", "\ufeffinvoice,total\nINV-1,10\n", encoding="utf-8")
    assert _rows(path)[0] == ["invoice", "total"]


def test_tolerates_ragged_rows_and_quoted_commas(tmp_path: Path) -> None:
    text = 'invoice,supplier\nINV-1,"ACME, Ltd"\nINV-2,Initech,late\n'
    assert _rows(write_csv(tmp_path / "ragged.csv", text)) == [
        ["invoice", "supplier", None],
        ["INV-1", "ACME, Ltd", None],
        ["INV-2", "Initech", "late"],
    ]


def test_single_column_csv(tmp_path: Path) -> None:
    assert _rows(write_csv(tmp_path / "one.csv", "invoice\nINV-1\nINV-2\n")) == [
        ["invoice"],
        ["INV-1"],
        ["INV-2"],
    ]


@pytest.mark.parametrize("text", ["", "\n\n  \n"])
def test_empty_csv_is_reported(tmp_path: Path, text: str) -> None:
    with pytest.raises(DocumentProcessingError) as error:
        CsvReader(write_csv(tmp_path / "empty.csv", text))
    assert error.value.code is DocumentErrorCode.EMPTY_DOCUMENT


def test_bom_with_invalid_utf8_is_read_with_replacements(tmp_path: Path) -> None:
    path = tmp_path / "broken.csv"
    path.write_bytes(b"\xef\xbb\xbfinvoice,total\nINV-\xff1,10\n")
    assert _rows(path) == [["invoice", "total"], ["INV-\ufffd1", "10"]]


def test_nul_bytes_after_the_sniffed_sample_are_removed(tmp_path: Path) -> None:
    text = "invoice,total\n" + "INV-1,10\n" * 20_000 + "INV-\x002,20\n"
    rows = _rows(write_csv(tmp_path / "nul.csv", text))
    assert all("\x00" not in str(cell) for row in rows for cell in row)
