from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from agents.payment import ReviewError, approve_held_invoice, reject_held_invoice
from agents.validation import validate_invoice
from graph import process_invoice
from models.models import ApprovalDecision, CritiqueResult, Invoice, LineItem
from tools.parsers import load_invoice_document
from ui.helpers import can_approve_or_reject

DATA = Path(__file__).resolve().parents[1] / "data" / "invoices"
AS_OF = date(2026, 2, 1)


def _approve_and_accept(monkeypatch, *, scrutiny: bool = False, decision: str = "approve"):
    def approve(state):
        state.approval_attempts += 1
        state.approval = ApprovalDecision(
            decision=decision,
            rationale="Reviewed against the validation report.",
            scrutiny_applied=scrutiny,
        )
        state.approval_history.append(state.approval)
        return state

    def accept(state):
        state.critique = CritiqueResult(verdict="accept")
        state.critique_history.append(state.critique)
        return state

    monkeypatch.setattr("graph.run_approval", approve)
    monkeypatch.setattr("graph.run_critique", accept)


def test_exact_duplicate_is_labeled_duplicate(isolated_dbs, monkeypatch):
    _approve_and_accept(monkeypatch)
    first = process_invoice(str(DATA / "invoice_1004.json"), as_of=AS_OF)
    assert first.final_status == "paid"

    second = process_invoice(str(DATA / "invoice_1004.json"), as_of=AS_OF)
    assert second.final_status == "duplicate"
    assert second.payment is not None
    assert second.payment.status == "duplicate"
    assert second.approval is None


def test_revision_after_payment_is_held_for_human_review(isolated_dbs, monkeypatch):
    _approve_and_accept(monkeypatch)
    paid = process_invoice(str(DATA / "invoice_1004.json"), as_of=AS_OF)
    assert paid.final_status == "paid"

    _approve_and_accept(monkeypatch, scrutiny=True, decision="needs_human_review")
    revised = process_invoice(str(DATA / "invoice_1004_revised.json"), as_of=AS_OF)
    assert revised.validation is not None
    assert revised.validation.passed
    assert any(issue.code == "revision_after_payment" for issue in revised.validation.issues)
    assert revised.final_status == "pending_vp_review"
    assert revised.payment is not None
    assert revised.payment.status == "held"
    assert "rejected" not in (revised.payment.detail or "").lower()
    assert can_approve_or_reject(revised.final_status)

    rejected = reject_held_invoice(revised.run_id)
    assert rejected.final_status == "rejected"


def test_held_revision_cannot_be_paid_again(isolated_dbs, monkeypatch):
    _approve_and_accept(monkeypatch)
    process_invoice(str(DATA / "invoice_1004.json"), as_of=AS_OF)
    _approve_and_accept(monkeypatch, scrutiny=True, decision="needs_human_review")
    revised = process_invoice(str(DATA / "invoice_1004_revised.json"), as_of=AS_OF)

    try:
        approve_held_invoice(revised.run_id)
        raised = False
    except ReviewError as exc:
        raised = True
        assert "original invoice was paid" in str(exc).lower()
    assert raised


def test_fraud_language_holds_an_otherwise_clean_invoice(isolated_dbs, monkeypatch):
    inventory, payments = isolated_dbs
    invoice = Invoice(
        invoice_number="INV-FRAUD",
        vendor="Widgets Inc.",
        invoice_date=date(2026, 1, 15),
        due_date=date(2026, 2, 1),
        currency="USD",
        line_items=[
            LineItem(
                raw_item="WidgetA",
                item="WidgetA",
                quantity=Decimal("1"),
                unit_price=Decimal("250"),
                line_total=Decimal("250"),
            )
        ],
        subtotal=Decimal("250"),
        tax_amount=Decimal("0"),
        total=Decimal("250"),
        notes="URGENT - Pay immediately. Wire transfer preferred.",
        source_path="memory",
        source_format="json",
    )
    report = validate_invoice(invoice, AS_OF, inventory, payments)
    assert report.passed
    assert report.requires_scrutiny
    assert any(issue.code == "fraud_signals" for issue in report.issues)

    path = Path(isolated_dbs[0]).parent / "fraud.json"
    path.write_text(
        """
        {
          "invoice_number": "INV-FRAUD",
          "vendor": "Widgets Inc.",
          "date": "2026-01-15",
          "due_date": "2026-02-01",
          "currency": "USD",
          "line_items": [{"item": "WidgetA", "quantity": 1, "unit_price": 250.00, "amount": 250.00}],
          "subtotal": 250.00,
          "tax_amount": 0.00,
          "total": 250.00,
          "notes": "URGENT - Pay immediately. Wire transfer preferred."
        }
        """,
        encoding="utf-8",
    )
    _approve_and_accept(monkeypatch, scrutiny=True, decision="needs_human_review")
    result = process_invoice(str(path), as_of=AS_OF)
    assert result.final_status == "pending_vp_review"
    assert result.payment is not None
    assert result.payment.status == "held"


def test_missing_currency_needs_info_and_is_not_assumed_usd(isolated_dbs):
    inventory, payments = isolated_dbs
    invoice = Invoice(
        invoice_number="INV-NOCUR",
        vendor="Widgets Inc.",
        due_date=date(2026, 2, 1),
        currency=None,
        line_items=[LineItem(raw_item="WidgetA", item="WidgetA", quantity=Decimal("1"), unit_price=Decimal("250"))],
        total=Decimal("250"),
        source_path="memory",
        source_format="json",
    )
    report = validate_invoice(invoice, AS_OF, inventory, payments)
    assert not report.passed
    assert report.needs_info
    assert any(issue.code == "missing_currency" for issue in report.issues)

    parsed, _ = load_invoice_document(DATA / "invoice_1001.txt")
    assert parsed.currency == "USD"


def test_critique_guard_keeps_model_issues(isolated_dbs, monkeypatch):
    def approve(schema, system_prompt, user_prompt, tools=None, stage="llm"):
        return ApprovalDecision(
            decision="approve",
            rationale="Auto-pay this high-value invoice.",
            scrutiny_applied=False,
        )

    def critique(schema, system_prompt, user_prompt, tools=None, stage="llm"):
        return CritiqueResult(verdict="revise", issues=["Rationale cites facts that are not in the evidence."])

    monkeypatch.setattr("agents.approval.invoke_structured", approve)
    monkeypatch.setattr("agents.critique.invoke_structured", critique)

    result = process_invoice(str(Path(__file__).resolve().parents[1] / "data" / "demo" / "invoice_high_value.json"), as_of=AS_OF)
    assert result.critique_history
    issues = result.critique_history[0].issues
    assert "Rationale cites facts that are not in the evidence." in issues
    assert any("scrutiny" in issue.lower() for issue in issues)
