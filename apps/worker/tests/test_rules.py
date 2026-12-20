from worker.invoices.rules import extract_with_rules, find_invoice_number

from .factories import INVOICE_LINES

GERMAN = """Müller Bürobedarf GmbH
USt-IdNr.: DE123456789
RECHNUNG Nr. RE-2024/118
Rechnungsdatum: 03.04.2024   Fällig: 03.05.2024
Kunde: Initech Deutschland AG
Zwischensumme 169,00 €
MwSt 19% 32,11 €
Gesamtbetrag 201,11 €"""


def test_reads_labelled_fields() -> None:
    found = extract_with_rules("\n".join(INVOICE_LINES))
    assert found == {
        "invoice_number": "INV-2024-0042",
        "invoice_date": "2024-03-15",
        "subtotal": "1,000.00",
        "tax_amount": "200.00",  # not the 20 from "(20%)"
        "total_amount": "1,200.00",  # not the subtotal
        "customer_name": "Globex Corporation",
        "currency": "USD",
        "supplier_name": "ACME Supplies Ltd",
    }


def test_reads_german_invoices() -> None:
    found = extract_with_rules(GERMAN)
    assert found["invoice_number"] == "RE-2024/118"
    assert found["invoice_date"] == "03.04.2024"
    assert found["due_date"] == "03.05.2024"
    assert found["subtotal"] == "169,00"
    assert found["tax_amount"] == "32,11"
    assert found["total_amount"] == "201,11"
    assert found["currency"] == "EUR"
    assert found["supplier_tax_id"] == "DE123456789"
    assert found["supplier_name"] == "Müller Bürobedarf GmbH"


def test_fields_without_labels_are_left_out() -> None:
    assert extract_with_rules("Thanks for your business!") == {}


def test_invoice_numbers_need_a_digit() -> None:
    assert find_invoice_number("Invoice Date: soon") is None
    assert find_invoice_number("Invoice # 7781-B") == "7781-B"


def test_a_due_date_is_not_taken_for_the_invoice_date() -> None:
    found = extract_with_rules("Due Date: 05/06/2024\nInvoice Date: 01/05/2024")
    assert found["due_date"] == "05/06/2024"
    assert found["invoice_date"] == "01/05/2024"


def test_a_tax_invoice_title_is_not_a_tax_amount() -> None:
    found = extract_with_rules("TAX INVOICE No. 10045\nGST 10% 15.00\nTotal 165.00")
    assert found["invoice_number"] == "10045"
    assert found["tax_amount"] == "15.00"


def test_a_net_total_is_not_the_total() -> None:
    found = extract_with_rules("Net Total 100.00\nVAT 20.00\nGrand Total 120.00")
    assert found["total_amount"] == "120.00"


def test_a_letter_addressing_a_customer_is_not_an_invoice() -> None:
    assert extract_with_rules("Dear customer, our office moves in May.") == {}


def test_customer_labels_at_the_start_of_a_line() -> None:
    assert extract_with_rules("Customer: Hooli Inc")["customer_name"] == "Hooli Inc"
    assert extract_with_rules("Bill To Hooli Inc")["customer_name"] == "Hooli Inc"


def test_a_heading_does_not_swallow_the_invoice_number_label() -> None:
    from worker.invoices.rules import find_invoice_number

    assert find_invoice_number("ACME\nINVOICE\nInvoice No: INV-834EA-003") == "INV-834EA-003"
    assert find_invoice_number("INVOICE\nNumber pending") is None
