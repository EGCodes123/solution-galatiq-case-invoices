"""VP approval agent with read-only tool use."""

from __future__ import annotations

from llm import consume_traces, invoke_structured, load_prompt
from models.models import ApprovalDecision, GraphState
from tools.agent_tools import APPROVAL_TOOLS, set_tool_context


def run_approval(state: GraphState) -> GraphState:
    if state.invoice is None or state.validation is None:
        state.errors.append("Approval skipped because invoice or validation is missing.")
        return state
    state.approval_attempts += 1
    set_tool_context(
        invoice=state.invoice,
        validation=state.validation,
        fx=state.fx,
        as_of_date=state.as_of_date,
    )
    critique_notes = ""
    if state.critique and state.critique.issues:
        critique_notes = "Previous critique issues:\n" + "\n".join(state.critique.issues)
    state.approval = invoke_structured(
        ApprovalDecision,
        load_prompt("approval"),
        (
            "Review this invoice for payment authorization.\n"
            f"Scrutiny required: {state.validation.requires_scrutiny}\n"
            f"{critique_notes}"
        ),
        tools=APPROVAL_TOOLS,
        stage="approval",
    )
    state.llm_traces.extend(consume_traces())
    if state.validation.requires_scrutiny and state.approval.decision == "approve":
        state.approval.scrutiny_applied = True
    state.add_event("approval", "Recorded VP decision", decision=state.approval.decision)
    return state
