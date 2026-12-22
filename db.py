"""SQLite setup, inventory queries, payment ledger, and persisted runs."""

from __future__ import annotations

import hashlib
import sqlite3
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

if __name__ == "__main__":
    root = Path(__file__).resolve().parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from bootstrap import ensure_runtime

    ensure_runtime()

import config
from models.models import GraphState, Invoice, PaymentResult

INVENTORY_SEED = (
    ("WidgetA", 15),
    ("WidgetB", 10),
    ("GadgetX", 5),
    ("FakeItem", 0),
)

# Documented local rate, not a live market quote.
FX_SEED = (("EUR", "USD", "1.0850", "2026-02-01", "local_fx_table"),)


def inventory_db(path: Path | None = None) -> Path:
    return path or config.INVENTORY_DB


def payments_db(path: Path | None = None) -> Path:
    return path or config.PAYMENTS_DB


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def init_inventory(path: Path | None = None, reset: bool = False) -> Path:
    db_path = inventory_db(path)
    if reset and db_path.exists():
        db_path.unlink()
    conn = connect(db_path)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS inventory (item TEXT PRIMARY KEY, stock INTEGER NOT NULL)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS fx_rates (
                base_currency TEXT NOT NULL,
                quote_currency TEXT NOT NULL,
                rate TEXT NOT NULL,
                as_of_date TEXT NOT NULL,
                source TEXT NOT NULL,
                PRIMARY KEY (base_currency, quote_currency, as_of_date)
            )
            """
        )
        existing = conn.execute("SELECT COUNT(*) AS n FROM inventory").fetchone()["n"]
        if existing == 0:
            conn.executemany("INSERT INTO inventory (item, stock) VALUES (?, ?)", INVENTORY_SEED)
        fx_count = conn.execute("SELECT COUNT(*) AS n FROM fx_rates").fetchone()["n"]
        if fx_count == 0:
            conn.executemany(
                """
                INSERT INTO fx_rates (base_currency, quote_currency, rate, as_of_date, source)
                VALUES (?, ?, ?, ?, ?)
                """,
                FX_SEED,
            )
        conn.commit()
    finally:
        conn.close()
    return db_path


def reset_scenario() -> tuple[Path, Path]:
    """Restore seed inventory and clear payment history for a fresh demo."""
    inventory = init_inventory(reset=True)
    payments = init_payments(reset=True)
    return inventory, payments


def init_payments(path: Path | None = None, reset: bool = False) -> Path:
    db_path = payments_db(path)
    if reset and db_path.exists():
        db_path.unlink()
    conn = connect(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                invoice_number TEXT NOT NULL,
                vendor TEXT NOT NULL,
                revision TEXT,
                content_hash TEXT NOT NULL,
                amount TEXT NOT NULL,
                currency TEXT NOT NULL,
                usd_amount TEXT,
                fx_rate TEXT,
                status TEXT NOT NULL,
                detail TEXT,
                paid_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS invoice_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                invoice_number TEXT,
                vendor TEXT,
                revision TEXT,
                content_hash TEXT,
                source_path TEXT,
                final_status TEXT,
                detail TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS pipeline_runs (
                run_id TEXT PRIMARY KEY,
                invoice_number TEXT,
                vendor TEXT,
                source_path TEXT,
                final_status TEXT,
                mock_payment_log TEXT,
                state_json TEXT NOT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.commit()
    finally:
        conn.close()
    return db_path


def get_stock(item: str, path: Path | None = None) -> int | None:
    conn = connect(inventory_db(path))
    try:
        row = conn.execute("SELECT stock FROM inventory WHERE item = ?", (item,)).fetchone()
        return None if row is None else int(row["stock"])
    finally:
        conn.close()


def get_all_stock(path: Path | None = None) -> dict[str, int]:
    conn = connect(inventory_db(path))
    try:
        rows = conn.execute("SELECT item, stock FROM inventory").fetchall()
        return {row["item"]: int(row["stock"]) for row in rows}
    finally:
        conn.close()


def decrement_stock(quantities: dict[str, Decimal], path: Path | None = None) -> None:
    conn = connect(inventory_db(path))
    try:
        for item, qty in quantities.items():
            conn.execute(
                "UPDATE inventory SET stock = stock - ? WHERE item = ?",
                (int(qty), item),
            )
        conn.commit()
    finally:
        conn.close()


def lookup_fx_rate(
    base: str,
    quote: str,
    as_of: date,
    path: Path | None = None,
) -> dict[str, str] | None:
    if base.upper() == quote.upper():
        return {
            "base_currency": base.upper(),
            "quote_currency": quote.upper(),
            "rate": "1",
            "as_of_date": as_of.isoformat(),
            "source": "identity",
        }
    conn = connect(inventory_db(path))
    try:
        row = conn.execute(
            """
            SELECT base_currency, quote_currency, rate, as_of_date, source
            FROM fx_rates
            WHERE base_currency = ? AND quote_currency = ? AND as_of_date <= ?
            ORDER BY as_of_date DESC
            LIMIT 1
            """,
            (base.upper(), quote.upper(), as_of.isoformat()),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def content_hash(invoice: Invoice) -> str:
    payload = invoice.model_dump_json(exclude={"source_path", "source_format", "warnings"})
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def find_payment(invoice_number: str, vendor: str, path: Path | None = None) -> dict | None:
    init_payments(path)
    conn = connect(payments_db(path))
    try:
        row = conn.execute(
            """
            SELECT * FROM payments
            WHERE invoice_number = ? AND lower(vendor) = lower(?) AND status = 'paid'
            ORDER BY id DESC LIMIT 1
            """,
            (invoice_number, vendor),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def record_run(
    invoice: Invoice | None,
    source_path: str,
    final_status: str,
    detail: str,
    path: Path | None = None,
) -> None:
    init_payments(path)
    conn = connect(payments_db(path))
    try:
        conn.execute(
            """
            INSERT INTO invoice_runs (
                invoice_number, vendor, revision, content_hash, source_path, final_status, detail
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                None if invoice is None else invoice.invoice_number,
                None if invoice is None else invoice.vendor,
                None if invoice is None else invoice.revision,
                None if invoice is None else content_hash(invoice),
                source_path,
                final_status,
                detail,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def record_payment(
    invoice: Invoice,
    amount: Decimal,
    currency: str,
    usd_amount: Decimal | None,
    fx_rate: Decimal | None,
    detail: str,
    path: Path | None = None,
) -> None:
    init_payments(path)
    conn = connect(payments_db(path))
    try:
        conn.execute(
            """
            INSERT INTO payments (
                invoice_number, vendor, revision, content_hash, amount, currency,
                usd_amount, fx_rate, status, detail
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'paid', ?)
            """,
            (
                invoice.invoice_number,
                invoice.vendor,
                invoice.revision,
                content_hash(invoice),
                str(amount),
                currency,
                None if usd_amount is None else str(usd_amount),
                None if fx_rate is None else str(fx_rate),
                detail,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def evaluate_duplicate(invoice: Invoice, path: Path | None = None) -> PaymentResult | None:
    if not invoice.invoice_number or not invoice.vendor:
        return None
    existing = find_payment(invoice.invoice_number, invoice.vendor, path)
    if existing is None:
        return None
    incoming_rev = invoice.revision or ""
    paid_rev = existing.get("revision") or ""
    if existing.get("content_hash") == content_hash(invoice):
        return PaymentResult(
            status="duplicate",
            vendor=invoice.vendor,
            amount=invoice.total,
            currency=invoice.currency,
            detail="Exact invoice content was already paid.",
        )
    if incoming_rev and incoming_rev != paid_rev:
        return PaymentResult(
            status="held",
            vendor=invoice.vendor,
            amount=invoice.total,
            currency=invoice.currency,
            detail="A revision arrived after the original invoice was paid; held for review.",
        )
    return PaymentResult(
        status="duplicate",
        vendor=invoice.vendor,
        amount=invoice.total,
        currency=invoice.currency,
        detail="Invoice number and vendor were already paid.",
    )


def save_run(state: GraphState, mock_payment_log: str = "", path: Path | None = None) -> None:
    init_payments(path)
    invoice = state.invoice
    conn = connect(payments_db(path))
    try:
        conn.execute(
            """
            INSERT INTO pipeline_runs (
                run_id, invoice_number, vendor, source_path, final_status,
                mock_payment_log, state_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(run_id) DO UPDATE SET
                invoice_number = excluded.invoice_number,
                vendor = excluded.vendor,
                source_path = excluded.source_path,
                final_status = excluded.final_status,
                mock_payment_log = excluded.mock_payment_log,
                state_json = excluded.state_json,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                state.run_id,
                None if invoice is None else invoice.invoice_number,
                None if invoice is None else invoice.vendor,
                state.invoice_path,
                state.final_status,
                mock_payment_log,
                state.model_dump_json(),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def load_run(run_id: str, path: Path | None = None) -> GraphState | None:
    init_payments(path)
    conn = connect(payments_db(path))
    try:
        row = conn.execute(
            "SELECT state_json FROM pipeline_runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    return GraphState.model_validate_json(row["state_json"])


def list_runs(path: Path | None = None) -> list[dict]:
    init_payments(path)
    conn = connect(payments_db(path))
    try:
        rows = conn.execute(
            """
            SELECT run_id, invoice_number, vendor, source_path, final_status,
                   mock_payment_log, created_at, updated_at
            FROM pipeline_runs
            ORDER BY updated_at DESC, created_at DESC
            """
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def load_run_record(run_id: str, path: Path | None = None) -> dict | None:
    init_payments(path)
    conn = connect(payments_db(path))
    try:
        row = conn.execute(
            """
            SELECT run_id, invoice_number, vendor, source_path, final_status,
                   mock_payment_log, state_json, created_at, updated_at
            FROM pipeline_runs
            WHERE run_id = ?
            """,
            (run_id,),
        ).fetchone()
        return None if row is None else dict(row)
    finally:
        conn.close()


def main() -> int:
    inventory = init_inventory()
    payments = init_payments()
    print(f"Initialized {inventory}")
    print(f"Initialized {payments}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
