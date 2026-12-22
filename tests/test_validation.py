from __future__ import annotations

from datetime import date
from pathlib import Path

from agents.validation import validate_invoice
from tools.parsers import load_invoice_document

DATA = Path(__file__).resolve().parents[1] / "data" / "invoices"
AS_OF = date(2026, 2, 1)


def _report(name: str, isolated_dbs):
    inventory, payments = isolated_dbs
    invoice, _ = load_invoice_document(DATA / name)
    return validate_invoice(invoice, AS_OF, inventory, payments)


def test_clean_invoice_passes(isolated_dbs):
    assert _report("invoice_1001.txt", isolated_dbs).passed


def test_assignment_normal_orders_pass(isolated_dbs):
    for name in ("invoice_1001.txt", "invoice_1004.json", "invoice_1006.csv"):
        report = _report(name, isolated_dbs)
        assert report.passed, name
        assert report.stock_snapshot


def test_assignment_unknown_widgetc_fails(isolated_dbs):
    report = _report("invoice_1016.json", isolated_dbs)
    assert not report.passed
    assert any(issue.code == "unknown_item" for issue in report.issues)


def test_overstock_fails(isolated_dbs):
    report = _report("invoice_1002.txt", isolated_dbs)
    assert not report.passed
    assert any(issue.code == "insufficient_stock" for issue in report.issues)


def test_zero_stock_fails(isolated_dbs):
    report = _report("invoice_1003.txt", isolated_dbs)
    assert not report.passed
    assert any(issue.code in {"zero_stock", "missing_due_date"} for issue in report.issues)


def test_unknown_item_fails(isolated_dbs):
    report = _report("invoice_1008.txt", isolated_dbs)
    assert not report.passed
    assert any(issue.code == "unknown_item" for issue in report.issues)


def test_negative_quantity_fails(isolated_dbs):
    report = _report("invoice_1009.json", isolated_dbs)
    assert not report.passed
    codes = {issue.code for issue in report.issues}
    assert "negative_or_zero_qty" in codes
    assert "missing_vendor" in codes


def test_arithmetic_mismatch_fails(isolated_dbs):
    report = _report("invoice_1007.csv", isolated_dbs)
    assert not report.passed
    assert any(issue.code == "total_mismatch" for issue in report.issues)


def test_repeated_sku_aggregates_within_stock(isolated_dbs):
    report = _report("invoice_1010.txt", isolated_dbs)
    assert report.passed
    assert report.aggregated_quantities["WidgetA"] == 12
