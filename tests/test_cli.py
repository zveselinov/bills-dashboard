"""Командите за терминал и cron."""
import sys
from datetime import date

import factory as f
import pandas as pd
import pytest

from bills import __main__ as cli
from bills import library
from bills.config import INVOICES_DIR
from bills.store import Store


@pytest.fixture
def run(as_text, home, monkeypatch, capsys):
    def _run(*args):
        monkeypatch.setattr(sys, "argv", ["bills", *map(str, args)])
        code = cli.main()
        return code, capsys.readouterr().out
    return _run


def test_scan_status_export_rescan(run, tmp_path):
    start, end = date(2026, 11, 1), date(2026, 11, 30)
    (tmp_path / "ток.pdf").write_text(f.electrohold("0400000001", start, end, issued=end, due=date(2099, 1, 1)))
    code, out = run("import", tmp_path)
    assert code == 0 and "НОВА" in out and (INVOICES_DIR / "Ток/2026/2026-11-30_0400000001.pdf").is_file()
    code, out = run("scan")
    assert code == 0 and "1 PDF-а, 1 фактури" in out

    db = Store()
    db.save_contract("phone", "common", "Yettel", date(2025, 2, 11), date(2099, 2, 11))
    db.set_overrides({("phone", "common", "2026-12"): 15.3})
    code, out = run("status")
    assert code == 0 and "ноември 2026" in out and "ДОГОВОР: Телефон, Yettel, до 11.02.2099" in out

    code, out = run("export", tmp_path / "всичко.xlsx")
    sheets = pd.read_excel(tmp_path / "всичко.xlsx", sheet_name=None)
    assert sheets["Телефон"].to_dict("records")[0]["Платено, €"] == 15.3 and len(sheets["Договори"]) == 1
    assert run("rescan")[0] == 0


def test_folder_without_rights_stops_the_import(run, monkeypatch):
    monkeypatch.setattr(library, "problem", lambda *_: "Permission denied")
    assert run("scan")[0] == 1
