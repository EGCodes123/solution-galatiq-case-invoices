"""CLI logs, trace formatting, and database display helpers."""

from __future__ import annotations

import json
import logging
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import config
from models.models import GraphState
from db import connect, init_inventory, init_payments


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        extra = getattr(record, "event", None)
        if isinstance(extra, dict):
            payload.update(extra)
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level: int = logging.INFO) -> logging.Logger:
    logger = logging.getLogger("invoice_processor")
    if logger.handlers:
        return logger
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)
    logger.setLevel(level)
    logger.propagate = False
    return logger


def log_event(logger: logging.Logger, message: str, **event: Any) -> None:
    logger.info(message, extra={"event": event})

LINE = "=" * 72
THIN = "-" * 72


def render_trace_report(result: GraphState) -> str:
    invoice = result.invoice
    lines = [
        LINE,
        f"INVOICE RUN  {invoice.invoice_number if invoice else result.invoice_path}",
        LINE,
        f"File:     {result.invoice_path}",
        f"Status:   {(result.final_status or 'unknown').upper()}",
        f"Vendor:   {_value(invoice.vendor if invoice else None)}",
        f"Amount:   {_amount(invoice.total if invoice else None, invoice.currency if invoice else None)}",
        f"Due date: {_value(invoice.due_date if invoice else None)}",
        "",
        "PIPELINE",
        THIN,
    ]
    for event in result.audit_events:
        lines.append(f"  {event.get('stage', '?'):<12} {event.get('message', '')}")

    lines.extend(["", "EXTRACTED INVOICE", THIN])
    if invoice is None:
        lines.append("  No invoice was extracted.")
    else:
        lines.append(f"  Number: { _value(invoice.invoice_number) }")
        lines.append(f"  Vendor: { _value(invoice.vendor) }")
        lines.append(f"  Total:  {_amount(invoice.total, invoice.currency)}")
        if invoice.line_items:
            lines.append("  Items:")
            for item in invoice.line_items:
                lines.append(
                    f"    - {_value(item.item or item.raw_item)}  qty={_value(item.quantity)}  "
                    f"price={_value(item.unit_price)}  line={_value(item.line_total)}"
                )

    lines.extend(["", "VALIDATION", THIN])
    if result.validation is None:
        lines.append("  Validation did not run.")
    else:
        lines.append(f"  Result: {'PASS' if result.validation.passed else 'FAIL'}")
        if not result.validation.issues:
            lines.append("  No issues.")
        for issue in result.validation.issues:
            lines.append(f"  [{issue.severity.upper()}] {issue.code}: {issue.message}")

    lines.extend(["", "VENDOR INFORMATION REQUEST", THIN])
    if result.info_request is None:
        lines.append("  No vendor email was drafted.")
    else:
        lines.append(f"  To: {result.info_request.to}")
        lines.append(f"  Subject: {result.info_request.subject}")
        lines.append("  Body:")
        for line in result.info_request.body.splitlines() or [result.info_request.body]:
            lines.append(f"    {line}")
        lines.append("  Status: drafted, not sent")

    lines.extend(["", "APPROVAL AND CRITIQUE", THIN])
    if result.approval is None:
        lines.append("  Approval skipped.")
    else:
        lines.append(f"  Decision: {result.approval.decision}")
        lines.append(f"  Attempts: {result.approval_attempts}")
        lines.append(f"  Scrutiny: {'yes' if result.approval.scrutiny_applied else 'no'}")
        lines.append(f"  Rationale: {result.approval.rationale}")
        if result.approval.risk_flags:
            lines.append(f"  Risk flags: {', '.join(result.approval.risk_flags)}")
    if result.approval_history:
        lines.append("  Decision history:")
        for index, decision in enumerate(result.approval_history, start=1):
            lines.append(f"    {index}. {decision.decision}: {decision.rationale}")
    if result.critique is None:
        lines.append("  Critique skipped.")
    else:
        lines.append(f"  Critique: {result.critique.verdict}")
        for issue in result.critique.issues:
            lines.append(f"    - {issue}")
    if result.critique_history:
        lines.append("  Critique history:")
        for index, critique in enumerate(result.critique_history, start=1):
            lines.append(f"    {index}. {critique.verdict}")
            for issue in critique.issues:
                lines.append(f"      - {issue}")

    lines.extend(["", "PAYMENT", THIN])
    if result.fx and result.fx.base_currency != result.fx.quote_currency:
        lines.append(
            f"  FX: {result.fx.original_amount} {result.fx.base_currency} x {result.fx.rate} "
            f"= {result.fx.converted_amount} {result.fx.quote_currency} ({result.fx.source})"
        )
    if result.payment is None:
        lines.append("  No payment result.")
    else:
        lines.append(f"  Status: {result.payment.status}")
        lines.append(f"  Detail: {result.payment.detail}")

    lines.extend(["", "MODEL OUTPUTS", THIN])
    if not result.llm_traces:
        lines.append("  No model outputs recorded.")
    for index, trace in enumerate(result.llm_traces, start=1):
        lines.extend(_render_stage(index, trace))

    if result.errors:
        lines.extend(["", "ERRORS", THIN])
        for error in result.errors:
            lines.append(f"  - {error}")
    lines.append(LINE)
    return "\n".join(lines)


def _render_stage(index: int, trace: dict[str, Any]) -> list[str]:
    stage = str(trace.get("stage", "unknown")).upper()
    provider = trace.get("provider", "unknown")
    model = trace.get("model", "unknown")
    lines = [f"  [{index}] {stage}  ({provider} / {model})"]

    tool_outputs = [
        tool for tool in (trace.get("tools") or []) if tool.get("name") not in {"thought", "model_notes"}
    ]
    if tool_outputs:
        lines.append("  Tool outputs:")
        for tool in tool_outputs:
            lines.append(f"    {tool.get('name')}:")
            lines.extend(_indent_block(_pretty(tool.get("result")), 6))

    model_notes = ""
    thought = ""
    for tool in trace.get("tools") or []:
        if tool.get("name") == "model_notes":
            model_notes = _clean_text(tool.get("result"))
        elif tool.get("name") == "thought":
            thought = _clean_text(tool.get("result"))
    intermediate = model_notes or thought
    if intermediate:
        lines.append("  Model output:")
        lines.extend(_indent_block(intermediate, 4))

    raw = _clean_text(trace.get("raw_response"))
    structured = trace.get("structured")
    if raw:
        lines.append("  Final model output:")
        lines.extend(_indent_block(raw, 4))
    if structured:
        pretty = _pretty(structured)
        if pretty != raw:
            lines.append("  Parsed model output:")
            lines.extend(_indent_block(pretty, 4))
    lines.append("")
    return lines


def _pretty(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("{") or text.startswith("["):
            try:
                return json.dumps(json.loads(text), indent=2, default=str)
            except json.JSONDecodeError:
                return _clean_text(text)
        return _clean_text(text)
    return json.dumps(value, indent=2, default=str)


def _indent_block(text: str, spaces: int) -> list[str]:
    pad = " " * spaces
    return [f"{pad}{line}" if line else pad.rstrip() for line in text.splitlines()]


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    match = re.search(r"'text':\s*'((?:\\'|[^'])*)'", text)
    if match:
        text = match.group(1).encode("utf-8").decode("unicode_escape")
    match = re.search(r'"text":\s*"((?:\\"|[^"])*)"', text)
    if match:
        text = match.group(1).encode("utf-8").decode("unicode_escape")
    text = text.replace("\\n", "\n")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _wrap(text: str, width: int = 88) -> list[str]:
    wrapped: list[str] = []
    for raw_line in text.splitlines() or [text]:
        line = raw_line.strip()
        if not line:
            continue
        while len(line) > width:
            cut = line.rfind(" ", 0, width)
            cut = width if cut <= 0 else cut
            wrapped.append(line[:cut])
            line = line[cut:].strip()
        wrapped.append(line)
    return wrapped


def _value(value: Any) -> str:
    return "missing" if value in (None, "") else str(value)


def _amount(total: Any, currency: Any) -> str:
    if total is None:
        return "missing"
    return f"{total} {currency or ''}".strip()

LINE = "=" * 72
THIN = "-" * 72


def render_db_snapshot(
    inventory_path: Path | None = None,
    payments_path: Path | None = None,
) -> str:
    inventory_db = inventory_path or config.INVENTORY_DB
    payments_db = payments_path or config.PAYMENTS_DB
    init_inventory(inventory_db)
    init_payments(payments_db)

    lines = [
        LINE,
        "LOCAL DATABASE SNAPSHOT",
        LINE,
        f"Inventory file: {inventory_db}",
        f"Payments file:  {payments_db}",
        "",
        "INVENTORY  (inventory.db / inventory)",
        THIN,
        f"{'Item':<16} {'Stock':>8}  Status",
    ]

    conn = connect(inventory_db)
    try:
        rows = conn.execute("SELECT item, stock FROM inventory ORDER BY item").fetchall()
        fx_rows = conn.execute(
            "SELECT base_currency, quote_currency, rate, as_of_date, source FROM fx_rates"
        ).fetchall()
    finally:
        conn.close()

    for row in rows:
        stock = int(row["stock"])
        status = "out of stock" if stock <= 0 else "available"
        lines.append(f"{row['item']:<16} {stock:>8}  {status}")

    lines.extend(["", "FX RATES  (inventory.db / fx_rates)", THIN])
    for row in fx_rows:
        lines.append(
            f"  {row['base_currency']} -> {row['quote_currency']}  "
            f"rate={row['rate']}  as_of={row['as_of_date']}  source={row['source']}"
        )

    conn = connect(payments_db)
    try:
        payments = conn.execute(
            """
            SELECT id, invoice_number, vendor, revision, amount, currency, usd_amount, status, paid_at
            FROM payments
            ORDER BY id
            """
        ).fetchall()
        runs = conn.execute(
            """
            SELECT id, invoice_number, vendor, source_path, final_status, created_at
            FROM invoice_runs
            ORDER BY id
            """
        ).fetchall()
    finally:
        conn.close()

    lines.extend(["", "PAYMENTS  (payments.db / payments)", THIN])
    if not payments:
        lines.append("  No payments recorded.")
    else:
        lines.append(f"  {'ID':<4} {'Invoice':<10} {'Vendor':<28} {'Amount':<14} {'USD':<10} Status")
        for row in payments:
            amount = f"{row['amount']} {row['currency']}"
            lines.append(
                f"  {row['id']:<4} {row['invoice_number']:<10} {str(row['vendor'])[:28]:<28} "
                f"{amount:<14} {str(row['usd_amount'] or '-'):<10} {row['status']}"
            )

    lines.extend(["", "INVOICE RUNS  (payments.db / invoice_runs)", THIN])
    if not runs:
        lines.append("  No invoice runs recorded.")
    else:
        lines.append(f"  {'ID':<4} {'Invoice':<10} {'Status':<10} File")
        for row in runs:
            lines.append(
                f"  {row['id']:<4} {str(row['invoice_number'] or '-'):<10} "
                f"{str(row['final_status'] or '-'):<10} {row['source_path']}"
            )
    lines.append(LINE)
    return "\n".join(lines)
