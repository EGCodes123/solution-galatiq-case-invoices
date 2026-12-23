"""Presentation and data helpers for the invoice operations dashboard."""

from __future__ import annotations

import csv
import io
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from uuid import uuid4

from models.models import GraphState
from db import connect, init_payments, payments_db

VP_HOLD_STATUSES = {"pending_vp_review", "pending_vp_fx_review"}
ATTENTION_STATUSES = VP_HOLD_STATUSES | {"needs_info"}
STATUS_LABELS = {
    "paid": "Paid",
    "rejected": "Rejected",
    "pending_vp_review": "Pending approval",
    "pending_vp_fx_review": "Pending FX approval",
    "needs_info": "Pending vendor information",
    "held": "Held",
    "duplicate": "Duplicate",
    "failed": "Failed",
}
STATUS_TONES = {
    "paid": "paid",
    "rejected": "rejected",
    "pending_vp_review": "attention",
    "pending_vp_fx_review": "fx",
    "needs_info": "info",
    "held": "held",
    "duplicate": "rejected",
    "failed": "rejected",
}
STATUS_BUCKETS = (
    ("paid", "Paid"),
    ("pending_vp_review", "Pending approval"),
    ("pending_vp_fx_review", "Pending FX approval"),
    ("needs_info", "Pending vendor information"),
    ("rejected", "Rejected"),
    ("duplicate", "Duplicate"),
    ("failed", "Failed"),
    ("held", "Held"),
)
QUEUE_FILTERS = {
    "all": "All invoices",
    "needs_attention": "Needs attention",
    "paid": "Paid",
    "rejected": "Rejected",
}
ALLOWED_UPLOAD_SUFFIXES = {".txt", ".pdf", ".json", ".csv", ".xml"}
MAX_UPLOAD_BYTES = 2 * 1024 * 1024
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
WORKFLOW_STAGES = (
    ("ingestion", "Ingestion"),
    ("validation", "Validation"),
    ("request_info", "Vendor information request"),
    ("fx", "FX quote"),
    ("approval", "VP approval"),
    ("critique", "Critique"),
    ("payment", "Payment gate"),
    ("reject", "Rejection"),
    ("vp_review", "Human VP review"),
)


def status_label(status: str | None) -> str:
    if not status:
        return "Unknown"
    return STATUS_LABELS.get(status, status.replace("_", " "))


def status_tone(status: str | None) -> str:
    if not status:
        return "held"
    return STATUS_TONES.get(status, "held")


def _as_decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def format_amount(amount: Any) -> str:
    value = _as_decimal(amount)
    if value is None:
        return "—"
    return f"{value:,.2f}"


def format_usd(amount: Any) -> str:
    value = _as_decimal(amount)
    if value is None:
        return "—"
    return f"${value:,.2f}"


def format_money(amount: Any, currency: str | None) -> str:
    if amount is None or amount == "":
        return "—"
    text = format_amount(amount)
    if text == "—":
        text = str(amount)
    return f"{text} {currency}".strip() if currency else text


def format_date(value: Any) -> str:
    if value is None or value == "":
        return "—"
    return str(value)


def source_name(path: str | None) -> str:
    if not path:
        return "—"
    return Path(path).name


def unique_sentences(text: str) -> list[str]:
    parts = [part.strip() for part in re.split(r"(?<=[.!?])\s+", text or "") if part.strip()]
    unique: list[str] = []
    seen: set[str] = set()
    for part in parts:
        cleaned = re.sub(r"^Agent rationale:\s*", "", part, flags=re.IGNORECASE).strip()
        key = cleaned.lower()
        if key and key not in seen:
            unique.append(cleaned)
            seen.add(key)
    return unique


def flag_reasons(state: GraphState) -> list[str]:
    if state.payment and state.payment.detail:
        reasons = unique_sentences(state.payment.detail)
        if reasons:
            return reasons
    if state.validation and state.validation.issues:
        return unique_sentences(" ".join(issue.message for issue in state.validation.issues))
    return ["This invoice is waiting for a person to review it."]


def usd_equivalent_for_state(state: GraphState | None) -> Decimal | None:
    if state is None:
        return None
    if state.validation is not None and state.validation.usd_equivalent is not None:
        return state.validation.usd_equivalent
    if state.fx is not None and state.fx.converted_amount is not None:
        return state.fx.converted_amount
    invoice = state.invoice
    if invoice is None or invoice.total is None:
        return None
    if (invoice.currency or "USD").upper() == "USD":
        return invoice.total
    return None


def primary_issue(state: GraphState | None) -> str:
    if state is None:
        return "—"
    if state.validation is not None:
        blocking = [issue.message for issue in state.validation.issues if issue.severity == "blocking"]
        if blocking:
            return blocking[0]
        warnings = [issue.message for issue in state.validation.issues if issue.severity == "warning"]
        if warnings:
            return warnings[0]
    if state.final_status in VP_HOLD_STATUSES:
        reasons = flag_reasons(state)
        if reasons:
            return reasons[0]
    if state.payment is not None and state.payment.detail:
        reasons = unique_sentences(state.payment.detail)
        if reasons:
            return reasons[0]
    return "—"


def queue_row(record: dict, state: GraphState | None) -> dict[str, Any]:
    invoice = None if state is None else state.invoice
    amount = None if invoice is None else invoice.total
    currency = None if invoice is None else invoice.currency
    due_date = None if invoice is None else invoice.due_date
    usd_equivalent = usd_equivalent_for_state(state)
    return {
        "run_id": record["run_id"],
        "invoice_number": record.get("invoice_number") or (None if invoice is None else invoice.invoice_number),
        "vendor": record.get("vendor") or (None if invoice is None else invoice.vendor),
        "amount": amount,
        "currency": currency,
        "amount_label": format_money(amount, currency),
        "usd_equivalent": usd_equivalent,
        "usd_label": "Unavailable" if usd_equivalent is None else format_usd(usd_equivalent),
        "status": record.get("final_status"),
        "status_label": status_label(record.get("final_status")),
        "due_date": due_date,
        "due_date_label": format_date(due_date),
        "issue": primary_issue(state),
        "source": source_name(record.get("source_path") or (None if state is None else state.invoice_path)),
        "source_path": record.get("source_path"),
        "updated_at": record.get("updated_at"),
    }


def matches_search(row: dict[str, Any], query: str) -> bool:
    needle = (query or "").strip().lower()
    if not needle:
        return True
    haystacks = [
        str(row.get("invoice_number") or ""),
        str(row.get("vendor") or ""),
        str(row.get("source") or ""),
    ]
    return any(needle in value.lower() for value in haystacks)


def matches_filter(row: dict[str, Any], queue_filter: str) -> bool:
    status = row.get("status")
    if queue_filter == "needs_attention":
        return status in ATTENTION_STATUSES
    if queue_filter == "paid":
        return status == "paid"
    if queue_filter == "rejected":
        return status in {"rejected", "duplicate"}
    return True


def filter_queue(rows: list[dict[str, Any]], query: str, queue_filter: str) -> list[dict[str, Any]]:
    return [row for row in rows if matches_filter(row, queue_filter) and matches_search(row, query)]


def resolve_selection(selected_run_id: str | None, all_run_ids: list[str], visible_run_ids: list[str]) -> str | None:
    if selected_run_id and selected_run_id in all_run_ids:
        return selected_run_id
    if visible_run_ids:
        return visible_run_ids[0]
    if all_run_ids:
        return all_run_ids[0]
    return None


def filter_after_status(status: str | None) -> str:
    if status in ATTENTION_STATUSES:
        return "needs_attention"
    if status == "paid":
        return "paid"
    if status in {"rejected", "duplicate"}:
        return "rejected"
    return "all"


def invoice_identity(row: dict[str, Any]) -> tuple[str, str]:
    number = row.get("invoice_number")
    if number:
        return (str(number).upper(), str(row.get("vendor") or "").strip().lower())
    return ("run", str(row.get("run_id") or ""))


def latest_invoice_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    latest: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        key = invoice_identity(row)
        if key in seen:
            continue
        seen.add(key)
        latest.append(row)
    return latest


def paid_usd_summary(path: Path | None = None) -> dict[str, Any]:
    init_payments(path)
    conn = connect(payments_db(path))
    try:
        rows = conn.execute(
            "SELECT usd_amount, amount, currency FROM payments WHERE status = 'paid'"
        ).fetchall()
    finally:
        conn.close()
    total = Decimal("0")
    unknown = 0
    for row in rows:
        usd_amount = _as_decimal(row["usd_amount"])
        if usd_amount is not None:
            total += usd_amount
            continue
        if (row["currency"] or "").upper() == "USD":
            amount = _as_decimal(row["amount"])
            if amount is not None:
                total += amount
                continue
        unknown += 1
    return {"amount": total, "count": len(rows), "unknown": unknown}


def paid_usd_total(path: Path | None = None) -> Decimal:
    return paid_usd_summary(path)["amount"]


def _bucket_amount(rows: list[dict[str, Any]], statuses: set[str]) -> dict[str, Any]:
    amount = Decimal("0")
    count = 0
    unknown = 0
    for row in rows:
        if row.get("status") not in statuses:
            continue
        count += 1
        usd_equivalent = _as_decimal(row.get("usd_equivalent"))
        if usd_equivalent is None:
            unknown += 1
            continue
        amount += usd_equivalent
    return {"amount": amount, "count": count, "unknown": unknown}


def status_distribution(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    latest = latest_invoice_rows(rows)
    total = len(latest)
    distribution = []
    for status, label in STATUS_BUCKETS:
        count = sum(1 for row in latest if row.get("status") == status)
        if count:
            bucket = _bucket_amount(latest, {status})
            distribution.append(
                {
                    "status": status,
                    "label": label,
                    "count": count,
                    "share": 0 if total == 0 else count / total,
                    "tone": status_tone(status),
                    "usd_amount": bucket["amount"],
                    "usd_unknown": bucket["unknown"],
                }
            )
    return distribution


def workflow_timeline(state: GraphState) -> list[dict[str, str]]:
    timeline = []
    for stage, label in WORKFLOW_STAGES:
        if not stage_ran(state, stage):
            timeline.append({"stage": stage, "label": label, "result": "skipped"})
            continue
        result = "completed"
        if stage == "validation" and state.validation is not None and not state.validation.passed:
            result = "failed"
        elif stage == "payment" and state.final_status in {"rejected", "failed", "duplicate"}:
            result = "failed"
        timeline.append({"stage": stage, "label": label, "result": result})
    return timeline


def overview_metrics(rows: list[dict[str, Any]], path: Path | None = None) -> dict[str, Any]:
    latest = latest_invoice_rows(rows)
    paid = paid_usd_summary(path)
    approval = _bucket_amount(latest, VP_HOLD_STATUSES)
    rejected = _bucket_amount(latest, {"rejected"})
    vendor = _bucket_amount(latest, {"needs_info"})
    return {
        "awaiting_approval": approval["count"],
        "awaiting_approval_usd": approval["amount"],
        "awaiting_approval_unknown": approval["unknown"],
        "paid_usd": paid["amount"],
        "paid_count": paid["count"],
        "paid_unknown": paid["unknown"],
        "rejected": rejected["count"],
        "rejected_usd": rejected["amount"],
        "rejected_unknown": rejected["unknown"],
        "awaiting_vendor_info": vendor["count"],
        "awaiting_vendor_info_usd": vendor["amount"],
        "awaiting_vendor_info_unknown": vendor["unknown"],
    }


def can_approve_or_reject(status: str | None) -> bool:
    return status in VP_HOLD_STATUSES


def can_send_vendor_request(state: GraphState) -> bool:
    return state.final_status == "needs_info" and state.info_request is not None and not vendor_request_recorded(state)


def vendor_request_recorded(state: GraphState) -> bool:
    for event in state.audit_events:
        message = str(event.get("message") or "").lower()
        if event.get("stage") == "vp_review" and "recorded as sent" in message:
            return True
    detail = "" if state.payment is None else (state.payment.detail or "")
    return "recorded as sent" in detail.lower()


def mock_payment_preview(state: GraphState) -> str | None:
    if not can_approve_or_reject(state.final_status):
        return None
    invoice = state.invoice
    if invoice is None:
        return None
    currency = (invoice.currency or "USD").upper()
    if currency != "USD":
        if state.fx is None:
            return "Payment amount is unavailable until an FX quote is present."
        return (
            f"Mock payment will send {format_money(state.fx.converted_amount, 'USD')} "
            f"to {invoice.vendor or 'the vendor'}."
        )
    return f"Mock payment will send {format_money(invoice.total, 'USD')} to {invoice.vendor or 'the vendor'}."


def decision_summary(state: GraphState) -> str:
    status = state.final_status
    if status == "paid":
        return state.payment.detail if state.payment and state.payment.detail else "This invoice was paid."
    if status == "rejected":
        return state.payment.detail if state.payment and state.payment.detail else "This invoice was rejected and was not paid."
    if status in VP_HOLD_STATUSES:
        return " ".join(flag_reasons(state))
    if status == "needs_info":
        missing = []
        if state.info_request is not None:
            missing = state.info_request.missing_fields
        if missing:
            return "This invoice needs vendor information before it can be paid: " + ", ".join(missing) + "."
        return "This invoice needs vendor information before it can be paid."
    if status == "duplicate":
        return state.payment.detail if state.payment and state.payment.detail else "This invoice is a duplicate and was not paid."
    if status == "failed":
        return state.payment.detail if state.payment and state.payment.detail else "This invoice failed and was not paid."
    if state.payment and state.payment.detail:
        return state.payment.detail
    return "No decision has been recorded for this invoice."


def missing_fields(state: GraphState) -> list[str]:
    invoice = state.invoice
    missing: list[str] = []
    if invoice is None:
        return ["invoice"]
    for field in ("invoice_number", "vendor", "due_date", "total", "currency"):
        if getattr(invoice, field) in (None, ""):
            missing.append(field)
    if state.info_request is not None:
        for field in state.info_request.missing_fields:
            if field not in missing:
                missing.append(field)
    return missing


def stage_ran(state: GraphState, stage: str) -> bool:
    if any(event.get("stage") == stage for event in state.audit_events):
        return True
    mapping = {
        "ingestion": state.invoice is not None,
        "validation": state.validation is not None,
        "request_info": state.info_request is not None,
        "fx": state.fx is not None,
        "approval": state.approval is not None,
        "critique": state.critique is not None,
        "payment": state.payment is not None,
        "reject": state.final_status == "rejected" and any(event.get("stage") == "reject" for event in state.audit_events),
        "vp_review": any(event.get("stage") == "vp_review" for event in state.audit_events),
    }
    return bool(mapping.get(stage, False))


def skipped_stages(state: GraphState) -> list[str]:
    return [label for stage, label in WORKFLOW_STAGES if not stage_ran(state, stage)]


def sanitize_filename(name: str) -> str:
    base = Path(name or "").name
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", base).strip("._")
    if not cleaned:
        cleaned = "invoice"
    suffix = Path(cleaned).suffix.lower()
    stem = Path(cleaned).stem or "invoice"
    if suffix:
        return f"{stem}{suffix}"
    return stem


def validate_upload(filename: str, data: bytes) -> None:
    suffix = Path(filename or "").suffix.lower()
    if suffix not in ALLOWED_UPLOAD_SUFFIXES:
        allowed = ", ".join(sorted(ALLOWED_UPLOAD_SUFFIXES))
        raise ValueError(f"Unsupported invoice format: {suffix or 'none'}. Use {allowed}.")
    if not data:
        raise ValueError("The uploaded file is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError(f"The uploaded file is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")


def store_upload(filename: str, data: bytes, dest_dir: Path) -> Path:
    validate_upload(filename, data)
    dest_dir.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid4().hex}_{sanitize_filename(filename)}"
    path = dest_dir / stored_name
    path.write_bytes(data)
    return path


def csv_safe(value: Any) -> str:
    text = "" if value is None else str(value)
    stripped = text.lstrip()
    if text[:1] in FORMULA_PREFIXES or stripped[:1] in FORMULA_PREFIXES:
        return "'" + text
    return text


def export_queue_csv(rows: list[dict[str, Any]]) -> str:
    buffer = io.StringIO()
    fieldnames = [
        "invoice_number",
        "vendor",
        "amount",
        "currency",
        "usd_equivalent",
        "status",
        "due_date",
        "issue",
        "source",
        "run_id",
    ]
    writer = csv.DictWriter(buffer, fieldnames=fieldnames)
    writer.writeheader()
    for row in rows:
        writer.writerow(
            {
                "invoice_number": csv_safe(row.get("invoice_number")),
                "vendor": csv_safe(row.get("vendor")),
                "amount": "" if row.get("amount") is None else str(row.get("amount")),
                "currency": csv_safe(row.get("currency")),
                "usd_equivalent": "" if row.get("usd_equivalent") is None else str(row.get("usd_equivalent")),
                "status": csv_safe(row.get("status_label") or row.get("status")),
                "due_date": csv_safe(row.get("due_date_label") or row.get("due_date")),
                "issue": csv_safe(row.get("issue")),
                "source": csv_safe(row.get("source")),
                "run_id": csv_safe(row.get("run_id")),
            }
        )
    return buffer.getvalue()


def export_run_evidence(record: dict, state: GraphState) -> str:
    payload = {
        "run_id": record.get("run_id"),
        "final_status": record.get("final_status") or state.final_status,
        "source_path": record.get("source_path") or state.invoice_path,
        "mock_payment_log": record.get("mock_payment_log") or "",
        "created_at": record.get("created_at"),
        "updated_at": record.get("updated_at"),
        "state": state.model_dump(mode="json"),
    }
    return json.dumps(payload, indent=2, default=str)


def export_email_draft(state: GraphState) -> str | None:
    request = state.info_request
    if request is None:
        return None
    missing = ", ".join(request.missing_fields) if request.missing_fields else "—"
    return (
        f"To: {request.to}\n"
        f"Subject: {request.subject}\n"
        f"Missing fields: {missing}\n"
        f"\n"
        f"{request.body}\n"
    )


def mock_payment_line(record: dict, state: GraphState | None) -> str:
    log = (record.get("mock_payment_log") or "").strip()
    if log:
        return log
    payment = None if state is None else state.payment
    if payment and payment.status == "paid" and payment.vendor and payment.amount is not None:
        return f"Paid {payment.amount} to {payment.vendor}"
    return ""
