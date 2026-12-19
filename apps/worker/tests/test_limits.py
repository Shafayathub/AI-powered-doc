import pytest

from worker.extraction.limits import MAX_OCR_PIXELS, MAX_OCR_SIDE, ocr_render_scale


def test_normal_pages_render_at_the_requested_dpi() -> None:
    scale, reduced = ocr_render_scale(595, 842, 200)  # A4
    assert scale == pytest.approx(200 / 72)
    assert not reduced


@pytest.mark.parametrize(("width", "height"), [(14_400, 14_400), (200, 14_400), (5_000, 3_000)])
def test_oversized_pages_are_clamped(width: float, height: float) -> None:
    scale, reduced = ocr_render_scale(width, height, 200)
    assert reduced
    assert max(width, height) * scale <= MAX_OCR_SIDE + 1
    assert width * height * scale * scale <= MAX_OCR_PIXELS * 1.01
