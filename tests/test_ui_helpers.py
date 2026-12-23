from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from agents.payment import approve_held_invoice, send_vendor_info_request
from db import record_payment, save_run
from graph import process_invoice
from models.models import (
    ApprovalDecision,
    CritiqueResult,
    FxQuote,
    GraphState,
    InfoRequest,
    Invoice,
    PaymentResult,
)
from ui.helpers import (
    can_approve_or_reject,
    can_send_vendor_request,
    csv_safe,
    decision_summary,
    export_email_draft,
    export_queue_csv,
    export_run_evidence,
    filter_queue,
    format_usd,
    latest_invoice_rows,
    mock_payment_preview,
    overview_metrics,
    paid_usd_total,
    queue_row,
    resolve_selection,
    sanitize_filename,
    skipped_stages,
    status_distribution,
    status_tone,
    store_upload,
    validate_upload,
    vendor_request_recorded,
)

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "invoices"
DEMO = ROOT / "data" / "demo"
AS_OF = date(2026, 2, 1)
APP_PATH = ROOT / "ui" / "app.py"


def _invoice(**overrides) -> Invoice:
    payload = {
        "invoice_number": "INV-1001",
        "vendor": "Widgets Inc.",
        "due_date": date(2026, 2, 1),
        "currency": "USD",
        "total": Decimal("5000.00"),
        "source_path": "invoice_1001.txt",
        "source_format": "txt",
    }
    payload.update(overrides)
    return Invoice(**payload)


def _state(**overrides) -> GraphState:
    payload = {
        "run_id": "run-1",
        "invoice_path": "invoice_1001.txt",
        "as_of_date": AS_OF,
        "invoice": _invoice(),
        "final_status": "paid",
        "payment": PaymentResult(status="paid", vendor="Widgets Inc.", amount=Decimal("5000.00"), currency="USD", detail="Mock payment succeeded."),
    }
    payload.update(overrides)
    return GraphState(**payload)


def _record(state: GraphState, **overrides) -> dict:
    payload = {
        "run_id": state.run_id,
        "invoice_number": None if state.invoice is None else state.invoice.invoice_number,
        "vendor": None if state.invoice is None else state.invoice.vendor,
        "source_path": state.invoice_path,
        "final_status": state.final_status,
        "mock_payment_log": "",
        "created_at": "2026-02-01 00:00:00",
        "updated_at": "2026-02-01 00:00:00",
    }
    payload.update(overrides)
    return payload


def test_search_matches_invoice_vendor_and_filename():
    rows = [
        queue_row(_record(_state()), _state()),
        queue_row(
            _record(_state(run_id="run-2", invoice=_invoice(invoice_number="INV-1002", vendor="Fraudster LLC"), invoice_path="invoice_1002.txt", final_status="rejected")),
            _state(run_id="run-2", invoice=_invoice(invoice_number="INV-1002", vendor="Fraudster LLC"), invoice_path="invoice_1002.txt", final_status="rejected"),
        ),
    ]
    assert [row["invoice_number"] for row in filter_queue(rows, "1002", "all")] == ["INV-1002"]
    assert [row["vendor"] for row in filter_queue(rows, "fraudster", "all")] == ["Fraudster LLC"]
    assert [row["source"] for row in filter_queue(rows, "invoice_1001", "all")] == ["invoice_1001.txt"]
    assert filter_queue(rows, "missing", "all") == []


def test_filters_keep_completed_runs_available():
    paid = queue_row(_record(_state()), _state())
    rejected_state = _state(run_id="run-2", final_status="rejected", payment=PaymentResult(status="skipped", detail="Rejected."))
    held_state = _state(run_id="run-3", final_status="pending_vp_review", payment=PaymentResult(status="held", detail="Held."))
    info_state = _state(run_id="run-4", final_status="needs_info", payment=PaymentResult(status="held", detail="Needs info."))
    rows = [
        paid,
        queue_row(_record(rejected_state), rejected_state),
        queue_row(_record(held_state), held_state),
        queue_row(_record(info_state), info_state),
    ]
    assert {row["run_id"] for row in filter_queue(rows, "", "needs_attention")} == {"run-3", "run-4"}
    assert [row["run_id"] for row in filter_queue(rows, "", "paid")] == ["run-1"]
    assert [row["run_id"] for row in filter_queue(rows, "", "rejected")] == ["run-2"]
    assert len(filter_queue(rows, "", "all")) == 4


def test_selection_stays_stable_across_filters():
    assert resolve_selection("run-2", ["run-1", "run-2"], ["run-1"]) == "run-2"
    assert resolve_selection("missing", ["run-1", "run-2"], ["run-2"]) == "run-2"
    assert resolve_selection(None, [], []) is None


def test_paid_usd_summary_does_not_mix_currencies(isolated_dbs):
    _inventory, payments = isolated_dbs
    usd_invoice = _invoice()
    eur_invoice = _invoice(invoice_number="INV-1014", vendor="TechParts International", currency="EUR", total=Decimal("4750.00"))
    record_payment(usd_invoice, Decimal("5000.00"), "USD", Decimal("5000.00"), None, "Paid USD", payments)
    record_payment(eur_invoice, Decimal("4750.00"), "EUR", Decimal("5153.75"), Decimal("1.0850"), "Paid FX", payments)
    rows = [
        queue_row(_record(_state()), _state()),
        queue_row(
            _record(_state(run_id="run-fx", invoice=eur_invoice, invoice_path="invoice_1014.xml")),
            _state(run_id="run-fx", invoice=eur_invoice, invoice_path="invoice_1014.xml"),
        ),
        queue_row(
            _record(_state(run_id="run-hold", invoice=_invoice(invoice_number="INV-HOLD"), final_status="pending_vp_fx_review")),
            _state(
                run_id="run-hold",
                invoice=_invoice(invoice_number="INV-HOLD"),
                final_status="pending_vp_fx_review",
                validation=None,
            ),
        ),
        queue_row(
            _record(_state(run_id="run-info", invoice=_invoice(invoice_number="INV-INFO"), final_status="needs_info")),
            _state(run_id="run-info", invoice=_invoice(invoice_number="INV-INFO"), final_status="needs_info"),
        ),
        queue_row(
            _record(_state(run_id="run-rej", invoice=_invoice(invoice_number="INV-REJ"), final_status="rejected")),
            _state(run_id="run-rej", invoice=_invoice(invoice_number="INV-REJ"), final_status="rejected"),
        ),
    ]
    metrics = overview_metrics(rows, payments)
    assert metrics["paid_usd"] == Decimal("10153.75")
    assert metrics["awaiting_approval"] == 1
    assert metrics["rejected"] == 1
    assert metrics["awaiting_vendor_info"] == 1
    assert metrics["awaiting_approval_usd"] == Decimal("5000.00")
    assert metrics["rejected_usd"] == Decimal("5000.00")
    assert metrics["awaiting_vendor_info_usd"] == Decimal("5000.00")
    assert paid_usd_total(payments) == Decimal("10153.75")


def test_format_usd_uses_separators_and_two_decimals():
    assert format_usd(Decimal("10153.75")) == "$10,153.75"
    assert format_usd(None) == "—"


def test_latest_invoice_rows_avoids_double_counting():
    first = queue_row(_record(_state(run_id="run-old")), _state(run_id="run-old"))
    second = queue_row(_record(_state(run_id="run-new", final_status="rejected")), _state(run_id="run-new", final_status="rejected"))
    latest = latest_invoice_rows([second, first])
    assert [row["run_id"] for row in latest] == ["run-new"]


def test_pending_approval_stat_combines_high_value_and_fx_holds():
    high_value = _state(
        run_id="run-high",
        invoice=_invoice(invoice_number="INV-2004", total=Decimal("11250.00")),
        final_status="pending_vp_review",
        payment=PaymentResult(status="held", detail="Held for VP."),
    )
    fx_hold = _state(
        run_id="run-fx-hold",
        invoice=_invoice(invoice_number="INV-1014", vendor="TechParts International", currency="EUR", total=Decimal("4125.00")),
        final_status="pending_vp_fx_review",
        fx=FxQuote(
            base_currency="EUR",
            quote_currency="USD",
            rate=Decimal("1.0850"),
            as_of_date=AS_OF,
            source="local_fx_table",
            original_amount=Decimal("4125.00"),
            converted_amount=Decimal("4475.63"),
            requires_human_review=True,
        ),
        payment=PaymentResult(status="held", detail="Held for FX."),
    )
    rows = [
        queue_row(_record(high_value), high_value),
        queue_row(_record(fx_hold), fx_hold),
    ]
    metrics = overview_metrics(rows)
    assert metrics["awaiting_approval"] == 2
    assert metrics["awaiting_approval_usd"] == Decimal("15725.63")
    assert status_tone("pending_vp_review") == "attention"
    assert status_tone("pending_vp_fx_review") == "fx"
    tones = {item["status"]: item["tone"] for item in status_distribution(rows)}
    amounts = {item["status"]: item["usd_amount"] for item in status_distribution(rows)}
    assert tones["pending_vp_review"] != tones["pending_vp_fx_review"]
    assert amounts["pending_vp_review"] == Decimal("11250.00")
    assert amounts["pending_vp_fx_review"] == Decimal("4475.63")


def test_unknown_fx_is_not_treated_as_zero():
    foreign = _state(
        run_id="run-foreign",
        invoice=_invoice(invoice_number="INV-EUR", currency="EUR", total=Decimal("100.00")),
        final_status="pending_vp_fx_review",
    )
    row = queue_row(_record(foreign), foreign)
    assert row["usd_equivalent"] is None
    assert row["usd_label"] == "Unavailable"
    metrics = overview_metrics([row])
    assert metrics["awaiting_approval_usd"] == Decimal("0")
    assert metrics["awaiting_approval_unknown"] == 1
    assert metrics["awaiting_approval"] == 1


def test_upload_validation_and_safe_storage(tmp_path: Path):
    dest = tmp_path / "uploads"
    stored = store_upload("../../evil invoice?.txt", b"Vendor: Widgets Inc.\n", dest)
    assert stored.parent == dest
    assert stored.name.endswith("_evil_invoice_.txt")
    assert stored.read_bytes() == b"Vendor: Widgets Inc.\n"
    assert sanitize_filename("..\\secret.csv") == "secret.csv"

    with pytest.raises(ValueError, match="Unsupported invoice format"):
        validate_upload("notes.exe", b"abc")
    with pytest.raises(ValueError, match="empty"):
        validate_upload("invoice.txt", b"")
    with pytest.raises(ValueError, match="larger"):
        validate_upload("invoice.txt", b"x" * (2 * 1024 * 1024 + 1))


def test_csv_export_preserves_precision_and_blocks_formulas():
    state = _state(invoice=_invoice(vendor="=CMD()", total=Decimal("5000.00")))
    row = queue_row(_record(state), state)
    exported = export_queue_csv([row])
    assert "5000.00" in exported
    assert "'=CMD()" in exported
    assert csv_safe("+SUM(A1)") == "'+SUM(A1)"
    assert csv_safe("-1+2") == "'-1+2"
    assert csv_safe("@hidden") == "'@hidden"
    assert csv_safe("Widgets Inc.") == "Widgets Inc."


def test_json_and_email_exports_use_persisted_evidence():
    state = _state(
        final_status="needs_info",
        payment=PaymentResult(status="held", detail="Waiting for vendor."),
        info_request=InfoRequest(
            to="vendor billing contact",
            subject="Missing vendor name for INV-2003",
            body="Please resend the invoice with the vendor company name.",
            missing_fields=["vendor"],
        ),
        raw_text='{"vendor": ""}',
    )
    evidence = export_run_evidence(_record(state, mock_payment_log=""), state)
    assert '"final_status": "needs_info"' in evidence
    assert "Please resend the invoice" in evidence
    draft = export_email_draft(state)
    assert draft is not None
    assert "vendor billing contact" in draft
    assert "Missing fields: vendor" in draft
    assert "No email" not in draft


def test_action_helpers_for_paid_rejected_held_and_needs_info():
    paid = _state()
    rejected = _state(final_status="rejected", payment=PaymentResult(status="skipped", detail="Stock shortage."))
    held = _state(
        final_status="pending_vp_review",
        payment=PaymentResult(status="held", vendor="Widgets Inc.", amount=Decimal("11250.00"), currency="USD", detail="Held for VP."),
        invoice=_invoice(invoice_number="INV-2004", total=Decimal("11250.00")),
    )
    fx_held = _state(
        final_status="pending_vp_fx_review",
        invoice=_invoice(invoice_number="INV-1014", vendor="TechParts International", currency="EUR", total=Decimal("4750.00")),
        fx=FxQuote(
            base_currency="EUR",
            quote_currency="USD",
            rate=Decimal("1.0850"),
            as_of_date=AS_OF,
            source="local_fx_table",
            original_amount=Decimal("4750.00"),
            converted_amount=Decimal("5153.75"),
            requires_human_review=True,
        ),
        payment=PaymentResult(status="held", detail="Foreign-currency invoice held for VP and human review."),
    )
    needs_info = _state(
        final_status="needs_info",
        invoice=_invoice(invoice_number="INV-2003", vendor=None),
        info_request=InfoRequest(to="vendor billing contact", subject="Missing vendor", body="Please send vendor.", missing_fields=["vendor"]),
        payment=PaymentResult(status="held", detail="Waiting for vendor."),
    )

    assert not can_approve_or_reject(paid.final_status)
    assert not can_approve_or_reject(rejected.final_status)
    assert can_approve_or_reject(held.final_status)
    assert "11,250.00 USD" in (mock_payment_preview(held) or "")
    assert "5,153.75 USD" in (mock_payment_preview(fx_held) or "")
    assert mock_payment_preview(rejected) is None
    assert "cannot" not in decision_summary(paid).lower()
    assert "Stock shortage" in decision_summary(rejected)
    assert "vendor" in decision_summary(needs_info).lower()
    assert can_send_vendor_request(needs_info)
    assert "approval" in " ".join(skipped_stages(needs_info)).lower()


def test_recorded_vendor_send_blocks_repeat_action(isolated_dbs, tmp_path: Path, monkeypatch):
    invoice_path = tmp_path / "missing_vendor.json"
    invoice_path.write_text((DEMO / "invoice_missing_vendor.json").read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(
        "agents.request_info.invoke_structured",
        lambda *args, **kwargs: InfoRequest(
            to="vendor billing contact",
            subject="Missing vendor name for INV-2003",
            body="Please resend the invoice with the vendor company name.",
            missing_fields=["vendor"],
        ),
    )
    result = process_invoice(str(invoice_path), as_of=AS_OF)
    assert can_send_vendor_request(result)
    sent = send_vendor_info_request(result.run_id)
    assert vendor_request_recorded(sent)
    assert not can_send_vendor_request(sent)
    send_events = [event for event in sent.audit_events if "recorded as sent" in str(event.get("message", "")).lower()]
    assert len(send_events) == 1


def _run_app(monkeypatch) -> AppTest:
    monkeypatch.setattr("ui.app.require_live_key", lambda: None)
    app = AppTest.from_file(str(APP_PATH), default_timeout=10)
    app.run()
    return app


def test_dashboard_empty_state(isolated_dbs, monkeypatch):
    app = _run_app(monkeypatch)
    assert not app.exception
    titles = [str(item.value) for item in app.title] + [str(item.value) for item in app.markdown]
    assert any("Accounts Payable" in value for value in titles)
    assert any("No invoices have been processed yet" in str(item.value) for item in app.markdown)


def test_dashboard_shows_rejected_invoice_without_pay_action(isolated_dbs, monkeypatch):
    process_invoice(str(DATA / "invoice_1002.txt"), as_of=AS_OF)
    app = _run_app(monkeypatch)
    assert not app.exception
    markdown = " ".join(str(item.value) for item in app.markdown)
    captions = " ".join(str(item.value) for item in app.caption)
    assert "Rejected" in markdown
    assert "cannot be paid from the dashboard" in captions
    assert not any(getattr(button, "label", "") == "Approve and pay" for button in app.button)


def test_dashboard_held_invoice_shows_approval_actions(isolated_dbs, monkeypatch):
    def approve(state):
        state.approval_attempts += 1
        state.approval = ApprovalDecision(
            decision="approve",
            rationale="High-value invoice reviewed with extra scrutiny.",
            scrutiny_applied=True,
        )
        return state

    def accept(state):
        state.critique = CritiqueResult(verdict="accept")
        return state

    monkeypatch.setattr("graph.run_approval", approve)
    monkeypatch.setattr("graph.run_critique", accept)
    held = process_invoice(str(DEMO / "invoice_high_value.json"), as_of=AS_OF)
    save_run(held)
    app = _run_app(monkeypatch)
    assert not app.exception
    labels = [getattr(button, "label", "") for button in app.button]
    assert "Approve and pay" in labels
    assert "Reject" in labels
    info_text = " ".join(str(item.value) for item in app.info)
    assert "11250" in info_text.replace(",", "")
    paid, _mock_log = approve_held_invoice(held.run_id)
    assert paid.final_status == "paid"


def test_dashboard_reject_with_reason_does_not_crash(isolated_dbs, monkeypatch):
    def approve(state):
        state.approval_attempts += 1
        state.approval = ApprovalDecision(
            decision="approve",
            rationale="High-value invoice reviewed with extra scrutiny.",
            scrutiny_applied=True,
        )
        return state

    def accept(state):
        state.critique = CritiqueResult(verdict="accept")
        return state

    monkeypatch.setattr("graph.run_approval", approve)
    monkeypatch.setattr("graph.run_critique", accept)
    held = process_invoice(str(DEMO / "invoice_high_value.json"), as_of=AS_OF)
    save_run(held)
    app = _run_app(monkeypatch)
    reason = next(item for item in app.text_input if item.label == "Optional rejection reason")
    reason.set_value("Amount is too high for this cycle.")
    reject = next(item for item in app.button if item.label == "Reject")
    reject.click().run()
    assert not app.exception
    markdown = " ".join(str(item.value) for item in app.markdown)
    captions = " ".join(str(item.value) for item in app.caption)
    success = " ".join(str(item.value) for item in app.success)
    assert "Rejected" in markdown
    assert "cannot be paid from the dashboard" in captions
    assert "You rejected this invoice" in success


def test_dashboard_needs_info_shows_recorded_send_state(isolated_dbs, tmp_path: Path, monkeypatch):
    invoice_path = tmp_path / "missing_vendor.json"
    invoice_path.write_text((DEMO / "invoice_missing_vendor.json").read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(
        "agents.request_info.invoke_structured",
        lambda *args, **kwargs: InfoRequest(
            to="vendor billing contact",
            subject="Missing vendor name for INV-2003",
            body="Please resend the invoice with the vendor company name.",
            missing_fields=["vendor"],
        ),
    )
    result = process_invoice(str(invoice_path), as_of=AS_OF)
    send_vendor_info_request(result.run_id)
    app = _run_app(monkeypatch)
    assert not app.exception
    success = " ".join(str(item.value) for item in app.success)
    assert "No email left this machine" in success
    assert not any(getattr(button, "label", "") == "Record simulated send" for button in app.button)
