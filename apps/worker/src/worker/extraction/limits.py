"""Resource limits that protect the worker from oversized or malicious files."""

import math

# Longest side and total pixels an image may have when handed to OCR.
MAX_OCR_SIDE = 4_000
MAX_OCR_PIXELS = 16_000_000

# Pillow refuses to decode images above twice this many pixels (DecompressionBombError).
MAX_IMAGE_PIXELS = 25_000_000

# XLSX archives (zip bombs): total uncompressed size, compression ratio and entry count.
MAX_XLSX_UNCOMPRESSED_BYTES = 500 * 1024 * 1024
MAX_XLSX_COMPRESSION_RATIO = 200
MAX_XLSX_ENTRIES = 2_000
MAX_SHEETS = 200


def ocr_render_scale(width_pt: float, height_pt: float, dpi: int) -> tuple[float, bool]:
    """Scale for rendering a PDF page so the bitmap stays within OCR limits.

    Returns the scale and whether it had to be reduced below the requested DPI.
    """
    wanted = dpi / 72
    if width_pt <= 0 or height_pt <= 0:
        return wanted, False
    by_side = MAX_OCR_SIDE / max(width_pt, height_pt)
    by_pixels = math.sqrt(MAX_OCR_PIXELS / (width_pt * height_pt))
    scale = min(wanted, by_side, by_pixels)
    return scale, scale < wanted
