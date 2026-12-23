"""Качване, архив, партиди и начални данни."""
import io
import json
import os
import sqlite3
import time
import zipfile
from datetime import date

import factory as f
import pytest

from bills import ingest, insights, ui
from bills import months as mm
from bills.store import Store

D = date
POWER = f.electrohold("0400000001", D(2026, 11, 4), D(2026, 12, 3), issued=D(2026, 12, 10), due=D(2026, 12, 29))
POWER_2 = f.electrohold("0400000002", D(2026, 11, 7), D(2026, 12, 7), issued=D(2026, 12, 15), due=D(2026, 12, 29),
                        client="300000000002", address=f.NAMELESS)
WATER_2 = f.voda("0100000001", D(2026, 10, 5), D(2026, 11, 25), 2, issued=D(2026, 12, 18), due=D(2027, 1, 17),
                 account="2000000002", address=f.OVCHA)


def accounts(store):
    return {a["account"]: a["property"] for a in store.accounts()}


def test_duplicates_are_skipped(store, load, tmp_path):
    (first, same_file, same_number) = load(POWER, POWER, POWER + "\nкопие")
    assert [r.status for r in (first, same_file, same_number)] == ["new", "duplicate", "duplicate"]
    assert len(store.documents()) == 1
    assert (tmp_path / "invoices/electrohold/2026/2026-12-03_0400000001.pdf").is_file()


def test_flat_is_recognised_by_address(store, load):
    load(POWER, POWER_2)
    assert accounts(store) == {"300000000001": "lyulin", "300000000002": None}  # на втория не пише квартал
    load(WATER_2)  # водата дава и квартала, и улицата
    assert accounts(store)["300000000002"] == "ovcha_kupel"


def test_unknown_flat_is_chosen_once(store, load):
    load(POWER_2)
    store.assign_account("electrohold", "300000000002", store.add_property("Младост"))
    assert store.documents()[0]["property"] == store.add_property("младост")  # не прави втори със същото име
    assert list(store.properties().values()) == ["Люлин", "Овча купел", "Младост", "Общи"]


def test_zip_and_bad_files(store, load):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("Ток/a.pdf", POWER)
        z.writestr("бележки.txt", "не е фактура")
    files = ingest.unpack([("всички.zip", buffer.getvalue()), ("развален.zip", b"xx"), ("b.pdf", b"y")])
    assert [name for name, _ in files] == ["a.pdf", "развален.zip", "b.pdf"]


def test_inbox(store, load, tmp_path):
    inbox = tmp_path / "inbox"
    (inbox / "нови").mkdir(parents=True)
    old = time.time() - 60
    for name, text in (("нови/a.pdf", POWER), ("b.pdf", POWER), ("c.pdf", "нещо друго " * 40)):
        (inbox / name).write_text(text)
        os.utime(inbox / name, (old, old))
    (inbox / "още-се-копира.pdf").write_text(WATER_2)
    results = ingest.ingest_inbox(store, inbox=inbox, archive=tmp_path / "invoices")
    assert sorted(r.status for r in results) == ["duplicate", "error", "new"]
    left = sorted(p.relative_to(inbox).as_posix() for p in inbox.rglob("*") if p.is_file())
    assert left == ["duplicates/a.pdf", "failed/c.pdf", "още-се-копира.pdf"]
    assert not ingest.inbox_files(inbox)


def test_rescan_keeps_choices(store, load, tmp_path):
    load(POWER, POWER_2)
    store.assign_account("electrohold", "300000000002", "ovcha_kupel")
    store.set_paid(store.find_document("electrohold", "0400000001")["id"], True)
    ingest.rescan_archive(store, archive=tmp_path / "invoices")
    assert len(store.documents()) == 2 and accounts(store)["300000000002"] == "ovcha_kupel"
    assert store.find_document("electrohold", "0400000001")["paid"] == 1


def test_removed_invoice_goes_to_trash(store, load, tmp_path):
    load(POWER)
    ingest.remove(store, store.documents()[0], archive=tmp_path / "invoices", trash=tmp_path / "trash")
    assert not store.documents() and (tmp_path / "trash/2026-12-03_0400000001.pdf").is_file()
    assert load(POWER)[0].status == "new"  # може да се качи пак


def test_seed_is_loaded_once(store, tmp_path):
    seed = tmp_path / "seed.json"
    seed.write_text(json.dumps({
        "recurring": [{"service": "phone", "amount": 10.0, "per": "month", "valid_from": "2026-01"}],
        "taxes": [{"label": "Жилище", "property": "Люлин", "amounts": {"2026": 40.0}}]}), encoding="utf-8")
    assert store.load_seed(seed) and store.recurring()[0]["property"] == "common"
    assert store.taxes()[0]["amounts"] == {2026: 40.0}
    store.delete_tariff(store.recurring()[0]["id"])
    assert not store.load_seed(seed) and store.recurring() == []


def test_new_price_keeps_the_old_one_and_same_month_replaces_it(store):
    store.set_tariff("internet", "lyulin", 60.0, "year", "2026-01", 100)
    store.set_tariff("internet", "lyulin", 84.0, "year", "2027-01", 200)
    store.set_tariff("internet", "lyulin", 66.0, "year", "2026-01", 100)  # поправка
    assert [(r["amount"], r["speed_mbps"], r["valid_from"]) for r in store.recurring()] == [
        (66.0, 100, "2026-01"), (84.0, 200, "2027-01")]
    (cost,) = insights.fixed_costs(store.recurring(), [], "2026-12")
    assert (cost.name, cost.monthly, cost.yearly) == ("Интернет 100 Mbps", 5.5, 66.0)
    assert cost.upcoming["amount"] == 84.0
    (cost,) = insights.fixed_costs(store.recurring(), [], "2027-01")
    assert (cost.name, cost.yearly, cost.upcoming) == ("Интернет 200 Mbps", 84.0, None)


def test_database_from_the_previous_version_is_upgraded(tmp_path):
    path = tmp_path / "bills.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE recurring (id INTEGER PRIMARY KEY, service TEXT, property TEXT, amount REAL, per TEXT, "
                   "speed_mbps REAL, valid_from TEXT)")
        db.execute("INSERT INTO recurring VALUES (1, 'phone', 'common', 10, 'month', NULL, '2026-01')")
    store = Store(path)
    assert store.recurring()[0]["backfill"] == 1  # старите цени продължават да важат и назад
    store.set_tariff("phone", "common", 11.0, "month", "2026-01")
    store.set_tariff("other", "common", 5.0, "month", "2026-11")
    assert [(r["service"], r["amount"], r["backfill"]) for r in store.recurring()] == [("other", 5.0, 0), ("phone", 11.0, 1)]


def test_fixed_costs_per_month_and_per_year():
    taxes = [{"label": "Жилище", "property": "lyulin", "amounts": {2026: 48.0}}]
    phone = [{"service": "phone", "property": "common", "amount": 10.0, "per": "month", "speed_mbps": None,
              "valid_from": "2026-01"}]
    assert [(c.name, c.monthly, c.yearly, c.since) for c in insights.fixed_costs(phone, taxes, "2027-02")] == [
        ("Телефон", 10.0, 120.0, "2026-01"), ("Жилище", 4.0, 48.0, "2026")]  # 2027 още не е въведена


@pytest.mark.parametrize("text, amount", [
    ("12,50", 12.5), ("12.5", 12.5), ("1 234,50 €", 1234.5), ("1.234,50", 1234.5), ("0", 0.0),
    ("", None), ("много", None), ("-5", None), ("1,2,3", None)])
def test_amount_with_comma_or_dot(text, amount):
    assert ui.parse_amount(text) == amount


def test_overrides_and_taxes_round_trip(store):
    december, january = ("phone", "common", "2026-12"), ("phone", "common", "2027-01")
    store.set_overrides({december: 15.3, january: 9.0})
    store.set_overrides({december: 16.0, january: None})
    assert store.overrides() == {december: 16.0}
    store.replace_taxes([{"label": "Кола", "property": "common", "amounts": {2026: 19.0, 2027: None}}])
    assert store.taxes()[0]["amounts"] == {2026: 19.0}


def test_backup_once_a_day(store, tmp_path):
    folder = tmp_path / "backups"
    folder.mkdir()
    for day in range(1, 21):
        (folder / f"bills-2026-01-{day:02d}.db").touch()
    assert store.backup(folder).is_file() and store.backup(folder) is None
    assert len(list(folder.iterdir())) == 14


@pytest.mark.parametrize("months, text", [
    (["2024-08"], "август 2024"),
    (["2024-08", "2025-01", "2025-02"], "август 2024, януари 2025 – февруари 2025"),
    ([], ""),
])
def test_month_ranges(months, text):
    assert mm.ranges(months) == text
