"""Generate the realistic, fictitious demo invoice set + manifest.

Uses only PyMuPDF (already a dependency) and Pillow. Produces three visually different
vendor layouts, separated and embedded tax, explicit and missing PO references, and an
image-only "scanned" PDF.

Run from backend/:  python scripts/generate_samples.py
"""
from __future__ import annotations

import io
import json
import random
import sys
from pathlib import Path

import pymupdf
from PIL import Image, ImageFilter

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from app.normalize import money_str  # noqa: E402

OUT = BACKEND / "samples"
OUT.mkdir(exist_ok=True)

BUYER = ("Acme Manufacturing Pvt Ltd", "Plot 42, Okhla Industrial Area Phase II", "New Delhi 110020",
         "07AAACA1111B1Z3")


def m(x: float) -> str:
    return money_str(x).replace("₹", "")


def lines_html(lines, cols=("#", "Description", "Qty", "Rate", "Amount")):
    head = "".join(f"<th>{c}</th>" for c in cols)
    body = ""
    for i, (desc, qty, rate) in enumerate(lines, 1):
        body += (f"<tr><td>{i}</td><td>{desc}</td><td class='r'>{qty}</td>"
                 f"<td class='r'>{m(rate)}</td><td class='r'>{m(qty * rate)}</td></tr>")
    return f"<table class='items'><tr>{head}</tr>{body}</table>"


CSS_CLASSIC = """
* { font-family: sans-serif; }
body { font-size: 9.5pt; color: #1f2937; }
h1 { font-size: 20pt; color: #0f3d68; margin: 0; }
.muted { color: #6b7280; font-size: 8.5pt; }
.title { font-size: 14pt; font-weight: bold; text-align: right; color: #0f3d68; }
table { border-collapse: collapse; width: 100%; }
table.items th { background: #0f3d68; color: white; padding: 5px; border: 1px solid #0f3d68; text-align: left; }
table.items td { padding: 5px; border: 1px solid #cbd5e1; }
.r { text-align: right; }
table.meta td { padding: 2px 4px; }
table.totals td { padding: 4px; border-bottom: 1px solid #e5e7eb; }
.grand { font-weight: bold; font-size: 11pt; background: #eef4fb; }
"""

CSS_MODERN = """
* { font-family: serif; }
body { font-size: 10pt; color: #111; }
.big { font-size: 26pt; letter-spacing: 3px; color: #7c2d12; }
table { border-collapse: collapse; width: 100%; }
table.items th { border-bottom: 2px solid #7c2d12; border-top: 1px solid #7c2d12; padding: 6px; text-align: left; }
table.items td { border-bottom: 1px solid #d6d3d1; padding: 6px; }
.r { text-align: right; }
table.totals td { padding: 4px; }
.grand { font-weight: bold; font-size: 12pt; border-top: 2px solid #7c2d12; }
.box { border: 1px solid #a8a29e; padding: 6px; }
"""

CSS_LETTER = """
* { font-family: monospace; }
body { font-size: 10.5pt; color: #000; }
h2 { font-size: 15pt; margin: 0; }
table { border-collapse: collapse; width: 100%; }
table.items th, table.items td { border: 1px solid #000; padding: 5px; text-align: left; }
.r { text-align: right; }
"""


def render(path: Path, html: str, css: str) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_htmlbox(pymupdf.Rect(40, 40, 555, 802), html, css=css)
    doc.set_metadata({"producer": "InvoiceIQ sample generator", "title": path.stem})
    doc.save(path, garbage=3, deflate=True)
    doc.close()
    return path


def classic_invoice(path, vendor, gstin, addr, number, inv_date, due, po, lines, tax_mode="cgst_sgst",
                    banner=""):
    subtotal = sum(q * r for _, q, r in lines)
    rows = f"<tr><td>Subtotal</td><td class='r'>{m(subtotal)}</td></tr>"
    total = subtotal
    if tax_mode == "cgst_sgst":
        half = round(subtotal * 0.09, 2)
        rows += f"<tr><td>CGST @ 9%</td><td class='r'>{m(half)}</td></tr>"
        rows += f"<tr><td>SGST @ 9%</td><td class='r'>{m(half)}</td></tr>"
        total = subtotal + 2 * half
    rows += f"<tr class='grand'><td>Grand Total (INR)</td><td class='r'>₹{m(total)}</td></tr>"
    meta = ""
    if number:
        meta += f"<tr><td><b>Invoice No.</b></td><td>{number}</td></tr>"
    meta += f"<tr><td><b>Invoice Date</b></td><td>{inv_date}</td></tr>"
    meta += f"<tr><td><b>Due Date</b></td><td>{due}</td></tr>"
    if po:
        meta += f"<tr><td><b>PO Number</b></td><td>{po}</td></tr>"
    banner_html = f"<p style='color:#b91c1c;font-weight:bold'>{banner}</p>" if banner else ""
    html = f"""
    <table><tr>
      <td style="width:60%"><h1>{vendor}</h1>
        <div class="muted">{addr}<br/>GSTIN: {gstin}<br/>accounts@{vendor.split()[0].lower()}.example.in</div></td>
      <td style="width:40%"><div class="title">TAX INVOICE</div>
        <table class="meta">{meta}</table></td>
    </tr></table>
    {banner_html}
    <p><b>Bill To</b><br/>{BUYER[0]}<br/>{BUYER[1]}<br/>{BUYER[2]}<br/>Buyer GSTIN: {BUYER[3]}</p>
    {lines_html(lines)}
    <br/>
    <table><tr><td style="width:55%" class="muted">Payment terms: 30 days from invoice date.<br/>
      Bank: HDFC Bank, A/c 50200012345678, IFSC HDFC0000123</td>
      <td style="width:45%"><table class="totals">{rows}</table></td></tr></table>
    <p class="muted">This is a computer generated invoice. For {vendor} – Authorised Signatory</p>
    """
    render(path, html, CSS_CLASSIC)
    return total


def modern_invoice(path, vendor, gstin, addr, number, inv_date, due, po, lines):
    subtotal = sum(q * r for _, q, r in lines)
    igst = round(subtotal * 0.18, 2)
    total = subtotal + igst
    po_html = f"<tr><td>Your PO Ref</td><td><b>{po}</b></td></tr>" if po else ""
    html = f"""
    <table><tr>
      <td style="width:50%"><div class="big">INVOICE</div></td>
      <td style="width:50%" class="r"><b>{vendor}</b><br/>{addr}<br/>GSTIN {gstin}</td>
    </tr></table>
    <br/>
    <table><tr>
      <td style="width:50%" class="box"><b>Billed to:</b><br/>{BUYER[0]}<br/>{BUYER[1]}, {BUYER[2]}<br/>GSTIN {BUYER[3]}</td>
      <td style="width:50%"><table>
        <tr><td>Invoice #</td><td><b>{number}</b></td></tr>
        <tr><td>Dated</td><td>{inv_date}</td></tr>
        <tr><td>Payment due</td><td>{due}</td></tr>
        {po_html}
        <tr><td>Place of supply</td><td>07 – Delhi (inter-state)</td></tr>
      </table></td>
    </tr></table>
    <br/>
    {lines_html(lines, ("Sl", "Item", "Qty", "Unit price", "Line total"))}
    <br/>
    <table class="totals" style="width:60%; margin-left:40%">
      <tr><td>Taxable Value</td><td class="r">{m(subtotal)}</td></tr>
      <tr><td>IGST 18%</td><td class="r">{m(igst)}</td></tr>
      <tr class="grand"><td>Total Amount Payable (INR)</td><td class="r">{m(total)}</td></tr>
    </table>
    <p>Please remit by bank transfer quoting the invoice number. Thank you for your business.</p>
    """
    render(path, html, CSS_MODERN)
    return total


def letter_invoice(path):
    lines = [("Freight Delhi to Mumbai (FTL, 20 ft)", 1, 48000.00),
             ("Warehousing, Nov 2026 (pallet-days)", 350, 70.00)]
    total = sum(q * r for _, q, r in lines)
    gst_inc = round(total * 18 / 118, 2)
    html = f"""
    <h2>BLUESTONE LOGISTICS LLP</h2>
    <p>Unit 7, Bhiwandi Logistics Park, Thane, Maharashtra 421302<br/>GSTIN: 27AAJFB9012M1ZQ</p>
    <p>To: {BUYER[0]}, {BUYER[2]}</p>
    <p>Bill No.: BLL-1187<br/>Date: 28/11/2026<br/>Due Date: 28/12/2026</p>
    {lines_html(lines, ("No", "Service", "Qty", "Rate", "Amount"))}
    <p>Sub Total: Rs. {m(total)}<br/>
    Total (inclusive of GST): Rs. {m(total)}<br/>
    GST @18% included in above: Rs. {m(gst_inc)}</p>
    <p>All amounts are inclusive of GST. Kindly pay within 30 days.</p>
    <p>For Bluestone Logistics LLP<br/>Partner</p>
    """
    tmp = OUT / "_letter_tmp.pdf"
    render(tmp, html, CSS_LETTER)
    # Simulate a physical scan: rasterise, grey, slight rotation, blur and noise -> image-only PDF
    src = pymupdf.open(tmp)
    pix = src[0].get_pixmap(dpi=200)
    img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("L")
    img = img.rotate(0.7, expand=False, fillcolor=255, resample=Image.BICUBIC)
    img = img.filter(ImageFilter.GaussianBlur(0.5))
    random.seed(7)
    noise = Image.effect_noise(img.size, 18)
    img = Image.blend(img, noise, 0.06)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=70)
    out = pymupdf.open()
    page = out.new_page(width=595, height=842)
    page.insert_image(page.rect, stream=buf.getvalue())
    out.save(path, garbage=3, deflate=True)
    out.close()
    src.close()
    tmp.unlink()
    return total


def main():
    nw_lines = [("Ergonomic mesh office chair", 10, 8500.00),
                ("Height-adjustable standing desk", 4, 22000.00),
                ("Dual monitor arm", 10, 2450.00)]
    nw_addr = "B-17, Mayapuri Industrial Area Phase I, New Delhi 110064"
    manifest = []

    t = classic_invoice(OUT / "01_northwind_INV-2026-0042.pdf", "Northwind Traders Pvt Ltd", "07AABCN1234F1Z5",
                        nw_addr, "INV-2026-0042", "30 Nov 2026", "30 Dec 2026", "PO-2026-001", nw_lines)
    manifest.append(dict(id="happy_path", file="01_northwind_INV-2026-0042.pdf", order=1,
                         title="Happy path – Northwind Traders",
                         scenario="Clean machine-readable invoice, CGST+SGST shown separately, cites PO-2026-001. "
                                  "Total is 0.41% above PO – inside the 2% tolerance.",
                         expected_decision="AUTO_APPROVED", total=t))

    manifest.append(dict(id="duplicate_renamed", file="01_northwind_INV-2026-0042.pdf",
                         upload_as="Northwind_invoice_resent_FINAL.pdf", order=2,
                         title="Edge – exact duplicate, renamed file",
                         scenario="Same PDF re-sent under a different filename. Caught by file fingerprint.",
                         expected_decision="REJECTED", requires=["happy_path"], total=t))

    classic_invoice(OUT / "02_northwind_duplicate_reformatted.pdf", "Northwind Traders Pvt Ltd", "07AABCN1234F1Z5",
                    nw_addr, "INV 2026 0042", "30 Nov 2026", "30 Dec 2026", "PO-2026-001", nw_lines,
                    banner="PAYMENT REMINDER – copy of invoice re-issued")
    manifest.append(dict(id="duplicate_reformatted", file="02_northwind_duplicate_reformatted.pdf", order=3,
                         title="Edge – duplicate re-issued with reformatted number",
                         scenario="Vendor re-sends a 'reminder copy' with the number printed as 'INV 2026 0042'. "
                                  "Different file, same invoice – caught by normalised vendor + number.",
                         expected_decision="REJECTED", requires=["happy_path"], total=t))

    apex_addr = "44, 2nd Cross, Peenya Industrial Estate, Bengaluru 560058"
    t = modern_invoice(OUT / "03_apex_APX-1001_split_A.pdf", "Apex Office Supplies", "29AAGCA5678K1Z2", apex_addr,
                       "APX-1001", "12 Nov 2026", "12 Dec 2026", "PO-2026-010",
                       [("HP 89A toner cartridge", 20, 1850.00), ("A4 copier paper 75gsm, box of 5 reams", 25, 554.00)])
    manifest.append(dict(id="split_po_a", file="03_apex_APX-1001_split_A.pdf", order=4,
                         title="Edge – split PO, invoice 1 of 2",
                         scenario="First partial invoice against PO-2026-010 (₹1,00,000). IGST 18%. "
                                  "Fits the remaining balance → approved, PO becomes partially invoiced.",
                         expected_decision="AUTO_APPROVED", total=t))

    t = modern_invoice(OUT / "04_apex_APX-1002_split_B.pdf", "Apex Office Supplies", "29AAGCA5678K1Z2", apex_addr,
                       "APX-1002", "26 Nov 2026", "26 Dec 2026", "PO-2026-010",
                       [("HP 89A toner cartridge", 15, 1850.00), ("Imaging drum unit", 5, 2077.00)])
    manifest.append(dict(id="split_po_b", file="04_apex_APX-1002_split_B.pdf", order=5,
                         title="Edge – split PO, invoice 2 of 2 over-bills",
                         scenario="Second invoice against the same PO. Checked against the *remaining* balance "
                                  "(not the PO total) – exceeds it by 12.5%, beyond tolerance → human review.",
                         expected_decision="NEEDS_REVIEW", requires=["split_po_a"], total=t))

    t = letter_invoice(OUT / "05_bluestone_scanned_no_po.pdf")
    manifest.append(dict(id="scanned_implied_po", file="05_bluestone_scanned_no_po.pdf", order=6,
                         title="Edge – scanned invoice, no PO reference",
                         scenario="Image-only PDF (no text layer) with GST embedded in prices and no PO number. "
                                  "Requires OCR; PO is inferred from the vendor's only open PO.",
                         expected_decision="AUTO_APPROVED", total=t,
                         note="Needs Tesseract or an LLM key; otherwise the run is routed to review as unreadable."))

    t = modern_invoice(OUT / "06_globex_unapproved_vendor.pdf", "Globex Consulting LLP", "06AAKFG4321R1Z9",
                       "Tower B, Cyber Greens, DLF Phase 3, Gurugram 122002", "GBX-0193", "25 Nov 2026",
                       "10 Dec 2026", None, [("Strategy consulting retainer – November 2026", 1, 100000.00)])
    manifest.append(dict(id="unapproved_vendor", file="06_globex_unapproved_vendor.pdf", order=7,
                         title="Edge – vendor not on approved list",
                         scenario="Well-formed invoice from a vendor that is not in the approved-vendor master.",
                         expected_decision="REJECTED", total=t))

    t = classic_invoice(OUT / "07_contoso_missing_invoice_number.pdf", "Contoso Stationers", "24AAECC3456P1Z8",
                        "12 Ashram Road, Ahmedabad 380009", None, "27 Nov 2026", "27 Dec 2026", "PO-2026-004",
                        [("A4 ruled notebook, 200 pages", 100, 60.00), ("Gel pens, box of 10", 40, 150.00)])
    manifest.append(dict(id="missing_fields", file="07_contoso_missing_invoice_number.pdf", order=8,
                         title="Edge – missing invoice number",
                         scenario="Invoice has no invoice number. Cannot be paid or de-duplicated safely.",
                         expected_decision="NEEDS_REVIEW", total=t))

    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False))
    print(f"Wrote {len(manifest)} scenarios to {OUT}")


if __name__ == "__main__":
    main()
