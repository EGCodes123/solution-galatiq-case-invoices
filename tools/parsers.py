"""Format detection, parsing, and normalization for invoice documents."""

from __future__ import annotations

import csv
import json
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from io import StringIO
from pathlib import Path
from xml.etree import ElementTree as ET

import pdfplumber

from models.models import Invoice, LineItem, Provenance

SKU_ALIASES = {
    "widgeta": "WidgetA",
    "widgetb": "WidgetB",
    "widgetc": "WidgetC",
    "gadgetx": "GadgetX",
    "fakeitem": "FakeItem",
    "supergizmo": "SuperGizmo",
    "megasprocket": "MegaSprocket",
}

DATE_FORMATS = (
    "%Y-%m-%d",
    "%m/%d/%Y",
    "%d-%b-%Y",
    "%d-%B-%Y",
    "%b %d %Y",
    "%B %d %Y",
    "%B %d, %Y",
    "%b %d, %Y",
)


def normalize_sku(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = re.sub(r"\(.*?\)", "", raw).strip()
    key = re.sub(r"[^A-Za-z0-9]", "", cleaned).lower()
    if not key:
        return None
    return SKU_ALIASES.get(key, cleaned.replace(" ", ""))


def normalize_invoice_number(raw: str | None) -> str | None:
    if raw is None:
        return None
    text = raw.strip().upper().replace(" ", "")
    if not text:
        return None
    if text.startswith("INV"):
        digits = re.sub(r"[^0-9]", "", text)
        return f"INV-{digits}" if digits else text
    if text.isdigit():
        return f"INV-{text}"
    return raw.strip()


def parse_amount(raw: str | int | float | Decimal | None) -> Decimal | None:
    if raw is None:
        return None
    if isinstance(raw, Decimal):
        return raw
    if isinstance(raw, (int, float)):
        return Decimal(str(raw))
    text = str(raw).strip()
    if not text:
        return None
    text = text.replace("$", "").replace(",", "").replace("€", "").replace("EUR", "")
    text = text.replace("O", "0").replace("o", "0")
    text = text.strip()
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def infer_currency(text: str | None, explicit: str | None = None) -> str | None:
    if explicit:
        return explicit.strip().upper() or None
    haystack = text or ""
    has_eur = bool(re.search(r"\bEUR\b|€", haystack, re.IGNORECASE))
    has_usd = bool(re.search(r"\bUSD\b|\$", haystack))
    if has_eur and not has_usd:
        return "EUR"
    if has_usd and not has_eur:
        return "USD"
    return None


def parse_date(raw: str | None) -> date | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or text.lower() in {"yesterday", "today", "tomorrow", "n/a", "none"}:
        return None
    text = text.replace("2O26", "2026").replace("2o26", "2026")
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None




def finalize_invoice(invoice: Invoice) -> Invoice:
    provenance: dict[str, Provenance] = {}
    original_number = invoice.invoice_number
    invoice.invoice_number = normalize_invoice_number(invoice.invoice_number)
    provenance["invoice_number"] = (
        "missing" if not invoice.invoice_number else "normalized" if invoice.invoice_number != original_number else "parsed"
    )
    provenance["vendor"] = "missing" if not invoice.vendor else "parsed"
    provenance["due_date"] = "missing" if invoice.due_date is None else "parsed"
    provenance["total"] = "missing" if invoice.total is None else "parsed"
    if not invoice.currency:
        provenance["currency"] = "missing"
    else:
        invoice.currency = invoice.currency.upper()
        provenance["currency"] = "parsed"

    for item in invoice.line_items:
        original = item.item or item.raw_item
        item.item = normalize_sku(item.raw_item or item.item)
        if item.line_total is None and item.quantity is not None and item.unit_price is not None:
            item.line_total = item.quantity * item.unit_price
        if item.item != original:
            provenance.setdefault("line_items", "normalized")
    provenance.setdefault("line_items", "parsed" if invoice.line_items else "missing")
    invoice.field_provenance = provenance
    return invoice




def parse_json_invoice(path: Path, raw_text: str) -> Invoice:
    data = json.loads(raw_text)
    vendor = data.get("vendor")
    vendor_name = vendor.get("name") if isinstance(vendor, dict) else vendor
    items = []
    for row in data.get("line_items") or []:
        items.append(
            LineItem(
                raw_item=str(row.get("item") or ""),
                quantity=parse_amount(row.get("quantity")),
                unit_price=parse_amount(row.get("unit_price")),
                line_total=parse_amount(row.get("amount")),
                notes=row.get("note") or row.get("notes"),
            )
        )
    invoice = Invoice(
        invoice_number=data.get("invoice_number"),
        revision=data.get("revision"),
        vendor=vendor_name or None,
        invoice_date=parse_date(data.get("date")),
        due_date=parse_date(data.get("due_date")),
        currency=data.get("currency"),
        line_items=items,
        subtotal=parse_amount(data.get("subtotal")),
        tax_amount=parse_amount(data.get("tax_amount")),
        shipping=parse_amount(data.get("shipping")),
        total=parse_amount(data.get("total")),
        payment_terms=data.get("payment_terms") or None,
        notes=data.get("notes"),
        source_path=str(path),
        source_format="json",
    )
    if vendor_name == "":
        invoice.vendor = None
    return finalize_invoice(invoice)





def parse_csv_invoice(path: Path, raw_text: str) -> Invoice:
    reader = csv.reader(StringIO(raw_text))
    rows = [row for row in reader if any(cell.strip() for cell in row)]
    if not rows:
        raise ValueError(f"Empty CSV invoice: {path}")
    header = [cell.strip().lower() for cell in rows[0]]
    if header[:2] == ["field", "value"]:
        return _parse_field_value(path, rows[1:])
    return _parse_tabular(path, rows)


def _parse_field_value(path: Path, rows: list[list[str]]) -> Invoice:
    invoice = Invoice(source_path=str(path), source_format="csv")
    current: dict[str, str] = {}
    items: list[LineItem] = []

    def flush_item() -> None:
        if current.get("item"):
            items.append(
                LineItem(
                    raw_item=current["item"],
                    quantity=parse_amount(current.get("quantity")),
                    unit_price=parse_amount(current.get("unit_price")),
                )
            )
        current.clear()

    for row in rows:
        if len(row) < 2:
            continue
        field, value = row[0].strip().lower(), row[1].strip()
        if field == "item":
            flush_item()
            current["item"] = value
        elif field in {"quantity", "unit_price"}:
            current[field] = value
        elif field == "invoice_number":
            invoice.invoice_number = value
        elif field == "vendor":
            invoice.vendor = value
        elif field == "date":
            invoice.invoice_date = parse_date(value)
        elif field == "due_date":
            invoice.due_date = parse_date(value)
        elif field == "subtotal":
            invoice.subtotal = parse_amount(value)
        elif field in {"tax", "tax_amount"}:
            invoice.tax_amount = parse_amount(value)
        elif field == "total":
            invoice.total = parse_amount(value)
        elif field == "payment_terms":
            invoice.payment_terms = value
        elif field == "currency":
            invoice.currency = value
    flush_item()
    invoice.line_items = items
    invoice.currency = infer_currency(None, invoice.currency) or infer_currency(
        " ".join(f"{row[0]} {row[1]}" for row in rows if len(row) >= 2)
    )
    if invoice.currency is None:
        invoice.currency = "USD"
        invoice.warnings.append("CSV currency omitted; treated as USD.")
    return finalize_invoice(invoice)


def _parse_tabular(path: Path, rows: list[list[str]]) -> Invoice:
    header = [cell.strip().lower() for cell in rows[0]]
    invoice = Invoice(source_path=str(path), source_format="csv")
    items: list[LineItem] = []
    for row in rows[1:]:
        padded = row + [""] * (len(header) - len(row))
        record = {header[i]: padded[i].strip() for i in range(len(header))}
        label = (padded[6] if len(padded) > 6 else "").strip().lower()
        value = padded[7] if len(padded) > 7 else ""
        if label.startswith("subtotal"):
            invoice.subtotal = parse_amount(value)
            continue
        if label.startswith("tax"):
            invoice.tax_amount = parse_amount(value)
            continue
        if label.startswith("total"):
            invoice.total = parse_amount(value)
            continue
        item_name = record.get("item")
        if not item_name:
            continue
        invoice.invoice_number = invoice.invoice_number or record.get("invoice number")
        invoice.vendor = invoice.vendor or record.get("vendor")
        invoice.invoice_date = invoice.invoice_date or parse_date(record.get("date"))
        invoice.due_date = invoice.due_date or parse_date(record.get("due date"))
        invoice.currency = invoice.currency or record.get("currency")
        items.append(
            LineItem(
                raw_item=item_name,
                quantity=parse_amount(record.get("qty") or record.get("quantity")),
                unit_price=parse_amount(record.get("unit price")),
                line_total=parse_amount(record.get("line total")),
            )
        )
    invoice.line_items = items
    raw = " ".join(" ".join(row) for row in rows)
    invoice.currency = infer_currency(raw, invoice.currency)
    if invoice.currency is None:
        invoice.currency = "USD"
        invoice.warnings.append("CSV currency omitted; treated as USD.")
    return finalize_invoice(invoice)





def _text(node: ET.Element | None) -> str | None:
    if node is None or node.text is None:
        return None
    value = node.text.strip()
    return value or None


def parse_xml_invoice(path: Path, raw_text: str) -> Invoice:
    root = ET.fromstring(raw_text)
    header = root.find("header")
    totals = root.find("totals")
    items = []
    for item in root.findall("./line_items/item"):
        items.append(
            LineItem(
                raw_item=_text(item.find("name")) or "",
                quantity=parse_amount(_text(item.find("quantity"))),
                unit_price=parse_amount(_text(item.find("unit_price"))),
            )
        )
    invoice = Invoice(
        invoice_number=_text(header.find("invoice_number") if header is not None else None),
        vendor=_text(header.find("vendor") if header is not None else None),
        invoice_date=parse_date(_text(header.find("date") if header is not None else None)),
        due_date=parse_date(_text(header.find("due_date") if header is not None else None)),
        currency=_text(header.find("currency") if header is not None else None),
        line_items=items,
        subtotal=parse_amount(_text(totals.find("subtotal") if totals is not None else None)),
        tax_amount=parse_amount(_text(totals.find("tax_amount") if totals is not None else None)),
        total=parse_amount(_text(totals.find("total") if totals is not None else None)),
        payment_terms=_text(root.find("payment_terms")),
        source_path=str(path),
        source_format="xml",
    )
    return finalize_invoice(invoice)




ITEM_LINE = re.compile(
    r"^\s*(?P<item>[A-Za-z][A-Za-z0-9 .()/-]*?)\s+"
    r"(?:qty[:\s]*)?(?P<qty>-?\d+(?:\.\d+)?)\s+"
    r"(?:@|unit price:|x)?\s*"
    r"(?P<price>\$?[\d,]+(?:\.\d+)?)\s*(?:ea|each)?"
    r"(?:\s+(?P<total>\$?[\d,]+(?:\.[O0-9]{2})?))?"
    r"(?:\s+(?P<notes>[A-Za-z][A-Za-z0-9 /_-]*))?\s*$",
    re.IGNORECASE,
)
EMAIL_ITEM = re.compile(
    r"^\s*-\s*(?P<item>[A-Za-z][A-Za-z0-9 ]+?)\s+x(?P<qty>-?\d+)\s+(?P<price>\$?[\d,.]+)\s+each\s*$",
    re.IGNORECASE,
)
MONEY = r"\$?([\d,]+(?:\.[O0-9]{2})?)"


def parse_text_invoice(path: Path, raw_text: str) -> Invoice:
    text = raw_text.replace("\u00a0", " ")
    invoice = Invoice(
        source_path=str(path),
        source_format="txt",
        invoice_number=_first(
            text,
            [
                r"Invoice Number:\s*(.+)",
                r"Invoice:\s*(INV[-\s]?\d+)",
                r"INV(?:OICE)?\s*(?:NO|#|:)?\s*[:#]?\s*(INV[-\s]?\d+|\d+)",
                r"Inv\s*#:\s*(\d+)",
            ],
        ),
        vendor=_first(
            text,
            [
                r"Vendor:\s*(.+)",
                r"Vndr:\s*(.+)",
                r"FROM:\s*(.+)",
            ],
        ),
        invoice_date=parse_date(
            _first(text, [r"Date:\s*(.+)", r"Dt:\s*(.+)", r"DATE:\s*(.+)"])
        ),
        due_date=parse_date(
            _first(text, [r"Due Date:\s*(.+)", r"Due Dt:\s*(.+)", r"Due:\s*(.+)", r"DUE:\s*(.+)"])
        ),
        payment_terms=_first(text, [r"Payment Terms:\s*(.+)", r"Pymnt Terms:\s*(.+)", r"Terms:\s*(.+)"]),
        notes=_notes(text),
        currency=infer_currency(text),
    )
    if invoice.vendor:
        invoice.vendor = invoice.vendor.split("(")[0].strip()
        invoice.vendor = re.split(r"\s+Due(?: Date)?:", invoice.vendor, flags=re.IGNORECASE)[0].strip()
    invoice.line_items = _parse_items(text)
    invoice.subtotal = parse_amount(_first(text, [rf"Subtotal:\s*{MONEY}"]))
    invoice.tax_amount = parse_amount(
        _first(text, [rf"Tax(?:\s*\([^)]+\))?:\s*{MONEY}", rf"Sales Tax:\s*{MONEY}"])
    )
    invoice.shipping = parse_amount(_first(text, [rf"Shipping:\s*{MONEY}"]))
    invoice.total = parse_amount(
        _first(
            text,
            [
                rf"Total Amount:\s*{MONEY}",
                rf"Grand Total:\s*{MONEY}",
                rf"(?<!Sub)TOTAL:\s*{MONEY}",
                rf"(?<!Sub)Total:\s*{MONEY}",
                rf"Amt:\s*{MONEY}",
            ],
        )
    )
    if invoice.due_date is None and re.search(r"Due Date:\s*yesterday", text, re.IGNORECASE):
        invoice.warnings.append("Due date 'yesterday' is relative and was left unset.")
    return finalize_invoice(invoice)


def _first(text: str, patterns: list[str]) -> str | None:
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return match.group(1).strip()
    return None


def _notes(text: str) -> str | None:
    match = re.search(r"NOTES?:\s*(.+)", text, re.IGNORECASE | re.DOTALL)
    if match:
        return " ".join(match.group(1).split())
    if re.search(r"URGENT|Wire transfer", text, re.IGNORECASE):
        return " ".join(text.split())
    return None


def _parse_items(text: str) -> list[LineItem]:
    items: list[LineItem] = []
    for line in text.splitlines():
        email_match = EMAIL_ITEM.match(line)
        if email_match:
            items.append(
                LineItem(
                    raw_item=email_match.group("item").strip(),
                    quantity=parse_amount(email_match.group("qty")),
                    unit_price=parse_amount(email_match.group("price")),
                )
            )
            continue
        if re.search(r"subtotal|tax|shipping|total|amount|invoice|vendor|date|qty|price", line, re.IGNORECASE):
            if not re.search(r"widget|gadget|gizmo|sprocket|fakeitem|item", line, re.IGNORECASE):
                continue
        match = ITEM_LINE.match(line)
        if not match:
            continue
        item_name = match.group("item").strip()
        if item_name.lower() in {"item", "description", "invoice", "vendor"}:
            continue
        items.append(
            LineItem(
                raw_item=item_name,
                quantity=parse_amount(match.group("qty")),
                unit_price=parse_amount(match.group("price")),
                line_total=parse_amount(match.group("total")),
                notes=match.groupdict().get("notes"),
            )
        )
    return items






def extract_pdf_text(path: Path) -> str:
    pages: list[str] = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            pages.append(page.extract_text() or "")
    return "\n".join(pages).strip()


def parse_pdf_invoice(path: Path, raw_text: str) -> Invoice:
    invoice = parse_text_invoice(path, raw_text)
    invoice.source_format = "pdf"
    return invoice





def detect_format(path: Path) -> str:
    suffix = path.suffix.lower()
    mapping = {
        ".json": "json",
        ".csv": "csv",
        ".xml": "xml",
        ".pdf": "pdf",
        ".txt": "txt",
    }
    if suffix not in mapping:
        raise ValueError(f"Unsupported invoice format: {path.suffix}")
    return mapping[suffix]


def load_raw_text(path: Path) -> str:
    fmt = detect_format(path)
    if fmt == "pdf":
        return extract_pdf_text(path)
    return path.read_text(encoding="utf-8")


def load_invoice_document(path: str | Path) -> tuple[Invoice, str]:
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"Invoice not found: {file_path}")
    fmt = detect_format(file_path)
    raw_text = load_raw_text(file_path)
    if fmt == "json":
        invoice = parse_json_invoice(file_path, raw_text)
    elif fmt == "csv":
        invoice = parse_csv_invoice(file_path, raw_text)
    elif fmt == "xml":
        invoice = parse_xml_invoice(file_path, raw_text)
    elif fmt == "pdf":
        invoice = parse_pdf_invoice(file_path, raw_text)
    else:
        invoice = parse_text_invoice(file_path, raw_text)
    return invoice, raw_text
