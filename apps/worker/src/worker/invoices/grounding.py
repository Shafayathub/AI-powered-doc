"""Checks proposed invoice values against the text they supposedly came from.

Language models sometimes return plausible values that are not in the document. Every
proposed value is accepted only if it can be found in the source text; otherwise it is
discarded and recorded as rejected, so nothing invented reaches the database.
"""

import re
import unicodedata
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from functools import cached_property
from typing import Any

from worker.invoices.parsing import date_readings, parse_amount, parse_date, printed_amounts
from worker.invoices.schema import (
    AMOUNT_FIELDS,
    CURRENCY_FIELD,
    DATE_FIELDS,
    TEXT_FIELDS,
    FieldSource,
    FieldState,
    FieldStatus,
    GroundedFields,
    LineItem,
)

_TOKEN = re.compile(r"[0-9a-z\u00c0-\u024f\u0370-\u1fff\u3040-\uffef]+")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_AMOUNT_TOLERANCE = Decimal("0.005")
_MAX_TEXT_LENGTH = 500
# Share of a name's or address's words that must appear in the source (lines wrap and reorder).
_FUZZY_TOKEN_SHARE = 0.8
# Identifiers must match exactly: one wrong digit makes a different invoice.
_EXACT_FIELDS = frozenset({"invoice_number", "po_number", "supplier_tax_id"})
_UNAMBIGUOUS_SYMBOLS = {
    "€": "EUR",
    "£": "GBP",
    "₹": "INR",
    "৳": "BDT",
    "₩": "KRW",
    "₽": "RUB",
    "₺": "TRY",
    "₪": "ILS",
    "₫": "VND",
}
# ISO 4217 codes worth recognising when printed (avoids taking "VAT" or "INV" for a code).
_ISO_CODES = frozenset(
    [
        "AED",
        "ARS",
        "AUD",
        "BDT",
        "BGN",
        "BHD",
        "BRL",
        "CAD",
        "CHF",
        "CLP",
        "CNY",
        "COP",
        "CZK",
        "DKK",
        "EGP",
        "EUR",
        "GBP",
        "GHS",
        "HKD",
        "HUF",
        "IDR",
        "ILS",
        "INR",
        "ISK",
        "JOD",
        "JPY",
        "KES",
        "KRW",
        "KWD",
        "LKR",
        "MAD",
        "MXN",
        "MYR",
        "NGN",
        "NOK",
        "NPR",
        "NZD",
        "OMR",
        "PEN",
        "PHP",
        "PKR",
        "PLN",
        "QAR",
        "RON",
        "RSD",
        "RUB",
        "SAR",
        "SEK",
        "SGD",
        "THB",
        "TND",
        "TRY",
        "TWD",
        "UAH",
        "UGX",
        "USD",
        "UYU",
        "VND",
        "XAF",
        "XOF",
        "ZAR",
    ]
)
# Symbols shared by several currencies: the code must be printed to be sure.
_SHARED_SYMBOLS = {
    "$": ("USD", "CAD", "AUD", "NZD", "SGD", "HKD", "MXN"),
    "¥": ("JPY", "CNY"),
}


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(unicodedata.normalize("NFKC", text).casefold())


def _clean(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(_CONTROL.sub(" ", str(value)).split())[:_MAX_TEXT_LENGTH]


def _phrase(tokens: list[str]) -> str:
    return f" {' '.join(tokens)} "


class SourceIndex:
    """Pre-computed views of a source text for fast repeated lookups."""

    def __init__(self, text: str) -> None:
        self.text = text

    @cached_property
    def tokens(self) -> list[str]:
        return _tokens(self.text)

    @cached_property
    def token_set(self) -> frozenset[str]:
        return frozenset(self.tokens)

    @cached_property
    def joined(self) -> str:
        return _phrase(self.tokens)

    @cached_property
    def amounts(self) -> dict[Decimal, bool]:
        return printed_amounts(self.text)

    @cached_property
    def lines(self) -> list[tuple[str, dict[Decimal, bool]]]:
        """Each non-empty line as tokens and printed amounts."""
        raw = [line for line in self.text.splitlines() if line.strip()]
        return [(_phrase(_tokens(line)), printed_amounts(line)) for line in raw]

    @cached_property
    def dates(self) -> dict[date, bool]:
        """Every date reading in the text, mapped to whether it came from an ambiguous date."""
        found: dict[date, bool] = {}
        for readings in date_readings(self.text):
            for reading in readings:
                found[reading] = found.get(reading, False) or len(readings) > 1
        return found

    def contains_text(self, value: str, exact: bool = False) -> bool:
        tokens = _tokens(value)
        if not tokens:
            return False
        if _phrase(tokens) in self.joined:
            return True
        if exact or len(tokens) < 3:
            return False
        # Names and addresses may wrap or reorder, but every number in them must be printed.
        if any(any(ch.isdigit() for ch in t) and t not in self.token_set for t in tokens):
            return False
        present = sum(token in self.token_set for token in tokens)
        return present / len(tokens) >= _FUZZY_TOKEN_SHARE

    def contains_amount(self, value: Decimal, amounts: dict[Decimal, bool] | None = None) -> bool:
        """True when the value is the likely reading of a number printed outside a date."""
        printed = self.amounts if amounts is None else amounts
        return any(likely and abs(n - value) <= _AMOUNT_TOLERANCE for n, likely in printed.items())

    @cached_property
    def currency_codes(self) -> frozenset[str]:
        found = re.findall(r"(?<![A-Za-z])([A-Z]{3})(?![A-Za-z])", self.text)
        return frozenset(code for code in found if code in _ISO_CODES)

    def line_with(self, description: str | None, amounts: list[Decimal]) -> bool:
        """True when all amounts sit on one line with the description.

        The description may also be on the line above when that line is text only, for
        descriptions that wrap above their numbers.
        """
        phrase = _phrase(_tokens(description)) if description else None
        for i, (tokens, printed) in enumerate(self.lines):
            if not all(self.contains_amount(a, printed) for a in amounts):
                continue
            if phrase is None or phrase in tokens:
                return True
            if i > 0 and not self.lines[i - 1][1]:
                above = self.lines[i - 1][0].rstrip() + tokens
                if phrase in above:
                    return True
        return False


def _missing() -> FieldState:
    return FieldState(FieldStatus.MISSING)


def _rejected(source: FieldSource, value: Any) -> FieldState:
    return FieldState(FieldStatus.REJECTED, source, rejected_value=_clean(value))


def _ground_text(
    raw: Any, index: SourceIndex, source: FieldSource, name: str
) -> tuple[str | None, FieldState]:
    value = _clean(raw)
    if not value:
        return None, _missing()
    if index.contains_text(value, exact=name in _EXACT_FIELDS):
        return value, FieldState(FieldStatus.EXTRACTED, source)
    return None, _rejected(source, raw)


def _ground_amount(
    raw: Any, index: SourceIndex, source: FieldSource
) -> tuple[Decimal | None, FieldState]:
    value = parse_amount(raw)
    if value is None:
        return None, (_missing() if raw in (None, "") else _rejected(source, raw))
    if index.contains_amount(value):
        return value, FieldState(FieldStatus.EXTRACTED, source)
    return None, _rejected(source, raw)


def _ground_date(
    raw: Any, index: SourceIndex, source: FieldSource
) -> tuple[date | None, FieldState]:
    if raw in (None, ""):
        return None, _missing()
    readings = parse_date(raw)
    if not readings or not any(r in index.dates for r in readings):
        return None, _rejected(source, raw)
    if len(readings) == 1 and not index.dates[readings[0]]:
        return readings[0], FieldState(FieldStatus.EXTRACTED, source)
    # 03/04/2024 is 3 April or 4 March. Whoever proposed a reading, a person must decide.
    chosen = readings[0]
    candidates = readings if len(readings) > 1 else (chosen, *_other_readings(chosen, index))
    return None, FieldState(
        FieldStatus.AMBIGUOUS, source, candidates=tuple(d.isoformat() for d in candidates)
    )


def _other_readings(chosen: date, index: SourceIndex) -> list[date]:
    """The alternative readings of the printed date a proposed value matches."""
    for readings in date_readings(index.text):
        if chosen in readings and len(readings) > 1:
            return [d for d in readings if d != chosen]
    return []


def _ground_currency(
    raw: Any, index: SourceIndex, source: FieldSource
) -> tuple[str | None, FieldState]:
    code = _clean(raw).upper()
    if not code:
        return None, _missing()
    if not re.fullmatch(r"[A-Z]{3}", code):
        return None, _rejected(source, raw)
    if code in index.currency_codes:
        return code, FieldState(FieldStatus.EXTRACTED, source)
    if index.currency_codes:
        return None, _rejected(source, raw)  # a different currency code is printed
    if any(
        symbol in index.text and mapped == code for symbol, mapped in _UNAMBIGUOUS_SYMBOLS.items()
    ):
        return code, FieldState(FieldStatus.EXTRACTED, source)
    for symbol, codes in _SHARED_SYMBOLS.items():
        if symbol in index.text and code in codes:
            # "$" alone could be US, Canadian, Australian... dollars; a person must decide.
            ordered = (code, *(c for c in codes if c != code))
            return None, FieldState(FieldStatus.AMBIGUOUS, source, candidates=ordered)
    return None, _rejected(source, raw)


def _ground_line_items(raw_items: Any, index: SourceIndex, warnings: list[str]) -> list[LineItem]:
    """Keeps items whose description and amounts are printed together on one line."""
    if not isinstance(raw_items, list):
        return []
    items: list[LineItem] = []
    dropped = 0
    for raw in raw_items:
        if not isinstance(raw, Mapping):
            dropped += 1
            continue
        description = _clean(raw.get("description")) or None
        values = [parse_amount(raw.get(key)) for key in ("quantity", "unit_price", "amount")]
        present = [v for v in values if v is not None]
        if (description is None and not present) or not index.line_with(description, present):
            dropped += 1
            continue
        items.append(LineItem(description, *values))
    if dropped:
        warnings.append(f"line_items_dropped:{dropped}")
    return items


def ground_invoice(
    raw: Mapping[str, Any], source_text: str | SourceIndex, source: FieldSource
) -> GroundedFields:
    """Keeps only values that can be found in the source text."""
    index = source_text if isinstance(source_text, SourceIndex) else SourceIndex(source_text)
    result = GroundedFields()
    for name in TEXT_FIELDS:
        result.values[name], result.status[name] = _ground_text(raw.get(name), index, source, name)
    for name in DATE_FIELDS:
        result.values[name], result.status[name] = _ground_date(raw.get(name), index, source)
    for name in AMOUNT_FIELDS:
        result.values[name], result.status[name] = _ground_amount(raw.get(name), index, source)
    result.values[CURRENCY_FIELD], result.status[CURRENCY_FIELD] = _ground_currency(
        raw.get(CURRENCY_FIELD), index, source
    )
    result.line_items = _ground_line_items(raw.get("line_items"), index, result.warnings)
    return result


# When the model returned nothing for a field, only these label patterns are precise enough
# to fill it; a rule-read amount or date could belong to a different field.
_SAFE_TO_FILL_WHEN_MISSING = frozenset({"invoice_number", "po_number", "supplier_tax_id"})


def merge(primary: GroundedFields, fallback: GroundedFields) -> GroundedFields:
    """Fills fields the primary result got wrong, or safely lacks, with confirmed values."""
    merged = GroundedFields(
        values=dict(primary.values),
        status=dict(primary.status),
        line_items=primary.line_items,
        warnings=list(primary.warnings),
    )
    for name, state in fallback.status.items():
        if state.status is not FieldStatus.EXTRACTED or primary.extracted(name):
            continue
        current = primary.status.get(name)
        rejected = current is not None and current.status is FieldStatus.REJECTED
        if rejected or (
            name in _SAFE_TO_FILL_WHEN_MISSING
            and current is not None
            and current.status is FieldStatus.MISSING
        ):
            merged.values[name] = fallback.values[name]
            merged.status[name] = state
    return merged
