from __future__ import annotations

from pathlib import Path

import pytest

from db import init_inventory, init_payments


@pytest.fixture()
def isolated_dbs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    inventory = tmp_path / "inventory.db"
    payments = tmp_path / "payments.db"
    monkeypatch.setattr("config.INVENTORY_DB", inventory)
    monkeypatch.setattr("config.PAYMENTS_DB", payments)
    init_inventory(inventory, reset=True)
    init_payments(payments, reset=True)
    return inventory, payments
