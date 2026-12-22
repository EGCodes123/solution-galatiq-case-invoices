"""Shared read-only LLM tools and per-agent access lists."""

from __future__ import annotations

from typing import Any

from langchain_core.tools import tool

from db import find_payment

_CONTEXT: dict[str, Any] = {}


def set_tool_context(**kwargs: Any) -> None:
    _CONTEXT.clear()
    _CONTEXT.update(kwargs)


@tool
def get_invoice_snapshot() -> dict[str, Any]:
    """Return the normalized invoice currently under review."""
    invoice = _CONTEXT.get("invoice")
    return invoice.model_dump(mode="json") if invoice is not None else {}


@tool
def get_validation_report() -> dict[str, Any]:
    """Return the deterministic validation report for the current invoice."""
    report = _CONTEXT.get("validation")
    return report.model_dump(mode="json") if report is not None else {}


@tool
def get_fx_quote() -> dict[str, Any]:
    """Return the local FX quote proposed for VP review. Empty for USD invoices."""
    quote = _CONTEXT.get("fx")
    return quote.model_dump(mode="json") if quote is not None else {}


@tool
def get_payment_history() -> dict[str, Any]:
    """Return any prior successful payment for this invoice number and vendor."""
    invoice = _CONTEXT.get("invoice")
    if invoice is None or not invoice.invoice_number or not invoice.vendor:
        return {"paid": False}
    existing = find_payment(invoice.invoice_number, invoice.vendor)
    return {"paid": existing is not None, "record": existing}


APPROVAL_TOOLS = [get_invoice_snapshot, get_validation_report, get_payment_history, get_fx_quote]
CRITIQUE_TOOLS = [get_invoice_snapshot, get_validation_report, get_payment_history, get_fx_quote]
REQUEST_INFO_TOOLS = [get_invoice_snapshot, get_validation_report]
