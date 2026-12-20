from datetime import date
from decimal import Decimal

from worker.invoices.grounding import SourceIndex, ground_invoice, merge
from worker.invoices.schema import FieldSource, FieldStatus

from .factories import INVOICE_LINES

TEXT = "\n".join(INVOICE_LINES)


def _status(result: object, name: str) -> FieldStatus:
    return result.status[name].status  # type: ignore[attr-defined]


def test_values_found_in_the_source_are_kept() -> None:
    result = ground_invoice(
        {
            "invoice_number": "INV-2024-0042",
            "invoice_date": "2024-03-15",
            "supplier_name": "ACME Supplies Ltd",
            "customer_name": "Globex Corporation",
            "subtotal": 1000.0,
            "tax_amount": 200,
            "total_amount": "1,200.00",
            "currency": "usd",
        },
        TEXT,
        FieldSource.LLM,
    )
    assert result.values["invoice_number"] == "INV-2024-0042"
    assert result.values["invoice_date"] == date(2024, 3, 15)
    assert result.values["total_amount"] == Decimal("1200.00")
    assert result.values["currency"] == "USD"
    assert result.core_field_count() == 4


def test_invented_values_are_rejected_and_recorded() -> None:
    result = ground_invoice(
        {
            "supplier_name": "Acme Corporation Inc",
            "total_amount": 1250.0,
            "invoice_date": "2024-03-16",
            "currency": "EUR",
            "po_number": "PO-7781",
        },
        TEXT,
        FieldSource.LLM,
    )
    for name in ("supplier_name", "total_amount", "invoice_date", "currency", "po_number"):
        assert result.values[name] is None
        assert _status(result, name) is FieldStatus.REJECTED
    assert result.status["total_amount"].rejected_value == "1250.0"


def test_absent_values_are_missing_not_rejected() -> None:
    result = ground_invoice({"supplier_address": None, "due_date": None}, TEXT, FieldSource.LLM)
    assert _status(result, "supplier_address") is FieldStatus.MISSING
    assert _status(result, "due_date") is FieldStatus.MISSING
    assert _status(result, "subtotal") is FieldStatus.MISSING


def test_text_matching_ignores_case_punctuation_and_line_breaks() -> None:
    index = SourceIndex("Müller Bürobedarf GmbH\nHauptstr. 12,\n10115 Berlin")
    assert index.contains_text("MÜLLER BÜROBEDARF GMBH")
    assert index.contains_text("Hauptstr. 12, 10115 Berlin")
    assert not index.contains_text("Müller Office Supplies")


def test_short_values_must_match_exactly() -> None:
    index = SourceIndex("Invoice INV-42 for ACME")
    assert not index.contains_text("INV-43")


def _currency(value: str, text: str) -> tuple[str | None, FieldStatus]:
    result = ground_invoice({"currency": value}, text, FieldSource.LLM)
    return result.values["currency"], result.status["currency"].status  # type: ignore[return-value]


def test_unambiguous_currency_symbols_ground_their_codes() -> None:
    assert _currency("EUR", "Total: 201,11 €") == ("EUR", FieldStatus.EXTRACTED)
    assert _currency("EUR", "Total: 201,11") == (None, FieldStatus.REJECTED)
    assert _currency("GBP", "Total due GBP 1,368.00") == ("GBP", FieldStatus.EXTRACTED)


def test_a_dollar_sign_alone_does_not_say_which_dollar() -> None:
    result = ground_invoice({"currency": "USD"}, "Total $5.00", FieldSource.LLM)
    state = result.status["currency"]
    assert state.status is FieldStatus.AMBIGUOUS
    assert state.candidates[0] == "USD" and "CAD" in state.candidates
    assert _currency("USD", "Total $5 CAD") == (None, FieldStatus.REJECTED)


def test_ordinary_words_are_not_currency_codes() -> None:
    assert _currency("ALL", "Please pay all now") == (None, FieldStatus.REJECTED)


def test_ambiguous_dates_from_raw_text_need_a_person() -> None:
    result = ground_invoice({"invoice_date": "03/04/2024"}, "Date: 03/04/2024", FieldSource.RULES)
    state = result.status["invoice_date"]
    assert state.status is FieldStatus.AMBIGUOUS
    assert state.candidates == ("2024-04-03", "2024-03-04")
    assert result.values["invoice_date"] is None


def test_a_model_reading_of_an_ambiguous_date_still_needs_a_person() -> None:
    result = ground_invoice({"invoice_date": "2024-04-03"}, "Date: 03/04/2024", FieldSource.LLM)
    state = result.status["invoice_date"]
    assert result.values["invoice_date"] is None
    assert state.status is FieldStatus.AMBIGUOUS
    assert state.candidates == ("2024-04-03", "2024-03-04")  # the model's reading first


def test_dates_written_unambiguously_are_extracted() -> None:
    result = ground_invoice({"invoice_date": "2024-04-03"}, "Datum: 03.04.2024", FieldSource.LLM)
    assert result.values["invoice_date"] == date(2024, 4, 3)


def _amount(value: object, text: str) -> FieldStatus:
    return (
        ground_invoice({"total_amount": value}, text, FieldSource.LLM).status["total_amount"].status
    )


def test_amounts_cannot_be_borrowed_from_dates() -> None:
    assert _amount(4, "Date: 03/04/2024") is FieldStatus.REJECTED
    assert _amount(2024, "Invoice date 2024-03-15") is FieldStatus.REJECTED


def test_amounts_must_match_the_likely_reading_of_a_number() -> None:
    assert _amount(1200, "Total 1,200") is FieldStatus.EXTRACTED
    assert _amount(1.2, "Total 1,200") is FieldStatus.REJECTED  # a 1000x error


def test_amounts_keep_their_sign() -> None:
    assert _amount(-100, "Credit (100.00)") is FieldStatus.EXTRACTED
    assert _amount(100, "Credit (100.00)") is FieldStatus.REJECTED


def test_impossible_amounts_are_rejected_without_crashing() -> None:
    assert _amount(float("nan"), "Total 5") is FieldStatus.REJECTED
    assert _amount(float("inf"), "Total 5") is FieldStatus.REJECTED
    assert _amount("123456789012345678", "Account 123456789012345678") is FieldStatus.REJECTED


def test_identifiers_must_match_exactly() -> None:
    text = "PO number PO-2024-05-17-0042, VAT No GB 123 4567 89"
    result = ground_invoice(
        {"po_number": "PO-2024-05-17-0043", "supplier_tax_id": "GB 123 4567 89"},
        text,
        FieldSource.LLM,
    )
    assert result.status["po_number"].status is FieldStatus.REJECTED
    assert result.values["supplier_tax_id"] == "GB 123 4567 89"


def test_addresses_may_wrap_but_every_number_must_be_printed() -> None:
    text = "ACME Ltd\n12 Main Street\nSpringfield 62704"
    ok = ground_invoice(
        {"supplier_address": "12 Main Street, Springfield 62704"}, text, FieldSource.LLM
    )
    bad = ground_invoice(
        {"supplier_address": "12 Main Street, Springfield 62705"}, text, FieldSource.LLM
    )
    assert ok.status["supplier_address"].status is FieldStatus.EXTRACTED
    assert bad.status["supplier_address"].status is FieldStatus.REJECTED


def test_control_characters_never_reach_the_database() -> None:
    result = ground_invoice(
        {"supplier_name": "ACME\x00 Supplies Ltd", "po_number": "X\x00Y"}, TEXT, FieldSource.LLM
    )
    assert result.values["supplier_name"] == "ACME Supplies Ltd"
    assert "\x00" not in (result.status["po_number"].rejected_value or "")


def test_line_items_must_be_printed_together_on_one_line() -> None:
    text = "Paper   10   4.50   45.00\nToner    2   62.00  124.00"
    result = ground_invoice(
        {"line_items": [{"description": "Paper", "quantity": 2, "unit_price": 62, "amount": 124}]},
        text,
        FieldSource.LLM,
    )
    assert result.line_items == []  # description from one row, numbers from another
    assert "line_items_dropped:1" in result.warnings


def test_line_items_keep_only_confirmed_parts() -> None:
    text = "Druckerpapier A4   10   4,50   45,00"
    result = ground_invoice(
        {
            "line_items": [
                {
                    "description": "Druckerpapier A4",
                    "quantity": 10,
                    "unit_price": 4.5,
                    "amount": 45,
                },
                {"description": "Toner", "quantity": 1, "unit_price": 99, "amount": 99},
            ]
        },
        text,
        FieldSource.LLM,
    )
    [item] = result.line_items
    assert item.description == "Druckerpapier A4"
    assert item.amount == Decimal("45")
    assert "line_items_dropped:1" in result.warnings  # the invented "Toner" row


def test_merge_respects_a_model_that_found_nothing() -> None:
    model = ground_invoice({"invoice_number": None, "total_amount": None}, TEXT, FieldSource.LLM)
    rules = ground_invoice(
        {"invoice_number": "INV-2024-0042", "total_amount": "1,000.00"}, TEXT, FieldSource.RULES
    )
    merged = merge(model, rules)
    assert merged.values["invoice_number"] == "INV-2024-0042"  # precise label pattern
    assert merged.values["total_amount"] is None  # a rule-read amount may be the wrong one


def test_merge_fills_gaps_but_never_overrides_confirmed_values() -> None:
    model = ground_invoice({"total_amount": 1200, "supplier_name": "Nope"}, TEXT, FieldSource.LLM)
    rules = ground_invoice(
        {"total_amount": "1,000.00", "supplier_name": "ACME Supplies Ltd"}, TEXT, FieldSource.RULES
    )
    merged = merge(model, rules)
    assert merged.values["total_amount"] == Decimal("1200")
    assert merged.status["total_amount"].source is FieldSource.LLM
    assert merged.values["supplier_name"] == "ACME Supplies Ltd"
    assert merged.status["supplier_name"].source is FieldSource.RULES
