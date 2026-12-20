from datetime import date
from decimal import Decimal

from worker.invoices.schema import ExtractionMethod, FieldStatus
from worker.invoices.segments import SourcePage
from worker.invoices.tables import invoices_from_table, map_headers


def _page(rows: list[list[object]], sheet: str = "Invoices") -> SourcePage:
    return SourcePage(1, "", sheet_name=sheet, table_rows=rows)


def test_recognises_common_headers() -> None:
    mapping = map_headers(["Invoice #", "Vendor", "Invoice Date", "Total (USD)", "VAT", "Notes"])
    assert mapping == {
        "invoice_number": 0,
        "supplier_name": 1,
        "invoice_date": 2,
        "total_amount": 3,
        "tax_amount": 4,
    }


def test_each_row_of_an_invoice_list_becomes_an_invoice() -> None:
    invoices = invoices_from_table(
        _page(
            [
                ["Monthly export"],
                ["invoice_number", "invoice_date", "supplier", "total", "currency"],
                ["INV-1", "2024-03-15T00:00:00", "ACME", 1200, "USD"],
                ["INV-2", "18/03/2024", "Initech", "85,50", "EUR"],
                [None, None, None, None, None],
                ["Total", None, None, 1285.5, None],
            ]
        )
    )
    assert invoices is not None and len(invoices) == 2
    first, second = invoices
    assert first.method is ExtractionMethod.TABLE
    assert first.source_rows == [3]
    assert first.fields.values["invoice_date"] == date(2024, 3, 15)
    assert first.fields.values["total_amount"] == Decimal("1200")
    assert second.fields.values["total_amount"] == Decimal("85.50")
    assert second.fields.values["currency"] == "EUR"
    assert second.fields.values["invoice_date"] == date(2024, 3, 18)


def test_ambiguous_dates_in_cells_are_not_guessed() -> None:
    [invoice] = (
        invoices_from_table(_page([["Invoice No", "Date", "Total"], ["A1", "03/04/2024", 5]])) or []
    )
    assert invoice.fields.status["invoice_date"].status is FieldStatus.AMBIGUOUS


def test_rows_sharing_an_invoice_number_become_line_items() -> None:
    invoices = invoices_from_table(
        _page(
            [
                ["Invoice No", "Supplier", "Description", "Qty", "Unit price", "Amount"],
                ["A-1", "ACME", "Paper", 10, 4.5, 45],
                ["A-1", "ACME", "Toner", 2, 62, 124],
                ["B-2", "Globex", "Pens", 1, 3, 3],
            ]
        )
    )
    assert invoices is not None
    assert [i.fields.values["invoice_number"] for i in invoices] == ["A-1", "B-2"]
    assert [item.description for item in invoices[0].fields.line_items] == ["Paper", "Toner"]
    assert invoices[0].source_rows == [2, 3]
    assert invoices[0].fields.values["total_amount"] is None  # never summed for the user


def test_unrecognised_sheets_are_left_for_text_extraction() -> None:
    assert invoices_from_table(_page([["Name", "Phone"], ["Ann", "555"]])) is None


def test_company_names_starting_with_total_are_not_summary_rows() -> None:
    invoices = invoices_from_table(
        _page([["Supplier", "Total"], ["Total Energies Ltd", 500], ["Total", 500]])
    )
    assert invoices is not None
    assert [i.fields.values["supplier_name"] for i in invoices] == ["Total Energies Ltd"]


def test_numeric_invoice_numbers_lose_the_excel_float() -> None:
    [invoice] = invoices_from_table(_page([["Invoice No", "Total"], [1001.0, 25]])) or []
    assert invoice.fields.values["invoice_number"] == "1001"
