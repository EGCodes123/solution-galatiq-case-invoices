from __future__ import annotations

from datetime import date
from pathlib import Path

from graph import process_invoice
from llm import LLMConfigError, require_live_key
from models.models import ApprovalDecision

DATA = Path(__file__).resolve().parents[1] / "data" / "invoices"
AS_OF = date(2026, 2, 1)

REJECTED = [
    "invoice_1002.txt",
    "invoice_1003.txt",
    "invoice_1005.json",
    "invoice_1007.csv",
    "invoice_1008.txt",
    "invoice_1009.json",
    "invoice_1013.json",
    "invoice_1016.json",
]


def test_rejected_invoices_never_pay(isolated_dbs):
    for name in REJECTED:
        result = process_invoice(str(DATA / name), as_of=AS_OF)
        assert result.final_status == "rejected", name
        assert result.payment is not None
        assert result.payment.status in {"skipped", "held"}
        assert result.approval is None


def test_forced_approval_cannot_pay_invalid_invoice(isolated_dbs, monkeypatch):
    def approve_anyway(state):
        state.approval_attempts += 1
        state.approval = ApprovalDecision(
            decision="approve",
            rationale="Forced approval for gate test.",
            scrutiny_applied=True,
        )
        return state

    monkeypatch.setattr("graph.run_approval", approve_anyway)
    result = process_invoice(str(DATA / "invoice_1002.txt"), as_of=AS_OF)
    assert result.final_status == "rejected"
    assert result.payment is not None
    assert result.payment.status != "paid"


def test_grok_mode_requires_key(monkeypatch):
    monkeypatch.setattr("llm.LLM_MODE", "live")
    monkeypatch.setattr("llm.XAI_API_KEY", "")
    try:
        require_live_key()
        raised = False
    except LLMConfigError:
        raised = True
    assert raised
