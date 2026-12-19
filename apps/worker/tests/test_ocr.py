from worker.extraction.image_ocr import ocr_image
from worker.extraction.ocr import RapidOcrEngine, assemble

from .factories import degrade, invoice_image


def _box(left: float, top: float, right: float, bottom: float) -> list[list[float]]:
    return [[left, top], [right, top], [right, bottom], [left, bottom]]


def test_assemble_rebuilds_reading_order_and_columns() -> None:
    boxes = [
        _box(600, 100, 760, 130),  # right column, first line
        _box(50, 102, 200, 128),  # left column, first line
        _box(50, 160, 260, 190),  # second line
    ]
    result = assemble(boxes, ["1,200.00", "Total:", "Thank you"], [0.9, 0.99, 0.95])

    assert result.text == "Total:    1,200.00\nThank you"
    assert result.line_count == 2
    assert 0.9 < (result.confidence or 0) < 1


def test_assemble_handles_no_detections() -> None:
    assert assemble(None, None, None).text == ""


def test_reads_a_clean_invoice_image(ocr_engine: RapidOcrEngine) -> None:
    result, warnings = ocr_image(invoice_image(), ocr_engine)

    assert "INV-2024-0042" in result.text
    assert "1,200.00" in result.text
    assert (result.confidence or 0) > 0.9
    assert warnings == []


def test_recovers_text_from_a_degraded_photo(ocr_engine: RapidOcrEngine) -> None:
    result, _ = ocr_image(degrade(invoice_image()), ocr_engine)

    assert "INV-2024-0042" in result.text.replace(" ", "")
    assert "1,200.00" in result.text
