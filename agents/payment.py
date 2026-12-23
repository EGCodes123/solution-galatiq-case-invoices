"""Deterministic FX preparation, payment gate, rejection, and human VP review."""

from __future__ import annotations

import io
from contextlib import redirect_stdout
from decimal import Decimal

from agents.validation import validate_invoice
from config import SCRUTINY_THRESHOLD
from models.models import FxQuote, GraphState, PaymentResult
from db import (
    decrement_stock,
    evaluate_duplicate,
    load_run,
    record_payment,
    record_run,
    save_run,
)
from tools.fx import convert_amount, resolve_fx_quote
from tools.payment_api import mock_payment


class ReviewError(RuntimeError):
    pass


def run_fx(state: GraphState) -> GraphState:
    invoice = state.invoice
    if invoice is None or invoice.total is None:
        state.errors.append("FX skipped because invoice total is missing.")
        return state
    if not invoice.currency:
        state.errors.append("FX skipped because invoice currency is missing.")
        return state
    currency = invoice.currency.upper()
    quote = resolve_fx_quote(currency, "USD", state.as_of_date)
    if quote is None:
        state.errors.append(f"No FX rate for {currency}/USD.")
        state.add_event("fx", "FX lookup failed", currency=currency)
        return state
    rate = Decimal(quote["rate"])
    converted = convert_amount(invoice.total, rate)
    state.fx = FxQuote(
        base_currency=currency,
        quote_currency="USD",
        rate=rate,
        as_of_date=state.as_of_date,
        source=quote["source"],
        original_amount=invoice.total,
        converted_amount=converted,
        requires_human_review=currency != "USD",
    )
    state.add_event(
        "fx",
        "Proposed local FX rate for VP review",
        currency=currency,
        rate=str(rate),
        source=quote["source"],
        requires_human_review=currency != "USD",
    )
    return state


def run_payment(state: GraphState) -> GraphState:
    invoice = state.invoice
    validation = state.validation
    approval = state.approval
    if validation is not None and not validation.passed:
        state.llm_traces.append(
            {
                "stage": "approval",
                "provider": "none",
                "model": "none",
                "tools": [],
                "raw_response": "No LLM call was made because deterministic validation failed.",
                "structured": None,
            }
        )
        duplicate = evaluate_duplicate(invoice) if invoice is not None else None
        if duplicate is not None and duplicate.status == "duplicate":
            state.payment = duplicate
            state.final_status = "duplicate"
            record_run(invoice, state.invoice_path, "duplicate", duplicate.detail)
            state.add_event("payment", duplicate.detail, status="duplicate")
            return state
        return reject_invoice(state, "Invoice rejected because validation failed.")
    if invoice is None or validation is None or approval is None:
        state.payment = PaymentResult(status="failed", detail="Payment gate missing required state.")
        state.final_status = "failed"
        return state
    if not validation.passed:
        return reject_invoice(state, "Payment blocked by validation failures.")
    if not invoice.currency:
        return reject_invoice(state, "Payment blocked because currency is missing.")
    currency = invoice.currency.upper()
    human_requested = approval.decision == "needs_human_review"
    if approval.decision != "approve" and not human_requested:
        return reject_invoice(state, approval.rationale)
    if state.critique is None or state.critique.verdict != "accept":
        return reject_invoice(state, "Payment blocked because critique did not accept the decision.")
    duplicate = evaluate_duplicate(invoice)
    if duplicate is not None and duplicate.status == "duplicate":
        state.payment = duplicate
        state.final_status = "duplicate"
        record_run(invoice, state.invoice_path, "duplicate", duplicate.detail)
        state.add_event("payment", duplicate.detail, status="duplicate")
        return state
    if invoice.vendor is None or invoice.total is None:
        return reject_invoice(state, "Payment blocked because vendor or total is missing.")
    hold_status, hold_detail = _human_review_hold(state)
    if hold_status is not None:
        state.payment = PaymentResult(
            status="held",
            vendor=invoice.vendor,
            amount=invoice.total,
            currency=currency,
            detail=hold_detail,
        )
        state.final_status = hold_status
        record_run(invoice, state.invoice_path, state.final_status, hold_detail)
        state.add_event("payment", hold_detail, status=state.payment.status)
        return state

    pay_amount = invoice.total
    result = mock_payment(invoice.vendor, pay_amount)
    if result.get("status") != "success":
        state.payment = PaymentResult(
            status="failed",
            vendor=invoice.vendor,
            amount=pay_amount,
            currency="USD",
            detail="Mock payment API returned a failure.",
        )
        state.final_status = "failed"
        record_run(invoice, state.invoice_path, "failed", state.payment.detail)
        return state

    record_payment(
        invoice,
        amount=invoice.total,
        currency=invoice.currency,
        usd_amount=pay_amount,
        fx_rate=None if state.fx is None else state.fx.rate,
        detail="Paid after approval and critique.",
    )
    if state.validation.aggregated_quantities:
        decrement_stock(state.validation.aggregated_quantities)
    state.payment = PaymentResult(
        status="paid",
        vendor=invoice.vendor,
        amount=pay_amount,
        currency="USD",
        detail="Mock payment succeeded.",
    )
    state.final_status = "paid"
    record_run(invoice, state.invoice_path, "paid", state.payment.detail)
    state.add_event("payment", "Invoice paid", amount=str(pay_amount))
    return state


def reject_invoice(state: GraphState, reason: str) -> GraphState:
    issues = []
    if state.validation:
        issues = [issue.message for issue in state.validation.issues if issue.severity == "blocking"]
    detail = reason if not issues else reason + " " + " ".join(issues)
    state.payment = PaymentResult(
        status="skipped",
        vendor=None if state.invoice is None else state.invoice.vendor,
        amount=None if state.invoice is None else state.invoice.total,
        currency=None if state.invoice is None else state.invoice.currency,
        detail=detail,
    )
    state.final_status = "rejected"
    record_run(state.invoice, state.invoice_path, state.final_status, detail)
    state.add_event("reject", detail, status=state.final_status)
    return state


def approve_held_invoice(run_id: str) -> tuple[GraphState, str]:
    state = _require_held_vp_run(run_id)
    invoice = state.invoice
    if invoice is None or invoice.vendor is None or invoice.total is None:
        raise ReviewError("Held invoice is missing vendor or total.")

    report = validate_invoice(invoice, state.as_of_date)
    state.validation = report
    if not report.passed:
        raise ReviewError("Payment blocked because validation no longer passes.")

    duplicate = evaluate_duplicate(invoice)
    if duplicate is not None and duplicate.status == "duplicate":
        raise ReviewError(duplicate.detail)
    if duplicate is not None and duplicate.status == "held":
        raise ReviewError(
            "This revision arrived after the original invoice was paid. "
            "It cannot be auto-paid. Reject it or handle the difference outside this payment gate."
        )
    if not invoice.currency:
        raise ReviewError("Held invoice is missing currency.")

    currency = invoice.currency.upper()
    if currency != "USD":
        if state.fx is None:
            raise ReviewError("Held invoice is missing an FX quote.")
        pay_amount = state.fx.converted_amount
        pay_currency = "USD"
        ledger_detail = "Paid at the proposed FX rate after human VP approval."
        event_message = "Human VP approved foreign-currency payment"
        fx_rate = state.fx.rate
        usd_amount = pay_amount
    else:
        pay_amount = invoice.total
        pay_currency = "USD"
        ledger_detail = "Paid after human VP approval of a flagged invoice."
        event_message = "Human VP approved flagged invoice payment"
        fx_rate = None if state.fx is None else state.fx.rate
        usd_amount = pay_amount

    buffer = io.StringIO()
    with redirect_stdout(buffer):
        result = mock_payment(invoice.vendor, pay_amount)
    mock_log = buffer.getvalue().strip()
    if result.get("status") != "success":
        raise ReviewError("Mock payment API returned a failure.")

    record_payment(
        invoice,
        amount=invoice.total,
        currency=invoice.currency,
        usd_amount=usd_amount,
        fx_rate=fx_rate,
        detail=ledger_detail,
    )
    if report.aggregated_quantities:
        decrement_stock(report.aggregated_quantities)

    state.payment = PaymentResult(
        status="paid",
        vendor=invoice.vendor,
        amount=pay_amount,
        currency=pay_currency,
        detail=f"Mock payment succeeded. {mock_log}".strip(),
    )
    state.final_status = "paid"
    state.add_event("vp_review", event_message, amount=str(pay_amount))
    record_run(invoice, state.invoice_path, "paid", state.payment.detail)
    save_run(state, mock_payment_log=mock_log)
    return state, mock_log


def reject_held_invoice(run_id: str, reason: str = "Human VP rejected the flagged invoice.") -> GraphState:
    state = _require_held_vp_run(run_id)
    invoice = state.invoice
    state.payment = PaymentResult(
        status="skipped",
        vendor=None if invoice is None else invoice.vendor,
        amount=None if invoice is None else invoice.total,
        currency=None if invoice is None else invoice.currency,
        detail=reason,
    )
    state.final_status = "rejected"
    state.add_event("vp_review", reason)
    record_run(invoice, state.invoice_path, "rejected", reason)
    save_run(state)
    return state


def send_vendor_info_request(run_id: str) -> GraphState:
    state = load_run(run_id)
    if state is None:
        raise ReviewError("Invoice run was not found.")
    if state.final_status != "needs_info" or state.info_request is None:
        raise ReviewError("Only invoices waiting for vendor information can send a request.")
    detail = "Vendor information request recorded as sent. No email left this machine."
    if state.payment is not None:
        state.payment.detail = detail
    state.add_event("vp_review", detail, to=state.info_request.to, subject=state.info_request.subject)
    record_run(state.invoice, state.invoice_path, "needs_info", detail)
    save_run(state)
    return state


def approve_held_fx_invoice(run_id: str) -> tuple[GraphState, str]:
    return approve_held_invoice(run_id)


def reject_held_fx_invoice(run_id: str, reason: str = "Human VP rejected the foreign-currency invoice.") -> GraphState:
    return reject_held_invoice(run_id, reason)


def _human_review_hold(state: GraphState) -> tuple[str | None, str]:
    invoice = state.invoice
    validation = state.validation
    approval = state.approval
    if invoice is None or validation is None or approval is None:
        return None, ""
    currency = (invoice.currency or "").upper()
    usd_equivalent = validation.usd_equivalent
    high_value = usd_equivalent is not None and usd_equivalent > SCRUTINY_THRESHOLD
    issue_codes = {issue.code for issue in validation.issues}
    reasons: list[str] = []
    if currency and currency != "USD":
        reasons.append("Foreign-currency invoice held for VP and human review.")
        if state.fx is not None:
            reasons.append(
                f"Proposed conversion: {state.fx.original_amount} {state.fx.base_currency} "
                f"x {state.fx.rate} = {state.fx.converted_amount} USD via {state.fx.source}."
            )
    if high_value:
        reasons.append(
            f"USD equivalent {usd_equivalent} exceeds {SCRUTINY_THRESHOLD} and requires human VP approval."
        )
    if "fraud_signals" in issue_codes:
        reasons.append("Invoice contains urgent or unusual payment language and requires human VP review.")
    if "revision_after_payment" in issue_codes:
        reasons.append("A revision arrived after the original invoice was paid and requires human VP review.")
    if approval.decision == "needs_human_review" and approval.rationale:
        reasons.append(approval.rationale)
    if not reasons:
        return None, ""
    status = "pending_vp_fx_review" if currency != "USD" else "pending_vp_review"
    return status, " ".join(reasons)


def _require_held_vp_run(run_id: str) -> GraphState:
    state = load_run(run_id)
    if state is None:
        raise ReviewError("Invoice run was not found.")
    if state.final_status not in {"pending_vp_review", "pending_vp_fx_review"}:
        raise ReviewError("Only invoices waiting for VP review can be actioned.")
    return state
