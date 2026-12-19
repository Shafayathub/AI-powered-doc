import zipfile
from pathlib import Path

from worker.extraction.types import DocumentKind

_SIGNATURES: list[tuple[bytes, str]] = [
    (b"%PDF-", "pdf"),
    (b"\x89PNG\r\n\x1a\n", "image"),
    (b"\xff\xd8\xff", "image"),
    (b"II*\x00", "image"),
    (b"MM\x00*", "image"),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "xls"),
]


def sniff_format(path: Path) -> str | None:
    """Returns pdf, image, xlsx, xls or csv from file content; None if unrecognised."""
    with path.open("rb") as handle:
        head = handle.read(8192)
    for signature, name in _SIGNATURES:
        if head.startswith(signature):
            return name
    if head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(path) as archive:
                names = set(archive.namelist())
        except zipfile.BadZipFile:
            return "xlsx"  # Looks like a workbook container; the reader reports the damage.
        return "xlsx" if "xl/workbook.xml" in names else None
    if head and b"\x00" not in head:
        return "csv"
    return None


EXPECTED_KIND = {
    "pdf": DocumentKind.PDF,
    "image": DocumentKind.IMAGE,
    "xlsx": DocumentKind.SPREADSHEET,
    "xls": DocumentKind.SPREADSHEET,
    "csv": DocumentKind.CSV,
}
