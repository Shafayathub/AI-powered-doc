import math
import zipfile
from collections.abc import Iterable, Iterator
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any

import xlrd
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from worker.errors import DocumentErrorCode, DocumentProcessingError
from worker.extraction.limits import (
    MAX_SHEETS,
    MAX_XLSX_COMPRESSION_RATIO,
    MAX_XLSX_ENTRIES,
    MAX_XLSX_UNCOMPRESSED_BYTES,
)
from worker.extraction.text import clean_text
from worker.extraction.types import ExtractedPage, PageMethod, Table

MAX_ROWS = 5_000
MAX_COLUMNS = 200

Cell = str | int | float | bool | None


def _strip_nul(value: str) -> str:
    # PostgreSQL text and jsonb cannot store NUL characters.
    return value.replace("\x00", "")


def to_cell(value: Any) -> Cell:
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, str):
        return _strip_nul(value)
    if isinstance(value, float):
        return None if math.isnan(value) or math.isinf(value) else value
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    return _strip_nul(str(value)) if not isinstance(value, Decimal) else str(value)


def build_table(raw_rows: Iterable[Iterable[Any]]) -> Table:
    """Normalises cell values, trims empty edges and caps very large sheets."""
    rows: list[list[Cell]] = []
    truncated = False
    for raw in raw_rows:
        if len(rows) >= MAX_ROWS:
            truncated = True
            break
        rows.append([to_cell(value) for value in list(raw)[:MAX_COLUMNS]])

    def is_empty(cell: Cell) -> bool:
        return cell is None or (isinstance(cell, str) and not cell.strip())

    while rows and all(is_empty(cell) for cell in rows[-1]):
        rows.pop()
    width = max(
        (i + 1 for row in rows for i, cell in enumerate(row) if not is_empty(cell)), default=0
    )
    padded = [row[:width] + [None] * (width - len(row)) for row in rows]
    return Table(rows=padded, truncated=truncated)


def table_text(table: Table) -> str:
    lines = (" | ".join("" if cell is None else str(cell) for cell in row) for row in table.rows)
    return clean_text("\n".join(lines))


def sheet_page(number: int, name: str | None, table: Table) -> ExtractedPage:
    warnings = []
    if table.truncated:
        warnings.append(f"truncated_to_{MAX_ROWS}_rows")
    if not table.rows:
        warnings.append("empty_sheet")
    return ExtractedPage(
        page_number=number,
        method=PageMethod.SPREADSHEET,
        text=table_text(table),
        sheet_name=_strip_nul(name) if name is not None else None,
        table=table,
        warnings=warnings,
    )


def _too_many_sheets(count: int) -> DocumentProcessingError:
    return DocumentProcessingError(
        DocumentErrorCode.FILE_TOO_LARGE,
        f"The workbook has {count} sheets; at most {MAX_SHEETS} are supported.",
    )


def check_xlsx_archive(path: Path) -> None:
    """Rejects zip bombs before openpyxl decompresses anything."""
    try:
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
    except zipfile.BadZipFile as error:
        raise DocumentProcessingError(
            DocumentErrorCode.CORRUPTED_FILE, "The Excel workbook is damaged or unreadable."
        ) from error
    uncompressed = sum(entry.file_size for entry in entries)
    compressed = max(sum(entry.compress_size for entry in entries), 1)
    if (
        len(entries) > MAX_XLSX_ENTRIES
        or uncompressed > MAX_XLSX_UNCOMPRESSED_BYTES
        or uncompressed / compressed > MAX_XLSX_COMPRESSION_RATIO
    ):
        raise DocumentProcessingError(
            DocumentErrorCode.FILE_TOO_LARGE,
            "The workbook expands to more data than can be processed safely.",
        )


class XlsxReader:
    """Reads sheets one at a time; only the current sheet's rows are held in memory."""

    def __init__(self, path: Path) -> None:
        check_xlsx_archive(path)
        try:
            self._workbook = load_workbook(path, read_only=True, data_only=True)
        except (InvalidFileException, KeyError, OSError, ValueError) as error:
            raise DocumentProcessingError(
                DocumentErrorCode.CORRUPTED_FILE, "The Excel workbook is damaged or unreadable."
            ) from error
        self._sheet_names = list(self._workbook.sheetnames)
        if len(self._sheet_names) > MAX_SHEETS:
            self.close()
            raise _too_many_sheets(len(self._sheet_names))

    @property
    def page_count(self) -> int:
        return len(self._sheet_names)

    def pages(self) -> Iterator[ExtractedPage]:
        for number, name in enumerate(self._sheet_names, start=1):
            sheet = self._workbook[name]
            yield sheet_page(number, name, build_table(sheet.iter_rows(values_only=True)))

    def close(self) -> None:
        self._workbook.close()


def _xls_value(cell: xlrd.sheet.Cell, datemode: int) -> Any:
    if cell.ctype == xlrd.XL_CELL_DATE:
        try:
            return xlrd.xldate.xldate_as_datetime(cell.value, datemode)
        except (xlrd.xldate.XLDateError, ValueError, OverflowError):
            return cell.value
    if cell.ctype == xlrd.XL_CELL_BOOLEAN:
        return bool(cell.value)
    if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK, xlrd.XL_CELL_ERROR):
        return None
    return cell.value


class XlsReader:
    """Legacy .xls workbooks, loading and unloading one sheet at a time."""

    def __init__(self, path: Path) -> None:
        try:
            self._book = xlrd.open_workbook(path, on_demand=True)
        except (xlrd.XLRDError, xlrd.compdoc.CompDocError) as error:
            code = (
                DocumentErrorCode.ENCRYPTED_FILE
                if "encrypt" in str(error).lower()
                else DocumentErrorCode.CORRUPTED_FILE
            )
            raise DocumentProcessingError(
                code, "The legacy Excel (.xls) workbook is damaged, encrypted or unreadable."
            ) from error
        if self._book.nsheets > MAX_SHEETS:
            self.close()
            raise _too_many_sheets(self._book.nsheets)

    @property
    def page_count(self) -> int:
        return int(self._book.nsheets)

    def pages(self) -> Iterator[ExtractedPage]:
        for index in range(self._book.nsheets):
            sheet = self._book.sheet_by_index(index)
            rows = (
                [_xls_value(cell, self._book.datemode) for cell in sheet.row(r)]
                for r in range(min(sheet.nrows, MAX_ROWS + 1))
            )
            page = sheet_page(index + 1, sheet.name, build_table(rows))
            self._book.unload_sheet(index)
            yield page

    def close(self) -> None:
        self._book.release_resources()
