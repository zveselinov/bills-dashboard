"""Платеното по месеци и договорите: въведеното се помни, месеците стигат до края на договора, краят не изненадва."""
from datetime import date, timedelta

import pandas as pd
import pytest

from bills import contracts, forms, insights, ledger, payments
from bills import months as mm
from bills.payments import PHONE

D = date
TODAY = D(2026, 12, 24)
NOW = "2026-12"
PRICE = [{"service": "phone", "property": "common", "amount": 10.0, "per": "month", "speed_mbps": None,
          "valid_from": "2026-01", "backfill": 1}]
NET = [{"service": "internet", "property": "lyulin", "amount": 60.0, "per": "year", "speed_mbps": 100.0,
        "valid_from": "2026-03", "backfill": 0}]


def paid(where=PHONE, **months):
    return {(*where, m.strip("_").replace("_", "-")): v for m, v in months.items()}


def excel(**months):
    return pd.DataFrame([{"month": m.strip("_").replace("_", "-"), "property": "common", "service": "phone", "amount": v}
                         for m, v in months.items()])


def contract(signed, expires, operator="Yettel", where=PHONE, id=1):
    return {"id": id, "service": where[0], "property": where[1], "operator": operator, "signed": signed,
            "expires": expires, "note": ""}


def phone(recurring=PRICE, overrides=None, old=None, agreements=(), start="2023-05", today=TODAY):
    return payments.history(*PHONE, recurring, overrides or {}, old, list(agreements), start, today)


CONTRACT = contract(D(2025, 4, 16), D(2027, 4, 15))


# ---------- какво е платено досега ----------

def test_what_was_paid_beats_the_contract():
    out = phone(overrides=paid(_2026_03=15.3, _2026_04=10.0))
    assert [m for m, p in out.items() if p.paid] == mm.span("2026-01", "2026-12")
    assert (out["2026-03"].amount, out["2026-03"].source) == (15.3, "manual")
    assert out["2026-03"].extra == pytest.approx(5.3) and out["2026-04"].extra == 0
    assert out["2026-04"].source == "manual"  # въведеното си е въведено, дори да е колкото по договор
    assert (out["2026-12"].amount, out["2026-12"].source) == (10.0, "fixed")


def test_paid_stays_when_the_price_changes():
    """„Искам да се помни през годините“: нова цена не пипа платеното."""
    was = phone(overrides=paid(_2026_03=15.3))
    prices = [*PRICE, {**PRICE[0], "amount": 14.0, "valid_from": "2026-06", "backfill": 0}]
    out = phone(prices, paid(_2026_03=15.3))
    assert [out[m].amount for m in ("2026-02", "2026-03", "2026-05", "2026-06")] == [10.0, 15.3, 10.0, 14.0]
    assert was["2026-03"] == out["2026-03"]


def test_old_excel_and_entered_months_are_not_filled_in_with_a_guess():
    """За 2023 се знаят само два месеца. Останалите са празни полета, а не цената от 2026."""
    old = excel(_2023_02=8.5, _2026_05=99.0)
    out = phone(overrides=paid(_2023_03=9.0), old=old)
    assert [(out[m].amount, out[m].source) for m in ("2023-02", "2023-03", "2026-05")] == [
        (8.5, "excel"), (9.0, "manual"), (10.0, "fixed")]
    assert [m for m in out if m < "2026"] == ["2023-02", "2023-03"]
    assert phone([], old=old)["2023-02"].amount == 8.5 and phone([]) == {}


def test_price_from_before_goes_back_to_the_first_year_only():
    """„Плащах толкова и преди това“: до януари на годината на първата цена или договор, не до първата фактура за ток."""
    late = [{**PRICE[0], "valid_from": "2026-05"}]
    assert min(phone(late)) == "2026-01" and phone(late)["2026-04"].source == "assumed"
    assert min(phone(late, start="2026-03")) == "2026-03"  # апартаментът е от март
    assert min(phone([{**late[0], "backfill": 0}])) == "2026-05"
    assert min(phone(agreements=[CONTRACT])) == "2025-01"


def test_years_before_the_contract_are_not_shown():
    """Таблото е от 2023, договорът от 2025. Нулите за 2023 и 2024 само са казвали „тогава го нямаше“."""
    zeros = {(*PHONE, m): 0.0 for m in mm.span("2023-05", "2024-12")}
    entered = {**zeros, **paid(_2025_09=12.5)}
    out = phone(overrides=entered, agreements=[CONTRACT])
    assert min(out) == "2025-01" and sum(p.amount for m, p in out.items() if m < "2026") == 122.5
    assert min(phone(overrides=zeros)) == "2026-01"  # и без договор
    older = phone(overrides={**entered, **paid(_2024_03=9.0)}, agreements=[CONTRACT])
    assert [m for m in older if m < "2025"] == ["2024-03"]  # истинска сума си остава


def test_free_month_is_shown_as_zero():
    out = phone(overrides=paid(_2026_03=0.0))
    assert out["2026-03"].amount == 0 and out["2026-02"].amount == 10


@pytest.mark.parametrize("signed, first, counted", [
    (D(2026, 10, 28), "2026-11", "2026-11"),   # първият интернет в новото жилище: октомври е без него
    (D(2026, 12, 20), "2027-01", "2027-01"),
    (D(2026, 5, 14), "2026-06", "2026-06"),    # започнал е преди първата фактура за ток
    (D(2027, 4, 1), "2026-12", "2026-10"),     # следващ договор: и дотогава го е имало, а годините преди него не се пишат
    (None, "2026-10", "2026-10")])
def test_first_contract_in_a_new_flat_is_the_beginning(signed, first, counted):
    """„Плащах толкова и преди това“ не може да е вярно за месеците, преди в новото жилище изобщо да има интернет."""
    where, flat = ("internet", "ovcha_kupel"), "2026-10"
    valid = contracts.first_bill(signed) if signed and signed < D(2027, 1, 1) else "2026-12"
    price = [{**NET[0], "property": "ovcha_kupel", "valid_from": valid, "backfill": 1}]
    mine = [contract(signed, D(2028, 3, 31), "Vivacom", where)] if signed else []
    out = payments.history(*where, price, {}, None, mine, flat, D(2027, 1, 31))
    assert min(out) == first
    months = mm.span("2026-01", "2027-01")
    rows = ledger._recurring(price, {}, months, {"ovcha_kupel": flat}, mine)
    assert rows[0]["month"] == counted
    assert [r["month"] for r in rows if r["month"] >= first] == [m for m in out if m in months]  # на двете места е еднакво


def test_older_flat_had_the_service_before_its_first_known_contract():
    mine = [contract(D(2026, 3, 9), D(2027, 3, 8), "Vivacom", ("internet", "lyulin"))]
    assert contracts.service_start(mine, "internet", "lyulin", "2023-05") == "2023-05"
    assert contracts.service_start(mine, "internet", "lyulin", "2026-01") == "2026-03"


# ---------- месеците до края на договора ----------

def ahead(out):
    return [m for m, p in out.items() if not p.paid]


def test_months_go_on_until_the_contract_ends():
    out = phone(agreements=[CONTRACT])
    assert ahead(out) == ["2027-01", "2027-02", "2027-03", "2027-04"]
    assert out["2027-04"] == payments.Payment(10.0, "expected", 10.0)
    assert payments.last_month([CONTRACT], *PHONE, TODAY) == "2027-04"
    assert sum(p.amount for p in out.values() if p.paid) == 24 * 10  # очакваното не е платено


def test_amount_entered_in_advance_counts_as_paid():
    out = phone(overrides=paid(_2027_01=12.5), agreements=[CONTRACT])
    assert out["2027-01"].paid and out["2027-01"].extra == 2.5 and ahead(out) == ["2027-02", "2027-03", "2027-04"]


def test_new_contract_adds_its_months():
    """Договорът се подновява за две години с друга цена: идват нови месеци до края му, старите остават."""
    after = contract(D(2027, 4, 16), D(2029, 4, 15), "A1", id=2)
    prices = [*PRICE, {**PRICE[0], "amount": 14.0, "valid_from": contracts.first_bill(after["signed"]), "backfill": 0}]
    was, out = phone(agreements=[CONTRACT]), phone(prices, agreements=[CONTRACT, after])
    assert payments.last_month([CONTRACT, after], *PHONE, TODAY) == max(out) == "2029-04"
    assert {m: out[m] for m in was} == was
    assert {out[m].amount for m in out if m > "2027-04"} == {14.0} and len(ahead(out)) == 4 + 24


def test_contract_signed_early_replaces_the_rest_of_the_old_one():
    shorter = contract(D(2026, 12, 1), D(2027, 2, 28), id=2)
    assert payments.last_month([CONTRACT, shorter], *PHONE, TODAY) == "2027-02"
    assert ahead(phone(agreements=[CONTRACT, shorter])) == ["2027-01", "2027-02"]


@pytest.mark.parametrize("agreements", [[], [contract(D(2020, 4, 16), None)]])
def test_without_an_end_months_go_to_the_end_of_next_year(agreements):
    out = phone(agreements=agreements)
    assert max(out) == payments.last_month(agreements, *PHONE, TODAY) == "2027-12" and len(ahead(out)) == 12


def test_expired_contract_goes_on_until_today():
    old = contract(D(2024, 4, 16), D(2026, 4, 15))
    out = phone(agreements=[old])
    assert max(out) == NOW and not ahead(out) and out[NOW].amount == 10.0
    assert payments.last_month([old], *PHONE, TODAY) == NOW


def test_months_stop_with_the_last_bill():
    """Договорът е до 09.06: последната сметка е за май. Празно поле за юни само би питало какво да се напише в него."""
    short = contract(D(2026, 6, 10), D(2027, 6, 9))
    assert max(phone(agreements=[short])) == payments.last_month([short], *PHONE, TODAY) == "2027-05"


def test_amount_entered_after_the_end_expects_nothing_around_it():
    out = phone(overrides=paid(_2027_08=5.0), agreements=[CONTRACT])
    assert ahead(out) == ["2027-01", "2027-02", "2027-03", "2027-04"] and max(out) == "2027-08"


def test_price_that_starts_later_is_not_expected_before_that():
    prices = [{**PRICE[0], "valid_from": "2027-03", "backfill": 0}]
    assert ahead(phone(prices, agreements=[contract(D(2027, 2, 14), D(2027, 6, 13))])) == ["2027-03", "2027-04", "2027-05",
                                                                                           "2027-06"]


def test_stopped_service_expects_nothing():
    prices = [*PRICE, {**PRICE[0], "amount": 0.0, "valid_from": "2026-11", "backfill": 0}]
    out = phone(prices, agreements=[CONTRACT])
    assert max(out) == NOW and out["2026-11"].amount == 0


def test_every_flat_has_its_own_months():
    """Интернетът в двата апартамента: различни договори, годишна цена, ръчните суми не се смесват."""
    here, there = ("internet", "lyulin"), ("internet", "ovcha_kupel")
    recurring = [*NET, {**NET[0], "property": "ovcha_kupel", "amount": 84.0, "valid_from": "2026-10"}]
    agreements = [contract(D(2026, 3, 1), D(2027, 2, 28), where=here), contract(D(2026, 10, 1), D(2027, 9, 30), where=there)]
    overrides = {**paid(here, _2026_05=7.0), **paid(there, _2026_11=8.0)}
    one, two = (payments.history(*w, recurring, overrides, None, agreements, "2023-05", TODAY) for w in (here, there))
    assert (min(one), max(one), min(two), max(two)) == ("2026-03", "2027-02", "2026-10", "2027-09")
    assert len(one) == len(two) == 12  # точно предплатените дванайсет месеца
    assert sum(p.amount for p in two.values()) == pytest.approx(84 + 1)
    assert (one["2026-05"].amount, one["2026-11"].amount, two["2026-11"].amount) == (7.0, 5.0, 8.0)


@pytest.mark.parametrize("amount, per, months", [
    (5.0, "year", None), (9.0, "year", None),          # малко повече за един месец
    (15.0, "year", 3), (30.0, "year", 6), (60.0, "year", 12), (72.0, "year", 12), (50.0, "year", 12), (125.0, "year", 24),
    (23.0, "month", None), (29.0, "month", None),      # при месечна цена това е просто висока сметка
    (31.0, "month", 6), (60.0, "month", 12)])
def test_payment_for_many_months_at_once_is_noticed(amount, per, months):
    """5 € на месец, написани като годишна или като месечна цена."""
    tariff = {**PRICE[0], "amount": 60.0 if per == "year" else 5.0, "per": per}
    assert payments.months_at_once(amount, tariff) == months


def test_payment_at_once_needs_a_price_to_compare_with():
    assert payments.months_at_once(60.0, None) is None and payments.months_at_once(60.0, {**PRICE[0], "amount": 0.0}) is None


def test_paid_at_once_is_split_to_the_cent():
    parts = payments.split(71.0, "2027-03", 12)
    assert list(parts) == mm.span("2027-03", "2028-02") and round(sum(parts.values()), 2) == 71.0
    assert set(list(parts.values())[:11]) == {5.92} and parts["2028-02"] == 5.88
    assert payments.split(10.0, "2026-12", 3) == {"2026-12": 3.33, "2027-01": 3.33, "2027-02": 3.34}


# ---------- таблото ----------

def test_dashboard_has_no_phone_before_the_contract():
    power = {"month": "2023-05", "property": "common", "service": "phone", "amount": 0.0}
    book = ledger.build([], PRICE, expenses=[{**power, "service": "other", "label": "", "amount": 1.0}],
                        agreements=[CONTRACT], today=TODAY)
    mine = book.rows[book.rows["service"] == "phone"]
    assert book.months[0] == "2023-05" and mine["month"].min() == "2025-01"


def test_dashboard_does_not_count_months_that_have_not_come():
    book = ledger.build([], PRICE, overrides=paid(_2026_11=12.0, _2027_01=99.0), agreements=[CONTRACT], today=TODAY)
    mine = book.rows[book.rows["service"] == "phone"].set_index("month")["amount"]
    assert mine.index.max() == NOW and mine["2026-11"] == 12.0


def test_payments_and_dashboard_agree():
    """Страницата и таблото смятат по отделно: до днес трябва да дават едно и също за всеки месец."""
    prices = [*PRICE, {**PRICE[0], "amount": 14.0, "valid_from": "2026-06", "backfill": 0}, *NET]
    overrides = {**paid(_2025_09=12.5, _2026_08=0.0, _2027_02=50.0), **paid(("internet", "lyulin"), _2026_04=6.5)}
    book = ledger.build([], prices, overrides, agreements=[CONTRACT], today=TODAY)
    for where in (PHONE, ("internet", "lyulin")):
        rows = book.rows[(book.rows["service"] == where[0]) & (book.rows["property"] == where[1])]
        out = payments.history(*where, prices, overrides, None, [CONTRACT], book.starts[where[1]], TODAY)
        assert dict(zip(rows["month"], rows["amount"])) == {
            m: p.amount for m, p in out.items() if m <= NOW and p.amount}


def test_internet_contract_does_not_erase_the_years_before_it():
    """Апартаментът е от 2023, договорът за интернет от 2026. Цената, която важи и назад, си остава и за старите години."""
    where, old = ("internet", "lyulin"), {**NET[0], "valid_from": "2026-01", "backfill": 1}
    power = {"month": "2023-05", "service": "electricity", "property": "lyulin", "label": "", "amount": 20.0}
    mine = contract(D(2026, 7, 1), D(2027, 6, 30), where=where)
    before, after = (ledger.build([], [old], expenses=[power], agreements=a, today=TODAY).rows for a in ([], [mine]))
    pd.testing.assert_frame_equal(before, after)
    assert after[after["service"] == "internet"]["month"].min() == "2023-05"


# ---------- цената върви с договора ----------

def test_price_is_valid_from_the_first_bill_of_the_contract(store):
    """Цената е въведена с начало 2026, договорът е от април 2025: платеното над него през 2025 вече се вижда."""
    store.set_tariff("phone", "common", 10.0, "month", "2026-01", backfill=True)
    store.save_contract("phone", "common", "Yettel", D(2025, 4, 16), D(2027, 4, 15))
    assert [r["valid_from"] for r in store.recurring()] == ["2025-05"]
    store.save_contract("phone", "common", "A1", D(2022, 3, 1), D(2024, 3, 1))  # старият договор е бил с друга цена
    assert [r["valid_from"] for r in store.recurring()] == ["2025-05"]
    out = phone(store.recurring(), paid(_2025_09=12.5), agreements=[CONTRACT])
    assert out["2025-09"].extra == 2.5 and (out["2025-04"].source, out["2025-05"].source) == ("assumed", "fixed")
    store.set_tariff("phone", "common", 12.0, "month", "2027-04")
    store.save_contract("phone", "common", "Yettel", D(2026, 5, 1), D(2028, 5, 1))
    assert [r["valid_from"] for r in store.recurring()] == ["2025-05", "2027-04"]  # по-късен договор не мести нищо


def test_price_that_was_not_paid_before_stays_where_it_is(store):
    store.set_tariff("phone", "common", 10.0, "month", "2026-01")
    store.save_contract("phone", "common", "Yettel", D(2025, 4, 16), D(2027, 4, 15))
    assert [r["valid_from"] for r in store.recurring()] == ["2026-01"]


def test_corrected_start_moves_the_price_too(store):
    store.set_tariff("phone", "common", 10.0, "month", "2026-01")
    store.save_contract("phone", "common", "A1", D(2027, 3, 16), D(2029, 3, 15))
    store.set_tariff("phone", "common", 14.0, "month", contracts.first_bill(D(2027, 3, 16)))
    mine = store.contracts()[0]
    store.save_contract("phone", "common", "A1", D(2027, 4, 16), D(2029, 4, 15), "", mine["id"])
    assert [(r["amount"], r["valid_from"]) for r in store.recurring()] == [(10.0, "2026-01"), (14.0, "2027-05")]
    store.save_contract("phone", "common", "A1", D(2027, 4, 16), D(2028, 4, 15), "само краят", mine["id"])
    assert [r["valid_from"] for r in store.recurring()] == ["2026-01", "2027-05"]
    store.save_contract("phone", "common", "A1", D(2025, 12, 25), D(2027, 12, 24), "", mine["id"])  # там вече има цена
    assert [(r["amount"], r["valid_from"]) for r in store.recurring()] == [(10.0, "2026-01"), (14.0, "2027-05")]


def test_deleted_contract_can_take_its_price_along(store):
    store.set_tariff("phone", "common", 10.0, "month", "2026-01")
    store.save_contract("phone", "common", "A1", D(2027, 4, 16), D(2029, 4, 15))
    store.set_tariff("phone", "common", 14.0, "month", "2027-05")
    store.set_overrides(paid(_2027_05=14.5))
    store.delete_contract(store.contracts()[0]["id"], store.recurring()[1]["id"])
    assert store.contracts() == [] and [r["amount"] for r in store.recurring()] == [10.0]
    assert store.overrides() == paid(_2027_05=14.5)  # платеното не се пипа


@pytest.mark.parametrize("months", [12, 24])
def test_contract_has_as_many_bills_as_months(months):
    """От който и ден да започва. Следващият договор продължава точно от следващия месец."""
    for i in range(800):
        signed = D(2027, 1, 1) + timedelta(days=i)
        expires = contracts.end_after(signed, months)
        assert len(mm.span(contracts.first_bill(signed), contracts.last_bill(expires))) == months
        assert contracts.first_bill(expires + timedelta(days=1)) == mm.add(contracts.last_bill(expires), 1)
        assert contracts.term(signed, expires) == months


@pytest.mark.parametrize("months", [12, 24])
def test_start_follows_from_the_end(months):
    """Пише се само краят. Какъвто и да е той, сметките са точно за толкова месеца."""
    assert contracts.start_before(D(2027, 4, 15), 24) == D(2025, 4, 16)
    for i in range(800):
        expires = D(2027, 1, 1) + timedelta(days=i)
        signed = contracts.start_before(expires, months)
        assert len(mm.span(contracts.first_bill(signed), contracts.last_bill(expires))) == months
        assert contracts.term(signed, expires) == months


@pytest.mark.parametrize("signed, expires, since", [
    (D(2027, 4, 16), D(2029, 4, 15), D(2027, 4, 16)),   # от деня след края
    (D(2027, 4, 1), None, D(2027, 4, 1)),               # малко по-рано, и е без срок
    (D(2029, 1, 1), D(2030, 12, 31), D(2029, 1, 1)),    # след време
    (D(2025, 4, 16), D(2028, 4, 15), D(2027, 4, 16)),   # само краят е преместен: подновен е от деня след стария
    (D(2025, 4, 16), D(2027, 4, 30), None),             # краят е поправен с дни
    (D(2025, 4, 16), D(2026, 4, 15), None), (D(2025, 4, 16), None, None),  # станал е безсрочен
    (D(2025, 6, 1), D(2027, 5, 31), None), (D(2026, 4, 16), D(2028, 4, 15), None), (None, D(2027, 4, 15), None)])
def test_correction_is_told_from_the_next_contract(signed, expires, since):
    assert contracts.renewed_from(CONTRACT, signed, expires) == since
    assert contracts.renewed_from(contract(D(2025, 4, 16), None), signed, expires) is None  # безсрочният няма край


def test_contract_saved_without_a_change_is_not_the_next_one():
    for signed, days in ((D(2025, 4, 16), 20), (D(2025, 4, 16), 364), (None, 0)):
        mine = contract(signed, (signed or D(2027, 4, 15)) + timedelta(days=days))
        assert contracts.renewed_from(mine, mine["signed"], mine["expires"]) is None
    unknown = contract(None, D(2027, 4, 15))
    assert contracts.renewed_from(unknown, None, D(2028, 4, 15)) == D(2027, 4, 16)
    assert contracts.renewed_from(unknown, D(2025, 4, 16), D(2027, 4, 15)) is None  # само се допълва началото


@pytest.mark.parametrize("signed, expires, text", [
    (D(2025, 4, 16), D(2027, 4, 15), "24 месеца"), (D(2026, 10, 15), D(2027, 4, 20), "6 месеца и 6 дни"),
    (D(2026, 1, 1), D(2026, 1, 31), "1 месец"), (D(2026, 1, 1), D(2026, 2, 1), "1 месец и 1 ден"),
    (D(2026, 1, 1), D(2026, 1, 20), "20 дни")])
def test_length_is_exact(signed, expires, text):
    assert contracts.length(signed, expires) == text


@pytest.mark.parametrize("months, asked", [
    ({}, "2026-12"),                                # още нищо не е въвеждано: пита само за сега
    ({"_2026_12": 10.0}, None),
    ({"_2026_11": 10.0}, "2026-12"),
    ({"_2026_10": 10.0}, "2026-11"),                # само ноември е пропуснат
    ({"_2026_03": 15.3}, "2026-12"),                # един отделен месец не е редица, не разпитва назад
    ({"_2026_10": 10.0, "_2026_12": 9.0}, "2026-11"),
    ({"_2026_12": 10.0, "_2027_01": 10.0}, None)])
def test_which_month_is_asked_for(months, asked):
    assert payments.awaited(paid(**months), TODAY) == asked


# ---------- договорите ----------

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


def test_bill_of_the_month_when_the_operator_changes(store):
    """Старият е до 15.04, новият от 16.04: сметката за април е още по стария, а тази за май по новия."""
    store.save_contract("phone", "common", "Yettel", D(2025, 4, 16), D(2027, 4, 15))
    store.save_contract("phone", "common", "A1", D(2027, 4, 16), D(2029, 4, 15))
    every = store.contracts()
    assert [contracts.operator_in(every, *PHONE, m) for m in ("2027-04", "2027-05")] == ["Yettel", "A1"]


def test_contract_signed_in_advance_starts_on_its_day(store):
    store.save_contract("phone", "common", "Yettel", D(2025, 2, 11), D(2027, 2, 11))
    store.save_contract("phone", "common", "A1", D(2027, 2, 11), D(2029, 2, 11))
    every = store.contracts()
    assert contracts.current(every, "phone", "common", TODAY)["operator"] == "Yettel"
    assert contracts.current(every, "phone", "common", D(2027, 2, 11))["operator"] == "A1"
    now = contracts.current(every, "phone", "common", TODAY)
    assert contracts.following(every, now)["operator"] == "A1"
    assert not contracts.is_urgent(every, now, TODAY)  # подновен е, няма за какво да напомня


def test_contract_with_an_unknown_start_finds_its_place():
    """Знае се само краят. Договорът пак е след досегашния, а не преди всички, и не го измества, преди да е дошъл."""
    after, always = contract(None, D(2029, 4, 15), "A1", id=2), contract(None, None, "Vivacom", id=3)
    every = [after, CONTRACT, always]
    assert [c["operator"] for c in contracts.history(every, *PHONE)] == ["Vivacom", "Yettel", "A1"]
    assert contracts.current(every, *PHONE, TODAY) == CONTRACT and contracts.following(every, CONTRACT) == after
    assert contracts.runs_until(every, *PHONE) == D(2029, 4, 15) and max(phone(agreements=every)) == "2029-04"
    assert contracts.current([after], *PHONE, TODAY) == after


@pytest.mark.parametrize("day, text, urgent", [
    (D(2028, 3, 1), "още 14 месеца", False), (D(2027, 3, 24), "още 90 дни", False), (D(2027, 2, 22), "още 60 дни", True),
    (D(2026, 12, 25), "изтича утре", True), (TODAY, "изтича днес", True), (D(2026, 12, 23), "изтече вчера", True),
    (D(2026, 12, 14), "изтече преди 10 дни", True)])
def test_how_much_is_left(day, text, urgent):
    mine = contract(None, day)
    assert contracts.left(day, TODAY) == text and contracts.is_urgent([mine], mine, TODAY) == urgent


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


@pytest.mark.parametrize("typed, in_the_list, new", [
    ("yet", "Yettel", "yet"), ("v", "Vivacom", "v"),  # в списъка първите букви стигат, а ново име се пише цялото
    ("А1", "A1", "A1"), (" a 1", "A1", "A1"), ("VIVACOM", "Vivacom", "Vivacom"),
    (" Булсатком  ЕАД", "Булсатком ЕАД", "Булсатком ЕАД"), ("друг", forms.OTHER, "друг")])
def test_operator_is_recognised(typed, in_the_list, new):
    known = list(contracts.OPERATORS)
    assert forms.match_operator(typed, [*known, forms.OTHER]) == in_the_list
    assert contracts.same_operator(typed, known) == new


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
