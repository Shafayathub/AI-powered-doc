from collections.abc import Iterator

import pytest

from worker.errors import DocumentErrorCode, DocumentProcessingError
from worker.extraction.pipeline import GuardedReader
from worker.extraction.types import ExtractedPage, PageMethod


class FlakyReader:
    page_count = 2

    def __init__(self, error: Exception) -> None:
        self._error = error

    def pages(self) -> Iterator[ExtractedPage]:
        yield ExtractedPage(page_number=1, method=PageMethod.TEXT_LAYER, text="ok")
        raise self._error

    def close(self) -> None:
        pass


def test_parser_crashes_become_corrupted_file() -> None:
    reader = GuardedReader(FlakyReader(KeyError("xl/sharedStrings.xml")))
    pages = reader.pages()
    assert next(pages).text == "ok"
    with pytest.raises(DocumentProcessingError) as error:
        next(pages)
    assert error.value.code is DocumentErrorCode.CORRUPTED_FILE


@pytest.mark.parametrize(
    "error",
    [MemoryError(), DocumentProcessingError(DocumentErrorCode.FILE_TOO_LARGE, "too big")],
)
def test_memory_and_domain_errors_pass_through(error: Exception) -> None:
    with pytest.raises(type(error)):
        list(GuardedReader(FlakyReader(error)).pages())
