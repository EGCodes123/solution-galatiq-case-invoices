"""Pydantic models for invoices and LangGraph state.

Keep this module aligned with docs/state/graph_state.md.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field


Provenance = Literal["parsed", "normalized", "llm_extracted", "missing"]
Severity = Literal["blocking", "warning"]
ApprovalChoice = Literal["approve", "reject", "needs_human_review"]
CritiqueVerdict = Literal["accept", "revise"]
PaymentStatus = Literal["paid", "skipped", "duplicate", "failed", "held"]


class LineItem(BaseModel):
    raw_item: str
    item: str | None = None
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    line_total: Decimal | None = None
    notes: str | None = None


class Invoice(BaseModel):
    invoice_number: str | None = None
    revision: str | None = None
    vendor: str | None = None
    invoice_date: date | None = None
    due_date: date | None = None
    currency: str | None = None
    line_items: list[LineItem] = Field(default_factory=list)
    subtotal: Decimal | None = None
    tax_amount: Decimal | None = None
    shipping: Decimal | None = None
    total: Decimal | None = None
    payment_terms: str | None = None
    notes: str | None = None
    source_path: str
    source_format: str
    field_provenance: dict[str, Provenance] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


class ValidationIssue(BaseModel):
    code: str
    severity: Severity
    message: str
    field: str | None = None


class ValidationReport(BaseModel):
    passed: bool
    needs_info: bool = False
    issues: list[ValidationIssue] = Field(default_factory=list)
    aggregated_quantities: dict[str, Decimal] = Field(default_factory=dict)
    computed_subtotal: Decimal | None = None
    computed_total: Decimal | None = None
    stock_snapshot: dict[str, int] = Field(default_factory=dict)
    usd_equivalent: Decimal | None = None
    requires_scrutiny: bool = False


class ApprovalDecision(BaseModel):
    decision: ApprovalChoice
    rationale: str
    risk_flags: list[str] = Field(default_factory=list)
    scrutiny_applied: bool = False


class CritiqueResult(BaseModel):
    verdict: CritiqueVerdict
    issues: list[str] = Field(default_factory=list)


class FxQuote(BaseModel):
    base_currency: str
    quote_currency: str
    rate: Decimal
    as_of_date: date
    source: str
    original_amount: Decimal
    converted_amount: Decimal
    requires_human_review: bool = False


class InfoRequest(BaseModel):
    to: str
    subject: str
    body: str
    missing_fields: list[str] = Field(default_factory=list)


class PaymentResult(BaseModel):
    status: PaymentStatus
    vendor: str | None = None
    amount: Decimal | None = None
    currency: str | None = None
    detail: str


class GraphState(BaseModel):
    run_id: str
    invoice_path: str
    as_of_date: date
    raw_text: str | None = None
    invoice: Invoice | None = None
    extraction_attempts: int = 0
    validation: ValidationReport | None = None
    info_request: InfoRequest | None = None
    approval: ApprovalDecision | None = None
    critique: CritiqueResult | None = None
    approval_history: list[ApprovalDecision] = Field(default_factory=list)
    critique_history: list[CritiqueResult] = Field(default_factory=list)
    approval_attempts: int = 0
    fx: FxQuote | None = None
    payment: PaymentResult | None = None
    final_status: str | None = None
    audit_events: list[dict[str, Any]] = Field(default_factory=list)
    llm_traces: list[dict[str, Any]] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)

    def add_event(self, stage: str, message: str, **payload: Any) -> None:
        event = {"stage": stage, "message": message, **payload}
        self.audit_events.append(event)
