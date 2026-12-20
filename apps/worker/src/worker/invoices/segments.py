"""Splits a document's pages into one text segment per invoice."""

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

from worker.invoices.rules import find_invoice_number

# Text sent to the model per invoice. Totals usually sit at the end, so keep head and tail.
MAX_SEGMENT_CHARS = 12_000
_TAIL_CHARS = 3_000
_TRUNCATION_MARK = "\n[... text omitted ...]\n"


@dataclass(frozen=True)
class SourcePage:
    page_number: int
    text: str
    sheet_name: str | None = None
    table_rows: list[list[object]] | None = None
    warnings: tuple[str, ...] = ()


@dataclass
class Segment:
    page_start: int
    page_end: int
    sheet_name: str | None
    invoice_number: str | None
    parts: list[str] = field(default_factory=list)
    truncated: bool = False
    _text: str | None = field(default=None, repr=False)

    def add(self, text: str, page_number: int) -> None:
        self.parts.append(text)
        self.page_end = page_number
        self._text = None

    @property
    def text(self) -> str:
        """The text the model sees: the whole segment, or its start and end when too long."""
        if self._text is None:
            full = "\n\n".join(self.parts)
            self.truncated = len(full) > MAX_SEGMENT_CHARS
            if self.truncated:
                head = MAX_SEGMENT_CHARS - _TAIL_CHARS - len(_TRUNCATION_MARK)
                full = full[:head] + _TRUNCATION_MARK + full[-_TAIL_CHARS:]
            self._text = full
        return self._text


def _same_number(a: str, b: str) -> bool:
    """True for two readings of one invoice number, e.g. "INV-834-003" and "834-003".

    The longer reading may only add a letter prefix (INV, RE, ...) to a distinctive number,
    so "1001" and "21001" stay different invoices.
    """
    key_a, key_b = (re.sub(r"[^0-9A-Z]", "", value.upper()) for value in (a, b))
    shorter, longer = sorted((key_a, key_b), key=len)
    prefix = longer[: len(longer) - len(shorter)]
    return (
        longer.endswith(shorter)
        and (prefix == "" or prefix.isalpha())
        and len(shorter) >= 4
        and any(ch.isdigit() for ch in shorter)
    ) or key_a == key_b


def segment_pages(pages: Iterable[SourcePage]) -> Iterator[Segment]:
    """Starts a new segment when a page shows a different invoice number or a new sheet.

    Pages without an invoice number (continuations, terms, "page 2 of 3") join the current
    segment. A document with no invoice numbers at all becomes a single segment.
    """
    current: Segment | None = None
    for page in pages:
        if not page.text.strip():
            continue
        number = find_invoice_number(page.text)
        starts_new = (
            current is None
            or page.sheet_name != current.sheet_name
            or (
                number is not None
                and current.invoice_number is not None
                and not _same_number(number, current.invoice_number)
            )
        )
        if starts_new:
            if current is not None:
                yield current
            current = Segment(page.page_number, page.page_number, page.sheet_name, number)
        assert current is not None
        current.add(page.text, page.page_number)
        current.invoice_number = current.invoice_number or number
    if current is not None:
        yield current
