"""LangGraph construction, node wrappers, and routing."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal
from uuid import uuid4

from langgraph.graph import END, START, StateGraph

from agents.approval import run_approval
from agents.critique import run_critique
from agents.ingestion import run_ingestion
from agents.payment import run_fx, run_payment
from agents.request_info import run_request_info
from agents.validation import run_validation
from config import DEFAULT_AS_OF, MAX_APPROVAL_ATTEMPTS
from models.models import GraphState
from db import save_run


def _state(data: GraphState | dict[str, Any]) -> GraphState:
    return data if isinstance(data, GraphState) else GraphState.model_validate(data)


def ingest_node(data: dict[str, Any]) -> dict[str, Any]:
    return run_ingestion(_state(data)).model_dump()


def validate_node(data: dict[str, Any]) -> dict[str, Any]:
    return run_validation(_state(data)).model_dump()


def approve_node(data: dict[str, Any]) -> dict[str, Any]:
    state = run_fx(_state(data))
    return run_approval(state).model_dump()


def critique_node(data: dict[str, Any]) -> dict[str, Any]:
    return run_critique(_state(data)).model_dump()


def pay_node(data: dict[str, Any]) -> dict[str, Any]:
    return run_payment(_state(data)).model_dump()


def request_info_node(data: dict[str, Any]) -> dict[str, Any]:
    return run_request_info(_state(data)).model_dump()


def after_validation(data: dict[str, Any]) -> Literal["approve", "request_info", "pay"]:
    state = _state(data)
    if state.validation and state.validation.passed:
        return "approve"
    if state.validation and state.validation.needs_info:
        return "request_info"
    return "pay"


def after_critique(data: dict[str, Any]) -> Literal["approve", "pay"]:
    state = _state(data)
    if state.critique and state.critique.verdict == "revise" and state.approval_attempts < MAX_APPROVAL_ATTEMPTS:
        return "approve"
    return "pay"


def build_graph():
    graph = StateGraph(GraphState)
    graph.add_node("ingest", ingest_node)
    graph.add_node("validate", validate_node)
    graph.add_node("approve", approve_node)
    graph.add_node("critique", critique_node)
    graph.add_node("pay", pay_node)
    graph.add_node("request_info", request_info_node)
    graph.add_edge(START, "ingest")
    graph.add_edge("ingest", "validate")
    graph.add_conditional_edges(
        "validate",
        after_validation,
        {"approve": "approve", "request_info": "request_info", "pay": "pay"},
    )
    graph.add_edge("request_info", END)
    graph.add_edge("approve", "critique")
    graph.add_conditional_edges("critique", after_critique, {"approve": "approve", "pay": "pay"})
    graph.add_edge("pay", END)
    return graph.compile()


def render_langgraph_mermaid() -> str:
    return build_graph().get_graph().draw_mermaid()


def process_invoice(invoice_path: str, as_of: date | None = None) -> GraphState:
    app = build_graph()
    initial = GraphState(
        run_id=str(uuid4()),
        invoice_path=invoice_path,
        as_of_date=as_of or DEFAULT_AS_OF,
    )
    result = app.invoke(initial)
    state = result if isinstance(result, GraphState) else GraphState.model_validate(result)
    save_run(state)
    return state
