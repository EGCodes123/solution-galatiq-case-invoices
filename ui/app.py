#!/usr/bin/env python3
"""Streamlit accounts payable dashboard for Acme human review."""

from __future__ import annotations

import html
import io
import os
import subprocess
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
from ui.components import kpi_card, kpi_grid, queue_table, status_badge, status_donut, timeline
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
    format_usd,
    missing_fields,
    mock_payment_line,
    mock_payment_preview,
    overview_metrics,
    queue_row,
    resolve_selection,
    source_name,
    status_distribution,
    status_label,
    store_upload,
    usd_equivalent_for_state,
    vendor_request_recorded,
    workflow_timeline,
)

INVOICE_DIR = ROOT / "data" / "invoices"
DEMO_DIR = ROOT / "data" / "demo"
UPLOAD_DIR = ROOT / "output" / "uploads"
SCENARIOS = [
    ("Clean invoice · should pay", INVOICE_DIR / "invoice_1001.txt"),
    ("Stock shortage · should reject", INVOICE_DIR / "invoice_1002.txt"),
    ("Over $10,000 · pending approval", DEMO_DIR / "invoice_high_value.json"),
    ("Foreign currency · pending FX approval", INVOICE_DIR / "invoice_1014.xml"),
    ("Missing vendor · draft email", DEMO_DIR / "invoice_missing_vendor.json"),
]
APP_CSS = """
<style>
    .stApp { background: #F4F7FA; }
    .block-container { padding-top: 1.1rem; padding-bottom: 2.2rem; max-width: 1280px; width: 100%; }
    [data-testid="stSidebar"] { background: #0F2744; }
    [data-testid="stSidebar"] h1,
    [data-testid="stSidebar"] h2,
    [data-testid="stSidebar"] h3,
    [data-testid="stSidebar"] label,
    [data-testid="stSidebar"] .stMarkdown,
    [data-testid="stSidebar"] [data-testid="stCaptionContainer"],
    [data-testid="stSidebar"] [data-testid="stWidgetLabel"],
    [data-testid="stSidebar"] [data-testid="stWidgetLabel"] * {
        color: #E2E8F0 !important;
    }
    [data-testid="stSidebar"] [data-testid="stExpander"] {
        background: #163556;
        border: 1px solid #2A4A6D;
        border-radius: 10px;
    }
    [data-testid="stSidebar"] [data-testid="stExpander"] summary,
    [data-testid="stSidebar"] [data-testid="stExpander"] summary span,
    [data-testid="stSidebar"] [data-testid="stExpander"] summary p {
        color: #F8FAFC !important;
        background: transparent !important;
    }
    [data-testid="stSidebar"] [data-baseweb="select"] > div,
    [data-testid="stSidebar"] [data-testid="stFileUploaderDropzone"],
    [data-testid="stSidebar"] [data-testid="stDateInput"] input,
    [data-testid="stSidebar"] input {
        background: #FFFFFF !important;
        color: #0F172A !important;
        border-color: #CBD5E1 !important;
    }
    [data-testid="stSidebar"] [data-baseweb="select"] span,
    [data-testid="stSidebar"] [data-testid="stFileUploaderDropzone"] *,
    [data-testid="stSidebar"] [data-testid="stDateInput"] input,
    [data-testid="stSidebar"] [data-testid="stDateInput"] [data-baseweb="input"] *,
    [data-testid="stSidebar"] input {
        color: #0F172A !important;
    }
    [data-testid="stSidebar"] button,
    [data-testid="stSidebar"] button p,
    [data-testid="stSidebar"] button span {
        color: #0F172A !important;
    }
    [data-testid="stSidebar"] button {
        background: #FFFFFF !important;
        border: 1px solid #CBD5E1 !important;
    }
    [data-testid="stSidebar"] button[kind="primary"],
    [data-testid="stSidebar"] [data-testid="stBaseButton-primary"],
    [data-testid="stSidebar"] button[kind="primary"] p,
    [data-testid="stSidebar"] [data-testid="stBaseButton-primary"] p {
        color: #FFFFFF !important;
        background: #0F766E !important;
        border-color: #0F766E !important;
    }
    [data-testid="stSidebar"] button:disabled,
    [data-testid="stSidebar"] button:disabled p,
    [data-testid="stSidebar"] [data-testid="stBaseButton-secondary"]:disabled,
    [data-testid="stSidebar"] [data-testid="stBaseButton-secondary"]:disabled p {
        color: #334155 !important;
        background: #E2E8F0 !important;
        border-color: #CBD5E1 !important;
    }
    [data-testid="stSidebar"] [data-testid="stFileUploaderDropzone"] {
        background: #F8FAFC !important;
    }
    [data-testid="stStatusWidget"],
    [data-testid="stDecoration"],
    [data-testid="stSidebarResizeHandle"],
    .stDeployButton { display: none !important; }
    header[data-testid="stHeader"] { display: none !important; }
    [data-testid="stMain"] { overflow-x: hidden !important; }
    [data-testid="stSidebar"] { min-width: 260px !important; max-width: 280px !important; }
    h1, h2, h3 { color: #0F2744; letter-spacing: -0.02em; }
    .workspace-kicker {
        color: #0F766E;
        font-size: 0.74rem;
        font-weight: 700;
        letter-spacing: 0.1em;
        text-transform: uppercase;
        margin-bottom: 0.15rem;
    }
    .workspace-title { margin: 0 0 0.2rem 0; font-size: 1.85rem; }
    .sim-note { color: #64748B; font-size: 0.86rem; margin-bottom: 1rem; }
    .section-title {
        color: #0F2744;
        font-size: 1.05rem;
        font-weight: 700;
        margin: 1.15rem 0 0.7rem 0;
    }
    .kpi-grid {
        display: grid;
        grid-template-columns: repeat(4, minmax(0, 1fr));
        gap: 0.85rem;
        margin-bottom: 0.85rem;
    }
    .kpi-card, .donut-card, .table-card, .detail-card, .panel-card {
        background: #FFFFFF;
        border: 1px solid #E2E8F0;
        border-radius: 14px;
        box-shadow: 0 1px 2px rgba(15, 39, 68, 0.05);
    }
    .overview-head {
        display: flex;
        justify-content: space-between;
        align-items: flex-start;
        flex-wrap: wrap;
        gap: 1rem;
        margin-bottom: 0.85rem;
    }
    .overview-copy { flex: 1 1 280px; min-width: 0; }
    .donut-card { width: min(468px, 100%); flex: 1 1 360px; max-width: 468px; padding: 0.95rem 1.05rem 1.7rem 1.05rem; overflow: visible; }
    .donut-title { color: #475569; font-size: 0.82rem; font-weight: 700; margin-bottom: 0.55rem; }
    .donut-body { display: flex; align-items: center; gap: 1rem; }
    .donut-chart-wrap { position: relative; width: 156px; height: 156px; flex: 0 0 156px; }
    .donut-chart { width: 156px; height: 156px; display: block; }
    .donut-slice { cursor: pointer; transition: opacity 0.12s ease; }
    .donut-slice:hover { opacity: 0.88; }
    .donut-tooltip {
        position: absolute; left: 50%; top: calc(100% + 0.35rem); transform: translateX(-50%);
        background: #0F2744; color: #F8FAFC; font-size: 0.74rem; font-weight: 650;
        line-height: 1.3; padding: 0.38rem 0.55rem; border-radius: 8px;
        opacity: 0; pointer-events: none; z-index: 5; box-shadow: 0 6px 16px rgba(15, 39, 68, 0.18);
        white-space: nowrap; text-align: center;
    }
    .donut-chart-wrap:has(.donut-slice[data-status="paid"]:hover) .donut-tooltip[data-status="paid"],
    .donut-chart-wrap:has(.donut-slice[data-status="pending_vp_review"]:hover) .donut-tooltip[data-status="pending_vp_review"],
    .donut-chart-wrap:has(.donut-slice[data-status="pending_vp_fx_review"]:hover) .donut-tooltip[data-status="pending_vp_fx_review"],
    .donut-chart-wrap:has(.donut-slice[data-status="needs_info"]:hover) .donut-tooltip[data-status="needs_info"],
    .donut-chart-wrap:has(.donut-slice[data-status="rejected"]:hover) .donut-tooltip[data-status="rejected"],
    .donut-chart-wrap:has(.donut-slice[data-status="duplicate"]:hover) .donut-tooltip[data-status="duplicate"],
    .donut-chart-wrap:has(.donut-slice[data-status="failed"]:hover) .donut-tooltip[data-status="failed"],
    .donut-chart-wrap:has(.donut-slice[data-status="held"]:hover) .donut-tooltip[data-status="held"] { opacity: 1; }
    .donut-total { fill: #0F2744; font-size: 20px; font-weight: 750; }
    .donut-caption { fill: #64748B; font-size: 10px; }
    .donut-legend { display: flex; flex-direction: column; gap: 0.45rem; flex: 1 1 auto; min-width: 230px; }
    .donut-legend-item {
        display: grid; grid-template-columns: 0.55rem minmax(0, 1fr) auto;
        align-items: center; column-gap: 0.45rem; color: #475569; font-size: 0.82rem;
    }
    .donut-legend-label { min-width: 0; white-space: nowrap; }
    .donut-legend-item strong { color: #0F2744; font-variant-numeric: tabular-nums; }
    .donut-empty { color: #64748B; font-size: 0.82rem; padding: 1.4rem 0; }
    .kpi-card { padding: 0.95rem 1rem 0.9rem 1rem; border-top: 3px solid #94A3B8; }
    .kpi-paid { border-top-color: #15803D; }
    .kpi-attention { border-top-color: #D97706; }
    .kpi-rejected { border-top-color: #DC2626; }
    .kpi-info { border-top-color: #2563EB; }
    .kpi-top { display: flex; align-items: center; gap: 0.45rem; margin-bottom: 0.45rem; }
    .kpi-icon {
        width: 1.45rem; height: 1.45rem; border-radius: 999px;
        display: inline-flex; align-items: center; justify-content: center;
        font-size: 0.78rem; font-weight: 700; background: #F1F5F9; color: #334155;
    }
    .kpi-paid .kpi-icon { background: #DCFCE7; color: #166534; }
    .kpi-attention .kpi-icon { background: #FEF3C7; color: #B45309; }
    .kpi-rejected .kpi-icon { background: #FEE2E2; color: #B91C1C; }
    .kpi-info .kpi-icon { background: #DBEAFE; color: #1D4ED8; }
    .kpi-label { color: #475569; font-size: 0.78rem; font-weight: 650; }
    .kpi-amount { color: #0F2744; font-size: 1.7rem; font-weight: 750; line-height: 1.15; white-space: nowrap; }
    .kpi-meta { color: #64748B; font-size: 0.8rem; margin-top: 0.25rem; }
    .kpi-unknown { color: #B45309; font-size: 0.75rem; margin-top: 0.3rem; }
    .dist-dot { display: inline-block; width: 0.55rem; height: 0.55rem; border-radius: 999px; flex: 0 0 0.55rem; }
    .table-card { overflow-x: auto; }
    .queue-table { width: 100%; border-collapse: collapse; }
    .queue-table th, .queue-table td { padding: 0.7rem 0.8rem; border-bottom: 1px solid #E2E8F0; text-align: left; vertical-align: top; }
    .queue-table th { color: #64748B; font-size: 0.74rem; font-weight: 700; letter-spacing: 0.04em; text-transform: uppercase; background: #F8FAFC; }
    .queue-table td { color: #0F172A; font-size: 0.88rem; }
    .queue-table .num { text-align: right; font-variant-numeric: tabular-nums; font-weight: 700; color: #0F2744; }
    .queue-table .issue { color: #475569; max-width: 280px; }
    .status-badge {
        display: inline-block; border-radius: 999px; padding: 0.16rem 0.62rem;
        font-size: 0.76rem; font-weight: 700; border: 1px solid transparent;
    }
    .status-paid { background: #DCFCE7; color: #166534; border-color: #86EFAC; }
    .status-rejected { background: #FEE2E2; color: #B91C1C; border-color: #FCA5A5; }
    .status-attention { background: #FEF3C7; color: #B45309; border-color: #FCD34D; }
    .status-fx { background: #EDE9FE; color: #6D28D9; border-color: #C4B5FD; }
    .status-info { background: #DBEAFE; color: #1D4ED8; border-color: #93C5FD; }
    .status-held { background: #E2E8F0; color: #334155; border-color: #CBD5E1; }
    .detail-card { padding: 1rem 1.1rem; margin-bottom: 0.85rem; }
    .detail-amount { color: #0F2744; font-size: 2rem; font-weight: 750; line-height: 1.1; }
    .detail-usd { color: #0F766E; font-size: 0.92rem; font-weight: 650; margin-top: 0.2rem; }
    .identity-grid {
        display: grid; grid-template-columns: repeat(4, minmax(0, 1fr));
        gap: 0.85rem 1rem; margin-top: 0.9rem;
    }
    .identity-label { color: #64748B; font-size: 0.74rem; font-weight: 700; text-transform: uppercase; letter-spacing: 0.04em; }
    .identity-value { color: #0F172A; font-size: 0.95rem; margin-top: 0.15rem; overflow-wrap: anywhere; }
    .timeline { display: grid; grid-template-columns: repeat(9, minmax(0, 1fr)); gap: 0.4rem; margin: 0.4rem 0 0.9rem 0; }
    .timeline-step { background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 10px; padding: 0.55rem 0.45rem; text-align: center; }
    .timeline-dot { width: 0.55rem; height: 0.55rem; border-radius: 999px; margin: 0 auto 0.35rem auto; background: #94A3B8; }
    .timeline-completed .timeline-dot { background: #0F766E; }
    .timeline-failed .timeline-dot { background: #DC2626; }
    .timeline-skipped .timeline-dot { background: #CBD5E1; }
    .timeline-label { color: #0F2744; font-size: 0.7rem; font-weight: 700; }
    .timeline-result { color: #64748B; font-size: 0.68rem; text-transform: capitalize; }
    .empty-panel {
        background: #FFFFFF; border: 1px dashed #CBD5E1; border-radius: 14px;
        padding: 1.1rem 1rem; color: #475569;
    }
    .panel-card { padding: 0.95rem 1rem; margin-bottom: 0.8rem; }
    @media (max-width: 1280px) {
        .kpi-grid, .identity-grid { grid-template-columns: 1fr 1fr; }
        .timeline { grid-template-columns: repeat(3, minmax(0, 1fr)); }
        .overview-head { flex-direction: column; }
        .donut-card { width: 100%; max-width: none; flex-basis: auto; }
    }
    @media (max-width: 768px) {
        .block-container { padding-left: 0.8rem; padding-right: 0.8rem; }
        .kpi-amount { font-size: 1.4rem; }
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
    command = [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        str(ROOT / "ui" / "app.py"),
        "--server.headless=true",
        "--browser.gatherUsageStats=false",
    ]
    if os.name == "nt":
        raise SystemExit(subprocess.call(command))
    os.execv(sys.executable, command)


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


def _safe_text(value: str | None) -> str:
    return value if value else "—"


def _select_run(run_id: str | None) -> None:
    if run_id:
        st.session_state["selected_run_id"] = run_id
        st.session_state["sync_open_invoice"] = True
    else:
        st.session_state.pop("selected_run_id", None)
        st.session_state.pop("open_invoice_id", None)
        st.session_state.pop("sync_open_invoice", None)


def _process_selected(invoice_path: Path, as_of: date) -> None:
    require_live_key()
    detect_format(invoice_path)
    load_raw_text(invoice_path)
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        state = process_invoice(str(invoice_path), as_of=as_of)
    save_run(state, mock_payment_log=buffer.getvalue().strip())
    _select_run(state.run_id)
    st.session_state["queue_filter"] = filter_after_status(state.final_status)
    st.session_state["queue_search"] = ""
    st.session_state["flash"] = f"{invoice_path.name} finished: {status_label(state.final_status)}."


def _reset_dashboard() -> None:
    reset_scenario()
    _select_run(None)
    st.session_state.pop("confirm_reset", None)
    st.session_state.pop("uploaded_path", None)
    st.session_state.pop("upload_key", None)
    st.session_state["queue_filter"] = "all"
    st.session_state["queue_filter_initialized"] = True
    st.session_state["queue_search"] = ""
    st.session_state["flash"] = "Scenario reset. Inventory is back to the starting stock and the queue is empty."


def _load_queue_rows() -> list[dict]:
    return [queue_row(record, load_run(record["run_id"])) for record in list_runs()]


def _render_sidebar() -> tuple[date, Path | None, Path | None]:
    with st.sidebar:
        st.markdown("**Acme AP**")
        st.header("Invoice intake")
        choices = _invoice_choices()
        labels = [label for label, _path in choices]
        selected_label = st.selectbox("Sample scenario", labels)
        selected_path = dict(choices)[selected_label]
        uploaded = st.file_uploader(
            "Upload invoice",
            type=["txt", "pdf", "json", "csv", "xml"],
            help="TXT, PDF, JSON, CSV, and XML. Maximum 2 MB.",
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

        as_of = st.session_state.get("as_of_date", DEFAULT_AS_OF)
        process_sample = st.button("Process sample", type="primary", width="stretch")
        process_upload = st.button("Process uploaded invoice", width="stretch", disabled=uploaded_path is None)

        with st.expander("Model settings", expanded=False):
            provider = st.radio("Model provider", ["Gemini", "Grok"], horizontal=True)
            _set_provider(provider == "Gemini")
            st.caption(f"Active provider: {current_provider()}")
            as_of = st.date_input("Processing date", value=DEFAULT_AS_OF, key="as_of_date")

        with st.expander("Inventory", expanded=False):
            for item, quantity in get_all_stock().items():
                st.write(f"{item}: {quantity}")

        with st.expander("Reset scenario", expanded=False):
            confirm = st.checkbox("I want to reset this demo", key="confirm_reset")
            if st.button("Reset scenario", width="stretch", disabled=not confirm):
                _reset_dashboard()
                st.rerun()

    return as_of, selected_path if process_sample else None, uploaded_path if process_upload else None


def _render_header(rows: list[dict]) -> None:
    st.markdown(
        (
            '<div class="overview-head">'
            '<div class="overview-copy">'
            '<div class="workspace-kicker">Acme accounts payable</div>'
            '<h1 class="workspace-title">Accounts Payable</h1>'
            '<p class="sim-note">Payments and vendor emails are simulated locally.</p>'
            "</div>"
            f"{status_donut(status_distribution(rows))}"
            "</div>"
        ),
        unsafe_allow_html=True,
    )


def _render_overview(rows: list[dict]) -> None:
    st.markdown('<div class="section-title">Financial overview</div>', unsafe_allow_html=True)
    metrics = overview_metrics(rows)
    st.markdown(
        kpi_grid(
            [
                kpi_card("Total paid amount (USD)", metrics["paid_usd"], metrics["paid_count"], metrics["paid_unknown"], "paid", "$"),
                kpi_card(
                    "Pending approval",
                    metrics["awaiting_approval_usd"],
                    metrics["awaiting_approval"],
                    metrics["awaiting_approval_unknown"],
                    "attention",
                    "!",
                ),
                kpi_card("Rejected invoice amount", metrics["rejected_usd"], metrics["rejected"], metrics["rejected_unknown"], "rejected", "×"),
                kpi_card(
                    "Awaiting vendor information",
                    metrics["awaiting_vendor_info_usd"],
                    metrics["awaiting_vendor_info"],
                    metrics["awaiting_vendor_info_unknown"],
                    "info",
                    "i",
                ),
            ]
        ),
        unsafe_allow_html=True,
    )


def _render_queue(rows: list[dict]) -> tuple[list[dict], str | None]:
    st.markdown('<div class="section-title">Invoice work queue</div>', unsafe_allow_html=True)
    search_col, filter_col, export_col = st.columns([2, 1, 1])
    query = search_col.text_input("Search invoices", key="queue_search", placeholder="Invoice number, vendor, or filename")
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
        st.markdown('<div class="empty-panel">No invoices have been processed yet. Choose a sample or upload a file, then click Process.</div>', unsafe_allow_html=True)
        return visible, None
    if not visible:
        if query.strip():
            st.markdown('<div class="empty-panel">No invoices match this search. Clear the search or change the filter.</div>', unsafe_allow_html=True)
        elif queue_filter == "needs_attention":
            st.markdown('<div class="empty-panel">Nothing needs attention right now. Switch to All invoices to review completed runs.</div>', unsafe_allow_html=True)
        else:
            st.markdown('<div class="empty-panel">No invoices match this filter.</div>', unsafe_allow_html=True)
        selected = resolve_selection(st.session_state.get("selected_run_id"), [row["run_id"] for row in rows], [])
        return visible, selected

    st.markdown(queue_table(visible), unsafe_allow_html=True)
    visible_ids = [row["run_id"] for row in visible]
    all_ids = [row["run_id"] for row in rows]
    selected = resolve_selection(st.session_state.get("selected_run_id"), all_ids, visible_ids)
    option_ids = visible_ids if selected in visible_ids or selected is None else [selected, *visible_ids]
    labels = {row["run_id"]: row for row in rows}
    if st.session_state.pop("sync_open_invoice", False) and selected in option_ids:
        st.session_state["open_invoice_id"] = selected
    elif st.session_state.get("open_invoice_id") not in option_ids:
        st.session_state["open_invoice_id"] = selected if selected in option_ids else option_ids[0]
    selected_run_id = st.selectbox(
        "Open invoice",
        option_ids,
        format_func=lambda run_id: (
            f"{labels[run_id]['invoice_number'] or '—'} · {labels[run_id]['status_label']} · {labels[run_id]['vendor'] or '—'}"
        ),
        key="open_invoice_id",
    )
    st.session_state["selected_run_id"] = selected_run_id
    if selected_run_id not in visible_ids:
        st.caption("The selected invoice is outside the current search or filter. It remains open for review.")
    return visible, selected_run_id


def _render_actions(state) -> None:
    if can_approve_or_reject(state.final_status):
        preview = mock_payment_preview(state)
        if preview:
            st.info(preview)
        approve_label = "Pay at proposed rate" if state.final_status == "pending_vp_fx_review" else "Approve and pay"
        reason = st.text_input("Optional rejection reason", key=f"reject_reason_{state.run_id}")
        approve_col, reject_col = st.columns(2)
        if approve_col.button(approve_label, type="primary", width="stretch"):
            try:
                paid_state, mock_log = approve_held_invoice(state.run_id)
                _select_run(paid_state.run_id)
                st.session_state["pending_queue_filter"] = "paid"
                st.session_state["flash"] = mock_log or paid_state.payment.detail
                st.rerun()
            except ReviewError as exc:
                st.session_state["error"] = str(exc)
                st.rerun()
        if reject_col.button("Reject", width="stretch"):
            try:
                rejected = reject_held_invoice(state.run_id, reason=reason.strip() or "Human VP rejected the flagged invoice.")
                _select_run(rejected.run_id)
                st.session_state["pending_queue_filter"] = "rejected"
                st.session_state["flash"] = "You rejected this invoice. It was not paid."
                st.rerun()
            except ReviewError as exc:
                st.session_state["error"] = str(exc)
                st.rerun()
    elif state.final_status in {"rejected", "failed", "duplicate"}:
        st.caption("This invoice cannot be paid from the dashboard.")

    if state.info_request is None:
        return
    st.markdown("**Vendor information request**")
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
            file_name=f"{(state.invoice.invoice_number if state.invoice else None) or state.run_id}_vendor_email.txt",
            mime="text/plain",
            width="stretch",
        )
    if vendor_request_recorded(state):
        st.success("Vendor information request recorded as sent. No email left this machine.")
    elif can_send_vendor_request(state):
        if action_col.button("Record simulated send", type="primary", width="stretch"):
            try:
                send_vendor_info_request(state.run_id)
                _select_run(state.run_id)
                st.session_state["flash"] = "Vendor email recorded as sent. No email left this machine."
                st.rerun()
            except ReviewError as exc:
                st.session_state["error"] = str(exc)
                st.rerun()
        st.caption("Sending is simulated. No email leaves this machine.")


def _render_review(selected_run_id: str) -> None:
    record = load_run_record(selected_run_id)
    state = load_run(selected_run_id)
    if record is None or state is None:
        st.error("The selected run could not be loaded.")
        return

    invoice = state.invoice
    identity = invoice.invoice_number if invoice and invoice.invoice_number else source_name(state.invoice_path)
    usd_equivalent = usd_equivalent_for_state(state)
    st.markdown('<div class="section-title">Selected invoice details</div>', unsafe_allow_html=True)
    st.markdown(
        (
            '<div class="detail-card">'
            f'<div>{status_badge(state.final_status)}</div>'
            f'<div class="identity-label" style="margin-top:0.7rem;">{html.escape(identity)}</div>'
            f'<div class="detail-amount">{html.escape(format_money(None if invoice is None else invoice.total, None if invoice is None else invoice.currency))}</div>'
            f'<div class="detail-usd">USD equivalent: {html.escape("Unavailable" if usd_equivalent is None else format_usd(usd_equivalent))}</div>'
            '<div class="identity-grid">'
            f'<div><div class="identity-label">Vendor</div><div class="identity-value">{html.escape(_safe_text(None if invoice is None else invoice.vendor))}</div></div>'
            f'<div><div class="identity-label">Due date</div><div class="identity-value">{html.escape(format_date(None if invoice is None else invoice.due_date))}</div></div>'
            f'<div><div class="identity-label">Invoice date</div><div class="identity-value">{html.escape(format_date(None if invoice is None else invoice.invoice_date))}</div></div>'
            f'<div><div class="identity-label">Source</div><div class="identity-value">{html.escape(source_name(state.invoice_path))}</div></div>'
            "</div></div>"
        ),
        unsafe_allow_html=True,
    )

    st.markdown(timeline(workflow_timeline(state)), unsafe_allow_html=True)

    left, right = st.columns([1.35, 1])
    with left:
        st.markdown("**Decision summary**")
        st.write(decision_summary(state))
        st.markdown("**Validation findings**")
        if state.validation is None:
            st.write("Validation did not run.")
        else:
            st.write("Passed" if state.validation.passed else "Failed")
            blocking = [issue for issue in state.validation.issues if issue.severity == "blocking"]
            warnings = [issue for issue in state.validation.issues if issue.severity == "warning"]
            for issue in blocking:
                st.error(issue.message)
            for issue in warnings:
                st.warning(issue.message)
            if not blocking and not warnings:
                st.write("No validation issues were recorded.")
        if state.fx is not None and (state.final_status == "pending_vp_fx_review" or state.fx.base_currency != state.fx.quote_currency):
            st.markdown("**FX conversion**")
            st.write(
                f"{format_money(state.fx.original_amount, state.fx.base_currency)} × {state.fx.rate} = "
                f"{format_money(state.fx.converted_amount, state.fx.quote_currency)}"
            )
            st.caption(f"{state.fx.source} · {state.fx.as_of_date}")
        st.markdown("**Approval agent recommendation**")
        if state.approval is None:
            st.write("The VP agent did not review this invoice.")
        else:
            st.write(state.approval.decision.replace("_", " "))
            st.write(state.approval.rationale)
            if len(state.approval_history) > 1:
                with st.expander("Approval history"):
                    for index, decision in enumerate(state.approval_history, start=1):
                        st.write(f"{index}. {decision.decision.replace('_', ' ')}")
                        st.caption(decision.rationale)
        st.markdown("**Critique findings**")
        if state.critique is None:
            st.write("Critique did not run.")
        else:
            st.write(state.critique.verdict)
            for issue in state.critique.issues:
                st.write(f"- {issue}")
            if len(state.critique_history) > 1:
                with st.expander("Critique history"):
                    for index, critique in enumerate(state.critique_history, start=1):
                        st.write(f"{index}. {critique.verdict}")
                        for issue in critique.issues:
                            st.caption(issue)

        st.markdown("**Line items**")
        if invoice is None or not invoice.line_items:
            st.write("No line items were extracted.")
        else:
            st.dataframe(
                [
                    {
                        "Item": item.item or item.raw_item,
                        "Quantity": "—" if item.quantity is None else str(item.quantity),
                        "Unit price": "—" if item.unit_price is None else str(item.unit_price),
                        "Line total": "—" if item.line_total is None else str(item.line_total),
                    }
                    for item in invoice.line_items
                ],
                width="stretch",
                hide_index=True,
            )

    with right:
        st.markdown("**Review actions**")
        _render_actions(state)
        mock_line = mock_payment_line(record, state)
        if mock_line:
            st.markdown("**Payment confirmation**")
            st.code(mock_line, language=None)
        st.download_button(
            "Export run evidence JSON",
            data=export_run_evidence(record, state),
            file_name=f"{identity}_evidence.json",
            mime="application/json",
        )

    details_tab, activity_tab = st.tabs(["Invoice details", "Activity"])
    with details_tab:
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
                st.write(f"Currency: {_safe_text(invoice.currency)}")
                st.write(f"Subtotal: {format_money(invoice.subtotal, invoice.currency)}")
                st.write(f"Tax: {format_money(invoice.tax_amount, invoice.currency)}")
                st.write(f"Total: {format_money(invoice.total, invoice.currency)}")
                missing = missing_fields(state)
                st.write(f"Missing fields: {', '.join(missing) if missing else 'None recorded.'}")
                if invoice.field_provenance:
                    st.dataframe(
                        [{"Field": field, "Provenance": provenance} for field, provenance in invoice.field_provenance.items()],
                        width="stretch",
                        hide_index=True,
                    )
    with activity_tab:
        if not state.audit_events:
            st.write("No audit events were recorded for this run.")
        for index, event in enumerate(state.audit_events, start=1):
            st.write(f"{index}. {event.get('stage') or 'event'}: {event.get('message') or ''}")
        with st.expander("Technical tool-call details"):
            if not state.llm_traces:
                st.write("No model or parser traces were recorded.")
            for trace in state.llm_traces:
                st.write(f"{trace.get('stage', 'stage')} · {trace.get('provider', 'unknown')} · {trace.get('model', 'unknown')}")
                if trace.get("tools"):
                    st.code(str(trace.get("tools")), language=None)
                if trace.get("raw_response"):
                    st.code(str(trace.get("raw_response")), language=None)


def render() -> None:
    st.set_page_config(page_title="Accounts Payable", layout="wide")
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
    if pending_filter := st.session_state.pop("pending_queue_filter", None):
        st.session_state["queue_filter"] = pending_filter
        st.session_state["queue_filter_initialized"] = True
    elif "queue_filter" not in st.session_state or not st.session_state.get("queue_filter_initialized"):
        has_attention = any(row.get("status") in ATTENTION_STATUSES for row in rows)
        st.session_state["queue_filter"] = "needs_attention" if has_attention else "all"
        st.session_state["queue_filter_initialized"] = True

    _render_header(rows)
    if flash := st.session_state.pop("flash", None):
        st.success(flash)
    if error := st.session_state.pop("error", None):
        st.error(error)

    _render_overview(rows)
    _visible, selected_run_id = _render_queue(rows)
    if selected_run_id:
        _render_review(selected_run_id)


if __name__ == "__main__" and not _running_under_streamlit():
    _launch_streamlit()
else:
    render()
