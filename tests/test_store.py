"""Качване, архив, партиди и начални данни."""
import io
import json
import os
import re
import sqlite3
import zipfile
from datetime import date

import factory as f
import pandas as pd
import pytest

from bills import forms, ingest, insights, ledger, ui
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


def test_duplicates_are_skipped(store, load, folder):
    (first, same_file, same_number) = load(POWER, POWER, POWER + "\nкопие")
    assert [r.status for r in (first, same_file, same_number)] == ["new", "duplicate", "duplicate"]
    assert len(store.documents()) == 1
    assert (folder / "Ток/2026/2026-12-03_0400000001.pdf").is_file()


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


def test_cost_that_starts_later_is_not_paid_yet(store):
    """Нов разход от март: дотогава „на месец“ и „на година“ са без него, а се вижда откога идва."""
    store.set_tariff("other", "lyulin", 5.0, "month", "2027-03")
    (cost,) = insights.fixed_costs(store.recurring(), [], "2026-12")
    assert (cost.monthly, cost.yearly, cost.upcoming["valid_from"]) == (0.0, 0.0, "2027-03")
    (cost,) = insights.fixed_costs(store.recurring(), [], "2027-03")
    assert (cost.monthly, cost.upcoming) == (5.0, None)
    store.set_tariff("entrance", "lyulin", 3.0, "month", "2027-03", backfill=True)  # „плащах толкова и преди това“
    assert [c.monthly for c in insights.fixed_costs(store.recurring(), [], "2026-12")] == [3.0, 0.0]


NET = ("internet", "ovcha_kupel")


@pytest.fixture
def next_contract_only(store):
    """Два договора поред, а цената е въведена само за втория: от януари 2027, „не и преди това“."""
    store.save_contract(*NET, "Нет", date(2026, 9, 1), date(2026, 12, 14))
    store.save_contract(*NET, "Нет", date(2026, 12, 15), date(2027, 5, 14))
    store.set_tariff(*NET, 5.0, "month", "2027-01", 50)

    def cost(month: str, *typed: str, amount=5.0) -> insights.FixedCost:
        overrides = {(*NET, m): amount for m in typed}
        (out,) = insights.fixed_costs(store.recurring(), [], month, store.contracts(), None, overrides)
        return out
    return cost


@pytest.mark.parametrize("month, typed, amount, shown", [
    ("2026-12", ("2026-10", "2026-11", "2026-12"), 5.0, (5.0, 60.0, "2026-10", None)),  # платено е, значи го има
    ("2026-12", ("2026-10", "2026-11"), 5.0, (5.0, 60.0, "2026-10", None)),             # за декември още не е въведено
    ("2026-12", ("2026-12",), 4.0, (4.0, 48.0, "2026-12", 5.0)),                        # от януари е друга цена
    ("2026-12", (), 5.0, (5.0, 60.0, "2026-09", None)),                                 # договорът вече тече
    ("2026-12", ("2026-10",), 4.0, (5.0, 60.0, "2026-09", None)),                       # отпреди два месеца е старо
    ("2026-08", (), 5.0, (0.0, 0.0, "2027-01", 5.0)),                                   # още не е започнал
    ("2027-01", ("2026-12",), 4.0, (5.0, 60.0, "2027-01", None))])                      # вече има цена
def test_running_contract_costs_something_before_its_price_starts(next_contract_only, month, typed, amount, shown):
    """Горе на „Интернет“ беше само единият апартамент, а другият също си плаща."""
    c = next_contract_only(month, *typed, amount=amount)
    assert (c.monthly, c.yearly, c.since, c.upcoming and c.upcoming["amount"]) == shown
    assert c.contract["operator"] == "Нет"


def test_ended_contract_costs_nothing_until_the_next_price(store):
    store.save_contract(*NET, "Нет", date(2026, 1, 1), date(2026, 10, 31))
    store.set_tariff(*NET, 5.0, "month", "2027-03")
    (cost,) = insights.fixed_costs(store.recurring(), [], "2026-12", store.contracts())
    assert (cost.monthly, cost.since, cost.upcoming["valid_from"]) == (0.0, "2027-03", "2027-03")
    (cost,) = insights.fixed_costs(store.recurring(), [], "2026-10", store.contracts())
    assert (cost.monthly, cost.since) == (5.0, "2026-01")  # дотогава е бил в сила


def test_cost_known_only_from_what_was_paid(store):
    """Без цена и без договор, само въведени месеци: брои се, докато се плаща."""
    typed = {(*NET, "2026-11"): 7.0, (*NET, "2026-12"): 8.0}
    (cost,) = insights.fixed_costs([], [], "2026-12", overrides=typed)
    assert (cost.name, cost.monthly, cost.yearly, cost.since, cost.tariff) == ("Интернет", 8.0, 96.0, "2026-11", None)
    assert insights.fixed_costs([], [], "2027-02", overrides=typed) == []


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
    taxes = [{"label": "Жилище", "property": "lyulin", "amounts": {2026: 48.0}},
             {"label": "Гараж", "property": "common", "amounts": {2026: 6.0}},
             {"label": "Кола", "property": "common", "amounts": {2025: 5.0, 2027: 6.0}}]
    phone = [{"service": "phone", "property": "common", "amount": 10.0, "per": "month", "speed_mbps": None,
              "valid_from": "2026-01"}]
    assert [(c.name, c.monthly, c.yearly, c.since) for c in insights.fixed_costs(phone, taxes, "2027-02")] == [
        ("Телефон", 10.0, 120.0, "2026-01"), ("Данъци", 4.0, 48.0, "2026"),  # 2027 още не е въведена
        ("Данъци, 2 обекта", 1.0, 12.0, "2026")]


@pytest.mark.parametrize("text, amount", [
    ("12,50", 12.5), ("12.5", 12.5), ("1 234,50 €", 1234.5), ("1.234,50", 1234.5), ("0", 0.0),
    ("", None), ("много", None), ("-5", None), ("1,2,3", None), ("22 лв", 11.25), ("22,50лв.", 11.5), ("лв", None)])
def test_amount_with_comma_or_dot(text, amount):
    assert ui.parse_amount(text) == amount


def test_grid_shows_and_reads_amounts_the_same_way_in_every_language():
    """Клетката е текст: браузър на английски иначе отхвърля „18,40“, без да каже."""
    frame = pd.DataFrame({"Разход": ["Интернет", None], "яну": [1234.5, None], "Общо": [0.0, -3.1]})
    shown = forms.as_text(frame)
    assert shown["яну"].tolist() == ["1\u00a0234,50", None] and shown["Общо"].tolist() == ["0,00", "\u22123,10"]
    pd.testing.assert_frame_equal(forms.as_numbers(shown, frame), frame)
    shown["яну"] = ["18,40", "18.4 €"]
    assert forms.as_numbers(shown, frame)["яну"].tolist() == [18.4, 18.4]
    allowed = re.compile(forms.money()["type_config"]["validate"])
    assert all(allowed.match(t) for t in ("18,40", "18.40", "1\u00a0234,50", "0")) and not allowed.match("-5")
    assert not any(allowed.match(t) for t in ("много", "1,2,3", "18,405")) and allowed.match("5 €")


def test_overrides_and_taxes_round_trip(store):
    december, january = ("phone", "common", "2026-12"), ("phone", "common", "2027-01")
    store.set_overrides({december: 15.3, january: 9.0})
    store.set_overrides({december: 16.0, january: None})
    assert store.overrides() == {december: 16.0}
    store.replace_taxes([{"label": "Кола", "property": "common", "amounts": {2026: 19.0, 2027: None}}])
    assert store.taxes()[0]["amounts"] == {2026: 19.0}


def test_tax_items_are_edited_one_by_one(store):
    car = store.save_tax_item(" Кола ", "1234А1", "common")
    flat = store.save_tax_item("Жилище", "", "lyulin")
    store.set_taxes({(car, 2026): 19.0, (flat, 2026): 40.0, (car, 2025): 18.0})
    store.set_taxes({(car, 2026): 20.5, (car, 2025): None})
    store.save_tax_item("Жилище и гараж", "5678", "ovcha_kupel", flat)
    assert [(i["label"], i["reference"], i["property"], i["amounts"]) for i in store.taxes()] == [
        ("Кола", "1234А1", "common", {2026: 20.5}), ("Жилище и гараж", "5678", "ovcha_kupel", {2026: 40.0})]
    store.delete_tax_item(car)
    assert [i["label"] for i in store.taxes()] == ["Жилище и гараж"]
    with store._db() as db:
        assert db.execute("SELECT COUNT(*) FROM taxes").fetchone()[0] == 1  # сумите си отиват с обекта


def test_operators_are_in_the_database(store):
    assert store.operators() == ["A1", "Vivacom", "Yettel"]
    store.save_contract("internet", "lyulin", " Булсатком  ", None, D(2027, 6, 30))  # нов: влиза в списъка с договора
    store.save_contract("phone", "common", "а1", None, D(2027, 6, 30))  # „а“ е на кирилица
    assert store.operators() == ["A1", "Vivacom", "Yettel", "Булсатком"]
    assert [c["operator"] for c in store.contracts()] == ["Булсатком", "A1"]
    assert store.save_operator("vivacom") == "Vivacom" and store.save_operator("Нет 1") == "Нет 1"
    assert store.delete_operator("Нет 1") and store.delete_operator("Yettel") and not store.delete_operator("A1")
    assert store.operators() == ["A1", "Vivacom", "Булсатком"]


def test_renamed_operator_is_renamed_in_its_contracts(store):
    store.save_contract("internet", "lyulin", "Булстком", None, D(2027, 6, 30))
    assert store.save_operator("Булсатком", "Булстком") == "Булсатком"
    assert store.operators() == ["A1", "Vivacom", "Yettel", "Булсатком"] and store.contracts()[0]["operator"] == "Булсатком"
    assert store.save_operator("БУЛСАТКОМ", "Булсатком") == "БУЛСАТКОМ"  # сменени са само главните букви
    store.save_operator("yettel", "БУЛСАТКОМ")  # вече го има: двата стават един
    assert store.operators() == ["A1", "Vivacom", "Yettel"] and store.contracts()[0]["operator"] == "Yettel"


def test_deleted_operator_does_not_come_back(store):
    """Списъкът се зарежда само веднъж, но операторът от договор винаги е в него: и след връщане към стара версия."""
    store.delete_operator("A1")
    with sqlite3.connect(store.path) as db:
        db.execute("INSERT INTO contracts (service, property, operator) VALUES ('phone', 'common', 'Булсатком')")
    assert Store(store.path).operators() == ["Vivacom", "Yettel", "Булсатком"]


def test_reads_come_from_memory_until_something_changes(store, monkeypatch):
    store.set_tariff("phone", "common", 10.0, "month", "2026-01")
    opened, real = [], sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: opened.append(a) or real(*a, **k))
    first = [store.recurring() for _ in range(5)][-1]
    assert len(opened) == 1
    first[0]["amount"] = 99.0  # променен отговор не разваля следващия
    assert store.recurring()[0]["amount"] == 10.0
    monkeypatch.setattr(type(store.path), "stat", lambda path, **k: os.stat_result([0] * 10))  # часът на файла не мърда
    for amount in (11.0, 11.5):
        store.set_tariff("phone", "common", amount, "month", "2026-01")
        assert store.recurring()[0]["amount"] == amount
    monkeypatch.undo()
    Store(store.path).set_tariff("phone", "common", 12.0, "month", "2026-01")  # друг процес, например командата от cron
    assert store.recurring()[0]["amount"] == 12.0


@pytest.mark.parametrize("year, since, expected", [
    (2026, "2020-01", (40.0, False)), (2028, "2020-01", (42.0, True)), (2024, "2020-01", (40.0, True)),
    (2024, "2025-03", (None, False)), (2025, "2025-03", (40.0, True)), (2024, None, (None, False))])
def test_tax_for_a_year_without_an_amount(year, since, expected):
    """Приема се най-близката въведена година, но не и за години, в които апартамента го е нямало."""
    assert ledger.tax_amount({"amounts": {2026: 40.0, 2027: 42.0}}, year, since) == expected


def test_backup_once_a_day_and_the_first_of_every_month_forever(store, tmp_path):
    copies = tmp_path / "copies"
    copies.mkdir()
    for month in (1, 2):
        for day in range(3, 21):
            (copies / f"bills-2026-{month:02d}-{day:02d}.db").touch()
    store.set_meta("проба", "има я")
    made = store.backup(copies)
    assert Store(made).get_meta("проба") == "има я" and store.backup(copies) is None
    left = sorted(p.stem[6:] for p in copies.iterdir())
    assert left[:2] == ["2026-01-03", "2026-02-03"] and len(left) == 2 + 14  # най-старите на месеца и последните 14


@pytest.mark.parametrize("months, text", [
    (["2024-08"], "август 2024"),
    (["2024-08", "2025-01", "2025-02"], "август 2024, януари – февруари 2025"),
    ([], ""),
])
def test_month_ranges(months, text):
    assert mm.ranges(months) == text


def test_price_entered_after_the_contract_is_the_same_after_a_restart(store):
    """Договорът е от юни, цената се въвежда чак през ноември с „плащах толкова и преди това“."""
    store.save_contract("internet", "lyulin", "Vivacom", date(2026, 5, 16), date(2027, 5, 15))
    store.set_tariff("internet", "lyulin", 60.0, "year", "2026-11", backfill=True)
    prices = store.recurring()
    assert [p["valid_from"] for p in prices] == ["2026-06"] and Store(store.path).recurring() == prices
    store.set_tariff("internet", "ovcha_kupel", 6.0, "month", "2026-11")  # без отметката е от ноември
    assert [p["valid_from"] for p in store.recurring() if p["property"] == "ovcha_kupel"] == ["2026-11"]
