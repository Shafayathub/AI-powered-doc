from pathlib import Path

import pytest

from worker.errors import DocumentErrorCode, DocumentProcessingError
from worker.extraction.detect import sniff_format
from worker.extraction.ocr import RapidOcrEngine
from worker.extraction.pipeline import open_reader
from worker.extraction.types import DocumentKind

from .factories import (
    digital_pdf,
    invoice_image,
    multipage_tiff,
    save_image,
    write_csv,
    xls_workbook,
    xlsx_workbook,
)


def test_sniffs_every_supported_format(tmp_path: Path) -> None:
    assert sniff_format(digital_pdf(tmp_path / "a.pdf")) == "pdf"
    assert sniff_format(save_image(invoice_image(), tmp_path / "a.png")) == "image"
    assert sniff_format(save_image(invoice_image(), tmp_path / "a.jpg", format="JPEG")) == "image"
    assert sniff_format(multipage_tiff(tmp_path / "a.tiff")) == "image"
    assert sniff_format(xlsx_workbook(tmp_path / "a.xlsx")) == "xlsx"
    assert sniff_format(xls_workbook(tmp_path / "a.xls")) == "xls"
    assert sniff_format(write_csv(tmp_path / "a.csv", "a,b\n1,2\n")) == "csv"


def test_rejects_content_that_does_not_match_the_declared_kind(
    tmp_path: Path, ocr_engine: RapidOcrEngine
) -> None:
    pdf = digital_pdf(tmp_path / "really-a-pdf.png")
    with pytest.raises(DocumentProcessingError) as error:
        open_reader(pdf, DocumentKind.IMAGE, ocr_engine)
    assert error.value.code is DocumentErrorCode.UNSUPPORTED_TYPE


def test_reports_missing_files(tmp_path: Path, ocr_engine: RapidOcrEngine) -> None:
    with pytest.raises(DocumentProcessingError) as error:
        open_reader(tmp_path / "gone.pdf", DocumentKind.PDF, ocr_engine)
    assert error.value.code is DocumentErrorCode.FILE_MISSING
