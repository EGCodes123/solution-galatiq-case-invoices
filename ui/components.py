"""Reusable HTML renderers for the accounts payable dashboard."""

from __future__ import annotations

import html
import math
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


def _polar(cx: float, cy: float, radius: float, angle_deg: float) -> tuple[float, float]:
    radians = math.radians(angle_deg - 90)
    return cx + radius * math.cos(radians), cy + radius * math.sin(radians)


def _donut_slice(start_deg: float, end_deg: float, inner: float, outer: float) -> str:
    sweep = max(0.0, end_deg - start_deg)
    if sweep >= 359.99:
        return (
            f'<circle cx="60" cy="60" r="{(inner + outer) / 2:.3f}" fill="none" '
            f'stroke-width="{outer - inner:.3f}"></circle>'
        )
    large = 1 if sweep > 180 else 0
    x1, y1 = _polar(60, 60, outer, start_deg)
    x2, y2 = _polar(60, 60, outer, end_deg)
    x3, y3 = _polar(60, 60, inner, end_deg)
    x4, y4 = _polar(60, 60, inner, start_deg)
    return (
        f"M {x1:.3f} {y1:.3f} "
        f"A {outer:.3f} {outer:.3f} 0 {large} 1 {x2:.3f} {y2:.3f} "
        f"L {x3:.3f} {y3:.3f} "
        f"A {inner:.3f} {inner:.3f} 0 {large} 0 {x4:.3f} {y4:.3f} Z"
    )


def _donut_tooltip(item: dict[str, Any]) -> str:
    count = int(item.get("count") or 0)
    count_label = "1 invoice" if count == 1 else f"{count} invoices"
    amount = format_usd(item.get("usd_amount"))
    unknown = int(item.get("usd_unknown") or 0)
    if unknown:
        noun = "invoice" if unknown == 1 else "invoices"
        amount = f"{amount} · {unknown} {noun} missing a USD equivalent"
    return f"{item.get('label') or 'Status'}: {amount} · {count_label}"


def status_donut(items: list[dict[str, Any]]) -> str:
    if not items:
        return (
            '<div class="donut-card">'
            '<div class="donut-title">Status mix</div>'
            '<div class="donut-empty">No invoices yet</div>'
            "</div>"
        )
    inner = 36.0
    outer = 52.0
    slices = []
    tooltips = []
    legend = []
    total = sum(item["count"] for item in items)
    angle = 0.0
    for item in items:
        share = 0 if total == 0 else item["count"] / total
        sweep = share * 360
        color = DONUT_COLORS.get(item["tone"], "#64748B")
        overlap = 0.0 if sweep >= 359.99 else 0.45
        path = _donut_slice(angle, angle + sweep + overlap, inner, outer)
        status = html.escape(str(item.get("status") or "unknown"))
        tooltip = html.escape(_donut_tooltip(item))
        slice_attrs = f' class="donut-slice" data-status="{status}" title="{tooltip}"'
        if path.startswith("<circle"):
            slices.append(path.replace("<circle", f"<circle{slice_attrs}").replace("></circle>", f' stroke="{color}"></circle>'))
        else:
            slices.append(f'<path d="{path}" fill="{color}"{slice_attrs}></path>')
        tooltips.append(f'<div class="donut-tooltip" data-status="{status}" role="tooltip">{tooltip}</div>')
        angle += sweep
        percent = share * 100
        legend.append(
            f'<div class="donut-legend-item" title="{tooltip}"><span class="dist-dot" style="background:{color}"></span>'
            f'<span class="donut-legend-label">{html.escape(item["label"])}</span>'
            f'<strong>{percent:.0f}%</strong></div>'
        )
    return (
        '<div class="donut-card">'
        '<div class="donut-title">Status mix</div>'
        '<div class="donut-body">'
        '<div class="donut-chart-wrap">'
        f'<svg class="donut-chart" viewBox="0 0 120 120" role="img" aria-label="Invoice status percentages">'
        f'{"".join(slices)}'
        f'<text x="60" y="56" text-anchor="middle" class="donut-total">{total}</text>'
        '<text x="60" y="72" text-anchor="middle" class="donut-caption">invoices</text>'
        "</svg>"
        f'{"".join(tooltips)}'
        "</div>"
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
