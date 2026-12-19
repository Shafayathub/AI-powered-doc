from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol


class DocumentKind(StrEnum):
    PDF = "PDF"
    IMAGE = "IMAGE"
    SPREADSHEET = "SPREADSHEET"
    CSV = "CSV"


class PageMethod(StrEnum):
    TEXT_LAYER = "TEXT_LAYER"
    OCR = "OCR"
    SPREADSHEET = "SPREADSHEET"


@dataclass(frozen=True)
class Table:
    rows: list[list[Any]]
    truncated: bool = False

    def to_json(self) -> dict[str, Any]:
        return {"rows": self.rows, "truncated": self.truncated}


@dataclass(frozen=True)
class ExtractedPage:
    page_number: int
    method: PageMethod
    text: str
    sheet_name: str | None = None
    table: Table | None = None
    ocr_confidence: float | None = None
    warnings: list[str] = field(default_factory=list)


class DocumentReader(Protocol):
    """Streams pages so very large documents never sit in memory at once."""

    @property
    def page_count(self) -> int: ...

    def pages(self) -> Iterator[ExtractedPage]: ...

    def close(self) -> None: ...
