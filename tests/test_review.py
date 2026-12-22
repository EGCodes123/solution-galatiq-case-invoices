from __future__ import annotations

from datetime import date
from pathlib import Path

from agents.payment import (
    ReviewError,
    approve_held_fx_invoice,
    approve_held_invoice,
    reject_held_fx_invoice,
    reject_held_invoice,
    send_vendor_info_request,
)
from graph import process_invoice
from models.models import ApprovalDecision, CritiqueResult
from db import find_payment, get_stock, list_runs, load_run

DATA = Path(__file__).resolve().parents[1] / "data" / "invoices"
AS_OF = date(2026, 2, 1)


def _hold_foreign_invoice(monkeypatch):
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
    return process_invoice(str(DATA / "invoice_1014.xml"), as_of=AS_OF)


def test_pipeline_run_is_persisted(isolated_dbs):
    result = process_invoice(str(DATA / "invoice_1002.txt"), as_of=AS_OF)
    saved = load_run(result.run_id)
    assert saved is not None
    assert saved.final_status == "rejected"
    assert list_runs()[0]["run_id"] == result.run_id


def test_human_vp_can_pay_held_fx_invoice(isolated_dbs, monkeypatch):
    inventory, payments = isolated_dbs
    held = _hold_foreign_invoice(monkeypatch)
    assert held.final_status == "pending_vp_fx_review"

    paid, mock_log = approve_held_fx_invoice(held.run_id)
    assert paid.final_status == "paid"
    assert paid.payment is not None
    assert paid.payment.status == "paid"
    assert "Paid" in mock_log
    assert "TechParts International" in mock_log
    assert find_payment("INV-1014", "TechParts International", payments) is not None
    assert get_stock("WidgetA", inventory) == 11
    assert get_stock("WidgetB", inventory) == 4


def _hold_high_value_invoice(monkeypatch):
    def approve(state):
        state.approval_attempts += 1
        state.approval = ApprovalDecision(
            decision="approve",
            rationale="High-value invoice reviewed with extra scrutiny.",
            scrutiny_applied=True,
        )
        return state

    def accept(state):
        state.critique = CritiqueResult(verdict="accept")
        return state

    monkeypatch.setattr("graph.run_approval", approve)
    monkeypatch.setattr("graph.run_critique", accept)
    demo = Path(__file__).resolve().parents[1] / "data" / "demo" / "invoice_high_value.json"
    return process_invoice(str(demo), as_of=AS_OF)


def test_high_value_invoice_is_held_for_vp(isolated_dbs, monkeypatch):
    held = _hold_high_value_invoice(monkeypatch)
    assert held.validation is not None
    assert held.validation.passed
    assert held.validation.requires_scrutiny
    assert held.final_status == "pending_vp_review"
    assert held.payment is not None
    assert held.payment.status == "held"
    assert "10000" in held.payment.detail


def test_human_vp_can_pay_held_high_value_invoice(isolated_dbs, monkeypatch):
    inventory, payments = isolated_dbs
    held = _hold_high_value_invoice(monkeypatch)
    paid, mock_log = approve_held_invoice(held.run_id)
    assert paid.final_status == "paid"
    assert "Paid" in mock_log
    assert find_payment("INV-2004", "Widgets Inc.", payments) is not None
    assert get_stock("WidgetA", inventory) == 5
    assert get_stock("WidgetB", inventory) == 0
    assert get_stock("GadgetX", inventory) == 0


def test_human_vp_can_reject_held_fx_invoice(isolated_dbs, monkeypatch):
    held = _hold_foreign_invoice(monkeypatch)
    rejected = reject_held_fx_invoice(held.run_id)
    assert rejected.final_status == "rejected"
    try:
        approve_held_fx_invoice(held.run_id)
        raised = False
    except ReviewError:
        raised = True
    assert raised
