import pytest

from worker.validation.keys import duplicate_key, invoice_number_key, supplier_key


@pytest.mark.parametrize(
    "name",
    [
        "ACME Supplies Ltd.",
        "Acme Supplies Limited",
        "ACME SUPPLIES",
        "acme supplies, LTD",
        "The Acme Supplies Co.",
    ],
)
def test_supplier_names_differing_only_in_form_share_a_key(name: str) -> None:
    assert supplier_key(name) == "acme supplies"


def test_accents_are_folded_and_empty_names_have_no_key() -> None:
    assert supplier_key("Müller Bürobedarf GmbH") == "muller burobedarf"
    assert supplier_key("GmbH") is None
    assert supplier_key(None) is None


@pytest.mark.parametrize("number", ["INV-0042", "inv 0042", "INV0042", "INV/0042"])
def test_invoice_numbers_ignore_case_and_punctuation(number: str) -> None:
    assert invoice_number_key(number) == "INV0042"


def test_leading_zeros_are_significant() -> None:
    assert invoice_number_key("INV-042") != invoice_number_key("INV-0042")


def test_a_duplicate_key_needs_both_supplier_and_number() -> None:
    assert duplicate_key("ACME Ltd", "INV-1") == "acme|INV1"
    assert duplicate_key(None, "INV-1") is None
    assert duplicate_key("ACME Ltd", None) is None


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("Pet Co Supplies", "pet co supplies"),
        ("AS Watson", "as watson"),
        ("Private Eye", "private eye"),
        ("The Company Shop Ltd", "company shop"),
    ],
)
def test_legal_words_are_only_removed_from_the_end(name: str, key: str) -> None:
    assert supplier_key(name) == key


def test_names_in_any_script_keep_their_letters() -> None:
    assert supplier_key("ООО Яндекс") == "ооо яндекс"
    assert supplier_key("Яндекс Foo") != supplier_key("Foo")
    assert supplier_key("株式会社テスト") == "株式会社テスト"
    assert supplier_key("Straße GmbH") == "strasse"
    assert invoice_number_key("15-Б") == "15Б"
    assert invoice_number_key("Б-15") != invoice_number_key("B-15")  # Cyrillic vs Latin


def test_separators_between_digits_are_kept() -> None:
    assert invoice_number_key("1-23") != invoice_number_key("12-3")
    assert invoice_number_key("2024/0042") == "2024-0042"
