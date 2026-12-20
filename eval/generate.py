"""Generates the labeled evaluation dataset in eval/dataset/ (documents + labels.json).

Every invoice number carries a per-run token so documents from earlier runs in the same
database never trigger duplicate flags, except the intentional duplicate pair.

Usage: python eval/generate.py [--token ABC12]
"""

import argparse
import csv
import io
import json
import shutil
import sys
import time
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "apps" / "worker" / "tests"))

import openpyxl  # noqa: E402
import xlwt  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402
from reportlab.lib.pagesizes import A4  # noqa: E402
from reportlab.pdfgen import canvas  # noqa: E402

from factories import _font, degrade, truncated_copy  # noqa: E402

OUT = ROOT / "dataset"
CENT = Decimal("0.01")


def money(value: Decimal) -> str:
    return f"{value.quantize(CENT):,.2f}"


def money_de(value: Decimal) -> str:
    return f"{value.quantize(CENT):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def make_invoice(number, inv_date, due, supplier, customer, currency, items, tax_rate,
                 *, override_total=None):
    lines = []
    subtotal = Decimal("0")
    for desc, qty, unit in items:
        amount = (Decimal(str(qty)) * Decimal(unit)).quantize(CENT)
        subtotal += amount
        lines.append({"description": desc, "quantity": str(qty), "unit_price": unit,
                      "amount": str(amount)})
    tax = (subtotal * Decimal(tax_rate)).quantize(CENT) if tax_rate is not None else None
    total = subtotal + (tax or Decimal("0"))
    if override_total is not None:
        total = Decimal(override_total)
    return {
        "invoice_number": number,
        "invoice_date": inv_date,
        "due_date": due,
        "supplier_name": supplier,
        "customer_name": customer,
        "subtotal": str(subtotal.quantize(CENT)),
        "tax_amount": None if tax is None else str(tax),
        "total_amount": str(total.quantize(CENT)),
        "currency": currency,
        "line_items": lines,
        "line_item_count": len(lines),
        "tax_rate": tax_rate,
    }


def english_lines(inv, *, style="simple"):
    sym = inv["currency"]
    out = [inv["supplier_name"], "123 Commerce Street, Springfield", "", "INVOICE",
           f"Invoice No: {inv['invoice_number']}", f"Invoice Date: {inv['invoice_date']}"]
    if inv["due_date"]:
        out.append(f"Due Date: {inv['due_date']}")
    if inv["customer_name"]:
        out.append(f"Bill To: {inv['customer_name']}")
    out.append("")
    if style == "table":
        out.append(f"{'Description':<34}{'Qty':>6}{'Unit Price':>14}{'Amount':>14}")
    for item in inv["line_items"]:
        u, a = Decimal(item["unit_price"]), Decimal(item["amount"])
        if style == "table":
            out.append(f"{item['description']:<34}{item['quantity']:>6}{money(u):>14}{money(a):>14}")
        else:
            out.append(f"{item['description']} - {item['quantity']} x {money(u)} = {money(a)}")
    out.append("")
    out.append(f"Subtotal: {money(Decimal(inv['subtotal']))} {sym}")
    if inv["tax_amount"] is not None:
        pct = int(Decimal(inv["tax_rate"]) * 100)
        out.append(f"Tax ({pct}%): {money(Decimal(inv['tax_amount']))} {sym}")
    out.append(f"Total Due: {money(Decimal(inv['total_amount']))} {sym}")
    out.append("Payment terms: bank transfer. Thank you for your business.")
    return out


def german_lines(inv):
    d = lambda iso: date.fromisoformat(iso).strftime("%d.%m.%Y")  # noqa: E731
    out = [inv["supplier_name"], "Hauptstrasse 12, 10115 Berlin", "", "RECHNUNG",
           f"Rechnungsnummer: {inv['invoice_number']}", f"Rechnungsdatum: {d(inv['invoice_date'])}",
           f"Faellig am: {d(inv['due_date'])}", f"Kunde: {inv['customer_name']}", ""]
    out.append(f"{'Beschreibung':<34}{'Menge':>6}{'Einzelpreis':>14}{'Betrag':>14}")
    for item in inv["line_items"]:
        u, a = Decimal(item["unit_price"]), Decimal(item["amount"])
        out.append(f"{item['description']:<34}{item['quantity']:>6}{money_de(u):>14}{money_de(a):>14}")
    out += ["", f"Zwischensumme: {money_de(Decimal(inv['subtotal']))} EUR",
            f"MwSt. 19%: {money_de(Decimal(inv['tax_amount']))} EUR",
            f"Gesamtbetrag: {money_de(Decimal(inv['total_amount']))} EUR",
            "Zahlbar innerhalb von 30 Tagen ohne Abzug."]
    return out


def write_pdf(path, pages, font="Helvetica"):
    pdf = canvas.Canvas(str(path), pagesize=A4)
    for lines in pages:
        y = 790
        pdf.setFont(font, 10)
        for line in lines:
            pdf.drawString(50, y, line)
            y -= 16
        pdf.showPage()
    pdf.save()


def render_image(lines, width=1700):
    font = _font(30)
    image = Image.new("RGB", (width, 100 + 46 * len(lines)), "white")
    draw = ImageDraw.Draw(image)
    for i, line in enumerate(lines):
        draw.text((60, 50 + 46 * i), line, fill="black", font=font)
    return image


def entry(fmt, description, invoices, *, status="processable", error_code=None,
          issue_codes=None, score_line_items=True):
    for inv in invoices:
        inv.pop("tax_rate", None)
        if not score_line_items:
            inv["line_item_count"] = None
    return {"format": fmt, "description": description, "expected_status": status,
            "expected_error_code": error_code, "expected_issue_codes": issue_codes or [],
            "invoices": invoices}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--token", default=format(int(time.time()) % 0xFFFFF, "05X"))
    args = parser.parse_args()
    t = args.token
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    labels = {}

    # 1 clean digital PDF, simple layout (also source of the exact duplicate)
    inv = make_invoice(f"INV-{t}-001", "2026-11-03", "2026-12-03", "Northwind Office Supplies Ltd",
                       "Globex Corporation", "USD",
                       [("A4 copy paper (box)", 10, "24.50"), ("Toner cartridge black", 4, "89.90"),
                        ("Desk organiser", 6, "15.00")], "0.10")
    write_pdf(OUT / "01_clean_simple.pdf", [english_lines(inv)])
    labels["01_clean_simple.pdf"] = entry("pdf", "Clean digital PDF, simple layout", [inv])

    # 2 clean digital PDF, table layout, GBP
    inv = make_invoice(f"INV-{t}-002", "2026-10-15", "2026-11-14", "Blue Harbor Consulting LLP",
                       "Initech Systems Ltd", "GBP",
                       [("Strategy workshop (day)", 2, "1200.00"), ("Process audit", 1, "850.00"),
                        ("Travel expenses", 1, "135.40"), ("Report preparation (hours)", 5, "95.00")],
                       "0.20")
    write_pdf(OUT / "02_clean_table_gbp.pdf", [english_lines(inv, style="table")], font="Courier")
    labels["02_clean_table_gbp.pdf"] = entry("pdf", "Clean digital PDF, tabular layout, GBP", [inv])

    # 3 multi-page invoice (items continue on page 2, totals on page 2)
    items = [(f"Server rack component SKU-{k:03d}", k % 3 + 1, f"{40 + k * 7}.00") for k in range(1, 15)]
    inv = make_invoice(f"INV-{t}-003", "2026-09-30", "2026-10-30", "Vertex Hardware Distribution Inc",
                       "Umbrella Logistics Inc", "USD", items, "0.08")
    lines = english_lines(inv, style="table")
    split = lines.index("") + 1  # header block
    head_end = lines.index("", split) + 2 + 8  # header + table head + 8 items
    write_pdf(OUT / "03_multipage.pdf",
              [lines[:head_end] + ["", "Continued on page 2"],
               [f"Invoice No: {inv['invoice_number']} (page 2 of 2)", ""] + lines[head_end:]])
    labels["03_multipage.pdf"] = entry("pdf", "Digital PDF, one invoice over 2 pages (14 items)", [inv])

    # 4 one PDF containing two invoices
    a = make_invoice(f"INV-{t}-004", "2026-11-20", "2026-12-20", "Greenleaf Catering Co",
                     "Stark Events Ltd", "USD",
                     [("Lunch buffet (per person)", 40, "18.50"), ("Coffee service", 2, "65.00")], "0.07")
    b = make_invoice(f"INV-{t}-005", "2026-11-27", "2026-12-27", "Greenleaf Catering Co",
                     "Stark Events Ltd", "USD",
                     [("Dinner reception (per person)", 25, "42.00"), ("Waiter service (hours)", 8, "30.00"),
                      ("Equipment rental", 1, "150.00")], "0.07")
    write_pdf(OUT / "04_two_invoices.pdf", [english_lines(a), english_lines(b)])
    labels["04_two_invoices.pdf"] = entry("pdf", "One PDF with two separate invoices", [a, b])

    # 5 German invoice
    inv = make_invoice(f"RE-{t}-006", "2026-11-12", "2026-12-12", "Mueller Bueromoebel GmbH",
                       "Schmidt & Partner AG", "EUR",
                       [("Buerostuhl ergonomisch", 8, "349.00"), ("Schreibtisch hoehenverstellbar", 4, "1249.50"),
                        ("Rollcontainer", 4, "189.90")], "0.19")
    write_pdf(OUT / "05_german.pdf", [german_lines(inv)])
    labels["05_german.pdf"] = entry("pdf", "German invoice (comma decimals, DD.MM.YYYY)", [inv])

    # 6 deliberate math error: subtotal + tax != total
    inv = make_invoice(f"INV-{t}-007", "2026-12-01", "2026-12-31", "Pinnacle Print Services",
                       "Wayne Enterprises", "USD",
                       [("Business cards (500)", 4, "45.00"), ("Flyers A5 (1000)", 2, "120.00"),
                        ("Roll-up banner", 1, "220.00")], "0.10", override_total="737.00")
    write_pdf(OUT / "06_math_error.pdf", [english_lines(inv)])
    labels["06_math_error.pdf"] = entry("pdf", "Total deliberately wrong (subtotal+tax=726.00, total=737.00)",
                                        [inv], issue_codes=["total_mismatch"])

    # 7 exact duplicate of file 1 under another name
    shutil.copyfile(OUT / "01_clean_simple.pdf", OUT / "07_duplicate_of_01.pdf")
    dup = json.loads(json.dumps(labels["01_clean_simple.pdf"]["invoices"]))
    labels["07_duplicate_of_01.pdf"] = entry(
        "pdf", "Byte-identical copy of 01 with a different filename", dup,
        issue_codes=["duplicate_invoice", "duplicate_file", "possible_duplicate"])
    labels["07_duplicate_of_01.pdf"]["duplicate_of"] = "01_clean_simple.pdf"

    # 8 noisy scanned PNG
    inv = make_invoice(f"INV-{t}-008", "2026-10-02", "2026-11-01", "Riverside Plumbing Services",
                       "Hooli Facilities", "USD",
                       [("Pipe replacement", 1, "420.00"), ("Labour (hours)", 3, "75.00")], "0.05")
    degrade(render_image(english_lines(inv)), rotate=2.0, scale=0.6).save(OUT / "08_scan_noisy.png")
    labels["08_scan_noisy.png"] = entry("png", "Scanned PNG: blur, noise, 2 deg skew, 60% scale", [inv])

    # 9 noisy JPEG photo
    inv = make_invoice(f"INV-{t}-009", "2026-11-08", "2026-12-08", "Summit Electrical Contractors",
                       "Cyberdyne Labs", "USD",
                       [("Lighting installation", 1, "980.00"), ("Cable (metres)", 50, "2.40"),
                        ("Safety inspection", 1, "150.00")], "0.10")
    degrade(render_image(english_lines(inv)), rotate=-1.5, scale=0.65).convert("RGB").save(
        OUT / "09_photo.jpg", quality=55)
    labels["09_photo.jpg"] = entry("jpg", "Phone-photo style JPEG (quality 55, skew, noise)", [inv])

    # 10 clean image (PNG, no degradation)
    inv = make_invoice(f"INV-{t}-010", "2026-12-05", "2027-01-04", "Clearwater IT Services",
                       "Soylent Foods Inc", "USD",
                       [("Laptop setup", 5, "60.00"), ("Software licence (annual)", 5, "199.00")], "0.10")
    render_image(english_lines(inv, style="table")).save(OUT / "10_clean_image.png")
    labels["10_clean_image.png"] = entry("png", "Clean rendered PNG, table layout", [inv])

    # 11 scanned PDF (image only, slightly degraded)
    inv = make_invoice(f"INV-{t}-011", "2026-10-21", "2026-11-20", "Oakridge Landscaping",
                       "Massive Dynamic Corp", "USD",
                       [("Lawn maintenance (monthly)", 1, "640.00"), ("Hedge trimming", 1, "180.00")], "0.10")
    buf = io.BytesIO()
    degrade(render_image(english_lines(inv)), rotate=1.0, scale=0.8).save(buf, format="PNG")
    buf.seek(0)
    from reportlab.lib.utils import ImageReader
    pdf = canvas.Canvas(str(OUT / "11_scanned.pdf"), pagesize=A4)
    pdf.drawImage(ImageReader(buf), 30, 250, width=535, height=560, preserveAspectRatio=True)
    pdf.showPage()
    pdf.save()
    labels["11_scanned.pdf"] = entry("pdf-scanned", "Image-only (scanned) PDF, no text layer", [inv])

    # 12 multi-page TIFF: invoice page + remittance page
    inv = make_invoice(f"INV-{t}-012", "2026-11-16", "2026-12-16", "Harborview Freight Ltd",
                       "Tyrell Manufacturing", "USD",
                       [("Container shipping 20ft", 2, "1450.00"), ("Customs handling", 1, "210.00"),
                        ("Insurance", 1, "95.00")], "0.00")
    p1 = degrade(render_image(english_lines(inv, style="table")), rotate=0.5, scale=0.7)
    p2 = render_image(["Remittance advice", f"Reference: {inv['invoice_number']}",
                       f"Amount paid: {money(Decimal(inv['total_amount']))} USD", "Please keep for your records."])
    p1.save(OUT / "12_multipage.tiff", save_all=True, append_images=[p2.convert("RGB")])
    labels["12_multipage.tiff"] = entry("tiff", "2-page TIFF: degraded invoice + remittance advice", [inv])

    # 13 XLSX with two sheets (3 invoices + line items sheet)
    x = [make_invoice(f"INV-{t}-013", "2026-09-05", "2026-10-05", "Polar Cold Storage Ltd", "Acme Retail Group",
                      "USD", [("Cold storage pallet-week", 12, "38.00"), ("Handling fee", 1, "75.00")], "0.10"),
         make_invoice(f"INV-{t}-014", "2026-09-12", "2026-10-12", "Polar Cold Storage Ltd", "Initrode Foods",
                      "USD", [("Cold storage pallet-week", 30, "38.00")], "0.10"),
         make_invoice(f"INV-{t}-015", "2026-09-19", "2026-10-19", "Polar Cold Storage Ltd", "Acme Retail Group",
                      "USD", [("Blast freezing (tonne)", 4, "120.00"), ("Handling fee", 2, "75.00"),
                              ("Labelling", 1, "40.00")], "0.10")]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Invoices"
    ws.append(["invoice_number", "invoice_date", "due_date", "supplier", "customer", "subtotal", "tax",
               "total", "currency"])
    for inv in x:
        ws.append([inv["invoice_number"], date.fromisoformat(inv["invoice_date"]),
                   date.fromisoformat(inv["due_date"]), inv["supplier_name"], inv["customer_name"],
                   float(inv["subtotal"]), float(inv["tax_amount"]), float(inv["total_amount"]), inv["currency"]])
    li = wb.create_sheet("Line items")
    li.append(["invoice_number", "description", "qty", "unit_price", "amount"])
    for inv in x:
        for item in inv["line_items"]:
            li.append([inv["invoice_number"], item["description"], float(item["quantity"]),
                       float(item["unit_price"]), float(item["amount"])])
    wb.save(OUT / "13_workbook.xlsx")
    labels["13_workbook.xlsx"] = entry("xlsx", "XLSX: 'Invoices' sheet (3 rows) + 'Line items' sheet", x)

    # 14 legacy XLS (2 invoice rows, no line items)
    y = [make_invoice(f"INV-{t}-016", "2026-08-11", "2026-09-10", "Redwood Timber Supply", "BuildRight Homes",
                      "USD", [("Timber", 1, "2500.00")], "0.10"),
         make_invoice(f"INV-{t}-017", "2026-08-25", "2026-09-24", "Redwood Timber Supply", "Cascade Builders",
                      "USD", [("Timber", 1, "1820.40")], "0.10")]
    book = xlwt.Workbook()
    sh = book.add_sheet("Ledger")
    dstyle = xlwt.easyxf(num_format_str="YYYY-MM-DD")
    for col, head in enumerate(["invoice_number", "invoice_date", "supplier", "customer", "net", "vat",
                                "gross", "currency"]):
        sh.write(0, col, head)
    for r, inv in enumerate(y, start=1):
        sh.write(r, 0, inv["invoice_number"])
        sh.write(r, 1, date.fromisoformat(inv["invoice_date"]), dstyle)
        sh.write(r, 2, inv["supplier_name"])
        sh.write(r, 3, inv["customer_name"])
        sh.write(r, 4, float(inv["subtotal"]))
        sh.write(r, 5, float(inv["tax_amount"]))
        sh.write(r, 6, float(inv["total_amount"]))
        sh.write(r, 7, inv["currency"])
        inv["due_date"] = None
    book.save(str(OUT / "14_ledger.xls"))
    labels["14_ledger.xls"] = entry("xls", "Legacy XLS ledger, 2 invoice rows, no line items", y,
                                    score_line_items=False)

    # 15 CSV with several invoices
    z = [make_invoice(f"INV-{t}-018", "2026-10-01", "2026-10-31", "Brightside Cleaning Co", "Dunder Paper Co",
                      "USD", [("Cleaning", 1, "560.00")], "0.10"),
         make_invoice(f"INV-{t}-019", "2026-10-08", "2026-11-07", "Brightside Cleaning Co", "Vandelay Imports",
                      "USD", [("Cleaning", 1, "312.75")], "0.10"),
         make_invoice(f"INV-{t}-020", "2026-10-15", "2026-11-14", "Brightside Cleaning Co", "Dunder Paper Co",
                      "USD", [("Cleaning", 1, "1045.00")], "0.10")]
    with open(OUT / "15_invoices.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["invoice_number", "invoice_date", "due_date", "supplier", "customer", "subtotal",
                    "tax", "total", "currency"])
        for inv in z:
            w.writerow([inv["invoice_number"], inv["invoice_date"], inv["due_date"], inv["supplier_name"],
                        inv["customer_name"], inv["subtotal"], inv["tax_amount"], inv["total_amount"],
                        inv["currency"]])
    labels["15_invoices.csv"] = entry("csv", "CSV with 3 invoice rows, no line items", z, score_line_items=False)

    # 16 sparse invoice: no due date, no customer, no tax -> invented-value probe
    inv = make_invoice(f"INV-{t}-021", "2026-11-30", None, "Jade Photography Studio", None, "USD",
                       [("Event photography package", 1, "750.00")], None)
    write_pdf(OUT / "16_sparse_fields.pdf", [english_lines(inv)])
    labels["16_sparse_fields.pdf"] = entry("pdf", "Invoice without due date, customer or tax", [inv])

    # 17 second clean PDF, EUR, English, two-column header
    inv = make_invoice(f"INV-{t}-022", "2026-12-10", "2027-01-09", "Nordic Software AB", "Contoso Europe BV",
                       "EUR", [("SaaS subscription (seat-month)", 25, "29.00"), ("Onboarding", 1, "500.00")],
                       "0.25")
    write_pdf(OUT / "17_clean_eur.pdf", [english_lines(inv, style="table")])
    labels["17_clean_eur.pdf"] = entry("pdf", "Clean digital PDF in EUR, 25% VAT", [inv])

    # 18 corrupted PDF (truncated)
    truncated_copy(OUT / "02_clean_table_gbp.pdf", OUT / "18_corrupted.pdf", keep=0.35)
    labels["18_corrupted.pdf"] = entry("pdf", "PDF truncated to 35% of its bytes", [], status="FAILED",
                                       error_code="CORRUPTED_FILE")

    # 19 non-invoice letter
    write_pdf(OUT / "19_letter.pdf", [[
        "Northwind Office Supplies Ltd", "123 Commerce Street, Springfield", "", "1 December 2026", "",
        "Dear Ms. Alvarez,", "",
        "Thank you for attending our annual customer meeting last week. We were delighted to",
        "hear your feedback about our delivery times and we will be opening a second warehouse",
        "in the spring. Our office will be closed between 24 and 26 December.", "",
        "We look forward to working with you in the new year.", "", "Kind regards,", "Peter Lindqvist",
        "Customer Relations"]])
    labels["19_letter.pdf"] = entry("pdf", "Business letter, not an invoice", [],
                                    issue_codes=["no_invoice_found"])

    meta = {"token": t, "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "files": labels}
    (OUT / "labels.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"token={t} files={len(labels)} invoices={sum(len(v['invoices']) for v in labels.values())}")


if __name__ == "__main__":
    main()
