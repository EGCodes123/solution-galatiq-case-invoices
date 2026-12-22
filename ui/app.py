#!/usr/bin/env python3
"""Streamlit VP dashboard for invoice review and payment."""

from __future__ import annotations

import io
import os
import re
import sys
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bootstrap import ensure_runtime

ensure_runtime()

import streamlit as st

from agents.payment import (
    ReviewError,
    approve_held_invoice,
    reject_held_invoice,
    send_vendor_info_request,
)
from config import DEFAULT_AS_OF
from graph import process_invoice
from llm import LLMConfigError, current_provider, require_live_key
from db import (
    get_all_stock,
    init_inventory,
    init_payments,
    list_runs,
    load_run,
    load_run_record,
    reset_scenario,
    save_run,
)

INVOICE_DIR = ROOT / "data" / "invoices"
DEMO_DIR = ROOT / "data" / "demo"
SCENARIOS = [
    ("Clean invoice · should pay", INVOICE_DIR / "invoice_1001.txt"),
    ("Stock shortage · should reject", INVOICE_DIR / "invoice_1002.txt"),
    ("Over $10,000 · needs your approval", DEMO_DIR / "invoice_high_value.json"),
    ("Foreign currency · needs your approval", INVOICE_DIR / "invoice_1014.xml"),
    ("Missing vendor · draft email", DEMO_DIR / "invoice_missing_vendor.json"),
]
VP_HOLD_STATUSES = {"pending_vp_review", "pending_vp_fx_review"}
STATUS_LABELS = {
    "paid": "Paid",
    "rejected": "Rejected",
    "pending_vp_review": "Needs your approval",
    "pending_vp_fx_review": "Needs FX approval",
    "needs_info": "Needs vendor info",
    "held": "Held",
    "duplicate": "Duplicate",
    "failed": "Failed",
}


def _running_under_streamlit() -> bool:
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx
    except ImportError:
        return False
    return get_script_run_ctx() is not None


def _launch_streamlit() -> None:
    os.execv(
        sys.executable,
        [
            sys.executable,
            "-m",
            "streamlit",
            "run",
            str(ROOT / "ui" / "app.py"),
            "--server.headless=true",
            "--browser.gatherUsageStats=false",
        ],
    )


def _set_provider(use_gemini: bool) -> None:
    import config
    import llm

    mode = "gemini" if use_gemini else "live"
    os.environ["LLM_MODE"] = mode
    config.LLM_MODE = mode
    llm.LLM_MODE = mode


def _invoice_choices() -> list[tuple[str, Path]]:
    choices: list[tuple[str, Path]] = []
    seen: set[Path] = set()
    for label, path in SCENARIOS:
        if path.exists():
            choices.append((label, path))
            seen.add(path.resolve())
    extras = []
    if INVOICE_DIR.exists():
        extras.extend(sorted(path for path in INVOICE_DIR.iterdir() if path.is_file() and not path.name.startswith(".")))
    if DEMO_DIR.exists():
        extras.extend(sorted(path for path in DEMO_DIR.iterdir() if path.is_file() and not path.name.startswith(".")))
    for path in extras:
        if path.resolve() not in seen:
            choices.append((f"Sample file · {path.name}", path))
            seen.add(path.resolve())
    return choices


def _status_label(status: str | None) -> str:
    if not status:
        return "Unknown"
    return STATUS_LABELS.get(status, status.replace("_", " "))


def _money(amount, currency: str | None) -> str:
    if amount is None:
        return "—"
    return f"{amount} {currency or ''}".strip()


def _mock_payment_line(record: dict, state) -> str:
    log = (record.get("mock_payment_log") or "").strip()
    if log:
        return log
    payment = None if state is None else state.payment
    if payment and payment.status == "paid" and payment.vendor and payment.amount is not None:
        return f"Paid {payment.amount} to {payment.vendor}"
    return ""


def _unique_sentences(text: str) -> list[str]:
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


def _flag_reasons(state) -> list[str]:
    if state.payment and state.payment.detail:
        reasons = _unique_sentences(state.payment.detail)
        if reasons:
            return reasons
    if state.validation and state.validation.issues:
        return _unique_sentences(" ".join(issue.message for issue in state.validation.issues))
    return ["This invoice is waiting for a person to review it."]


def _process_selected(invoice_path: Path, as_of: date) -> None:
    require_live_key()
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        state = process_invoice(str(invoice_path), as_of=as_of)
    save_run(state, mock_payment_log=buffer.getvalue().strip())
    st.session_state["selected_run_id"] = state.run_id
    st.session_state["flash"] = (
        f"{invoice_path.name} finished: {_status_label(state.final_status)}."
    )


def _reset_dashboard() -> None:
    reset_scenario()
    st.session_state.pop("selected_run_id", None)
    st.session_state.pop("confirm_reset", None)
    st.session_state["flash"] = "Scenario reset. Inventory is back to the starting stock and the queue is empty."


def render() -> None:
    st.set_page_config(page_title="Acme VP Invoice Dashboard", layout="wide")
    init_inventory()
    init_payments()

    st.title("Acme VP Invoice Dashboard")
    st.caption("Pick a scenario, review what the pipeline decided, and finish anything that needs a person.")

    if flash := st.session_state.pop("flash", None):
        st.success(flash)
    if error := st.session_state.pop("error", None):
        st.error(error)

    with st.sidebar:
        st.header("1. Run a scenario")
        provider = st.radio("Model", ["Gemini", "Grok"], horizontal=True)
        _set_provider(provider == "Gemini")
        st.caption(f"Active provider: {current_provider()}")
        choices = _invoice_choices()
        labels = [label for label, _path in choices]
        selected_label = st.selectbox("What do you want to test?", labels)
        selected_path = dict(choices)[selected_label]
        st.caption(selected_path.name)
        as_of = st.date_input("As-of date", value=DEFAULT_AS_OF)
        if st.button("Run this scenario", type="primary", width="stretch"):
            try:
                with st.spinner(f"Processing {selected_path.name}..."):
                    _process_selected(selected_path, as_of)
                st.rerun()
            except LLMConfigError as exc:
                st.session_state["error"] = str(exc)
                st.rerun()
            except Exception as exc:  # noqa: BLE001
                st.session_state["error"] = f"Invoice run failed: {exc}"
                st.rerun()

        st.divider()
        st.header("2. Start over")
        st.caption("Clears processed invoices and restores starting inventory.")
        confirm = st.checkbox("I want to reset this demo", key="confirm_reset")
        if st.button("Reset scenario", width="stretch", disabled=not confirm):
            _reset_dashboard()
            st.rerun()

        st.divider()
        st.subheader("Current inventory")
        stock = get_all_stock()
        for item, quantity in stock.items():
            st.write(f"{item}: {quantity}")

    runs = list_runs()
    paid = sum(1 for row in runs if row["final_status"] == "paid")
    rejected = sum(1 for row in runs if row["final_status"] == "rejected")
    pending = sum(1 for row in runs if row["final_status"] in VP_HOLD_STATUSES)
    needs_info = sum(1 for row in runs if row["final_status"] == "needs_info")
    metric_cols = st.columns(4)
    metric_cols[0].metric("Needs your approval", pending)
    metric_cols[1].metric("Needs vendor info", needs_info)
    metric_cols[2].metric("Paid", paid)
    metric_cols[3].metric("Rejected", rejected)

    if not runs:
        st.info("Nothing has been processed yet. Choose a scenario on the left and click **Run this scenario**.")
        return

    queue = st.radio(
        "Show",
        ["Needs your action", "All invoices"],
        horizontal=True,
    )
    visible_runs = runs
    if queue == "Needs your action":
        visible_runs = [
            row for row in runs if row["final_status"] in VP_HOLD_STATUSES | {"needs_info"}
        ]
        if not visible_runs:
            st.success("No invoices are waiting on you. Switch to **All invoices** to review completed runs.")
            return

    table_rows = [
        {
            "Invoice": row["invoice_number"] or "—",
            "Vendor": row["vendor"] or "—",
            "Status": _status_label(row["final_status"]),
            "File": Path(row["source_path"]).name,
            "Updated": row["updated_at"],
            "run_id": row["run_id"],
        }
        for row in visible_runs
    ]
    st.subheader("Invoice queue")
    st.dataframe(
        [{key: value for key, value in row.items() if key != "run_id"} for row in table_rows],
        width="stretch",
        hide_index=True,
    )

    run_ids = [row["run_id"] for row in table_rows]
    default_id = st.session_state.get("selected_run_id", run_ids[0])
    if default_id not in run_ids:
        default_id = run_ids[0]
    selected_run_id = st.selectbox(
        "Open invoice",
        run_ids,
        index=run_ids.index(default_id),
        format_func=lambda run_id: next(
            f"{row['Invoice']} · {row['Status']} · {row['File']}"
            for row in table_rows
            if row["run_id"] == run_id
        ),
    )
    st.session_state["selected_run_id"] = selected_run_id

    record = load_run_record(selected_run_id)
    state = load_run(selected_run_id)
    if record is None or state is None:
        st.error("The selected run could not be loaded.")
        return

    invoice = state.invoice
    st.subheader(invoice.invoice_number if invoice and invoice.invoice_number else Path(state.invoice_path).name)
    detail_cols = st.columns(4)
    detail_cols[0].markdown(f"**Status**  \n{_status_label(state.final_status)}")
    detail_cols[1].markdown(f"**Vendor**  \n{invoice.vendor if invoice and invoice.vendor else '—'}")
    detail_cols[2].markdown(
        f"**Amount**  \n{_money(None if invoice is None else invoice.total, None if invoice is None else invoice.currency)}"
    )
    detail_cols[3].markdown(f"**Due date**  \n{str(invoice.due_date) if invoice and invoice.due_date else '—'}")

    if state.final_status in VP_HOLD_STATUSES or state.final_status == "needs_info":
        st.markdown("**Why this needs you**")
        for reason in _flag_reasons(state):
            st.warning(reason)

    if state.final_status in VP_HOLD_STATUSES:
        approve_label = "Pay at proposed rate" if state.final_status == "pending_vp_fx_review" else "Approve and pay"
        approve_col, reject_col = st.columns(2)
        if approve_col.button(approve_label, type="primary", width="stretch"):
            try:
                paid_state, mock_log = approve_held_invoice(state.run_id)
                st.session_state["flash"] = mock_log or paid_state.payment.detail
                st.rerun()
            except ReviewError as exc:
                st.session_state["error"] = str(exc)
                st.rerun()
        if reject_col.button("Reject", width="stretch"):
            try:
                reject_held_invoice(state.run_id)
                st.session_state["flash"] = "You rejected this invoice. It was not paid."
                st.rerun()
            except ReviewError as exc:
                st.session_state["error"] = str(exc)
                st.rerun()

    left, right = st.columns(2)
    with left:
        st.markdown("**What validation found**")
        if state.validation is None:
            st.write("Validation did not run.")
        else:
            st.write("Passed" if state.validation.passed else "Failed")
            if state.validation.usd_equivalent is not None:
                st.write(f"USD equivalent: {state.validation.usd_equivalent}")
            if state.validation.issues:
                for issue in state.validation.issues:
                    st.write(f"- {issue.message}")
            else:
                st.write("No issues.")

        if state.fx is not None and state.fx.base_currency != state.fx.quote_currency:
            st.markdown("**Proposed FX rate**")
            st.write(f"{state.fx.rate} {state.fx.base_currency}/{state.fx.quote_currency}")
            st.write(
                f"{state.fx.original_amount} {state.fx.base_currency} × {state.fx.rate} "
                f"= {state.fx.converted_amount} {state.fx.quote_currency}"
            )
            st.caption(f"Source: {state.fx.source} · as of {state.fx.as_of_date}")

    with right:
        st.markdown("**VP agent decision**")
        if state.approval is None:
            st.write("The VP agent did not review this invoice.")
        else:
            st.write(state.approval.decision.replace("_", " "))
            st.write(state.approval.rationale)
            if state.approval.scrutiny_applied:
                st.caption("Extra scrutiny was applied.")
        st.markdown("**Critique**")
        if state.critique is None:
            st.write("Critique did not run.")
        else:
            st.write(state.critique.verdict)
            for issue in state.critique.issues:
                st.write(f"- {issue}")

    if state.info_request is not None:
        st.markdown("**Vendor email**")
        st.write(f"To: {state.info_request.to}")
        st.write(f"Subject: {state.info_request.subject}")
        st.code(state.info_request.body, language=None)
        if state.final_status == "needs_info":
            if st.button("Send vendor email", type="primary"):
                try:
                    send_vendor_info_request(state.run_id)
                    st.session_state["flash"] = "Vendor email recorded as sent. No email left this machine."
                    st.rerun()
                except ReviewError as exc:
                    st.session_state["error"] = str(exc)
                    st.rerun()
            st.caption("Sending is simulated. No email leaves this machine.")

    mock_line = _mock_payment_line(record, state)
    if mock_line:
        st.markdown("**Payment confirmation**")
        st.code(mock_line, language=None)
    elif state.payment is not None and state.final_status not in VP_HOLD_STATUSES | {"needs_info"}:
        st.markdown("**Payment**")
        st.write(state.payment.detail)


if __name__ == "__main__" and not _running_under_streamlit():
    _launch_streamlit()
else:
    render()
