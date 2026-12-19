import threading
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np
from numpy.typing import NDArray

from worker.extraction.text import COLUMN_SEPARATOR, clean_text

# OpenCV and RapidOCR accept and return loosely typed arrays.
Image = NDArray[Any]

# A gap wider than this many average character widths marks a column break.
_COLUMN_GAP_CHARS = 2.5


@dataclass(frozen=True)
class OcrResult:
    text: str
    confidence: float | None
    line_count: int


@dataclass(frozen=True)
class _Fragment:
    text: str
    score: float
    left: float
    right: float
    top: float
    bottom: float

    @property
    def height(self) -> float:
        return self.bottom - self.top

    @property
    def center_y(self) -> float:
        return (self.top + self.bottom) / 2

    @property
    def char_width(self) -> float:
        return (self.right - self.left) / max(len(self.text), 1)


class OcrEngine(Protocol):
    def recognize(self, image: Image) -> OcrResult: ...


def _group_lines(fragments: list[_Fragment]) -> list[list[_Fragment]]:
    lines: list[list[_Fragment]] = []
    for fragment in sorted(fragments, key=lambda f: f.center_y):
        if lines:
            line = lines[-1]
            line_center = sum(f.center_y for f in line) / len(line)
            line_height = min(f.height for f in line)
            if abs(fragment.center_y - line_center) <= 0.6 * min(fragment.height, line_height):
                line.append(fragment)
                continue
        lines.append([fragment])
    return [sorted(line, key=lambda f: f.left) for line in lines]


def _join_line(line: list[_Fragment]) -> str:
    parts = [line[0].text]
    for previous, current in zip(line, line[1:], strict=False):
        gap = current.left - previous.right
        char_width = (previous.char_width + current.char_width) / 2
        parts.append(COLUMN_SEPARATOR if gap > _COLUMN_GAP_CHARS * char_width else " ")
        parts.append(current.text)
    return "".join(parts)


def assemble(boxes: Any, texts: Any, scores: Any) -> OcrResult:
    """Rebuilds reading order (top-to-bottom, left-to-right) from OCR fragments."""
    if boxes is None or texts is None or len(texts) == 0:
        return OcrResult(text="", confidence=None, line_count=0)

    fragments = []
    for box, text, score in zip(boxes, texts, scores, strict=True):
        points = np.asarray(box, dtype=float)
        fragments.append(
            _Fragment(
                text=str(text),
                score=float(score),
                left=float(points[:, 0].min()),
                right=float(points[:, 0].max()),
                top=float(points[:, 1].min()),
                bottom=float(points[:, 1].max()),
            )
        )

    lines = _group_lines(fragments)
    total_chars = sum(len(f.text) for f in fragments)
    confidence = sum(f.score * len(f.text) for f in fragments) / max(total_chars, 1)
    text = clean_text("\n".join(_join_line(line) for line in lines))
    return OcrResult(text=text, confidence=round(confidence, 4), line_count=len(lines))


class RapidOcrEngine:
    """RapidOCR (PP-OCR models on ONNX Runtime); models ship with the package, no download."""

    def __init__(self) -> None:
        self._engine: Any = None
        self._lock = threading.Lock()

    def _get_engine(self) -> Any:
        with self._lock:
            if self._engine is None:
                from rapidocr import RapidOCR

                self._engine = RapidOCR(params={"Global.log_level": "warning"})
            return self._engine

    def recognize(self, image: Image) -> OcrResult:
        output = self._get_engine()(image)
        return assemble(output.boxes, output.txts, output.scores)
