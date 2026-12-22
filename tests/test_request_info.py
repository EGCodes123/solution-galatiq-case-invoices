from datetime import date
from decimal import Decimal
from pathlib import Path

from agents.validation import validate_invoice
from graph import process_invoice
from models.models import InfoRequest, Invoice, LineItem


def test_missing_vendor_only_needs_info(isolated_dbs):
    inventory, payments = isolated_dbs
    invoice = Invoice(
        invoice_number="INV-2001",
        vendor=None,
        due_date=date(2026, 2, 1),
        currency="USD",
        line_items=[LineItem(raw_item="WidgetA", item="WidgetA", quantity=Decimal("1"), unit_price=Decimal("250"))],
        total=Decimal("250"),
        source_path="memory",
        source_format="json",
    )
    report = validate_invoice(invoice, date(2026, 2, 1), inventory, payments)
    assert not report.passed
    assert report.needs_info
    assert {issue.code for issue in report.issues if issue.severity == "blocking"} == {"missing_vendor"}


def test_missing_vendor_with_hard_failure_does_not_need_info(isolated_dbs):
    inventory, payments = isolated_dbs
    invoice = Invoice(
        invoice_number="INV-2002",
        vendor=None,
        due_date=date(2026, 2, 1),
        currency="USD",
        line_items=[LineItem(raw_item="WidgetA", item="WidgetA", quantity=Decimal("-1"), unit_price=Decimal("250"))],
        total=Decimal("-250"),
        source_path="memory",
        source_format="json",
    )
    report = validate_invoice(invoice, date(2026, 2, 1), inventory, payments)
    assert not report.passed
    assert not report.needs_info


def test_json_missing_vendor_skips_llm_extraction(isolated_dbs, tmp_path: Path, monkeypatch):
    invoice_path = tmp_path / "missing_vendor.json"
    invoice_path.write_text(
        """
        {
          "invoice_number": "INV-2003",
          "vendor": {"name": "", "address": null},
          "date": "2026-01-15",
          "due_date": "2026-02-01",
          "line_items": [{"item": "WidgetA", "quantity": 1, "unit_price": 250.00}],
          "subtotal": 250.00,
          "tax_amount": 0.00,
          "total": 250.00,
          "currency": "USD"
        }
        """,
        encoding="utf-8",
    )

    monkeypatch.setattr(
        "agents.request_info.invoke_structured",
        lambda *args, **kwargs: InfoRequest(
            to="vendor billing contact",
            subject="Missing vendor name for INV-2003",
            body="Please resend the invoice with the vendor company name.",
            missing_fields=["vendor"],
        ),
    )
    result = process_invoice(str(invoice_path), as_of=date(2026, 2, 1))
    assert result.invoice is not None
    assert result.invoice.vendor is None
    assert result.invoice.field_provenance.get("vendor") == "missing"
    assert result.invoice.field_provenance.get("invoice_number") == "parsed"
    assert result.final_status == "needs_info"


def test_request_info_drafts_email_and_holds_payment(isolated_dbs, tmp_path: Path, monkeypatch):
    invoice_path = tmp_path / "missing_vendor.json"
    invoice_path.write_text(
        """
        {
          "invoice_number": "INV-2003",
          "vendor": {"name": "", "address": null},
          "date": "2026-01-15",
          "due_date": "2026-02-01",
          "line_items": [{"item": "WidgetA", "quantity": 1, "unit_price": 250.00}],
          "subtotal": 250.00,
          "tax_amount": 0.00,
          "total": 250.00,
          "currency": "USD"
        }
        """,
        encoding="utf-8",
    )

    def fake_draft(schema, system_prompt, user_prompt, tools=None, stage="llm"):
        return InfoRequest(
            to="vendor billing contact",
            subject="Missing vendor name for INV-2003",
            body="Please resend the invoice with the vendor company name.",
            missing_fields=["vendor"],
        )

    monkeypatch.setattr("agents.request_info.invoke_structured", fake_draft)
    result = process_invoice(str(invoice_path), as_of=date(2026, 2, 1))
    assert result.final_status == "needs_info"
    assert result.info_request is not None
    assert "vendor" in result.info_request.body.lower() or "company" in result.info_request.body.lower()
    assert result.payment is not None
    assert result.payment.status == "held"
    assert result.approval is None

    from agents.payment import send_vendor_info_request

    sent = send_vendor_info_request(result.run_id)
    assert sent.final_status == "needs_info"
    assert sent.payment is not None
    assert "No email left this machine" in sent.payment.detail
