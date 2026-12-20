"""Turns extracted pages and invoices into the text pieces the search index stores."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

# The embedding model reads at most 128 word pieces; about 80 words fit, so longer windows
# would be cut off silently. The overlap keeps a phrase that straddles two windows findable.
WINDOW_WORDS = 80
OVERLAP_WORDS = 20
# A 1,000-page PDF yields roughly 5,000 windows; this caps pathological inputs.
MAX_CHUNKS_PER_DOCUMENT = 20_000
MAX_LINE_ITEMS_IN_SUMMARY = 30


class ChunkKind(StrEnum):
    """Mirrors the ChunkKind enum in packages/db/prisma/schema.prisma."""

    PAGE = "PAGE"
    INVOICE = "INVOICE"


@dataclass(frozen=True)
class Chunk:
    kind: ChunkKind
    chunk_index: int
    # Stored, shown as the snippet, and searched by keyword.
    text: str
    page_number: int | None = None
    invoice_id: UUID | None = None
    # What the embedding is computed from, when it should differ from `text`.
    semantic_text: str | None = None

    @property
    def embedding_text(self) -> str:
        return self.semantic_text or self.text


@dataclass(frozen=True)
class IndexedPage:
    page_number: int
    text: str


@dataclass(frozen=True)
class IndexedInvoice:
    id: UUID
    # updated_at: the write is skipped if the invoice changed after it was read.
    version: object
    values: Mapping[str, object]
    line_item_descriptions: Sequence[str] = ()


def page_windows(text: str) -> list[str]:
    words = text.split()
    if not words:
        return []
    step = WINDOW_WORDS - OVERLAP_WORDS
    windows = []
    for start in range(0, len(words), step):
        windows.append(" ".join(words[start : start + WINDOW_WORDS]))
        if start + WINDOW_WORDS >= len(words):
            break
    return windows


def page_chunks(pages: Iterable[IndexedPage]) -> list[Chunk]:
    chunks: list[Chunk] = []
    for page in pages:
        for window in page_windows(page.text):
            if len(chunks) >= MAX_CHUNKS_PER_DOCUMENT:
                return chunks
            chunks.append(Chunk(ChunkKind.PAGE, len(chunks), window, page_number=page.page_number))
    return chunks


def _value(values: Mapping[str, object], name: str) -> str | None:
    value = values.get(name)
    if value is None:
        return None
    if isinstance(value, Decimal):
        # NUMERIC(18,4) pads with zeros: 201.1100 is shown as 201.11, as in the API.
        text = format(value.normalize(), "f") if value.is_finite() else str(value)
    else:
        text = str(value).strip()
    return text or None


def invoice_summary(invoice: IndexedInvoice) -> str:
    """One sentence-like line per fact, so both keyword and semantic search can match it."""
    v = invoice.values
    parts: list[str] = []
    if number := _value(v, "invoice_number"):
        parts.append(f"Invoice {number}")
    else:
        parts.append("Invoice")
    if supplier := _value(v, "supplier_name"):
        parts.append(f"from {supplier}")
    if customer := _value(v, "customer_name"):
        parts.append(f"to {customer}")
    lines = [" ".join(parts) + "."]

    if date := _value(v, "invoice_date"):
        due = _value(v, "due_date")
        lines.append(f"Dated {date}" + (f", due {due}." if due else "."))
    currency = _value(v, "currency") or ""
    amounts = [
        f"{label} {amount} {currency}".rstrip()
        for label, name in (
            ("Total", "total_amount"),
            ("Subtotal", "subtotal"),
            ("Tax", "tax_amount"),
        )
        if (amount := _value(v, name))
    ]
    if amounts:
        lines.append(", ".join(amounts) + ".")
    if po := _value(v, "po_number"):
        lines.append(f"Purchase order {po}.")
    if tax_id := _value(v, "supplier_tax_id"):
        lines.append(f"Supplier tax ID {tax_id}.")
    if address := _value(v, "supplier_address"):
        lines.append(f"Supplier address: {address}.")
    if address := _value(v, "customer_address"):
        lines.append(f"Customer address: {address}.")
    items = [d.strip() for d in invoice.line_item_descriptions if d and d.strip()]
    if items:
        shown = items[:MAX_LINE_ITEMS_IN_SUMMARY]
        more = len(items) - len(shown)
        lines.append("Items: " + "; ".join(shown) + (f"; and {more} more." if more else "."))
    return " ".join(lines)


def invoice_meaning(invoice: IndexedInvoice) -> str | None:
    """Who sold what: the part of an invoice a meaning-based query is about.

    Numbers, dates and boilerplate ("Invoice ... Dated ... Total") make every invoice look
    alike to the embedding model; measured on sample queries, "supplier: items" matched the
    right invoice far more often than the full summary (7/8 vs 5/8 best matches).
    """
    supplier = _value(invoice.values, "supplier_name")
    items = [d.strip() for d in invoice.line_item_descriptions if d and d.strip()]
    items = items[:MAX_LINE_ITEMS_IN_SUMMARY]
    if supplier and items:
        return f"{supplier}: {', '.join(items)}"
    return supplier or (", ".join(items) if items else None)


def invoice_chunks(invoices: Iterable[IndexedInvoice]) -> list[Chunk]:
    return [
        Chunk(
            ChunkKind.INVOICE,
            index,
            invoice_summary(invoice),
            invoice_id=invoice.id,
            semantic_text=invoice_meaning(invoice),
        )
        for index, invoice in enumerate(invoices)
    ]
