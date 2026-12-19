import logging
from collections.abc import Iterator
from pathlib import Path

from worker.errors import DocumentErrorCode, DocumentProcessingError
from worker.extraction.csv_files import CsvReader
from worker.extraction.detect import EXPECTED_KIND, sniff_format
from worker.extraction.images import ImageReader
from worker.extraction.ocr import OcrEngine
from worker.extraction.pdf import PdfReader
from worker.extraction.spreadsheets import XlsReader, XlsxReader
from worker.extraction.types import DocumentKind, DocumentReader, ExtractedPage

logger = logging.getLogger(__name__)


def _parse_failure(error: Exception) -> DocumentProcessingError:
    # Parsers raise many exception types on malformed input. Re-running the same bytes
    # through the same parser fails the same way, so these are not worth retrying.
    logger.warning("Parser failed on malformed input", exc_info=error)
    return DocumentProcessingError(
        DocumentErrorCode.CORRUPTED_FILE,
        f"The file could not be parsed ({type(error).__name__}). It may be damaged.",
    )


class GuardedReader:
    """Wraps a reader so unexpected parser errors surface as CORRUPTED_FILE."""

    def __init__(self, inner: DocumentReader) -> None:
        self._inner = inner

    @property
    def page_count(self) -> int:
        return self._inner.page_count

    def pages(self) -> Iterator[ExtractedPage]:
        try:
            yield from self._inner.pages()
        except (DocumentProcessingError, MemoryError):
            raise
        except Exception as error:
            raise _parse_failure(error) from error

    def close(self) -> None:
        self._inner.close()


def _open(path: Path, detected: str, engine: OcrEngine, ocr_dpi: int) -> DocumentReader:
    match detected:
        case "pdf":
            return PdfReader(path, engine, ocr_dpi)
        case "image":
            return ImageReader(path, engine)
        case "xlsx":
            return XlsxReader(path)
        case "xls":
            return XlsReader(path)
        case _:
            return CsvReader(path)


def open_reader(
    path: Path, declared_kind: DocumentKind, engine: OcrEngine, ocr_dpi: int = 200
) -> DocumentReader:
    """Opens the right reader after re-checking the file content against the declared kind."""
    if not path.is_file():
        raise DocumentProcessingError(
            DocumentErrorCode.FILE_MISSING, "The uploaded file is no longer in storage."
        )
    detected = sniff_format(path)
    if detected is None or EXPECTED_KIND[detected] != declared_kind:
        raise DocumentProcessingError(
            DocumentErrorCode.UNSUPPORTED_TYPE,
            "The file content does not match a supported format.",
        )
    try:
        return GuardedReader(_open(path, detected, engine, ocr_dpi))
    except (DocumentProcessingError, MemoryError):
        raise
    except Exception as error:
        raise _parse_failure(error) from error
