from datetime import date
from decimal import Decimal

from models.models import (
    ApprovalDecision,
    CritiqueResult,
    GraphState,
    Invoice,
    LineItem,
    PaymentResult,
    ValidationReport,
)
from tools.reporting import render_trace_report


def test_trace_report_is_human_readable():
    state = GraphState(
        run_id="test",
        invoice_path="data/invoices/invoice_1001.txt",
        as_of_date=date(2026, 2, 1),
        invoice=Invoice(
            invoice_number="INV-1001",
            vendor="Widgets Inc.",
            due_date=date(2026, 2, 1),
            currency="USD",
            total=Decimal("5000.00"),
            line_items=[LineItem(raw_item="WidgetA", item="WidgetA", quantity=Decimal("10"), unit_price=Decimal("250"))],
            source_path="data/invoices/invoice_1001.txt",
            source_format="txt",
        ),
        validation=ValidationReport(passed=True),
        approval=ApprovalDecision(decision="approve", rationale="Validation passed and the amount is payable."),
        critique=CritiqueResult(verdict="accept"),
        payment=PaymentResult(status="paid", vendor="Widgets Inc.", amount=Decimal("5000.00"), currency="USD", detail="Mock payment succeeded."),
        final_status="paid",
        llm_traces=[
            {
                "stage": "approval",
                "provider": "gemini",
                "model": "gemini-3.5-flash-lite",
                "tools": [
                    {"name": "thought", "result": "I should look up get_validation_report before deciding."},
                    {"name": "get_validation_report", "result": {"passed": True, "issues": [], "requires_scrutiny": False}},
                    {"name": "model_notes", "result": "[{'type': 'text', 'text': 'Looks payable.', 'extras': {'signature': 'abc'}}]"},
                ],
                "raw_response": '{"decision":"approve"}',
                "structured": {"decision": "approve", "rationale": "Validation passed and the amount is payable."},
            }
        ],
    )
    report = render_trace_report(state)
    assert "INVOICE RUN  INV-1001" in report
    assert "Status:   PAID" in report
    assert "Decision: approve" in report
    assert "Validation passed and the amount is payable." in report
    assert "signature" not in report
    assert "MODEL OUTPUTS" in report
    assert "Tool outputs:" in report
    assert '"passed": true' in report
    assert "Final model output:" in report
    assert "PAUSE" not in report
    assert "Thought:" not in report
