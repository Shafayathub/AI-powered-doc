from collections.abc import Iterator
from pathlib import Path

from PIL import Image, ImageOps, ImageSequence, UnidentifiedImageError

from worker.errors import DocumentErrorCode, DocumentProcessingError
from worker.extraction.image_ocr import ocr_image
from worker.extraction.limits import MAX_IMAGE_PIXELS
from worker.extraction.ocr import OcrEngine
from worker.extraction.types import ExtractedPage, PageMethod

Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS

_TOO_LARGE = "The image is too large to process safely."


class ImageReader:
    """JPG, PNG and (multi-page) TIFF images, read frame by frame through OCR."""

    def __init__(self, path: Path, engine: OcrEngine) -> None:
        self._engine = engine
        try:
            self._image = Image.open(path)
            self._page_count = getattr(self._image, "n_frames", 1)
        except Image.DecompressionBombError as error:
            raise DocumentProcessingError(DocumentErrorCode.FILE_TOO_LARGE, _TOO_LARGE) from error
        except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as error:
            raise DocumentProcessingError(
                DocumentErrorCode.CORRUPTED_FILE, "The image file is damaged or unreadable."
            ) from error

    @property
    def page_count(self) -> int:
        return self._page_count

    def pages(self) -> Iterator[ExtractedPage]:
        for number, frame in enumerate(ImageSequence.Iterator(self._image), start=1):
            try:
                if frame.width * frame.height > 2 * MAX_IMAGE_PIXELS:
                    raise Image.DecompressionBombError(_TOO_LARGE)
                frame.load()
                upright = ImageOps.exif_transpose(frame)
            except Image.DecompressionBombError as error:
                raise DocumentProcessingError(
                    DocumentErrorCode.FILE_TOO_LARGE, _TOO_LARGE
                ) from error
            except (OSError, SyntaxError, ValueError) as error:
                raise DocumentProcessingError(
                    DocumentErrorCode.CORRUPTED_FILE,
                    f"Image frame {number} is damaged or truncated.",
                ) from error
            result, warnings = ocr_image(upright, self._engine)
            yield ExtractedPage(
                page_number=number,
                method=PageMethod.OCR,
                text=result.text,
                ocr_confidence=result.confidence,
                warnings=warnings,
            )

    def close(self) -> None:
        self._image.close()
