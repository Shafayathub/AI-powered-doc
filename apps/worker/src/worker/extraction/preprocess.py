from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray

# OpenCV and RapidOCR accept and return loosely typed arrays.
Image = NDArray[Any]

_MIN_WIDTH = 1600
_MAX_DESKEW_DEGREES = 15.0
_MIN_DESKEW_DEGREES = 0.5


def _to_gray(image: Image) -> Image:
    if image.ndim == 2:
        return image
    return cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)


def _upscale(gray: Image) -> Image:
    height, width = gray.shape[:2]
    if width >= _MIN_WIDTH:
        return gray
    factor = _MIN_WIDTH / width
    return cv2.resize(gray, (_MIN_WIDTH, round(height * factor)), interpolation=cv2.INTER_CUBIC)


def estimate_skew(gray: Image) -> float:
    """Angle in degrees that text lines are rotated by (positive = counter-clockwise)."""
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    # Merge characters into line blobs so the box follows the text lines.
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (max(gray.shape[1] // 40, 5), 3))
    dilated = cv2.dilate(binary, kernel, iterations=1)
    contours, _ = cv2.findContours(dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    angles: list[float] = []
    weights: list[float] = []
    for contour in contours:
        (_, _), (w, h), angle = cv2.minAreaRect(contour)
        if w < h:
            w, h = h, w
            angle += 90
        if angle > 45:
            angle -= 90
        elif angle < -45:
            angle += 90
        if w < gray.shape[1] * 0.1 or h == 0 or w / h < 3:
            continue
        angles.append(-angle)
        weights.append(w)
    if not angles:
        return 0.0
    return float(np.average(angles, weights=weights))


def _rotate(gray: Image, degrees: float) -> Image:
    height, width = gray.shape[:2]
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), -degrees, 1.0)
    return cv2.warpAffine(
        gray, matrix, (width, height), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE
    )


def enhance_for_ocr(image: Image) -> Image:
    """Cleans up low-quality scans and photos: upscale, denoise, boost contrast, deskew."""
    gray = _upscale(_to_gray(image))
    gray = cv2.fastNlMeansDenoising(gray, h=12)
    gray = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    skew = estimate_skew(gray)
    if _MIN_DESKEW_DEGREES <= abs(skew) <= _MAX_DESKEW_DEGREES:
        gray = _rotate(gray, skew)
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB)
