"""Locale-tolerant parsing of amounts and dates as they appear on real invoices."""

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

# A run of digits with optional grouping/decimal separators: 1200, 1,200.00, 1.200,00, 1'200.50
_NUMBER = re.compile(r"(?<![\w.,'])(\(?-?)(\d+(?:[.,']\d+)*)(\)?)")

_MONTHS = {
    name: number
    for number, names in enumerate(
        [
            ("jan", "january", "januar", "janvier", "enero"),
            ("feb", "february", "februar", "fevrier", "février", "febrero"),
            ("mar", "march", "märz", "maerz", "mars", "marzo"),
            ("apr", "april", "avril", "abril"),
            ("may", "mai", "mayo"),
            ("jun", "june", "juni", "juin", "junio"),
            ("jul", "july", "juli", "juillet", "julio"),
            ("aug", "august", "aout", "août", "agosto"),
            ("sep", "sept", "september", "septembre", "septiembre"),
            ("oct", "october", "oktober", "octobre", "octubre"),
            ("nov", "november", "novembre", "noviembre"),
            ("dec", "december", "dezember", "decembre", "décembre", "diciembre"),
        ],
        start=1,
    )
    for name in names
}
_MONTH = r"([a-zäéû]{3,9})\.?"
_ISO_DATE = re.compile(r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)")
_NUMERIC_DATE = re.compile(r"(?<!\d)(\d{1,2})([-/.])(\d{1,2})\2(\d{4}|\d{2})(?!\d)")
_DAY_MONTH_YEAR = re.compile(
    rf"(?<!\d)(\d{{1,2}})(?:st|nd|rd|th)?[\s\-./]*{_MONTH}[\s\-.,/]*(\d{{4}}|\d{{2}})(?!\d)",
    re.IGNORECASE,
)
_MONTH_DAY_YEAR = re.compile(
    rf"(?<![a-z]){_MONTH}[\s\-.]*(\d{{1,2}})(?:st|nd|rd|th)?,?[\s\-./]*(\d{{4}})(?!\d)",
    re.IGNORECASE,
)


def _decimal(text: str) -> Decimal | None:
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def amount_readings(token: str) -> list[Decimal]:
    """Every plausible value of a printed number, most likely first.

    "1,200" could be one thousand two hundred or (in much of Europe) one point two, so
    both readings are returned. Thousands separators win when three digits follow.
    """
    digits = token.replace("'", "")
    has_comma, has_dot = "," in digits, "." in digits
    if not has_comma and not has_dot:
        value = _decimal(digits)
        return [value] if value is not None else []
    if has_comma and has_dot:
        decimal_sep = "," if digits.rfind(",") > digits.rfind(".") else "."
        group_sep = "." if decimal_sep == "," else ","
        value = _decimal(digits.replace(group_sep, "").replace(decimal_sep, "."))
        return [value] if value is not None else []
    sep = "," if has_comma else "."
    parts = digits.split(sep)
    if len(parts) > 2:
        value = _decimal("".join(parts))
        return [value] if value is not None else []
    whole, fraction = parts
    as_decimal = _decimal(f"{whole}.{fraction}")
    as_grouped = _decimal(whole + fraction)
    readings = [as_grouped, as_decimal] if len(fraction) == 3 else [as_decimal]
    return [r for r in readings if r is not None]


def _signed(readings: list[Decimal], prefix: str, suffix: str) -> list[Decimal]:
    negative = "-" in prefix or (prefix.startswith("(") and suffix == ")")
    return [-r if negative else r for r in readings]


# NUMERIC(18,4) holds up to 14 integer digits; longer numbers are IDs, not amounts.
MAX_AMOUNT = Decimal(10) ** 14
_QUANTUM = Decimal("0.0001")


def _bounded(value: Decimal | None) -> Decimal | None:
    if value is None or not value.is_finite() or abs(value) >= MAX_AMOUNT:
        return None
    exponent = value.as_tuple().exponent
    return value.quantize(_QUANTUM) if isinstance(exponent, int) and exponent < -4 else value


def numbers_in(text: str) -> set[Decimal]:
    """All values any number in the text could stand for (dates included)."""
    found: set[Decimal] = set()
    for match in _NUMBER.finditer(text):
        found.update(_signed(amount_readings(match.group(2)), match.group(1), match.group(3)))
    return found


def printed_amounts(text: str) -> dict[Decimal, bool]:
    """Signed values printed in the text, outside dates, mapped to "is the likely reading".

    "1,200" maps 1200 -> True and 1.2 -> False: a value matching only an unlikely reading
    of a number is not good enough to confirm an amount.
    """
    date_spans = [(start, end) for start, end, _ in _scan_dates(text)]
    found: dict[Decimal, bool] = {}
    for match in _NUMBER.finditer(text):
        start, end = match.span(2)
        if any(s <= start and end <= e for s, e in date_spans):
            continue
        readings = _signed(amount_readings(match.group(2)), match.group(1), match.group(3))
        for position, reading in enumerate(readings):
            found[reading] = found.get(reading, False) or position == 0
    return found


def parse_amount(value: object) -> Decimal | None:
    """Normalises one amount (a number or text such as "$1,200.00" or "1.200,00 €")."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int | float | Decimal):
        return _bounded(_decimal(str(value)))
    matches = list(_NUMBER.finditer(str(value)))
    if len(matches) != 1:
        return None
    match = matches[0]
    readings = _signed(amount_readings(match.group(2)), match.group(1), match.group(3))
    return _bounded(readings[0]) if readings else None


def _year(text: str) -> int:
    year = int(text)
    if len(text) == 2:
        year += 2000 if year < 70 else 1900
    return year


def _make(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _scan_dates(text: str) -> list[tuple[int, int, tuple[date, ...]]]:
    """(start, end, readings) for each date in the text, in reading order."""
    found: list[tuple[int, int, tuple[date, ...]]] = []

    def add(span: tuple[int, int], readings: list[date | None]) -> None:
        if any(start < span[1] and span[0] < end for start, end, _ in found):
            return
        unique = tuple(dict.fromkeys(r for r in readings if r is not None))
        if unique:
            found.append((span[0], span[1], unique))

    for m in _ISO_DATE.finditer(text):
        add(m.span(), [_make(int(m[1]), int(m[2]), int(m[3]))])
    for m in _DAY_MONTH_YEAR.finditer(text):
        month = _MONTHS.get(m[2].lower())
        if month:
            add(m.span(), [_make(_year(m[3]), month, int(m[1]))])
    for m in _MONTH_DAY_YEAR.finditer(text):
        month = _MONTHS.get(m[1].lower())
        if month:
            add(m.span(), [_make(_year(m[3]), month, int(m[2]))])
    for m in _NUMERIC_DATE.finditer(text):
        first, second, year = int(m[1]), int(m[3]), _year(m[4])
        day_first = _make(year, second, first)
        # Dotted dates (03.04.2024) are a day-first convention; slashes and dashes vary.
        add(m.span(), [day_first] if m[2] == "." else [day_first, _make(year, first, second)])
    return sorted(found)


def date_mentions(text: str) -> list[tuple[str, tuple[date, ...]]]:
    """Each date written in the text, in reading order, with every valid reading of it.

    A tuple with two entries is ambiguous: 03/04/2024 is 3 April or 4 March.
    """
    return [(text[start:end], readings) for start, end, readings in _scan_dates(text)]


def date_readings(text: str) -> list[tuple[date, ...]]:
    return [readings for _, readings in date_mentions(text)]


def parse_date(value: object) -> tuple[date, ...]:
    """Readings of a single date value; empty when it is not a date."""
    if isinstance(value, datetime):
        return (value.date(),)
    if isinstance(value, date):
        return (value,)
    if value is None:
        return ()
    readings = date_readings(str(value))
    return readings[0] if len(readings) == 1 else ()
