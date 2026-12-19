import logging
import threading
from collections.abc import Iterator
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image

from worker.errors import DocumentErrorCode, DocumentProcessingError
from worker.extraction.image_ocr import ocr_image
from worker.extraction.limits import ocr_render_scale
from worker.extraction.ocr import OcrEngine
from worker.extraction.text import clean_text, meaningful_length
from worker.extraction.types import ExtractedPage, PageMethod

logger = logging.getLogger(__name__)

# PDFium is not thread-safe, even across documents; every call into it holds this lock.
# OCR runs outside the lock so concurrent jobs still overlap their slowest step.
PDFIUM_LOCK = threading.RLock()

_PDFIUM_PASSWORD_ERROR = 4
# Pages whose text layer has fewer alphanumeric characters than this are treated as scans.
MIN_TEXT_LAYER_CHARS = 25


class PdfReader:
    """Digital PDFs via the text layer; scanned pages are rendered and OCR'd page by page."""

    def __init__(self, path: Path, engine: OcrEngine, ocr_dpi: int = 200) -> None:
        self._engine = engine
        self._dpi = ocr_dpi
        with PDFIUM_LOCK:
            try:
                self._pdf = pdfium.PdfDocument(path)
                self._page_count = len(self._pdf)
            except pdfium.PdfiumError as error:
                if getattr(error, "err_code", None) == _PDFIUM_PASSWORD_ERROR:
                    raise DocumentProcessingError(
                        DocumentErrorCode.ENCRYPTED_FILE,
                        "The PDF is password-protected. Upload an unlocked copy.",
                    ) from error
                raise DocumentProcessingError(
                    DocumentErrorCode.CORRUPTED_FILE, "The PDF is damaged or not a valid PDF."
                ) from error
        if self._page_count == 0:
            self.close()
            raise DocumentProcessingError(DocumentErrorCode.EMPTY_DOCUMENT, "The PDF has no pages.")

    @property
    def page_count(self) -> int:
        return self._page_count

    def _text_or_render(self, index: int) -> tuple[str, Image.Image | None, list[str]]:
        """Returns the page's text layer, or a rendered image when it looks scanned."""
        with PDFIUM_LOCK:
            page = self._pdf[index]
            try:
                text_page = page.get_textpage()
                try:
                    text = clean_text(text_page.get_text_bounded())
                finally:
                    text_page.close()
                if meaningful_length(text) >= MIN_TEXT_LAYER_CHARS:
                    return text, None, []
                width, height = page.get_size()
                scale, reduced = ocr_render_scale(width, height, self._dpi)
                bitmap = page.render(scale=scale)
                try:
                    image = bitmap.to_pil().copy()
                finally:
                    bitmap.close()
                return text, image, ["downscaled_for_ocr"] if reduced else []
            finally:
                page.close()

    def _read_page(self, index: int) -> ExtractedPage:
        number = index + 1
        text, image, render_warnings = self._text_or_render(index)
        if image is None:
            return ExtractedPage(page_number=number, method=PageMethod.TEXT_LAYER, text=text)
        result, warnings = ocr_image(image, self._engine)
        return ExtractedPage(
            page_number=number,
            method=PageMethod.OCR,
            text=result.text,
            ocr_confidence=result.confidence,
            warnings=sorted({*render_warnings, *warnings}),
        )

    def pages(self) -> Iterator[ExtractedPage]:
        unreadable = 0
        for index in range(self._page_count):
            try:
                yield self._read_page(index)
            except pdfium.PdfiumError:
                logger.warning("PDF page %d could not be read", index + 1, exc_info=True)
                unreadable += 1
                yield ExtractedPage(
                    page_number=index + 1,
                    method=PageMethod.TEXT_LAYER,
                    text="",
                    warnings=["page_unreadable"],
                )
        if unreadable == self._page_count:
            raise DocumentProcessingError(
                DocumentErrorCode.CORRUPTED_FILE, "None of the PDF pages could be read."
            )

    def close(self) -> None:
        with PDFIUM_LOCK:
            self._pdf.close()
