"""Local FX quotes from the SQLite rate table."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from db import lookup_fx_rate as lookup_local_fx_rate


def resolve_fx_quote(
    base: str,
    quote: str,
    as_of: date,
    inventory_path: Path | None = None,
) -> dict[str, str] | None:
    if base.upper() == quote.upper():
        return {
            "base_currency": base.upper(),
            "quote_currency": quote.upper(),
            "rate": "1",
            "as_of_date": as_of.isoformat(),
            "source": "identity",
        }
    return lookup_local_fx_rate(base, quote, as_of, inventory_path)


def convert_amount(amount: Decimal, rate: Decimal) -> Decimal:
    return (amount * rate).quantize(Decimal("0.01"))
