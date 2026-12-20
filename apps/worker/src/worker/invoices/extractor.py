"""Turns a document's extracted pages into verified invoice records."""

import asyncio
import logging
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID

from worker.invoices.grounding import SourceIndex, ground_invoice, merge
from worker.invoices.prompt import (
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    LlmInvoice,
    LlmInvoiceBatch,
    build_user_message,
)
from worker.invoices.rules import extract_with_rules
from worker.invoices.schema import (
    ExtractionMethod,
    FieldSource,
    FieldStatus,
    GroundedFields,
    InvoiceRecord,
)
from worker.invoices.segments import Segment, SourcePage, segment_pages
from worker.invoices.tables import invoices_from_table
from worker.llm.client import LlmClient, LlmUnavailableError, cache_key

logger = logging.getLogger(__name__)

BATCH_MAX_DOCUMENTS = 8
BATCH_MAX_CHARS = 16_000


class InvoiceRepository(Protocol):
    async def load_source_pages(self, document_id: UUID) -> list[SourcePage]: ...

    async def replace_invoices(self, document_id: UUID, invoices: list[InvoiceRecord]) -> None: ...

    async def touch(self, document_id: UUID) -> None:
        """Signals progress, so a long model stage is not mistaken for a crashed worker."""

    async def save_extraction_warnings(self, document_id: UUID, warnings: list[str]) -> None: ...


@dataclass
class ExtractionSummary:
    invoices: int = 0
    methods: Counter[str] = field(default_factory=Counter)
    llm_calls: int = 0
    cached_calls: int = 0
    rejected_values: int = 0
    warnings: list[str] = field(default_factory=list)

    def warn(self, warning: str) -> None:
        if warning not in self.warnings:
            self.warnings.append(warning)

    @property
    def message(self) -> str:
        methods = ", ".join(f"{n} {m.lower()}" for m, n in sorted(self.methods.items())) or "none"
        parts = [f"{self.invoices} invoice(s) ({methods})"]
        parts.append(f"{self.llm_calls} model call(s), {self.cached_calls} cached")
        if self.rejected_values:
            parts.append(f"{self.rejected_values} unverifiable value(s) discarded")
        if self.warnings:
            parts.append("warnings: " + ", ".join(self.warnings))
        return "; ".join(parts)


def _batches(segments: list[Segment]) -> Iterator[list[Segment]]:
    batch: list[Segment] = []
    size = 0
    for segment in segments:
        length = len(segment.text)
        if batch and (len(batch) >= BATCH_MAX_DOCUMENTS or size + length > BATCH_MAX_CHARS):
            yield batch
            batch, size = [], 0
        batch.append(segment)
        size += length
    if batch:
        yield batch


def _attach_line_sheets(records: list[InvoiceRecord]) -> list[InvoiceRecord]:
    """Moves rows from a line-items sheet onto the invoice they reference in another sheet.

    Workbooks often keep invoices on one sheet and their lines on another, linked only by
    invoice number. Such a lines-only record carries nothing but the number and items.
    """
    by_number: dict[object, InvoiceRecord] = {}
    for record in records:
        number = record.fields.values.get("invoice_number")
        if number is not None and not _lines_only(record):
            by_number.setdefault(number, record)
    kept: list[InvoiceRecord] = []
    for record in records:
        target = by_number.get(record.fields.values.get("invoice_number"))
        if _lines_only(record) and target is not None and target is not record:
            target.fields.line_items.extend(record.fields.line_items)
            target.fields.warnings.append(f"line_items_from_sheet:{record.sheet_name}")
            continue
        kept.append(record)
    return kept


def _lines_only(record: InvoiceRecord) -> bool:
    fields = record.fields
    extracted = [name for name in fields.status if fields.extracted(name)]
    return (
        record.method is ExtractionMethod.TABLE
        and bool(fields.line_items)
        and extracted == ["invoice_number"]
    )


def _count_rejected(fields: GroundedFields) -> int:
    return sum(state.status is FieldStatus.REJECTED for state in fields.status.values())


NOT_AN_INVOICE = "not_an_invoice"
POSSIBLE_INVOICE_SKIPPED = "possible_invoice_skipped"
_INVOICE_WORDS = re.compile(
    r"\b(invoice|inv\.?\s*no|rechnung|facture|factura|fattura|bill\s+to|amount\s+due|"
    r"total\s+due|balance\s+due|grand\s+total)\b",
    re.IGNORECASE,
)


def _skip_warning(text: str, by_rules: GroundedFields, pages: str) -> str:
    """Names a skipped segment; one that still looks like an invoice must be reviewed."""
    looks_like_invoice = by_rules.core_field_count() > 0 or _INVOICE_WORDS.search(text)
    kind = POSSIBLE_INVOICE_SKIPPED if looks_like_invoice else NOT_AN_INVOICE
    return f"{kind}:pages_{pages}"


class InvoiceExtractor:
    def __init__(
        self,
        repository: InvoiceRepository,
        llm: LlmClient | None,
        max_llm_calls_per_document: int = 50,
    ) -> None:
        self._repository = repository
        self._llm = llm
        self._max_llm_calls = max_llm_calls_per_document

    async def run(self, document_id: UUID) -> ExtractionSummary:
        pages = await self._repository.load_source_pages(document_id)
        summary = ExtractionSummary()
        records: list[InvoiceRecord] = []
        text_pages: list[SourcePage] = []
        for page in pages:
            if any(w.startswith("truncated_to_") for w in page.warnings):
                summary.warn(f"sheet_truncated:{page.sheet_name or page.page_number}")
            if page.table_rows:
                table_records = await asyncio.to_thread(invoices_from_table, page)
                if table_records is not None:
                    records.extend(table_records)
                    continue
            text_pages.append(page)

        for batch in _batches(list(segment_pages(text_pages))):
            records.extend(await self._extract_batch(batch, summary))
            await self._repository.touch(document_id)

        records = _attach_line_sheets(records)
        records.sort(key=InvoiceRecord.sort_key)
        for sequence, record in enumerate(records, start=1):
            record.sequence = sequence
            summary.methods[record.method.value] += 1
        summary.invoices = len(records)
        if not records:
            summary.warn("no_invoice_found")
        await self._repository.replace_invoices(document_id, records)
        await self._repository.save_extraction_warnings(document_id, summary.warnings)
        return summary

    async def _ask_model(
        self, documents: dict[str, str], summary: ExtractionSummary
    ) -> tuple[dict[str, LlmInvoice], str | None]:
        if self._llm is None or not self._llm.configured:
            summary.warn("llm_not_configured")
            return {}, None
        if summary.llm_calls >= self._max_llm_calls:
            summary.warn("llm_budget_exhausted")
            return {}, None
        user = build_user_message(documents)
        try:
            result = await self._llm.complete_json(
                system=SYSTEM_PROMPT,
                user=user,
                response_model=LlmInvoiceBatch,
                key=cache_key(PROMPT_VERSION, SYSTEM_PROMPT, user),
            )
        except LlmUnavailableError as error:
            logger.warning("Language model unavailable, using rules instead: %s", error)
            summary.warn("llm_unavailable")
            return {}, None
        if result.cached:
            summary.cached_calls += 1
        else:
            summary.llm_calls += 1
        answers: dict[str, LlmInvoice] = {}
        for invoice in result.value.invoices:
            if invoice.document_id in documents:
                answers.setdefault(invoice.document_id, invoice)
        return answers, result.label

    async def _extract_batch(
        self, batch: list[Segment], summary: ExtractionSummary
    ) -> list[InvoiceRecord]:
        documents = {f"D{i}": segment.text for i, segment in enumerate(batch, start=1)}
        answers, model = await self._ask_model(documents, summary)
        records: list[InvoiceRecord] = []
        for (doc_id, text), segment in zip(documents.items(), batch, strict=True):
            index = SourceIndex(text)
            by_rules = ground_invoice(extract_with_rules(text), index, FieldSource.RULES)
            answer = answers.get(doc_id)
            if answer is None and model is not None:
                summary.warn("llm_missing_result")
            pages = f"{segment.page_start}-{segment.page_end}"

            if answer is not None:
                if not answer.is_invoice and by_rules.core_field_count() < 2:
                    summary.warn(_skip_warning(text, by_rules, pages))
                    continue
                by_model = ground_invoice(answer.as_raw(), index, FieldSource.LLM)
                summary.rejected_values += _count_rejected(by_model)
                fields, method = merge(by_model, by_rules), ExtractionMethod.LLM
                if not any(fields.extracted(n) for n in fields.status) and not fields.line_items:
                    # The model took it for an invoice, but none of its values could be verified.
                    summary.warn(f"{POSSIBLE_INVOICE_SKIPPED}:pages_{pages}")
                    continue
            else:
                if by_rules.core_field_count() == 0:
                    summary.warn(_skip_warning(text, by_rules, pages))
                    continue
                fields, method = by_rules, ExtractionMethod.RULES

            if segment.truncated:
                fields.warnings.append("text_truncated")
                summary.warn(f"text_truncated:pages_{pages}")
            records.append(
                InvoiceRecord(
                    method=method,
                    fields=fields,
                    model=model if method is ExtractionMethod.LLM else None,
                    page_start=segment.page_start,
                    page_end=segment.page_end,
                    sheet_name=segment.sheet_name,
                )
            )
        return records
