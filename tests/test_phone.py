"""Телефонът и договорите: платеното се помни, операторът се сменя, краят не идва изненадващо."""
from datetime import date

import pandas as pd
import pytest

from bills import contracts, forms, insights, ledger, phone
from bills import months as mm

D = date
TODAY = D(2026, 12, 24)
PRICE = [{"service": "phone", "property": "common", "amount": 10.0, "per": "month", "speed_mbps": None,
          "valid_from": "2026-01", "backfill": 1}]


def paid(**months):
    return {("phone", "common", m.strip("_").replace("_", "-")): v for m, v in months.items()}


def excel(**months):
    return pd.DataFrame([{"month": m.strip("_").replace("_", "-"), "property": "common", "service": "phone", "amount": v}
                         for m, v in months.items()])


def test_what_was_paid_beats_the_contract():
    out = phone.payments(PRICE, paid(_2026_03=15.3, _2026_04=10.0), None, "2026-01", TODAY)
    assert list(out) == mm.span("2026-01", "2026-12")
    assert (out["2026-03"].amount, out["2026-03"].source) == (15.3, "manual")
    assert out["2026-03"].extra == pytest.approx(5.3) and out["2026-04"].extra == 0
    assert out["2026-04"].source == "manual"  # въведеното си е въведено, дори да е колкото по договор
    assert (out["2026-12"].amount, out["2026-12"].source) == (10.0, "fixed")


def test_paid_stays_when_the_price_changes():
    """„Искам да се помни през годините“: нова цена не пипа платеното."""
    was = phone.payments(PRICE, paid(_2026_03=15.3), None, "2026-01", TODAY)
    prices = [*PRICE, {**PRICE[0], "amount": 14.0, "valid_from": "2026-06", "backfill": 0}]
    out = phone.payments(prices, paid(_2026_03=15.3), None, "2026-01", TODAY)
    assert [out[m].amount for m in ("2026-02", "2026-03", "2026-05", "2026-06")] == [10.0, 15.3, 10.0, 14.0]
    assert was["2026-03"] == out["2026-03"]


def test_old_excel_fills_only_the_years_before_the_price():
    old = excel(_2023_02=8.5, _2026_05=99.0)
    out = phone.payments(PRICE, paid(_2023_03=9.0), old, "2023-01", TODAY)
    assert [(out[m].amount, out[m].source) for m in ("2023-01", "2023-02", "2023-03", "2026-05")] == [
        (10.0, "assumed"), (8.5, "excel"), (9.0, "manual"), (10.0, "fixed")]
    assert phone.payments([], {}, old, "2023-01", TODAY)["2023-02"].amount == 8.5
    assert phone.payments([], {}, None, "2023-01", TODAY) == {}


CONTRACT = {"id": 1, "service": "phone", "property": "common", "operator": "Yettel", "signed": D(2025, 4, 16),
            "expires": D(2027, 4, 15), "note": ""}


def test_years_before_the_contract_are_not_shown():
    """Таблото е от 2023, договорът от 2025. Нулите за 2023 и 2024 само са казвали „тогава го нямаше“."""
    zeros = {("phone", "common", m): 0.0 for m in mm.span("2023-05", "2024-12")}
    entered = {**zeros, **paid(_2025_09=12.5)}
    first = phone.beginning([CONTRACT], "2023-05")
    out = phone.payments(PRICE, entered, None, first, TODAY)
    assert (first, min(out)) == ("2025-01", "2025-01") and sum(p.amount for m, p in out.items() if m < "2026") == 122.5
    assert min(phone.payments(PRICE, entered, None, "2023-05", TODAY)) == "2025-01"  # и без договор
    assert min(phone.payments(PRICE, {}, None, first, TODAY)) == "2025-01"           # и без нулите
    older = phone.payments(PRICE, {**entered, **paid(_2024_03=9.0)}, None, first, TODAY)
    assert [m for m in older if m < "2025"] == ["2024-03"]                           # истинска сума си остава


def test_free_month_is_shown_as_zero():
    out = phone.payments(PRICE, paid(_2026_03=0.0), None, "2026-01", TODAY)
    assert out["2026-03"].amount == 0 and out["2026-02"].amount == 10


def test_dashboard_has_no_phone_before_the_contract():
    power = {"month": "2023-05", "property": "common", "service": "phone", "amount": 0.0}
    book = ledger.build([], PRICE, expenses=[{**power, "service": "other", "label": "", "amount": 1.0}],
                        agreements=[CONTRACT], today=TODAY)
    mine = book.rows[book.rows["service"] == "phone"]
    assert book.months[0] == "2023-05" and mine["month"].min() == "2025-01"


def test_price_is_valid_from_the_day_of_the_contract(store):
    """Цената е въведена с начало 2026, договорът е от април 2025: платеното над него през 2025 вече се вижда."""
    store.set_tariff("phone", "common", 10.0, "month", "2026-01", backfill=True)
    store.save_contract("phone", "common", "Yettel", D(2025, 4, 16), D(2027, 4, 15))
    assert [r["valid_from"] for r in store.recurring()] == ["2025-04"]
    store.save_contract("phone", "common", "A1", D(2022, 3, 1), D(2024, 3, 1))  # старият договор е бил с друга цена
    assert [r["valid_from"] for r in store.recurring()] == ["2025-04"]
    out = phone.payments(store.recurring(), paid(_2025_09=12.5), None, "2025-01", TODAY)
    assert out["2025-09"].extra == 2.5 and (out["2025-03"].source, out["2025-04"].source) == ("assumed", "fixed")
    store.set_tariff("phone", "common", 12.0, "month", "2027-04")
    store.save_contract("phone", "common", "Yettel", D(2026, 5, 1), D(2028, 5, 1))
    assert [r["valid_from"] for r in store.recurring()] == ["2025-04", "2027-04"]  # по-късен договор не мести нищо


def test_price_that_was_not_paid_before_stays_where_it_is(store):
    store.set_tariff("phone", "common", 10.0, "month", "2026-01")
    store.save_contract("phone", "common", "Yettel", D(2025, 4, 16), D(2027, 4, 15))
    assert [r["valid_from"] for r in store.recurring()] == ["2026-01"]


@pytest.mark.parametrize("months, asked", [
    ({}, "2026-12"),                                # още нищо не е въвеждано: пита само за сега
    ({"_2026_12": 10.0}, None),
    ({"_2026_11": 10.0}, "2026-12"),
    ({"_2026_10": 10.0}, "2026-11"),                # само ноември е пропуснат
    ({"_2026_03": 15.3}, "2026-12"),                # един отделен месец не е редица, не разпитва назад
    ({"_2026_10": 10.0, "_2026_12": 9.0}, "2026-11")])
def test_which_month_is_asked_for(months, asked):
    assert phone.awaited(paid(**months), TODAY) == asked


def test_new_contract_keeps_the_old_one(store):
    store.save_contract("phone", "common", "A1", D(2023, 2, 10), D(2025, 2, 10))
    store.save_contract("phone", "common", " Yettel ", D(2025, 2, 11), D(2027, 2, 11), "план 10")
    store.save_contract("internet", "lyulin", "Vivacom", None, D(2026, 12, 31))
    every = store.contracts()
    now = contracts.current(every, "phone", "common", TODAY)
    assert (now["operator"], now["note"]) == ("Yettel", "план 10")
    assert [c["operator"] for c in contracts.history(every, "phone", "common")] == ["A1", "Yettel"]
    assert [contracts.operator_in(every, "phone", "common", m) for m in ("2022-12", "2024-05", "2025-02", "2026-12")] == [
        "", "A1", "Yettel", "Yettel"]
    assert [c["operator"] for c in contracts.ending(every, TODAY)] == ["Vivacom", "Yettel"]
    store.save_contract("phone", "common", "Yettel", D(2025, 2, 11), D(2027, 3, 11), "план 10", now["id"])  # поправка
    assert len(store.contracts()) == 3
    assert contracts.current(store.contracts(), "phone", "common", TODAY)["expires"] == D(2027, 3, 11)
    store.delete_contract(now["id"])
    assert contracts.current(store.contracts(), "phone", "common", TODAY)["operator"] == "A1"


def test_contract_signed_in_advance_starts_on_its_day(store):
    store.save_contract("phone", "common", "Yettel", D(2025, 2, 11), D(2027, 2, 11))
    store.save_contract("phone", "common", "A1", D(2027, 2, 11), D(2029, 2, 11))
    every = store.contracts()
    assert contracts.current(every, "phone", "common", TODAY)["operator"] == "Yettel"
    assert contracts.current(every, "phone", "common", D(2027, 2, 11))["operator"] == "A1"
    now = contracts.current(every, "phone", "common", TODAY)
    assert contracts.following(every, now)["operator"] == "A1"
    assert not contracts.is_urgent(every, now, TODAY)  # подновен е, няма за какво да напомня


@pytest.mark.parametrize("day, text, urgent", [
    (D(2028, 3, 1), "още 14 месеца", False), (D(2027, 3, 24), "още 90 дни", False), (D(2027, 2, 22), "още 60 дни", True),
    (D(2026, 12, 25), "изтича утре", True), (TODAY, "изтича днес", True), (D(2026, 12, 23), "изтече вчера", True),
    (D(2026, 12, 14), "изтече преди 10 дни", True)])
def test_how_much_is_left(day, text, urgent):
    contract = {"id": 1, "service": "phone", "property": "common", "signed": None, "expires": day}
    assert contracts.left(day, TODAY) == text and contracts.is_urgent([contract], contract, TODAY) == urgent


def test_contract_without_an_end_never_reminds(store):
    store.save_contract("phone", "common", "Yettel", D(2020, 2, 11))
    every = store.contracts()
    assert contracts.ending(every, TODAY) == [] and not contracts.is_urgent(every, every[0], TODAY)


def test_calendar_event():
    text = contracts.calendar({"service": "phone", "property": "common", "expires": D(2027, 2, 28)},
                              "Изтича договорът за телефон с Много Дълго Име, ООД").decode()
    lines = text.split("\r\n")
    assert "DTSTART;VALUE=DATE:20270228" in lines and "DTEND;VALUE=DATE:20270301" in lines
    assert [line for line in lines if line.startswith("TRIGGER")] == ["TRIGGER:-P30D", "TRIGGER:-P7D"]
    assert all(len(line.encode()) <= 75 for line in lines)
    assert "SUMMARY:Изтича договорът за телефон с Много Дълго Име\\, ООД" in text.replace("\r\n ", "")


@pytest.mark.parametrize("typed, name", [
    ("yet", "Yettel"), ("А1", "A1"), ("a1 ", "A1"), ("Vivacom", "Vivacom"), ("Булсатком", "Булсатком"), ("v", "Vivacom")])
def test_operator_is_recognised(typed, name):
    assert forms.match_operator(typed, list(contracts.OPERATORS)) == name


def test_operator_is_part_of_the_name(store):
    store.save_contract("phone", "common", "Yettel", D(2025, 2, 11), D(2027, 2, 11))
    (cost,) = insights.fixed_costs(PRICE, [], "2026-12", store.contracts())
    assert cost.name == "Телефон Yettel" and cost.contract["expires"] == D(2027, 2, 11)
    assert insights.fixed_costs(PRICE, [], "2026-12")[0].name == "Телефон"


def test_same_day_after_some_months():
    assert mm.later(D(2025, 1, 31), 1) == D(2025, 2, 28) and mm.later(D(2025, 3, 14), 24) == D(2027, 3, 14)
    assert contracts.whole_months(D(2025, 3, 14), D(2027, 3, 14)) == 24
    assert contracts.whole_months(D(2025, 3, 14), D(2027, 3, 13)) == 23


def test_last_day_of_the_contract_counts():
    assert contracts.term(D(2025, 4, 16), D(2027, 4, 15)) == contracts.term(D(2025, 4, 16), D(2027, 4, 16)) == 24
    assert contracts.term(D(2025, 4, 16), D(2027, 4, 14)) == 23
