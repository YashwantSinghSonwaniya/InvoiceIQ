
import re
import fitz


def extract_invoice_data(file_path):

    doc = fitz.open(file_path)
    text = "\n".join(page.get_text() for page in doc)
    doc.close()

    lines = [line.strip() for line in text.splitlines() if line.strip()]

    def find(patterns, default="Unknown"):
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
            if match:
                return match.group(1).strip()
        return default

    def amount(patterns):
        value = find(patterns, "0")
        try:
            cleaned = re.sub(r"[₹$,\s]", "", value)
            return float(cleaned)
        except (ValueError, TypeError):
            return 0.0

    vendor = lines[0][:100] if lines else "Unknown"

    invoice_number = find([
        r"Invoice\s*(?:No\.?|Number|#)\s*[:#-]?\s*([A-Z0-9/-]+)",
        r"Bill\s*(?:No\.?|Number)\s*[:#-]?\s*([A-Z0-9/-]+)",
        r"Reference\s*(?:No\.?|Number)\s*[:#-]?\s*([A-Z0-9/-]+)",
    ])

    invoice_date = find([
        r"Invoice\s*Date\s*[:#]?\s*(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})",
        r"\bDate\s*[:#]?\s*(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})",
    ])

    due_date = find([
        r"Due\s*Date\s*[:#]?\s*(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})",
        r"Payment\s*Due\s*[:#]?\s*(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})",
    ])

    subtotal = amount([
        r"Sub[\s-]*Total\s*[:₹$]?\s*([\d,]+\.?\d*)",
        r"Taxable\s*Amount\s*[:₹$]?\s*([\d,]+\.?\d*)",
    ])

    discount = amount([
        r"Discount\s*[:₹$-]*\s*([\d,]+\.?\d*)",
        r"Less\s*[:₹$]?\s*([\d,]+\.?\d*)",
    ])

    tax = amount([
        r"Total\s*Tax\s*[:₹$]?\s*([\d,]+\.?\d*)",
        r"GST\s*[:₹$]?\s*([\d,]+\.?\d*)",
        r"Tax\s*Amount\s*[:₹$]?\s*([\d,]+\.?\d*)",
        r"Tax\s*[:₹$]?\s*([\d,]+\.?\d*)",
    ])

    total = amount([
        r"Grand\s*Total\s*[:₹$]?\s*([\d,]+\.?\d*)",
        r"Total\s*Amount\s*[:₹$]?\s*([\d,]+\.?\d*)",
        r"Amount\s*Due\s*[:₹$]?\s*([\d,]+\.?\d*)",
        r"Net\s*Amount\s*[:₹$]?\s*([\d,]+\.?\d*)",
        r"^\s*Total\s*[:₹$]?\s*([\d,]+\.?\d*)\s*$",
    ])

    return {
        "vendor": vendor,
        "invoice_number": invoice_number,
        "invoice_date": invoice_date,
        "due_date": due_date,
        "subtotal": subtotal,
        "discount": discount,
        "tax": tax,
        "total": total,
    }


def validate_invoice_data(data):
    errors = []

    if not data["vendor"] or data["vendor"] == "Unknown":
        errors.append("Vendor name is missing")

    if not data["invoice_number"] or data["invoice_number"] == "Unknown":
        errors.append("Invoice number is missing")

    if data["total"] <= 0:
        errors.append("Invoice total must be greater than zero")

    expected_total = (
        data["subtotal"] - data["discount"] + data["tax"]
    )

    if abs(expected_total - data["total"]) > 1:
        errors.append("Invoice total does not match subtotal - discount + tax")

    return errors
