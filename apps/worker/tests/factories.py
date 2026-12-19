"""Builds realistic test documents on the fly so no binary fixtures live in the repo."""

import io
import random
from datetime import date
from pathlib import Path

import numpy as np
import openpyxl
import xlwt
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

INVOICE_LINES = [
    "ACME Supplies Ltd",
    "INVOICE NO: INV-2024-0042",
    "Date: 2024-03-15",
    "Bill to: Globex Corporation",
    "Subtotal: 1,000.00",
    "Tax (20%): 200.00",
    "Total: 1,200.00 USD",
]


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for name in ("arial.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def invoice_image(lines: list[str] = INVOICE_LINES, width: int = 1240) -> Image.Image:
    image = Image.new("RGB", (width, 120 + 70 * len(lines)), "white")
    draw = ImageDraw.Draw(image)
    font = _font(40)
    for index, line in enumerate(lines):
        draw.text((80, 60 + 70 * index), line, fill="black", font=font)
    return image


def degrade(image: Image.Image, *, rotate: float = 3.0, scale: float = 0.5) -> Image.Image:
    """Simulates a poor phone photo or fax: low resolution, blur, noise, skew, grey paper."""
    small = image.resize((int(image.width * scale), int(image.height * scale)))
    rotated = small.rotate(rotate, expand=True, fillcolor=(235, 235, 230))
    blurred = rotated.filter(ImageFilter.GaussianBlur(0.8))
    pixels = np.asarray(blurred).astype(np.int16)
    noise = np.random.default_rng(7).normal(0, 18, pixels.shape)
    return Image.fromarray(np.clip(pixels * 0.85 + 25 + noise, 0, 255).astype(np.uint8))


def digital_pdf(path: Path, pages: int = 2) -> Path:
    pdf = canvas.Canvas(str(path), pagesize=A4)
    for page in range(pages):
        y = 780
        for line in [*INVOICE_LINES, f"Page {page + 1} of {pages}"]:
            pdf.drawString(72, y, line)
            y -= 24
        pdf.showPage()
    pdf.save()
    return path


def scanned_pdf(path: Path) -> Path:
    buffer = io.BytesIO()
    invoice_image().save(buffer, format="PNG")
    buffer.seek(0)
    pdf = canvas.Canvas(str(path), pagesize=A4)
    pdf.drawImage(ImageReader(buffer), 36, 400, width=520, height=330)
    pdf.showPage()
    pdf.save()
    return path


def encrypted_pdf(path: Path) -> Path:
    pdf = canvas.Canvas(str(path), pagesize=A4, encrypt="secret")
    pdf.drawString(72, 780, "Confidential invoice")
    pdf.save()
    return path


def truncated_copy(source: Path, path: Path, keep: float = 0.4) -> Path:
    data = source.read_bytes()
    path.write_bytes(data[: int(len(data) * keep)])
    return path


def garbage_pdf(path: Path) -> Path:
    path.write_bytes(b"%PDF-1.7\n" + random.Random(1).randbytes(2048))
    return path


def save_image(image: Image.Image, path: Path, **options: object) -> Path:
    image.save(path, **options)
    return path


def multipage_tiff(path: Path) -> Path:
    first = invoice_image()
    second = invoice_image(["Remittance advice", "Reference: INV-2024-0042", "Paid: 1,200.00"])
    first.save(path, save_all=True, append_images=[second])
    return path


def xlsx_workbook(path: Path) -> Path:
    workbook = openpyxl.Workbook()
    invoices = workbook.active
    assert invoices is not None
    invoices.title = "Invoices"
    invoices.append(["invoice_number", "invoice_date", "supplier", "total"])
    invoices.append(["INV-2024-0042", date(2024, 3, 15), "ACME Supplies Ltd", 1200.0])
    invoices.append(["INV-2024-0043", date(2024, 3, 18), "Initech", 85.5])
    items = workbook.create_sheet("Line items")
    items.append(["invoice_number", "description", "qty", "unit_price"])
    items.append(["INV-2024-0042", "Widgets", 10, 100.0])
    workbook.create_sheet("Notes")
    workbook.save(path)
    return path


def empty_xlsx(path: Path) -> Path:
    openpyxl.Workbook().save(path)
    return path


def xls_workbook(path: Path) -> Path:
    book = xlwt.Workbook()
    sheet = book.add_sheet("Ledger")
    date_style = xlwt.easyxf(num_format_str="YYYY-MM-DD")
    for col, header in enumerate(["invoice_number", "invoice_date", "total"]):
        sheet.write(0, col, header)
    sheet.write(1, 0, "INV-2024-0042")
    sheet.write(1, 1, date(2024, 3, 15), date_style)
    sheet.write(1, 2, 1200.0)
    book.add_sheet("Summary").write(0, 0, "Total invoices: 1")
    book.save(str(path))
    return path


def write_csv(path: Path, text: str, encoding: str = "utf-8") -> Path:
    path.write_bytes(text.encode(encoding))
    return path
