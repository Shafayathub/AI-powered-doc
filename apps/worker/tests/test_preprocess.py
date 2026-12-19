import numpy as np
import pytest

from worker.extraction.preprocess import enhance_for_ocr, estimate_skew

from .factories import invoice_image


@pytest.mark.parametrize("angle", [-6.0, -2.0, 3.0, 8.0])
def test_estimates_text_skew(angle: float) -> None:
    rotated = invoice_image().convert("L").rotate(angle, expand=True, fillcolor=255)
    assert estimate_skew(np.asarray(rotated)) == pytest.approx(angle, abs=1.0)


def test_enhancement_upscales_small_images_and_keeps_rgb() -> None:
    small = np.asarray(invoice_image().resize((600, 300)))
    enhanced = enhance_for_ocr(small)
    assert enhanced.shape[1] >= 1600
    assert enhanced.shape[2] == 3
