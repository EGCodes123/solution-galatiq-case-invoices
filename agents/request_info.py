"""Draft a vendor email when an invoice is missing recoverable fields."""

from __future__ import annotations

from llm import consume_traces, invoke_structured, load_prompt
from models.models import GraphState, InfoRequest, PaymentResult
from tools.agent_tools import REQUEST_INFO_TOOLS, set_tool_context
from db import record_run


def run_request_info(state: GraphState) -> GraphState:
    if state.invoice is None or state.validation is None:
        state.errors.append("Info request skipped because invoice or validation is missing.")
        state.final_status = "failed"
        return state

    missing_fields = [
        issue.field or issue.code
        for issue in state.validation.issues
        if issue.severity == "blocking"
    ]
    set_tool_context(invoice=state.invoice, validation=state.validation, as_of_date=state.as_of_date)
    draft = invoke_structured(
        InfoRequest,
        load_prompt("request_info"),
        (
            "Draft an email requesting the missing invoice fields.\n"
            f"Missing fields: {', '.join(missing_fields)}"
        ),
        tools=REQUEST_INFO_TOOLS,
        stage="request_info",
    )
    draft.missing_fields = missing_fields
    state.info_request = draft
    state.llm_traces.extend(consume_traces())
    state.payment = PaymentResult(
        status="held",
        vendor=state.invoice.vendor,
        amount=state.invoice.total,
        currency=state.invoice.currency,
        detail="Invoice held pending vendor response. Email drafted, not sent.",
    )
    state.final_status = "needs_info"
    record_run(state.invoice, state.invoice_path, "needs_info", state.payment.detail)
    state.add_event("request_info", "Drafted vendor information request", missing_fields=missing_fields)
    return state
