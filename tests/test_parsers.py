from __future__ import annotations

from pathlib import Path

from tools.parsers import load_invoice_document

DATA = Path(__file__).resolve().parents[1] / "data" / "invoices"


def test_parse_clean_txt():
    invoice, _ = load_invoice_document(DATA / "invoice_1001.txt")
    assert invoice.invoice_number == "INV-1001"
    assert invoice.vendor == "Widgets Inc."
    assert invoice.total is not None
    assert len(invoice.line_items) == 2


def test_parse_messy_txt_normalizes_ocr():
    invoice, _ = load_invoice_document(DATA / "invoice_1012.txt")
    assert invoice.invoice_number == "INV-1012"
    assert {item.item for item in invoice.line_items} == {"WidgetA", "WidgetB", "GadgetX"}
    assert invoice.total is not None


def test_parse_json_nested_vendor():
    invoice, _ = load_invoice_document(DATA / "invoice_1004.json")
    assert invoice.vendor == "Precision Parts Ltd."
    assert invoice.currency == "USD"


def test_parse_field_value_csv():
    invoice, _ = load_invoice_document(DATA / "invoice_1006.csv")
    assert invoice.invoice_number == "INV-1006"
    assert len(invoice.line_items) == 2


def test_parse_xml_eur():
    invoice, _ = load_invoice_document(DATA / "invoice_1014.xml")
    assert invoice.currency == "EUR"
    assert invoice.total is not None


def test_parse_pdf():
    invoice, raw = load_invoice_document(DATA / "invoice_1011.pdf")
    assert "INV-1011" in raw
    assert invoice.invoice_number == "INV-1011"
    assert invoice.total is not None
