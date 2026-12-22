from datetime import date
from decimal import Decimal
from pathlib import Path

from agents.validation import validate_invoice
from graph import process_invoice
from models.models import ApprovalDecision, CritiqueResult
from tools.fx import resolve_fx_quote
from tools.parsers import load_invoice_document

DATA = Path(__file__).resolve().parents[1] / "data" / "invoices"


def test_fx_uses_local_table(isolated_dbs):
    inventory, _payments = isolated_dbs
    quote = resolve_fx_quote("EUR", "USD", date(2026, 2, 1), inventory)
    assert quote is not None
    assert quote["source"] == "local_fx_table"
    assert quote["rate"] == "1.0850"


def test_foreign_invoice_is_flagged_for_scrutiny(isolated_dbs):
    inventory, payments = isolated_dbs
    invoice, _ = load_invoice_document(DATA / "invoice_1014.xml")
    report = validate_invoice(invoice, date(2026, 2, 1), inventory, payments)
    assert report.passed
    assert report.requires_scrutiny
    assert any(issue.code == "foreign_currency" for issue in report.issues)
    assert report.usd_equivalent == Decimal("4475.62")


def test_foreign_invoice_is_held_after_approval(isolated_dbs, monkeypatch):
    def approve(state):
        state.approval_attempts += 1
        state.approval = ApprovalDecision(
            decision="approve",
            rationale="Foreign currency reviewed.",
            scrutiny_applied=True,
        )
        return state

    def accept(state):
        state.critique = CritiqueResult(verdict="accept")
        return state

    monkeypatch.setattr("graph.run_approval", approve)
    monkeypatch.setattr("graph.run_critique", accept)
    result = process_invoice(str(DATA / "invoice_1014.xml"), as_of=date(2026, 2, 1))
    assert result.fx is not None
    assert result.fx.requires_human_review
    assert result.final_status == "pending_vp_fx_review"
    assert result.payment is not None
    assert result.payment.status == "held"


def test_foreign_invoice_needs_human_review_is_held(isolated_dbs, monkeypatch):
    def review(state):
        state.approval_attempts += 1
        state.approval = ApprovalDecision(
            decision="needs_human_review",
            rationale="Foreign currency requires human VP review.",
            scrutiny_applied=True,
        )
        return state

    def accept(state):
        state.critique = CritiqueResult(verdict="accept")
        return state

    monkeypatch.setattr("graph.run_approval", review)
    monkeypatch.setattr("graph.run_critique", accept)
    result = process_invoice(str(DATA / "invoice_1014.xml"), as_of=date(2026, 2, 1))
    assert result.final_status == "pending_vp_fx_review"
    assert result.payment is not None
    assert result.payment.status == "held"
