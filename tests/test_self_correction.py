from __future__ import annotations

from datetime import date
from pathlib import Path

from graph import process_invoice
from models.models import ApprovalDecision, CritiqueResult

DATA = Path(__file__).resolve().parents[1] / "data"
AS_OF = date(2026, 2, 1)
CLEAN = DATA / "invoices" / "invoice_1001.txt"
HIGH_VALUE = DATA / "demo" / "invoice_high_value.json"


def _script_models(monkeypatch, approvals: list[ApprovalDecision], critiques: list[CritiqueResult]):
    approval_prompts: list[str] = []
    critique_prompts: list[str] = []

    def fake_approval(schema, system_prompt, user_prompt, tools=None, stage="llm"):
        approval_prompts.append(user_prompt)
        return approvals.pop(0)

    def fake_critique(schema, system_prompt, user_prompt, tools=None, stage="llm"):
        critique_prompts.append(user_prompt)
        if critiques:
            return critiques.pop(0)
        return CritiqueResult(verdict="accept")

    monkeypatch.setattr("agents.approval.invoke_structured", fake_approval)
    monkeypatch.setattr("agents.critique.invoke_structured", fake_critique)
    return approval_prompts, critique_prompts


def test_reasoning_error_is_critiqued_and_corrected(isolated_dbs, monkeypatch):
    approvals = [
        ApprovalDecision(
            decision="approve",
            rationale="The invoice total is 5000 USD, so it can be auto-paid.",
            scrutiny_applied=False,
        ),
        ApprovalDecision(
            decision="needs_human_review",
            rationale="USD equivalent 11250 exceeds 10000. Extra scrutiny applied and human VP review is required.",
            scrutiny_applied=True,
        ),
    ]
    critiques = [
        CritiqueResult(verdict="accept"),
        CritiqueResult(verdict="accept"),
    ]
    _script_models(monkeypatch, approvals, critiques)

    result = process_invoice(str(HIGH_VALUE), as_of=AS_OF)

    assert result.approval_attempts == 2
    assert len(result.approval_history) == 2
    assert result.approval_history[0].decision == "approve"
    assert result.approval_history[1].decision == "needs_human_review"
    assert result.critique_history[0].verdict == "revise"
    assert any("10000" in issue or "scrutiny" in issue.lower() for issue in result.critique_history[0].issues)
    assert result.critique is not None
    assert result.critique.verdict == "accept"
    assert result.final_status == "pending_vp_review"
    assert result.payment is not None
    assert result.payment.status == "held"


def test_second_attempt_receives_previous_decision_and_critique(isolated_dbs, monkeypatch):
    approvals = [
        ApprovalDecision(
            decision="approve",
            rationale="Auto-pay this high-value invoice.",
            scrutiny_applied=False,
        ),
        ApprovalDecision(
            decision="needs_human_review",
            rationale="Corrected after critique: amount exceeds 10000.",
            scrutiny_applied=True,
        ),
    ]
    approval_prompts, _critique_prompts = _script_models(
        monkeypatch,
        approvals,
        [CritiqueResult(verdict="accept"), CritiqueResult(verdict="accept")],
    )

    process_invoice(str(HIGH_VALUE), as_of=AS_OF)

    assert len(approval_prompts) == 2
    retry_prompt = approval_prompts[1]
    assert "Previous decision:" in retry_prompt
    assert "Auto-pay this high-value invoice." in retry_prompt
    assert "Critique verdict: revise" in retry_prompt
    assert "Critique issues:" in retry_prompt
    assert "scrutiny" in retry_prompt.lower() or "10000" in retry_prompt


def test_correct_decision_is_accepted_without_retry(isolated_dbs, monkeypatch):
    _script_models(
        monkeypatch,
        [
            ApprovalDecision(
                decision="approve",
                rationale="Validation passed, USD, and the amount is under 10000.",
                scrutiny_applied=False,
            )
        ],
        [CritiqueResult(verdict="accept")],
    )

    result = process_invoice(str(CLEAN), as_of=AS_OF)

    assert result.approval_attempts == 1
    assert len(result.approval_history) == 1
    assert len(result.critique_history) == 1
    assert result.critique is not None
    assert result.critique.verdict == "accept"
    assert result.final_status == "paid"


def test_persistent_disagreement_stops_at_attempt_limit(isolated_dbs, monkeypatch):
    approvals = [
        ApprovalDecision(decision="approve", rationale="Pay it.", scrutiny_applied=False),
        ApprovalDecision(decision="approve", rationale="Still pay it.", scrutiny_applied=False),
    ]
    _script_models(
        monkeypatch,
        approvals,
        [CritiqueResult(verdict="revise", issues=["Still unsupported."]), CritiqueResult(verdict="revise", issues=["Still unsupported."])],
    )

    result = process_invoice(str(CLEAN), as_of=AS_OF)

    assert result.approval_attempts == 2
    assert result.critique is not None
    assert result.critique.verdict == "revise"
    assert result.final_status == "rejected"
    assert result.payment is not None
    assert result.payment.status != "paid"


def test_revised_approval_cannot_bypass_high_value_hold(isolated_dbs, monkeypatch):
    approvals = [
        ApprovalDecision(decision="reject", rationale="Rejecting without checking the amount.", scrutiny_applied=False),
        ApprovalDecision(
            decision="approve",
            rationale="Changed to approve after critique, with scrutiny applied.",
            scrutiny_applied=True,
        ),
    ]
    _script_models(
        monkeypatch,
        approvals,
        [
            CritiqueResult(verdict="revise", issues=["Rejection is unsupported by the validation report."]),
            CritiqueResult(verdict="accept"),
        ],
    )

    result = process_invoice(str(HIGH_VALUE), as_of=AS_OF)

    assert result.approval_attempts == 2
    assert result.approval is not None
    assert result.approval.decision == "approve"
    assert result.final_status == "pending_vp_review"
    assert result.payment is not None
    assert result.payment.status == "held"


def test_incorrect_rejection_can_be_reconsidered(isolated_dbs, monkeypatch):
    approvals = [
        ApprovalDecision(
            decision="reject",
            rationale="Rejecting because the vendor name looks unfamiliar.",
            scrutiny_applied=False,
        ),
        ApprovalDecision(
            decision="approve",
            rationale="Validation passed and payment history is clean, so the earlier rejection was unsupported.",
            scrutiny_applied=False,
        ),
    ]
    _script_models(
        monkeypatch,
        approvals,
        [
            CritiqueResult(
                verdict="revise",
                issues=["Validation passed and the rejection rationale is not supported by the evidence."],
            ),
            CritiqueResult(verdict="accept"),
        ],
    )

    result = process_invoice(str(CLEAN), as_of=AS_OF)

    assert result.approval_attempts == 2
    assert result.approval_history[0].decision == "reject"
    assert result.approval_history[1].decision == "approve"
    assert result.final_status == "paid"
