"""Validation agent and deterministic invoice rules."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from config import AMOUNT_TOLERANCE, SCRUTINY_THRESHOLD
from models.models import GraphState, Invoice, ValidationIssue, ValidationReport
from db import evaluate_duplicate, get_all_stock
from tools.fx import resolve_fx_quote

TOLERANCE = Decimal(AMOUNT_TOLERANCE)
FRAUD_PATTERNS = ("urgent", "wire transfer", "pay immediately", "fraudster")
RECOVERABLE_MISSING_CODES = {"missing_vendor", "missing_due_date", "missing_invoice_number", "missing_currency"}


def run_validation(state: GraphState) -> GraphState:
    if state.invoice is None:
        state.errors.append("Validation skipped because ingestion produced no invoice.")
        state.final_status = "failed"
        return state
    state.validation = validate_invoice(state.invoice, state.as_of_date)
    state.add_event(
        "validation",
        "Completed deterministic validation",
        passed=state.validation.passed,
        issue_count=len(state.validation.issues),
    )
    return state


def validate_invoice(
    invoice: Invoice,
    as_of,
    inventory_path: Path | None = None,
    payments_path: Path | None = None,
) -> ValidationReport:
    issues: list[ValidationIssue] = []
    stock = get_all_stock(inventory_path)

    if not invoice.invoice_number:
        issues.append(_block("missing_invoice_number", "Invoice number is missing.", "invoice_number"))
    if not invoice.vendor:
        issues.append(_block("missing_vendor", "Vendor is missing.", "vendor"))
    if invoice.total is None:
        issues.append(_block("missing_total", "Total amount is missing.", "total"))
    if invoice.due_date is None:
        issues.append(_block("missing_due_date", "Due date is missing or unparseable.", "due_date"))
    if not invoice.currency:
        issues.append(_block("missing_currency", "Currency is missing.", "currency"))
    if not invoice.line_items:
        issues.append(_block("missing_items", "No line items were extracted.", "line_items"))

    aggregated: dict[str, Decimal] = {}
    computed_subtotal = Decimal("0")
    for index, item in enumerate(invoice.line_items):
        if item.quantity is None or item.unit_price is None:
            issues.append(_block("incomplete_line", f"Line {index + 1} is missing quantity or price.", "line_items"))
            continue
        if item.quantity <= 0:
            issues.append(_block("negative_or_zero_qty", f"{item.raw_item} has non-positive quantity {item.quantity}.", "quantity"))
        line_total = item.quantity * item.unit_price
        computed_subtotal += line_total
        if item.line_total is not None and abs(item.line_total - line_total) > TOLERANCE:
            issues.append(_block("line_arithmetic", f"{item.raw_item} line total does not equal quantity times price.", "line_total"))
        sku = item.item or item.raw_item
        aggregated[sku] = aggregated.get(sku, Decimal("0")) + item.quantity

    if len(invoice.line_items) != len({(i.item, i.unit_price, i.notes) for i in invoice.line_items}):
        issues.append(_warn("repeated_line_items", "Invoice contains repeated line items; quantities were aggregated for stock checks.", "line_items"))
    elif len(aggregated) < len(invoice.line_items):
        issues.append(_warn("repeated_line_items", "Invoice contains repeated SKUs; quantities were aggregated for stock checks.", "line_items"))

    snapshot: dict[str, int] = {}
    for sku, qty in aggregated.items():
        if sku not in stock:
            issues.append(_block("unknown_item", f"{sku} is not in inventory.", "item"))
            continue
        snapshot[sku] = stock[sku]
        if stock[sku] <= 0:
            issues.append(_block("zero_stock", f"{sku} has zero stock and is treated as unfulfillable.", "item"))
        elif qty > stock[sku]:
            issues.append(_block("insufficient_stock", f"{sku} requests {qty} but only {stock[sku]} are in stock.", "quantity"))

    if invoice.subtotal is not None and abs(invoice.subtotal - computed_subtotal) > TOLERANCE:
        issues.append(_block("subtotal_mismatch", f"Stated subtotal {invoice.subtotal} does not match computed {computed_subtotal}.", "subtotal"))

    tax = invoice.tax_amount or Decimal("0")
    shipping = invoice.shipping or Decimal("0")
    computed_total = computed_subtotal + tax + shipping
    if invoice.total is not None and abs(invoice.total - computed_total) > TOLERANCE:
        issues.append(_block("total_mismatch", f"Stated total {invoice.total} does not match computed {computed_total}.", "total"))

    haystack = " ".join(filter(None, [invoice.vendor, invoice.notes, invoice.payment_terms])).lower()
    if any(pattern in haystack for pattern in FRAUD_PATTERNS):
        issues.append(_warn("fraud_signals", "Invoice contains urgent or unusual payment language.", "notes"))

    usd_equivalent = _usd_equivalent(invoice, as_of, inventory_path)
    currency = (invoice.currency or "").upper()
    foreign_currency = bool(currency) and currency != "USD"
    fraud_signals = any(issue.code == "fraud_signals" for issue in issues)
    duplicate = evaluate_duplicate(invoice, payments_path)
    revision_after_payment = duplicate is not None and duplicate.status == "held"
    requires_scrutiny = (
        foreign_currency
        or fraud_signals
        or revision_after_payment
        or bool(usd_equivalent is not None and usd_equivalent > SCRUTINY_THRESHOLD)
    )
    if foreign_currency:
        issues.append(_warn("foreign_currency", f"Invoice currency is {currency} and must be reviewed by a VP and a human before payment.", "currency"))
    if usd_equivalent is not None and usd_equivalent > SCRUTINY_THRESHOLD:
        issues.append(_warn("high_value", f"USD equivalent {usd_equivalent} exceeds {SCRUTINY_THRESHOLD} and requires extra scrutiny.", "total"))
    if duplicate is not None and duplicate.status == "duplicate":
        issues.append(_block("duplicate", duplicate.detail, "invoice_number"))
    elif revision_after_payment:
        issues.append(_warn("revision_after_payment", duplicate.detail, "invoice_number"))

    blocking = [issue for issue in issues if issue.severity == "blocking"]
    passed = not blocking
    needs_info = bool(blocking) and all(issue.code in RECOVERABLE_MISSING_CODES for issue in blocking)
    if fraud_signals:
        needs_info = False
    return ValidationReport(
        passed=passed,
        needs_info=needs_info,
        issues=issues,
        aggregated_quantities=aggregated,
        computed_subtotal=computed_subtotal,
        computed_total=computed_total,
        stock_snapshot=snapshot,
        usd_equivalent=usd_equivalent,
        requires_scrutiny=requires_scrutiny,
    )


def _usd_equivalent(invoice: Invoice, as_of, inventory_path: Path | None) -> Decimal | None:
    if invoice.total is None or not invoice.currency:
        return None
    currency = invoice.currency.upper()
    if currency == "USD":
        return invoice.total
    quote = resolve_fx_quote(currency, "USD", as_of, inventory_path)
    if quote is None:
        return None
    return (invoice.total * Decimal(quote["rate"])).quantize(Decimal("0.01"))


def _block(code: str, message: str, field: str) -> ValidationIssue:
    return ValidationIssue(code=code, severity="blocking", message=message, field=field)


def _warn(code: str, message: str, field: str) -> ValidationIssue:
    return ValidationIssue(code=code, severity="warning", message=message, field=field)
