from datetime import date
from pathlib import Path

from db import get_all_stock, list_runs, reset_scenario
from graph import process_invoice

DATA = Path(__file__).resolve().parents[1] / "data" / "invoices"


def test_reset_scenario_restores_stock_and_clears_runs(isolated_dbs):
    process_invoice(str(DATA / "invoice_1002.txt"), as_of=date(2026, 2, 1))
    assert list_runs()
    reset_scenario()
    assert list_runs() == []
    assert get_all_stock() == {"WidgetA": 15, "WidgetB": 10, "GadgetX": 5, "FakeItem": 0}
