import numpy as np
from PIL import Image as PILImage

from worker.extraction.limits import MAX_OCR_PIXELS, MAX_OCR_SIDE
from worker.extraction.ocr import OcrEngine, OcrResult
from worker.extraction.preprocess import enhance_for_ocr

# Below this mean confidence the image is treated as low quality and enhanced.
LOW_CONFIDENCE = 0.85


def _better(first: OcrResult, second: OcrResult) -> OcrResult:
    if not first.text:
        return second
    if not second.text:
        return first
    return second if (second.confidence or 0) > (first.confidence or 0) else first


def ocr_image(image: PILImage.Image, engine: OcrEngine) -> tuple[OcrResult, list[str]]:
    """OCRs an image; retries on an enhanced copy when the first pass looks unreliable."""
    warnings: list[str] = []
    image = image.convert("RGB")
    if max(image.size) > MAX_OCR_SIDE or image.width * image.height > MAX_OCR_PIXELS:
        image.thumbnail((MAX_OCR_SIDE, MAX_OCR_SIDE))
        warnings.append("downscaled_for_ocr")
    pixels = np.asarray(image)
    result = engine.recognize(pixels)
    if not result.text or (result.confidence or 0) < LOW_CONFIDENCE:
        enhanced = engine.recognize(enhance_for_ocr(pixels))
        chosen = _better(result, enhanced)
        if chosen is enhanced:
            warnings.append("enhanced_for_low_quality")
        result = chosen
    if result.text and (result.confidence or 0) < LOW_CONFIDENCE:
        warnings.append("low_ocr_confidence")
    if not result.text:
        warnings.append("no_text_found")
    return result, warnings
