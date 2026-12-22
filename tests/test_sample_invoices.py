from __future__ import annotations

from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data" / "invoices"


def test_all_sample_files_are_present():
    files = sorted(path for path in DATA.iterdir() if path.is_file())
    assert len(files) == 20
