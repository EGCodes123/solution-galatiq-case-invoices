"""Ingestion agent: parse and normalize invoice documents."""

from __future__ import annotations

from models.models import GraphState
from tools.parsers import load_invoice_document


def run_ingestion(state: GraphState) -> GraphState:
    invoice, raw_text = load_invoice_document(state.invoice_path)
    state.raw_text = raw_text
    state.invoice = invoice
    state.add_event("ingestion", "Parsed invoice document", format=invoice.source_format)
    state.llm_traces.append(
        {
            "stage": "ingestion",
            "provider": "parser",
            "model": "deterministic",
            "tools": [],
            "raw_response": "Parser extracted the invoice. Missing fields were left missing.",
            "structured": None,
        }
    )
    return state
