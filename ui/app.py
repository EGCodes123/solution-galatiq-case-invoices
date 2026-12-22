#!/usr/bin/env python3
"""Streamlit human review dashboard for Acme accounts payable."""

from __future__ import annotations

import html
import io
import os
import sys
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) in sys.path:
    sys.path.remove(str(ROOT))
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
from tools.parsers import detect_format, load_raw_text
from ui.helpers import (
    ATTENTION_STATUSES,
    QUEUE_FILTERS,
    can_approve_or_reject,
    can_send_vendor_request,
    decision_summary,
    export_email_draft,
    export_queue_csv,
    export_run_evidence,
    filter_after_status,
    filter_queue,
    format_date,
    format_money,
    missing_fields,
    mock_payment_line,
    mock_payment_preview,
    overview_metrics,
    queue_row,
    resolve_selection,
    skipped_stages,
    source_name,
    status_label,
    status_tone,
    store_upload,
    vendor_request_recorded,
)

INVOICE_DIR = ROOT / "data" / "invoices"
DEMO_DIR = ROOT / "data" / "demo"
UPLOAD_DIR = ROOT / "output" / "uploads"
SCENARIOS = [
    ("Clean invoice · should pay", INVOICE_DIR / "invoice_1001.txt"),
    ("Stock shortage · should reject", INVOICE_DIR / "invoice_1002.txt"),
    ("Over $10,000 · needs your approval", DEMO_DIR / "invoice_high_value.json"),
    ("Foreign currency · needs your approval", INVOICE_DIR / "invoice_1014.xml"),
    ("Missing vendor · draft email", DEMO_DIR / "invoice_missing_vendor.json"),
]
APP_CSS = """
<style>
    .block-container { padding-top: 1.2rem; padding-bottom: 2.4rem; max-width: 1180px; }
    [data-testid="stStatusWidget"],
    [data-testid="stDecoration"],
    [data-testid="stHeaderActionElements"],
    [data-testid="stMainMenu"],
    .stDeployButton,
    #MainMenu {
        display: none !important;
    }
    header[data-testid="stHeader"] {
        background: transparent;
    }
    h1 { letter-spacing: -0.02em; margin-bottom: 0.35rem; }
    h2, h3 { letter-spacing: -0.015em; }
    .workspace-kicker {
        color: #4D7C0F;
        font-size: 0.78rem;
        font-weight: 700;
        letter-spacing: 0.08em;
        text-transform: uppercase;
        margin-bottom: 0.2rem;
    }
    .workspace-lead { font-size: 1.02rem; margin-bottom: 0.35rem; }
    .sim-note { opacity: 0.78; font-size: 0.9rem; margin-bottom: 1rem; }
    .next-step {
        background: #f7fee7;
        border: 1px solid #bef264;
        border-radius: 12px;
        padding: 0.85rem 1rem;
        margin: 0.2rem 0 1.2rem 0;
    }
    .next-step strong { color: #3F6212; }
    .section-kicker {
        color: #4D7C0F;
        font-size: 0.75rem;
        font-weight: 700;
        letter-spacing: 0.08em;
        text-transform: uppercase;
        margin: 1.3rem 0 0.15rem 0;
    }
    .status-badge {
        display: inline-block;
        border-radius: 999px;
        padding: 0.18rem 0.7rem;
        font-size: 0.82rem;
        font-weight: 650;
        border: 1px solid transparent;
        line-height: 1.4;
    }
    .status-paid { background: #ecfccb; color: #3F6212; border-color: #bef264; }
    .status-rejected { background: #fee2e2; color: #991b1b; border-color: #fca5a5; }
    .status-attention { background: #fef9c3; color: #854d0e; border-color: #fde047; }
    .status-info { background: #ecfccb; color: #3F6212; border-color: #a3e635; }
    .status-held { background: #e2e8f0; color: #334155; border-color: #cbd5e1; }
    .review-identity { margin: 0.2rem 0 0.8rem 0; }
    .review-identity h2 { margin-bottom: 0.35rem; }
    .identity-grid {
        display: grid;
        grid-template-columns: repeat(4, minmax(0, 1fr));
        gap: 0.9rem 1.1rem;
        margin: 0.4rem 0 0.9rem 0;
    }
    .identity-label {
        font-size: 0.78rem;
        font-weight: 700;
        opacity: 0.72;
        margin-bottom: 0.15rem;
    }
    .identity-value {
        font-size: 1rem;
        line-height: 1.35;
        overflow-wrap: anywhere;
    }
    @media (prefers-color-scheme: dark) {
        .workspace-kicker, .section-kicker { color: #bef264; }
        .next-step { background: #1a2e05; border-color: #4d7c0f; }
        .next-step strong { color: #d9f99d; }
        .status-paid { background: #365314; color: #ecfccb; border-color: #4d7c0f; }
        .status-rejected { background: #7f1d1d; color: #fecaca; border-color: #b91c1c; }
        .status-attention { background: #713f12; color: #fef9c3; border-color: #a16207; }
        .status-info { background: #365314; color: #ecfccb; border-color: #4d7c0f; }
        .status-held { background: #334155; color: #e2e8f0; border-color: #64748b; }
    }
    @media (max-width: 768px) {
        .block-container { padding-left: 0.8rem; padding-right: 0.8rem; }
        .workspace-lead { font-size: 0.96rem; }
        .identity-grid { grid-template-columns: 1fr 1fr; }
    }
</style>
"""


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


def _status_badge(status: str | None) -> str:
    label = html.escape(status_label(status))
    tone = html.escape(status_tone(status))
    return f'<span class="status-badge status-{tone}">{label}</span>'


def _safe_text(value: str | None) -> str:
    return value if value else "—"


def _process_selected(invoice_path: Path, as_of: date) -> None:
    require_live_key()
    detect_format(invoice_path)
    load_raw_text(invoice_path)
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        state = process_invoice(str(invoice_path), as_of=as_of)
    save_run(state, mock_payment_log=buffer.getvalue().strip())
    st.session_state["selected_run_id"] = state.run_id
    st.session_state["queue_filter"] = filter_after_status(state.final_status)
    st.session_state["queue_search"] = ""
    st.session_state["flash"] = (
        f"{invoice_path.name} finished: {status_label(state.final_status)}."
    )


def _reset_dashboard() -> None:
    reset_scenario()
    st.session_state.pop("selected_run_id", None)
    st.session_state.pop("confirm_reset", None)
    st.session_state.pop("uploaded_path", None)
    st.session_state.pop("upload_key", None)
    st.session_state["queue_filter"] = "all"
    st.session_state["queue_filter_initialized"] = True
    st.session_state["queue_search"] = ""
    st.session_state["flash"] = "Scenario reset. Inventory is back to the starting stock and the queue is empty."


def _load_queue_rows() -> list[dict]:
    rows = []
    for record in list_runs():
        rows.append(queue_row(record, load_run(record["run_id"])))
    return rows


def _render_sidebar() -> tuple[date, Path | None, Path | None]:
    with st.sidebar:
        st.header("1. Add an invoice")
        st.caption("Pick a sample or upload a file, then click Process. Nothing runs until you do.")
        choices = _invoice_choices()
        labels = [label for label, _path in choices]
        selected_label = st.selectbox("Sample scenario", labels)
        selected_path = dict(choices)[selected_label]
        st.caption(selected_path.name)
        uploaded = st.file_uploader(
            "Upload invoice",
            type=["txt", "pdf", "json", "csv", "xml"],
            help="TXT, PDF, JSON, CSV, and XML. Maximum 2 MB. The file is stored locally and is not processed until you click Process.",
        )
        uploaded_path = None
        if uploaded is not None:
            upload_key = f"{uploaded.name}:{uploaded.size}"
            if st.session_state.get("upload_key") != upload_key:
                try:
                    stored = store_upload(uploaded.name, uploaded.getvalue(), UPLOAD_DIR)
                    st.session_state["upload_key"] = upload_key
                    st.session_state["uploaded_path"] = str(stored)
                except ValueError as exc:
                    st.session_state.pop("uploaded_path", None)
                    st.session_state.pop("upload_key", None)
                    st.error(str(exc))
            stored_value = st.session_state.get("uploaded_path")
            uploaded_path = Path(stored_value) if stored_value else None
            if uploaded_path is not None:
                st.caption(f"Stored as {uploaded_path.name}")

        as_of = st.session_state.get("as_of_date", DEFAULT_AS_OF)
        process_sample = st.button("Process sample", type="primary", width="stretch")
        process_upload = st.button("Process uploaded invoice", width="stretch", disabled=uploaded_path is None)

        st.divider()
        with st.expander("Settings", expanded=False):
            provider = st.radio("Model provider", ["Gemini", "Grok"], horizontal=True)
            _set_provider(provider == "Gemini")
            st.caption(f"Active provider: {current_provider()}")
            as_of = st.date_input("Processing date", value=DEFAULT_AS_OF, key="as_of_date")

        with st.expander("Current inventory", expanded=False):
            stock = get_all_stock()
            for item, quantity in stock.items():
                st.write(f"{item}: {quantity}")

        with st.expander("Reset scenario", expanded=False):
            st.caption("Clears processed invoices and restores starting inventory.")
            confirm = st.checkbox("I want to reset this demo", key="confirm_reset")
            if st.button("Reset scenario", width="stretch", disabled=not confirm):
                _reset_dashboard()
                st.rerun()

    sample_to_process = selected_path if process_sample else None
    upload_to_process = uploaded_path if process_upload else None
    return as_of, sample_to_process, upload_to_process


def _next_step_message(rows: list[dict]) -> str:
    metrics = overview_metrics(rows)
    if not rows:
        return "Start in the left sidebar: choose a sample or upload a file, then click Process."
    waiting = metrics["awaiting_approval"] + metrics["awaiting_vendor_info"]
    if waiting:
        parts = []
        if metrics["awaiting_approval"]:
            parts.append(
                f"{metrics['awaiting_approval']} invoice"
                f"{'' if metrics['awaiting_approval'] == 1 else 's'} waiting for your approval"
            )
        if metrics["awaiting_vendor_info"]:
            parts.append(
                f"{metrics['awaiting_vendor_info']} invoice"
                f"{'' if metrics['awaiting_vendor_info'] == 1 else 's'} waiting for vendor information"
            )
        return "Next step: " + " and ".join(parts) + ". Open the invoice below and finish it in Review."
    return "Nothing is waiting on you. Use the queue to inspect paid or rejected invoices."


def _render_header(rows: list[dict]) -> None:
    st.markdown('<div class="workspace-kicker">Acme accounts payable</div>', unsafe_allow_html=True)
    st.title("Human Review Dashboard")
    st.markdown(
        '<p class="workspace-lead">Process invoices on the left, then review anything that needs a person on this page.</p>',
        unsafe_allow_html=True,
    )
    st.markdown(
        '<p class="sim-note">Payments and vendor emails are simulated locally. Nothing is sent to a bank or mailbox.</p>',
        unsafe_allow_html=True,
    )
    st.markdown(
        f'<div class="next-step"><strong>What to do now.</strong> {html.escape(_next_step_message(rows))}</div>',
        unsafe_allow_html=True,
    )


def _render_metrics(rows: list[dict]) -> None:
    st.markdown('<div class="section-kicker">Overview</div>', unsafe_allow_html=True)
    st.subheader("What needs you")
    metrics = overview_metrics(rows)
    cols = st.columns(4)
    cols[0].metric("Awaiting human approval", metrics["awaiting_approval"])
    cols[1].metric("Paid amount (USD)", format_money(metrics["paid_usd"], "USD"))
    cols[2].metric("Rejected invoices", metrics["rejected"])
    cols[3].metric("Awaiting vendor information", metrics["awaiting_vendor_info"])


def _render_queue(rows: list[dict]) -> tuple[list[dict], str | None]:
    st.markdown('<div class="section-kicker">Step 2</div>', unsafe_allow_html=True)
    st.subheader("Choose an invoice")
    st.caption("Search or filter the queue, then open the invoice you want to review.")
    search_col, filter_col, export_col = st.columns([2, 1, 1])
    query = search_col.text_input(
        "Search invoices",
        key="queue_search",
        placeholder="Invoice number, vendor, or filename",
    )
    queue_filter = filter_col.selectbox(
        "Show",
        options=list(QUEUE_FILTERS),
        format_func=lambda key: QUEUE_FILTERS[key],
        key="queue_filter",
    )
    visible = filter_queue(rows, query, queue_filter)
    export_col.caption("Export")
    export_col.download_button(
        "Export queue CSV",
        data=export_queue_csv(visible),
        file_name="invoice_queue.csv",
        mime="text/csv",
        disabled=not visible,
        width="stretch",
    )

    if not rows:
        st.info("No invoices have been processed yet. Choose a sample or upload a file, then click Process.")
        return visible, None
    if not visible:
        if query.strip():
            st.info("No invoices match this search. Clear the search or change the filter.")
        elif queue_filter == "needs_attention":
            st.info("Nothing needs your attention right now. Switch to All invoices to review completed runs.")
        else:
            st.info("No invoices match this filter.")
        selected = resolve_selection(st.session_state.get("selected_run_id"), [row["run_id"] for row in rows], [])
        if selected:
            st.caption("The selected invoice is outside the current search or filter. It remains open for review.")
        return visible, selected

    st.dataframe(
        [
            {
                "Invoice": row["invoice_number"] or "—",
                "Vendor": row["vendor"] or "—",
                "Amount": row["amount_label"],
                "Status": row["status_label"],
                "Due date": row["due_date_label"],
                "Source": row["source"],
            }
            for row in visible
        ],
        width="stretch",
        hide_index=True,
    )

    visible_ids = [row["run_id"] for row in visible]
    all_ids = [row["run_id"] for row in rows]
    selected = resolve_selection(st.session_state.get("selected_run_id"), all_ids, visible_ids)
    option_ids = visible_ids if selected in visible_ids or selected is None else [selected, *visible_ids]
    labels = {row["run_id"]: row for row in rows}
    selected_run_id = st.selectbox(
        "Open invoice for review",
        option_ids,
        index=option_ids.index(selected) if selected in option_ids else 0,
        format_func=lambda run_id: (
            f"{labels[run_id]['invoice_number'] or '—'} · {labels[run_id]['status_label']} · {labels[run_id]['source']}"
        ),
    )
    st.session_state["selected_run_id"] = selected_run_id
    if selected_run_id not in visible_ids:
        st.caption("The selected invoice is outside the current search or filter. It remains open for review.")
    return visible, selected_run_id


def _render_decision_tab(state, record) -> None:
    st.markdown("**Why this invoice is in its current state**")
    st.write(decision_summary(state))

    if can_approve_or_reject(state.final_status):
        st.markdown("**Your decision**")
        preview = mock_payment_preview(state)
        if preview:
            st.info(preview)
        approve_label = "Pay at proposed rate" if state.final_status == "pending_vp_fx_review" else "Approve and pay"
        reason = st.text_input("Optional rejection reason", key=f"reject_reason_{state.run_id}")
        approve_col, reject_col = st.columns(2)
        if approve_col.button(approve_label, type="primary", width="stretch"):
            try:
                paid_state, mock_log = approve_held_invoice(state.run_id)
                st.session_state["selected_run_id"] = paid_state.run_id
                st.session_state["queue_filter"] = "paid"
                st.session_state["flash"] = mock_log or paid_state.payment.detail
                st.rerun()
            except ReviewError as exc:
                st.session_state["error"] = str(exc)
                st.rerun()
        if reject_col.button("Reject", width="stretch"):
            try:
                reject_reason = reason.strip() or "Human VP rejected the flagged invoice."
                rejected = reject_held_invoice(state.run_id, reason=reject_reason)
                st.session_state["selected_run_id"] = rejected.run_id
                st.session_state["queue_filter"] = "rejected"
                st.session_state["flash"] = "You rejected this invoice. It was not paid."
                st.rerun()
            except ReviewError as exc:
                st.session_state["error"] = str(exc)
                st.rerun()
    elif state.final_status in {"rejected", "failed", "duplicate"}:
        st.caption("This invoice cannot be paid from the dashboard.")

    if state.info_request is not None:
        st.markdown("**Your next action: vendor follow-up**")
        st.write(f"Recipient: {state.info_request.to}")
        st.write(f"Subject: {state.info_request.subject}")
        missing = ", ".join(state.info_request.missing_fields) if state.info_request.missing_fields else "—"
        st.write(f"Missing fields: {missing}")
        st.code(state.info_request.body, language=None)
        draft = export_email_draft(state)
        action_col, download_col = st.columns(2)
        if draft:
            download_col.download_button(
                "Download email draft",
                data=draft,
                file_name=f"{state.invoice.invoice_number or state.run_id}_vendor_email.txt",
                mime="text/plain",
                width="stretch",
            )
        if vendor_request_recorded(state):
            st.success("Vendor information request recorded as sent. No email left this machine.")
        elif can_send_vendor_request(state):
            if action_col.button("Record simulated send", type="primary", width="stretch"):
                try:
                    send_vendor_info_request(state.run_id)
                    st.session_state["selected_run_id"] = state.run_id
                    st.session_state["flash"] = "Vendor email recorded as sent. No email left this machine."
                    st.rerun()
                except ReviewError as exc:
                    st.session_state["error"] = str(exc)
                    st.rerun()
            st.caption("Sending is simulated. No email leaves this machine.")

    if state.validation is None:
        st.write("Validation did not run.")
    else:
        blocking = [issue for issue in state.validation.issues if issue.severity == "blocking"]
        warnings = [issue for issue in state.validation.issues if issue.severity == "warning"]
        st.markdown("**Validation**")
        st.write("Passed" if state.validation.passed else "Failed")
        if state.validation.usd_equivalent is not None:
            st.write(f"USD equivalent: {format_money(state.validation.usd_equivalent, 'USD')}")
        if blocking:
            st.markdown("Blocking issues")
            for issue in blocking:
                st.error(issue.message)
        if warnings:
            st.markdown("Warnings")
            for issue in warnings:
                st.warning(issue.message)
        if not blocking and not warnings:
            st.write("No validation issues were recorded.")

    if state.fx is not None and (
        state.final_status == "pending_vp_fx_review" or state.fx.base_currency != state.fx.quote_currency
    ):
        st.markdown("**FX conversion for review**")
        fx_cols = st.columns(4)
        fx_cols[0].markdown(f"**Original amount**  \n{format_money(state.fx.original_amount, state.fx.base_currency)}")
        fx_cols[1].markdown(f"**Proposed rate**  \n{state.fx.rate} {state.fx.base_currency}/{state.fx.quote_currency}")
        fx_cols[2].markdown(f"**Converted amount**  \n{format_money(state.fx.converted_amount, state.fx.quote_currency)}")
        fx_cols[3].markdown(f"**Source and date**  \n{state.fx.source} · {state.fx.as_of_date}")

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

    mock_line = mock_payment_line(record, state)
    if mock_line:
        st.markdown("**Payment confirmation**")
        st.code(mock_line, language=None)
    elif state.payment is not None and state.final_status not in {"pending_vp_review", "pending_vp_fx_review", "needs_info"}:
        st.markdown("**Payment result**")
        st.write(state.payment.detail)


def _render_details_tab(state) -> None:
    invoice = state.invoice
    source_col, extracted_col = st.columns(2)
    with source_col:
        st.markdown("**Persisted source text**")
        if state.raw_text:
            st.code(state.raw_text, language=None)
            if invoice is not None and invoice.source_format == "pdf":
                st.caption("PDF review shows extracted text. This dashboard does not display PDF page images.")
        else:
            st.write("No source text was persisted for this run.")
    with extracted_col:
        st.markdown("**Extracted fields**")
        if invoice is None:
            st.write("No invoice was extracted.")
        else:
            st.write(f"Invoice number: {_safe_text(invoice.invoice_number)}")
            st.write(f"Vendor: {_safe_text(invoice.vendor)}")
            st.write(f"Invoice date: {format_date(invoice.invoice_date)}")
            st.write(f"Due date: {format_date(invoice.due_date)}")
            st.write(f"Currency: {_safe_text(invoice.currency)}")
            st.write(f"Subtotal: {format_money(invoice.subtotal, invoice.currency)}")
            st.write(f"Tax: {format_money(invoice.tax_amount, invoice.currency)}")
            st.write(f"Shipping: {format_money(invoice.shipping, invoice.currency)}")
            st.write(f"Total: {format_money(invoice.total, invoice.currency)}")
            st.write(f"Payment terms: {_safe_text(invoice.payment_terms)}")
            if invoice.notes:
                st.write("Notes")
                st.code(invoice.notes, language=None)

    if invoice is not None:
        st.markdown("**Line items**")
        if invoice.line_items:
            st.dataframe(
                [
                    {
                        "Source item": item.raw_item,
                        "Normalized item": item.item or "—",
                        "Quantity": "—" if item.quantity is None else str(item.quantity),
                        "Unit price": "—" if item.unit_price is None else str(item.unit_price),
                        "Line total": "—" if item.line_total is None else str(item.line_total),
                    }
                    for item in invoice.line_items
                ],
                width="stretch",
                hide_index=True,
            )
        else:
            st.write("No line items were extracted.")

        missing = missing_fields(state)
        st.markdown("**Missing fields**")
        st.write(", ".join(missing) if missing else "None recorded.")

        st.markdown("**Field provenance**")
        if invoice.field_provenance:
            st.dataframe(
                [{"Field": field, "Provenance": provenance} for field, provenance in invoice.field_provenance.items()],
                width="stretch",
                hide_index=True,
            )
        else:
            st.write("No field provenance was recorded.")

        if invoice.warnings:
            st.markdown("**Parser warnings**")
            for warning in invoice.warnings:
                st.warning(warning)


def _render_activity_tab(state) -> None:
    st.markdown("**Recorded events**")
    if not state.audit_events:
        st.write("No audit events were recorded for this run.")
    else:
        for index, event in enumerate(state.audit_events, start=1):
            stage = event.get("stage") or "event"
            message = event.get("message") or ""
            extras = {
                key: value
                for key, value in event.items()
                if key not in {"stage", "message"} and value not in (None, "", [], {})
            }
            st.write(f"{index}. {stage}: {message}")
            if extras:
                st.caption(", ".join(f"{key}={value}" for key, value in extras.items()))

    skipped = skipped_stages(state)
    st.markdown("**Stages that did not run**")
    if skipped:
        for label in skipped:
            st.write(f"- {label} did not run.")
    else:
        st.write("Every tracked workflow stage recorded an event.")

    with st.expander("Technical tool-call details"):
        if not state.llm_traces:
            st.write("No model or parser traces were recorded.")
        else:
            for trace in state.llm_traces:
                st.write(
                    f"{trace.get('stage', 'stage')} · {trace.get('provider', 'unknown')} · {trace.get('model', 'unknown')}"
                )
                tools = trace.get("tools") or []
                if tools:
                    st.code(str(tools), language=None)
                raw = trace.get("raw_response")
                if raw:
                    st.code(str(raw), language=None)


def _render_review(selected_run_id: str) -> None:
    record = load_run_record(selected_run_id)
    state = load_run(selected_run_id)
    if record is None or state is None:
        st.error("The selected run could not be loaded.")
        return

    invoice = state.invoice
    identity = invoice.invoice_number if invoice and invoice.invoice_number else source_name(state.invoice_path)
    st.markdown('<div class="section-kicker">Step 3</div>', unsafe_allow_html=True)
    st.subheader("Review the selected invoice")
    st.markdown('<div class="review-identity">', unsafe_allow_html=True)
    st.markdown(f"### {html.escape(identity)}", unsafe_allow_html=True)
    st.markdown(_status_badge(state.final_status), unsafe_allow_html=True)
    st.markdown("</div>", unsafe_allow_html=True)

    identity_fields = [
        ("Vendor", _safe_text(None if invoice is None else invoice.vendor)),
        ("Amount", format_money(None if invoice is None else invoice.total, None if invoice is None else invoice.currency)),
        ("Due date", format_date(None if invoice is None else invoice.due_date)),
        ("Source", source_name(state.invoice_path)),
    ]
    identity_html = "".join(
        (
            '<div>'
            f'<div class="identity-label">{html.escape(label)}</div>'
            f'<div class="identity-value">{html.escape(value)}</div>'
            "</div>"
        )
        for label, value in identity_fields
    )
    st.markdown(f'<div class="identity-grid">{identity_html}</div>', unsafe_allow_html=True)

    st.download_button(
        "Export run evidence JSON",
        data=export_run_evidence(record, state),
        file_name=f"{identity}_evidence.json",
        mime="application/json",
    )

    decision_tab, details_tab, activity_tab = st.tabs(["Decision and action", "Invoice details", "Activity"])
    with decision_tab:
        _render_decision_tab(state, record)
    with details_tab:
        _render_details_tab(state)
    with activity_tab:
        _render_activity_tab(state)


def render() -> None:
    st.set_page_config(page_title="Human Review Dashboard", layout="wide")
    st.markdown(APP_CSS, unsafe_allow_html=True)
    init_inventory()
    init_payments()

    if "queue_search" not in st.session_state:
        st.session_state["queue_search"] = ""

    as_of, sample_path, upload_path = _render_sidebar()
    process_path = sample_path or upload_path
    if process_path is not None:
        try:
            with st.spinner(f"Processing {process_path.name}..."):
                _process_selected(process_path, as_of)
            st.rerun()
        except LLMConfigError as exc:
            st.session_state["error"] = str(exc)
            st.rerun()
        except Exception as exc:  # noqa: BLE001
            st.session_state["error"] = f"Invoice run failed: {exc}"
            st.rerun()

    rows = _load_queue_rows()
    if "queue_filter" not in st.session_state or not st.session_state.get("queue_filter_initialized"):
        has_attention = any(row.get("status") in ATTENTION_STATUSES for row in rows)
        st.session_state["queue_filter"] = "needs_attention" if has_attention else "all"
        st.session_state["queue_filter_initialized"] = True

    _render_header(rows)
    if flash := st.session_state.pop("flash", None):
        st.success(flash)
    if error := st.session_state.pop("error", None):
        st.error(error)

    _render_metrics(rows)
    _visible, selected_run_id = _render_queue(rows)
    if selected_run_id:
        _render_review(selected_run_id)


if __name__ == "__main__" and not _running_under_streamlit():
    _launch_streamlit()
else:
    render()
