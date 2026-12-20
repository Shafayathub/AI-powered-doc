"""Normalised keys that make the same invoice recognisable across documents."""

import re
import unicodedata

# Legal forms that vary between documents of the same company. Removed only from the end
# of a name, so "Pet Co Supplies" and "AS Watson" keep their words.
_LEGAL_SUFFIXES = frozenset(
    {
        "ltd", "limited", "inc", "incorporated", "llc", "llp", "plc", "corp", "corporation",
        "co", "company", "gmbh", "ag", "kg", "ohg", "ug", "sa", "sas", "sarl", "srl", "spa",
        "bv", "nv", "pty", "pvt", "private", "oy", "ab", "as", "aps", "kft", "sro",
    }
)  # fmt: skip
_WORD = re.compile(r"[^\W_]+")


def _words(text: str) -> list[str]:
    """Words in any script, case-folded, with accents removed (Müller = Muller)."""
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return _WORD.findall(unicodedata.normalize("NFKC", stripped).casefold())


def supplier_key(name: str | None) -> str | None:
    """'ACME Supplies Ltd.' and 'Acme Supplies Limited' share the key 'acme supplies'."""
    if not name:
        return None
    words = _words(name)
    if len(words) > 1 and words[0] == "the":
        words = words[1:]
    while len(words) > 1 and words[-1] in _LEGAL_SUFFIXES:
        words = words[:-1]
    if len(words) == 1 and words[0] in _LEGAL_SUFFIXES:
        return None
    return " ".join(words) or None


def invoice_number_key(number: str | None) -> str | None:
    """'INV-0042', 'inv 0042' and 'INV0042' share the key 'INV0042'.

    A separator between two digits is kept, so '1-23' and '12-3' stay different.
    """
    if not number:
        return None
    key = ""
    for word in _words(number):
        if key and key[-1].isdigit() and word[0].isdigit():
            key += "-"
        key += word
    return key.upper() or None


def duplicate_key(supplier: str | None, number: str | None) -> str | None:
    """Only a supplier together with an invoice number identifies an invoice."""
    s, n = supplier_key(supplier), invoice_number_key(number)
    return f"{s}|{n}" if s and n else None
