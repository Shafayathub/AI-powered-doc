from pathlib import Path

import pytest

from worker.errors import DocumentErrorCode, DocumentProcessingError
from worker.extraction.ocr import RapidOcrEngine
from worker.extraction.pdf import PdfReader
from worker.extraction.types import PageMethod

from .factories import digital_pdf, encrypted_pdf, garbage_pdf, scanned_pdf, truncated_copy


def _read(path: Path, engine: RapidOcrEngine) -> PdfReader:
    return PdfReader(path, engine)


def test_reads_digital_pdf_from_text_layer(tmp_path: Path, ocr_engine: RapidOcrEngine) -> None:
    reader = _read(digital_pdf(tmp_path / "digital.pdf", pages=3), ocr_engine)
    pages = list(reader.pages())
    reader.close()

    assert reader.page_count == 3
    assert [p.page_number for p in pages] == [1, 2, 3]
    assert all(p.method is PageMethod.TEXT_LAYER for p in pages)
    assert "INVOICE NO: INV-2024-0042" in pages[0].text
    assert "Page 3 of 3" in pages[2].text


def test_ocrs_scanned_pdf_pages(tmp_path: Path, ocr_engine: RapidOcrEngine) -> None:
    reader = _read(scanned_pdf(tmp_path / "scan.pdf"), ocr_engine)
    [page] = list(reader.pages())
    reader.close()

    assert page.method is PageMethod.OCR
    assert "INV-2024-0042" in page.text
    assert (page.ocr_confidence or 0) > 0.8


def test_password_protected_pdf_is_reported_as_encrypted(
    tmp_path: Path, ocr_engine: RapidOcrEngine
) -> None:
    with pytest.raises(DocumentProcessingError) as error:
        _read(encrypted_pdf(tmp_path / "locked.pdf"), ocr_engine)
    assert error.value.code is DocumentErrorCode.ENCRYPTED_FILE


@pytest.mark.parametrize("make", ["truncated", "garbage"])
def test_damaged_pdf_is_reported_as_corrupted(
    tmp_path: Path, ocr_engine: RapidOcrEngine, make: str
) -> None:
    path = (
        truncated_copy(digital_pdf(tmp_path / "ok.pdf"), tmp_path / "bad.pdf")
        if make == "truncated"
        else garbage_pdf(tmp_path / "bad.pdf")
    )
    with pytest.raises(DocumentProcessingError) as error:
        reader = _read(path, ocr_engine)
        list(reader.pages())
    assert error.value.code is DocumentErrorCode.CORRUPTED_FILE
