from datetime import date
from decimal import Decimal

import pytest

from worker.invoices.parsing import date_mentions, numbers_in, parse_amount, parse_date


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1,200.00", Decimal("1200.00")),
        ("1.200,00", Decimal("1200.00")),
        ("$1,200.00", Decimal("1200.00")),
        ("1.200,00 €", Decimal("1200.00")),
        ("1'250.50", Decimal("1250.50")),
        ("1,234,567.89", Decimal("1234567.89")),
        ("85,5", Decimal("85.5")),
        ("1,200", Decimal("1200")),  # three digits after the separator: thousands
        ("(85.50)", Decimal("-85.50")),
        ("-12", Decimal("-12")),
        (85.5, Decimal("85.5")),
        (1200, Decimal("1200")),
    ],
)
def test_parse_amount_handles_common_formats(text: object, expected: Decimal) -> None:
    assert parse_amount(text) == expected


@pytest.mark.parametrize("text", [None, "", "n/a", "10.00 and 20.00", True])
def test_parse_amount_refuses_non_amounts(text: object) -> None:
    assert parse_amount(text) is None


def test_numbers_in_keeps_every_reading_of_ambiguous_numbers() -> None:
    assert {Decimal("1200"), Decimal("1.200")} <= numbers_in("Total 1,200")


def test_numbers_in_finds_amounts_next_to_percentages() -> None:
    assert {Decimal("20"), Decimal("200.00")} <= numbers_in("Tax (20%): 200.00")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2024-03-15", (date(2024, 3, 15),)),
        ("2024-03-15T00:00:00", (date(2024, 3, 15),)),
        ("15/03/2024", (date(2024, 3, 15),)),
        ("03/15/2024", (date(2024, 3, 15),)),
        ("15 March 2024", (date(2024, 3, 15),)),
        ("March 15th, 2024", (date(2024, 3, 15),)),
        ("15-Mar-24", (date(2024, 3, 15),)),
        ("3. März 2024", (date(2024, 3, 3),)),
        ("03.04.2024", (date(2024, 4, 3),)),  # dotted: always day first
        ("03/04/2024", (date(2024, 4, 3), date(2024, 3, 4))),  # genuinely ambiguous
    ],
)
def test_parse_date_returns_every_valid_reading(text: str, expected: tuple[date, ...]) -> None:
    assert parse_date(text) == expected


def test_parse_date_refuses_non_dates() -> None:
    assert parse_date("INV-2024-0042") == ()
    assert parse_date("31/31/2024") == ()


def test_date_mentions_are_in_reading_order() -> None:
    mentions = date_mentions("Due 2024-04-15, issued 15 March 2024")
    assert [text for text, _ in mentions] == ["2024-04-15", "15 March 2024"]


def test_parse_date_accepts_datetimes() -> None:
    from datetime import datetime

    assert parse_date(datetime(2024, 3, 5, 14, 30)) == (date(2024, 3, 5),)


def test_printed_amounts_skip_dates_and_rank_readings() -> None:
    from worker.invoices.parsing import printed_amounts

    amounts = printed_amounts("Date 03/04/2024 Total 1,200")
    assert Decimal("4") not in amounts and Decimal("2024") not in amounts
    assert amounts[Decimal("1200")] is True
    assert amounts[Decimal("1.200")] is False
