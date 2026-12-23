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
    guard_issues = _deterministic_issues(state)
    if guard_issues:
        merged = list(state.critique.issues)
        for issue in guard_issues:
            if issue not in merged:
                merged.append(issue)
        state.critique = CritiqueResult(verdict="revise", issues=merged)
    state.critique_history.append(state.critique)
    state.add_event(
        "critique",
        "Completed critique",
        verdict=state.critique.verdict,
        attempt=state.approval_attempts,
    )
    return state


def _deterministic_issues(state: GraphState) -> list[str]:
    approval = state.approval
    validation = state.validation
    if approval is None or validation is None:
        return []
    issues: list[str] = []
    if approval.decision == "approve" and not validation.passed:
        issues.append("Deterministic guard: blocking validation issues cannot be approved.")
    if approval.decision == "approve" and validation.requires_scrutiny and not approval.scrutiny_applied:
        issues.append("Deterministic guard: extra scrutiny is required before this invoice can be approved.")
    return issues
