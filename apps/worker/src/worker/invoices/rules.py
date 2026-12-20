"""Label-based extraction: the free, offline fallback when no language model is available.

It reads fields that sit next to a recognisable label ("Invoice No:", "Total:"). It never
fills fields it cannot see, and its output goes through the same grounding as the model's.
"""

import re
from typing import Any

from worker.invoices.parsing import date_mentions

_NUMBER_TOKEN = re.compile(r"\(?-?\d+(?:[.,']\d+)*\)?")

INVOICE_NUMBER = re.compile(
    r"\b(?:invoice|inv|bill|receipt|rechnung|facture|factura)\s*"
    r"(?:no\.?|nr\.?|number|num\.?|#|id|n°|nº)?\s*[:#.\-]?\s*"
    # The value must contain a digit, so a heading such as "INVOICE" cannot swallow the label
    # "Invoice No:" that follows and leave "INV-123" to be read as "123".
    r"(?P<value>(?=[A-Z0-9\-/._]*\d)[A-Z0-9][A-Z0-9\-/._]{1,40})",
    re.IGNORECASE,
)
_INVOICE_DATE = re.compile(
    # "(?<!due )date": a bare "Date" label, but never the "date" of "Due Date".
    r"\b(?:invoice\s*date|date\s*of\s*issue|issue\s*date|issued(?:\s*on)?|rechnungsdatum|"
    r"(?<!due )(?<!due)(?<!due\t)date)\b\s*[:\-]?\s*(?P<rest>.+)",
    re.IGNORECASE,
)
_DUE_DATE = re.compile(
    r"\b(?:due\s*date|payment\s*due|due\s*by|due|fällig(?:keitsdatum)?)\b\s*[:\-]?\s*(?P<rest>.+)",
    re.IGNORECASE,
)
_SUBTOTAL = re.compile(
    r"\b(?:sub\s*-?\s*total|net\s*(?:amount|total)?|zwischensumme)\b(?P<rest>.*)", re.IGNORECASE
)
_TAX = re.compile(r"\b(?:tax|vat|gst|hst|mwst|ust|iva)\b(?P<rest>.*)", re.IGNORECASE)
_TOTAL = re.compile(
    r"(?<!sub)(?<!sub\s)(?<!net\s)(?<!net)\b(?:grand\s*total|total\s*(?:due|amount|payable)?|amount\s*(?:due|payable)|"
    r"balance\s*due|gesamtbetrag|summe)\b(?P<rest>.*)",
    re.IGNORECASE,
)
# A label at the start of a line: "Bill to: Hooli", "Customer: Hooli", not "Dear customer, ...".
_CUSTOMER = re.compile(
    r"^\s*(?:(?:bill(?:ed)?\s*to|sold\s*to|invoice\s*to)\b\s*[:\-]?"
    r"|(?:customer|client)(?:\s*name)?\s*:)\s*(?P<rest>\w.*)",
    re.IGNORECASE,
)
_TAX_ID = re.compile(
    r"\b(?:vat\s*(?:no|number|id|reg(?:istration)?)|tax\s*id|tin|gstin|ein|abn|ust-?id(?:nr)?)"
    r"\.?\s*[:#]?\s*(?P<value>[A-Z]{0,3}[\s\-]?[0-9][0-9A-Z\s\-]{4,20}[0-9A-Z])",
    re.IGNORECASE,
)
_PO_NUMBER = re.compile(
    r"\b(?:p\.?\s*o\.?|purchase\s*order)\s*(?:no\.?|number|#)?\s*[:#]?\s*(?P<value>[A-Z0-9][A-Z0-9\-/]{1,30})",
    re.IGNORECASE,
)
_CURRENCY_CODE = re.compile(
    r"\b(USD|EUR|GBP|INR|JPY|CNY|CAD|AUD|CHF|SEK|NOK|DKK|PLN|BDT|SGD|HKD|NZD|ZAR|AED|SAR|BRL|MXN)\b"
)
_CURRENCY_SYMBOL = {"$": "USD", "€": "EUR", "£": "GBP", "₹": "INR", "৳": "BDT"}
_HEADER_WORDS = re.compile(
    r"^(?:tax\s+)?(?:invoice|receipt|bill|statement|quotation|rechnung|facture|factura)\b",
    re.IGNORECASE,
)
_LABEL_LINE = re.compile(
    r"\b(invoice|date|due|total|tax|vat|bill|page|phone|tel|fax|email|www\.|http|qty|amount)\b",
    re.IGNORECASE,
)


def _last_amount(text: str) -> str | None:
    """The last number on a line, skipping percentages such as the 20 in "Tax (20%)"."""
    tokens = [
        m
        for m in _NUMBER_TOKEN.finditer(text)
        if not text[m.end() : m.end() + 2].lstrip().startswith("%")
    ]
    return tokens[-1].group(0) if tokens else None


def _first_date(text: str) -> str | None:
    """The first date on a line, as written, so ambiguity survives to grounding."""
    mentions = date_mentions(text)
    return mentions[0][0] if mentions else None


def find_invoice_number(text: str) -> str | None:
    for match in INVOICE_NUMBER.finditer(text):
        value = match.group("value").rstrip(".-/")
        if any(ch.isdigit() for ch in value) and not re.fullmatch(r"\d{1,2}", value):
            return value
    return None


def _supplier_guess(lines: list[str]) -> str | None:
    """The first line that reads like a company name rather than a label."""
    for line in lines[:6]:
        if _HEADER_WORDS.match(line) or _LABEL_LINE.search(line) or ":" in line:
            continue
        if sum(ch.isalpha() for ch in line) >= 3 and len(line) <= 80:
            return line
    return None


def extract_with_rules(text: str) -> dict[str, Any]:
    """Raw field proposals from label patterns; unseen fields are simply absent."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    found: dict[str, Any] = {}

    def first(pattern: re.Pattern[str], name: str, convert: Any) -> None:
        if name in found:
            return
        for line in lines:
            match = pattern.search(line)
            if match and (value := convert(match)) is not None:
                found[name] = value
                return

    if number := find_invoice_number(text):
        found["invoice_number"] = number
    first(_DUE_DATE, "due_date", lambda m: _first_date(m.group("rest")))
    first(
        _INVOICE_DATE,
        "invoice_date",
        lambda m: (
            None
            if re.search(r"\bdue\b", m.group(0), re.IGNORECASE)
            else _first_date(m.group("rest"))
        ),
    )
    first(_SUBTOTAL, "subtotal", lambda m: _last_amount(m.group("rest")))
    first(_TOTAL, "total_amount", lambda m: _last_amount(m.group("rest")))
    first(
        _TAX,
        "tax_amount",
        # "VAT No: GB123..." and "USt-IdNr.: DE..." are tax IDs, not tax amounts.
        # "TAX INVOICE No. 10045" is a title, not a tax amount.
        lambda m: (
            None
            if _TAX_ID.search(m.string) or re.search(r"\binvoice\b", m.string, re.IGNORECASE)
            else _last_amount(m.group("rest"))
        ),
    )
    first(_CUSTOMER, "customer_name", lambda m: m.group("rest").strip() or None)
    first(_TAX_ID, "supplier_tax_id", lambda m: m.group("value").strip())
    first(_PO_NUMBER, "po_number", lambda m: m.group("value"))

    if match := _CURRENCY_CODE.search(text):
        found["currency"] = match.group(1)
    else:
        for symbol, code in _CURRENCY_SYMBOL.items():
            if symbol in text:
                found["currency"] = code
                break
    # A company-name guess is only worth making on something that looks like an invoice.
    invoice_signals = ("invoice_number", "invoice_date", "total_amount", "subtotal")
    if any(name in found for name in invoice_signals) and (supplier := _supplier_guess(lines)):
        found["supplier_name"] = supplier
    return found
