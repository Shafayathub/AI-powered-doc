"""Spreadsheets that list invoices: map recognised column headers straight to fields.

No model is needed when the headers are recognisable, so ledgers with thousands of rows
cost nothing to extract. Sheets whose headers are not recognised are treated as text.
"""

import re
from collections.abc import Sequence
from typing import Any

from worker.invoices.grounding import SourceIndex, ground_invoice
from worker.invoices.schema import ExtractionMethod, FieldSource, InvoiceRecord
from worker.invoices.segments import SourcePage

_HEADER_SCAN_ROWS = 10
_LINE_FIELDS = ("description", "quantity", "unit_price", "line_amount")

_SYNONYMS: dict[str, tuple[str, ...]] = {
    "invoice_number": (
        "invoice number",
        "invoice no",
        "invoice #",
        "invoice id",
        "invoice",
        "inv no",
        "inv #",
        "inv number",
        "bill no",
        "bill number",
        "document number",
        "doc no",
        "reference",
        "rechnungsnummer",
        "rechnung nr",
        "numero de facture",
        "numero factura",
    ),
    "invoice_date": (
        "invoice date",
        "date",
        "issue date",
        "date issued",
        "billing date",
        "document date",
        "rechnungsdatum",
        "datum",
        "date de facture",
        "fecha",
    ),
    "due_date": (
        "due date",
        "payment due",
        "due",
        "due by",
        "faelligkeit",
        "fälligkeit",
        "fälligkeitsdatum",
    ),
    "supplier_name": (
        "supplier",
        "supplier name",
        "vendor",
        "vendor name",
        "seller",
        "company",
        "payee",
        "lieferant",
        "fournisseur",
        "proveedor",
    ),
    "supplier_address": ("supplier address", "vendor address", "address"),
    "supplier_tax_id": (
        "vat number",
        "vat no",
        "vat id",
        "tax id",
        "supplier tax id",
        "tin",
        "gstin",
        "ust id",
    ),
    "customer_name": (
        "customer",
        "customer name",
        "client",
        "client name",
        "bill to",
        "buyer",
        "kunde",
    ),
    "customer_address": ("customer address", "billing address", "bill to address"),
    "po_number": ("po", "po number", "po no", "po #", "purchase order", "purchase order number"),
    "currency": ("currency", "ccy", "cur", "währung", "waehrung", "devise", "moneda"),
    "subtotal": (
        "subtotal",
        "sub total",
        "net",
        "net amount",
        "net total",
        "amount excl tax",
        "netto",
        "zwischensumme",
    ),
    "tax_amount": (
        "tax",
        "vat",
        "tax amount",
        "vat amount",
        "gst",
        "sales tax",
        "mwst",
        "ust",
        "iva",
    ),
    "total_amount": (
        "total",
        "total amount",
        "amount",
        "grand total",
        "gross",
        "gross amount",
        "amount due",
        "invoice total",
        "invoice amount",
        "betrag",
        "gesamt",
        "brutto",
        "montant",
        "importe",
    ),
    "description": (
        "description",
        "item",
        "item description",
        "product",
        "service",
        "details",
        "beschreibung",
    ),
    "quantity": ("qty", "quantity", "units", "menge"),
    "unit_price": ("unit price", "price", "rate", "unit cost", "einzelpreis"),
    "line_amount": ("line total", "line amount", "extended amount", "line value"),
}
_LOOKUP = {phrase: name for name, phrases in _SYNONYMS.items() for phrase in phrases}


def _normalise_header(cell: Any) -> str:
    text = re.sub(r"\(.*?\)", " ", str(cell or "")).casefold().replace("_", " ").replace("-", " ")
    return " ".join(re.findall(r"[#\w]+", text))


def map_headers(row: Sequence[Any]) -> dict[str, int]:
    """Column index for each recognised field; the first matching column wins."""
    mapping: dict[str, int] = {}
    for index, cell in enumerate(row):
        name = _LOOKUP.get(_normalise_header(cell))
        if name and name not in mapping:
            mapping[name] = index
    has_lines = any(name in mapping for name in ("description", "quantity", "unit_price"))
    if has_lines and "line_amount" not in mapping and "total_amount" in mapping:
        header = _normalise_header(row[mapping["total_amount"]])
        if header == "amount":
            mapping["line_amount"] = mapping.pop("total_amount")
    return mapping


def _find_header(rows: list[list[Any]]) -> tuple[int, dict[str, int]] | None:
    best: tuple[int, dict[str, int]] | None = None
    for index, row in enumerate(rows[:_HEADER_SCAN_ROWS]):
        mapping = map_headers(row)
        invoice_fields = {k for k in mapping if k not in _LINE_FIELDS}
        if len(mapping) < 2 or not invoice_fields & {"invoice_number", "total_amount"}:
            continue
        if best is None or len(mapping) > len(best[1]):
            best = (index, mapping)
    return best


def _cell(row: Sequence[Any], index: int | None) -> Any:
    if index is None or index >= len(row):
        return None
    value = row[index]
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        return int(value)  # Excel stores 1001 as 1001.0; an invoice number is "1001"
    return None if isinstance(value, str) and not value.strip() else value


def _row_text(row: Sequence[Any]) -> str:
    return " | ".join("" if cell is None else str(cell) for cell in row)


# The whole cell must be the label: "Total" is a summary line, "Total Energies Ltd" is not.
_SUMMARY_LABEL = re.compile(
    r"\s*(grand\s+|sub\s*)?(total|totals|sum|summe)\s*:?\s*$", re.IGNORECASE
)


def _is_summary_row(row: Sequence[Any], mapping: dict[str, int]) -> bool:
    """A "Total" line under the list: its label is the first text, wherever it sits."""
    first_text = next((str(c) for c in row if isinstance(c, str) and c.strip()), "")
    if not _SUMMARY_LABEL.match(first_text):
        return False
    number = _cell(row, mapping.get("invoice_number"))
    return number is None or str(number).strip() == first_text.strip()


def invoices_from_table(page: SourcePage) -> list[InvoiceRecord] | None:
    """Invoices for a sheet that lists them, or None when its headers are not recognised."""
    rows = page.table_rows or []
    found = _find_header(rows)
    if found is None:
        return None
    header_index, mapping = found
    header_text = _row_text(rows[header_index])

    groups: dict[str, list[tuple[int, list[Any]]]] = {}
    order: list[str] = []
    for offset, row in enumerate(rows[header_index + 1 :], start=header_index + 2):
        if all(_cell(row, i) is None for i in mapping.values()) or _is_summary_row(row, mapping):
            continue
        number = _cell(row, mapping.get("invoice_number"))
        # Rows sharing an invoice number are line items of one invoice; others stand alone.
        key = f"n:{number}" if number is not None and "description" in mapping else f"r:{offset}"
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append((offset, row))

    invoices: list[InvoiceRecord] = []
    for key in order:
        members = groups[key]
        raw: dict[str, Any] = {}
        for name, index in mapping.items():
            if name in _LINE_FIELDS:
                continue
            raw[name] = next((v for _, r in members if (v := _cell(r, index)) is not None), None)
        if any(name in mapping for name in ("description", "line_amount")):
            raw["line_items"] = [
                {
                    "description": _cell(r, mapping.get("description")),
                    "quantity": _cell(r, mapping.get("quantity")),
                    "unit_price": _cell(r, mapping.get("unit_price")),
                    "amount": _cell(r, mapping.get("line_amount")),
                }
                for _, r in members
            ]
        source = SourceIndex("\n".join([header_text, *(_row_text(r) for _, r in members)]))
        invoices.append(
            InvoiceRecord(
                method=ExtractionMethod.TABLE,
                fields=ground_invoice(raw, source, FieldSource.TABLE),
                page_start=page.page_number,
                page_end=page.page_number,
                sheet_name=page.sheet_name,
                source_rows=[offset for offset, _ in members],
            )
        )
    return invoices
