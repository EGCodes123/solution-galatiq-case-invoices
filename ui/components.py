"""Reusable HTML renderers for the accounts payable dashboard."""

from __future__ import annotations

import html
from typing import Any

from ui.helpers import format_usd, status_label, status_tone


def kpi_card(label: str, amount: Any, count: int, unknown: int, tone: str, icon: str) -> str:
    unknown_note = ""
    if unknown:
        noun = "invoice" if unknown == 1 else "invoices"
        unknown_note = f'<div class="kpi-unknown">{unknown} {noun} missing a USD equivalent</div>'
    count_label = "1 invoice" if count == 1 else f"{count} invoices"
    return (
        f'<div class="kpi-card kpi-{html.escape(tone)}">'
        f'<div class="kpi-top"><span class="kpi-icon">{html.escape(icon)}</span>'
        f'<span class="kpi-label">{html.escape(label)}</span></div>'
        f'<div class="kpi-amount">{html.escape(format_usd(amount))}</div>'
        f'<div class="kpi-meta">{html.escape(count_label)}</div>'
        f"{unknown_note}</div>"
    )


def kpi_grid(cards: list[str]) -> str:
    return f'<div class="kpi-grid">{"".join(cards)}</div>'


DONUT_COLORS = {
    "paid": "#15803D",
    "attention": "#D97706",
    "fx": "#7C3AED",
    "rejected": "#DC2626",
    "info": "#2563EB",
    "held": "#64748B",
}


def status_donut(items: list[dict[str, Any]]) -> str:
    if not items:
        return (
            '<div class="donut-card">'
            '<div class="donut-title">Status mix</div>'
            '<div class="donut-empty">No invoices yet</div>'
            "</div>"
        )
    radius = 44
    circumference = 2 * 3.141592653589793 * radius
    offset = 0.0
    rings = [
        f'<circle cx="60" cy="60" r="{radius}" fill="none" stroke="#E2E8F0" stroke-width="16"></circle>'
    ]
    legend = []
    total = sum(item["count"] for item in items)
    for item in items:
        share = 0 if total == 0 else item["count"] / total
        length = circumference * share
        color = DONUT_COLORS.get(item["tone"], "#64748B")
        rings.append(
            f'<circle cx="60" cy="60" r="{radius}" fill="none" stroke="{color}" stroke-width="16" '
            f'stroke-dasharray="{length:.3f} {circumference - length:.3f}" '
            f'stroke-dashoffset="{-offset:.3f}" transform="rotate(-90 60 60)"></circle>'
        )
        offset += length
        percent = share * 100
        legend.append(
            f'<div class="donut-legend-item"><span class="dist-dot" style="background:{color}"></span>'
            f'<span class="donut-legend-label">{html.escape(item["label"])}</span>'
            f'<strong>{percent:.0f}%</strong></div>'
        )
    return (
        '<div class="donut-card">'
        '<div class="donut-title">Status mix</div>'
        '<div class="donut-body">'
        f'<svg class="donut-chart" viewBox="0 0 120 120" role="img" aria-label="Invoice status percentages">'
        f'{"".join(rings)}'
        f'<text x="60" y="56" text-anchor="middle" class="donut-total">{total}</text>'
        '<text x="60" y="72" text-anchor="middle" class="donut-caption">invoices</text>'
        "</svg>"
        f'<div class="donut-legend">{"".join(legend)}</div>'
        "</div></div>"
    )


def status_badge(status: str | None) -> str:
    return (
        f'<span class="status-badge status-{html.escape(status_tone(status))}">'
        f"{html.escape(status_label(status))}</span>"
    )


def queue_table(rows: list[dict[str, Any]]) -> str:
    body = []
    for row in rows:
        body.append(
            "<tr>"
            f"<td>{html.escape(str(row.get('invoice_number') or '—'))}</td>"
            f"<td>{html.escape(str(row.get('vendor') or '—'))}</td>"
            f"<td class=\"num\">{html.escape(row.get('amount_label') or '—')}</td>"
            f"<td class=\"num\">{html.escape(row.get('usd_label') or 'Unavailable')}</td>"
            f"<td>{html.escape(str(row.get('due_date_label') or '—'))}</td>"
            f"<td>{status_badge(row.get('status'))}</td>"
            f"<td class=\"issue\">{html.escape(str(row.get('issue') or '—'))}</td>"
            "</tr>"
        )
    return (
        '<div class="table-card"><table class="queue-table">'
        "<thead><tr>"
        "<th>Invoice</th><th>Vendor</th><th class=\"num\">Original amount</th>"
        "<th class=\"num\">USD equivalent</th><th>Due date</th><th>Status</th><th>Primary issue</th>"
        "</tr></thead>"
        f"<tbody>{''.join(body)}</tbody></table></div>"
    )


def timeline(items: list[dict[str, str]]) -> str:
    steps = []
    for item in items:
        result = html.escape(item["result"])
        steps.append(
            f'<div class="timeline-step timeline-{result}">'
            f'<div class="timeline-dot"></div>'
            f'<div class="timeline-label">{html.escape(item["label"])}</div>'
            f'<div class="timeline-result">{result}</div>'
            "</div>"
        )
    return f'<div class="timeline">{"".join(steps)}</div>'
