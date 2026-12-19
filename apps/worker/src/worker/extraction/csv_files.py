import codecs
import csv
from collections.abc import Iterator
from pathlib import Path

from charset_normalizer import from_bytes

from worker.errors import DocumentErrorCode, DocumentProcessingError
from worker.extraction.spreadsheets import build_table, sheet_page
from worker.extraction.types import ExtractedPage

_DELIMITERS = ",;\t|"
_SAMPLE_BYTES = 64 * 1024


def _decodes(sample: bytes, encoding: str) -> bool:
    try:
        # Incremental decoding tolerates a multi-byte character cut off at the sample's end.
        codecs.getincrementaldecoder(encoding)().decode(sample, final=False)
        return True
    except UnicodeDecodeError:
        return False


def detect_encoding(sample: bytes) -> str:
    """UTF-8 first, then Windows-1252 (typical for Excel exports), then statistical detection.

    Detection alone is unreliable on short files: it often picks an unrelated code page.
    """
    if sample.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    for encoding in ("utf-8", "cp1252"):
        if _decodes(sample, encoding):
            return encoding
    best = from_bytes(sample).best()
    if best is None:
        raise DocumentProcessingError(
            DocumentErrorCode.CORRUPTED_FILE, "The CSV file's text encoding is not recognised."
        )
    return best.encoding


def _delimiter(sample: str) -> str:
    try:
        return csv.Sniffer().sniff(sample, delimiters=_DELIMITERS).delimiter
    except csv.Error:
        return ","


class CsvReader:
    """CSV with any common delimiter and encoding; streams rows and tolerates ragged lines."""

    def __init__(self, path: Path) -> None:
        with path.open("rb") as handle:
            sample = handle.read(_SAMPLE_BYTES)
        encoding = detect_encoding(sample)
        sample_text = sample.decode(encoding, errors="ignore")
        if not sample_text.strip():
            raise DocumentProcessingError(
                DocumentErrorCode.EMPTY_DOCUMENT, "The CSV file is empty."
            )

        with path.open(encoding=encoding, errors="replace", newline="") as handle:
            rows = csv.reader(handle, delimiter=_delimiter(sample_text))
            try:
                table = build_table(row for row in rows if any(cell.strip() for cell in row))
            except csv.Error as error:
                raise DocumentProcessingError(
                    DocumentErrorCode.CORRUPTED_FILE, f"The CSV file is malformed: {error}"
                ) from error
        if not table.rows:
            raise DocumentProcessingError(
                DocumentErrorCode.EMPTY_DOCUMENT, "The CSV file has no data."
            )
        self._page = sheet_page(1, None, table)

    @property
    def page_count(self) -> int:
        return 1

    def pages(self) -> Iterator[ExtractedPage]:
        yield self._page

    def close(self) -> None:
        pass
