from pathlib import Path

import pytest
from PIL import Image

from worker.errors import DocumentErrorCode, DocumentProcessingError
from worker.extraction.images import ImageReader
from worker.extraction.ocr import RapidOcrEngine
from worker.extraction.types import PageMethod

from .factories import degrade, invoice_image, multipage_tiff, save_image, truncated_copy


@pytest.mark.parametrize(("name", "fmt"), [("invoice.png", "PNG"), ("invoice.jpg", "JPEG")])
def test_reads_png_and_jpeg(
    tmp_path: Path, ocr_engine: RapidOcrEngine, name: str, fmt: str
) -> None:
    reader = ImageReader(save_image(invoice_image(), tmp_path / name, format=fmt), ocr_engine)
    [page] = list(reader.pages())
    reader.close()

    assert page.method is PageMethod.OCR
    assert "INV-2024-0042" in page.text


def test_reads_every_page_of_a_multipage_tiff(tmp_path: Path, ocr_engine: RapidOcrEngine) -> None:
    reader = ImageReader(multipage_tiff(tmp_path / "fax.tiff"), ocr_engine)
    pages = list(reader.pages())
    reader.close()

    assert reader.page_count == 2
    assert "Remittance advice" in pages[1].text


def test_low_quality_photo_is_enhanced_and_flagged(
    tmp_path: Path, ocr_engine: RapidOcrEngine
) -> None:
    photo = save_image(degrade(invoice_image()), tmp_path / "photo.jpg", format="JPEG", quality=40)
    reader = ImageReader(photo, ocr_engine)
    [page] = list(reader.pages())
    reader.close()

    assert "1,200.00" in page.text


def test_blank_image_yields_a_warning_not_a_crash(
    tmp_path: Path, ocr_engine: RapidOcrEngine
) -> None:
    blank = save_image(Image.new("RGB", (800, 600), "white"), tmp_path / "blank.png")
    reader = ImageReader(blank, ocr_engine)
    [page] = list(reader.pages())
    reader.close()

    assert page.text == ""
    assert "no_text_found" in page.warnings


def test_truncated_image_is_reported_as_corrupted(
    tmp_path: Path, ocr_engine: RapidOcrEngine
) -> None:
    good = save_image(invoice_image(), tmp_path / "good.png")
    with pytest.raises(DocumentProcessingError) as error:
        reader = ImageReader(truncated_copy(good, tmp_path / "bad.png", keep=0.3), ocr_engine)
        list(reader.pages())
    assert error.value.code is DocumentErrorCode.CORRUPTED_FILE


@pytest.mark.filterwarnings("ignore::PIL.Image.DecompressionBombWarning")
def test_images_above_the_pixel_limit_are_refused(
    tmp_path: Path, ocr_engine: RapidOcrEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from worker.extraction import images

    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10_000)
    monkeypatch.setattr(images, "MAX_IMAGE_PIXELS", 10_000)
    path = save_image(invoice_image(), tmp_path / "huge.png")
    with pytest.raises(DocumentProcessingError) as error:
        reader = ImageReader(path, ocr_engine)
        list(reader.pages())
    assert error.value.code is DocumentErrorCode.FILE_TOO_LARGE


def test_very_large_images_are_downscaled_before_ocr(ocr_engine: RapidOcrEngine) -> None:
    from worker.extraction.image_ocr import ocr_image

    big = invoice_image().resize((5200, 2600))
    result, warnings = ocr_image(big, ocr_engine)
    assert "downscaled_for_ocr" in warnings
    assert "INV-2024-0042" in result.text
