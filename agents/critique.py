"""Critique agent for the bounded reflection loop."""

from __future__ import annotations

from llm import consume_traces, invoke_structured, load_prompt
from models.models import CritiqueResult, GraphState
from tools.agent_tools import CRITIQUE_TOOLS, set_tool_context


def run_critique(state: GraphState) -> GraphState:
    if state.approval is None or state.validation is None:
        state.errors.append("Critique skipped because approval or validation is missing.")
        return state
    set_tool_context(
        invoice=state.invoice,
        validation=state.validation,
        fx=state.fx,
        as_of_date=state.as_of_date,
    )
    state.critique = invoke_structured(
        CritiqueResult,
        load_prompt("critique"),
        (
            "Critique this proposed decision against the evidence.\n"
            f"Decision: {state.approval.model_dump_json()}"
        ),
        tools=CRITIQUE_TOOLS,
        stage="critique",
    )
    state.llm_traces.extend(consume_traces())
    if state.approval.decision == "approve" and not state.validation.passed:
        state.critique = CritiqueResult(
            verdict="revise",
            issues=["Deterministic guard: blocking validation issues cannot be approved."],
        )
    state.add_event("critique", "Completed critique", verdict=state.critique.verdict)
    return state
