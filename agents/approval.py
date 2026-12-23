"""VP approval agent with read-only tool use."""

from __future__ import annotations

from llm import consume_traces, invoke_structured, load_prompt
from models.models import ApprovalDecision, GraphState
from tools.agent_tools import APPROVAL_TOOLS, set_tool_context


def run_approval(state: GraphState) -> GraphState:
    if state.invoice is None or state.validation is None:
        state.errors.append("Approval skipped because invoice or validation is missing.")
        return state
    previous = state.approval
    state.approval_attempts += 1
    set_tool_context(
        invoice=state.invoice,
        validation=state.validation,
        fx=state.fx,
        as_of_date=state.as_of_date,
    )
    retry_notes = ""
    if previous is not None and state.critique is not None:
        issues = "\n".join(f"- {issue}" for issue in state.critique.issues) or "- No specific issues were listed."
        retry_notes = (
            "This is a revision attempt after critique.\n"
            f"Previous decision: {previous.model_dump_json()}\n"
            f"Critique verdict: {state.critique.verdict}\n"
            f"Critique issues:\n{issues}\n"
            "Examine the previous decision, address each critique issue, and either "
            "change the decision or explain why the original decision still holds."
        )
    state.approval = invoke_structured(
        ApprovalDecision,
        load_prompt("approval"),
        (
            "Review this invoice for payment authorization.\n"
            f"Scrutiny required: {state.validation.requires_scrutiny}\n"
            f"{retry_notes}"
        ),
        tools=APPROVAL_TOOLS,
        stage="approval",
    )
    state.approval_history.append(state.approval)
    state.llm_traces.extend(consume_traces())
    state.add_event(
        "approval",
        "Recorded VP decision",
        decision=state.approval.decision,
        attempt=state.approval_attempts,
    )
    return state
