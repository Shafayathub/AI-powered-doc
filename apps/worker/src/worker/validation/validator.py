"""Validates every invoice of a document and decides whether a person must review it."""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, Protocol
from uuid import UUID

from worker.validation.checks import StoredInvoice, check_invoice, money
from worker.validation.issues import Issue, IssueCode, error, warning
from worker.validation.keys import duplicate_key, invoice_number_key, supplier_key

COMPLETED = "COMPLETED"
NEEDS_REVIEW = "NEEDS_REVIEW"

_MODEL_WARNINGS = {
    "llm_not_configured": "no language model API key is configured",
    "llm_unavailable": "the language model providers were unavailable",
    "llm_budget_exhausted": "the per-document model budget was used up",
}


@dataclass(frozen=True)
class InvoiceRef:
    invoice_id: UUID
    document_id: UUID
    document_name: str
    sequence: int

    def to_json(self) -> dict[str, Any]:
        return {
            "invoiceId": str(self.invoice_id),
            "documentId": str(self.document_id),
            "documentName": self.document_name,
            "sequence": self.sequence,
        }


@dataclass(frozen=True)
class EarlierInvoice:
    """An invoice from a document uploaded before the one being validated."""

    ref: InvoiceRef
    duplicate_key: str | None
    supplier_key: str | None
    invoice_number: str | None
    total_amount: Decimal | None
    invoice_date: date | None
    currency: str | None = None


@dataclass(frozen=True)
class PossibleDuplicateQuery:
    """Supplier, date and total of an invoice, to look for the same bill without a number."""

    supplier_key: str
    invoice_date: date
    total_amount: Decimal


@dataclass
class ValidationInput:
    document_id: UUID
    extraction_warnings: list[str]
    invoices: list[StoredInvoice]
    earlier_file: InvoiceRef | None = None  # only document_id/document_name are meaningful
    document_approved: bool = False


@dataclass
class InvoiceValidation:
    invoice_id: UUID
    supplier_key: str | None
    duplicate_key: str | None
    issues: list[Issue] = field(default_factory=list)
    approved: bool = False
    version: object = None

    @property
    def needs_review(self) -> bool:
        """Errors need a person, unless one has already accepted this invoice as it is."""
        return not self.approved and any(issue.is_error for issue in self.issues)


class ValidationRepository(Protocol):
    async def load_validation_input(self, document_id: UUID) -> ValidationInput: ...

    async def find_earlier_duplicates(
        self, document_id: UUID, duplicate_keys: list[str]
    ) -> list[EarlierInvoice]:
        """Every invoice in an earlier document with one of these duplicate keys."""
        ...

    async def find_earlier_lookalikes(
        self, document_id: UUID, queries: list[PossibleDuplicateQuery]
    ) -> list[EarlierInvoice]:
        """Invoices in earlier documents with the same supplier, date and total as a query."""
        ...

    async def save_validation(
        self,
        document_id: UUID,
        results: list[InvoiceValidation],
        document_issues: list[Issue],
        guard: "SaveGuard",
    ) -> bool:
        """Saves the verdict only if nothing it was based on changed since it was read."""
        ...


@dataclass(frozen=True)
class SaveGuard:
    """What must still hold when the verdict is saved.

    statuses: the document must be in one of them (PROCESSING for a first run;
    COMPLETED/NEEDS_REVIEW for a re-validation). final_status, when given, is set in the
    same transaction. document_approved: the approval the verdict assumed.
    """

    statuses: tuple[str, ...]
    document_approved: bool
    final_status: str | None = None


@dataclass
class ValidationSummary:
    status: str
    applied: bool = True
    invoices: int = 0
    needs_review: int = 0
    errors: int = 0
    warnings: int = 0

    @property
    def message(self) -> str:
        verdict = "needs review" if self.status == NEEDS_REVIEW else "passed"
        return (
            f"{verdict}: {self.invoices} invoice(s) checked, {self.needs_review} need review "
            f"({self.errors} error(s), {self.warnings} warning(s))"
        )


def document_issues(data: ValidationInput) -> list[Issue]:
    issues: list[Issue] = []
    warnings = data.extraction_warnings
    if "no_invoice_found" in warnings:
        issues.append(error(IssueCode.NO_INVOICE_FOUND, "No invoice was found in this document."))
    for code, reason in _MODEL_WARNINGS.items():
        if code in warnings:
            issues.append(
                warning(
                    IssueCode.MODEL_UNAVAILABLE,
                    f"Some invoices were read with label rules only because {reason}.",
                    reason=code,
                )
            )
    skipped = _pages(warnings, "possible_invoice_skipped")
    if skipped:
        issues.append(
            error(
                IssueCode.PAGES_SKIPPED,
                f"Pages {', '.join(skipped)} look like an invoice, but no invoice could be read "
                "from them; check them by hand.",
                pages=skipped,
            )
        )
    other = _pages(warnings, "not_an_invoice")
    if other:
        issues.append(
            warning(
                IssueCode.PAGES_SKIPPED,
                f"Pages {', '.join(other)} were skipped because they do not look like an "
                "invoice (for example a cover letter or terms).",
                pages=other,
            )
        )
    for item in warnings:
        if item.startswith("sheet_truncated:"):
            sheet = item.split(":", 1)[1]
            issues.append(
                warning(
                    IssueCode.SHEET_TRUNCATED,
                    f"Sheet {sheet} has more rows than can be processed; later rows were skipped.",
                    sheet=sheet,
                )
            )
    if data.earlier_file is not None:
        issues.append(
            warning(
                IssueCode.DUPLICATE_FILE,
                f"The same file was already uploaded as {data.earlier_file.document_name!r}.",
                documentId=str(data.earlier_file.document_id),
                documentName=data.earlier_file.document_name,
            )
        )
    return issues


def _pages(warnings: list[str], kind: str) -> list[str]:
    prefix = f"{kind}:pages_"
    return [w.removeprefix(prefix) for w in warnings if w.startswith(prefix)]


def _duplicate_issues(
    invoices: list[StoredInvoice],
    results: dict[UUID, InvoiceValidation],
    earlier: list[EarlierInvoice],
) -> None:
    by_key: dict[str, list[StoredInvoice]] = defaultdict(list)
    for invoice in invoices:
        key = results[invoice.id].duplicate_key
        if key:
            by_key[key].append(invoice)

    for group in by_key.values():
        for invoice in group[1:]:  # the first occurrence in the document is the original
            first = group[0]
            results[invoice.id].issues.append(
                error(
                    IssueCode.DUPLICATE_IN_DOCUMENT,
                    f"Invoice {invoice.values.get('invoice_number')} from "
                    f"{invoice.values.get('supplier_name')} appears again in this document "
                    f"(first at {first.location}).",
                    "invoiceNumber",
                    sequence=first.sequence,
                )
            )

    earlier_by_key: dict[str, list[EarlierInvoice]] = defaultdict(list)
    for match in earlier:
        if match.duplicate_key:
            earlier_by_key[match.duplicate_key].append(match)

    for invoice in invoices:
        result = results[invoice.id]
        if result.duplicate_key and (matches := earlier_by_key.get(result.duplicate_key)):
            original = matches[0].ref
            result.issues.append(
                error(
                    IssueCode.DUPLICATE_INVOICE,
                    f"Invoice {invoice.values.get('invoice_number')} from "
                    f"{invoice.values.get('supplier_name')} was already received in "
                    f"{original.document_name!r}.",
                    "invoiceNumber",
                    duplicates=[m.ref.to_json() for m in matches[:10]],
                )
            )
            continue
        possible = _possible_duplicates(invoice, result, earlier)
        if possible:
            result.issues.append(
                warning(
                    IssueCode.POSSIBLE_DUPLICATE,
                    f"An invoice from the same supplier with the same date and total "
                    f"({money(invoice.amount('total_amount') or Decimal(0))}) was already "
                    f"received in {possible[0].ref.document_name!r}.",
                    duplicates=[m.ref.to_json() for m in possible[:10]],
                )
            )

    seen: dict[tuple[object, ...], StoredInvoice] = {}
    for invoice in invoices:
        lookalike = _lookalike_key(invoice, results[invoice.id])
        if lookalike is None:
            continue
        first = seen.setdefault(lookalike, invoice)
        no_number = invoice_number_key(_text(invoice.values.get("invoice_number"))) is None
        first_no_number = invoice_number_key(_text(first.values.get("invoice_number"))) is None
        if first is not invoice and (no_number or first_no_number):
            results[invoice.id].issues.append(
                warning(
                    IssueCode.POSSIBLE_DUPLICATE,
                    f"Same supplier, date and total as the invoice at {first.location} of "
                    "this document.",
                    sequence=first.sequence,
                )
            )


def _lookalike_key(invoice: StoredInvoice, result: InvoiceValidation) -> tuple[object, ...] | None:
    total, issued = invoice.amount("total_amount"), invoice.day("invoice_date")
    if result.supplier_key is None or total is None or issued is None:
        return None
    return (result.supplier_key, issued, total)


def _possible_duplicates(
    invoice: StoredInvoice, result: InvoiceValidation, earlier: list[EarlierInvoice]
) -> list[EarlierInvoice]:
    """Same supplier, date, total (and currency when both show one), where an invoice number
    is missing on either side. Two different invoice numbers mean two invoices.
    """
    key = _lookalike_key(invoice, result)
    if key is None:
        return []
    own_number = invoice_number_key(_text(invoice.values.get("invoice_number")))
    currency = _text(invoice.values.get("currency"))
    return [
        match
        for match in earlier
        if (match.supplier_key, match.invoice_date, match.total_amount) == key
        and (currency is None or match.currency is None or match.currency == currency)
        and (own_number is None or invoice_number_key(match.invoice_number) is None)
    ]


def _text(value: object) -> str | None:
    return value if isinstance(value, str) else None


class DocumentValidator:
    def __init__(self, repository: ValidationRepository, today: date | None = None) -> None:
        self._repository = repository
        self._today = today

    async def run(self, document_id: UUID, *, revalidation: bool = False) -> ValidationSummary:
        """Validates the document's invoices and stores the verdict.

        A first run happens while the document is PROCESSING; the caller sets the final status.
        A re-validation (after a correction) sets the status itself. Either way the verdict is
        dropped (applied=False) if a reviewer changed or approved something meanwhile, or the
        document is being reprocessed: a newer job, or the reviewer's action, wins.
        """
        data = await self._repository.load_validation_input(document_id)
        today = self._today or datetime.now(UTC).date()

        results: dict[UUID, InvoiceValidation] = {}
        for invoice in data.invoices:
            supplier = _text(invoice.values.get("supplier_name"))
            number = _text(invoice.values.get("invoice_number"))
            results[invoice.id] = InvoiceValidation(
                invoice.id,
                supplier_key(supplier),
                duplicate_key(supplier, number),
                check_invoice(invoice, today),
                approved=invoice.approved,
                version=invoice.version,
            )

        duplicate_keys = sorted({r.duplicate_key for r in results.values() if r.duplicate_key})
        queries = sorted(
            {
                PossibleDuplicateQuery(*key)  # type: ignore[arg-type]
                for invoice in data.invoices
                if (key := _lookalike_key(invoice, results[invoice.id])) is not None
            },
            key=lambda q: (q.supplier_key, q.invoice_date, q.total_amount),
        )
        earlier = []
        if duplicate_keys:
            earlier += await self._repository.find_earlier_duplicates(document_id, duplicate_keys)
        if queries:
            earlier += await self._repository.find_earlier_lookalikes(document_id, queries)
        unique = list({match.ref.invoice_id: match for match in earlier}.values())
        _duplicate_issues(data.invoices, results, unique)

        doc_issues = document_issues(data)
        ordered = [results[invoice.id] for invoice in data.invoices]
        all_issues = [i for r in ordered for i in r.issues] + doc_issues
        document_errors = any(i.is_error for i in doc_issues) and not data.document_approved
        needs_review = any(r.needs_review for r in ordered) or document_errors
        status = NEEDS_REVIEW if needs_review else COMPLETED
        guard = SaveGuard(
            statuses=(COMPLETED, NEEDS_REVIEW) if revalidation else ("PROCESSING",),
            document_approved=data.document_approved,
            final_status=status if revalidation else None,
        )
        applied = await self._repository.save_validation(document_id, ordered, doc_issues, guard)
        return ValidationSummary(
            status=status,
            applied=applied,
            invoices=len(ordered),
            needs_review=sum(r.needs_review for r in ordered),
            errors=sum(i.is_error for i in all_issues),
            warnings=sum(not i.is_error for i in all_issues),
        )
