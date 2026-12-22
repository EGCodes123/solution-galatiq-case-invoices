"""Mock banking API provided by the assignment."""

from __future__ import annotations

from decimal import Decimal


def mock_payment(vendor: str, amount: float | Decimal) -> dict[str, str]:
    """Provided mock payment API."""
    print(f"Paid {amount} to {vendor}")
    return {"status": "success"}
