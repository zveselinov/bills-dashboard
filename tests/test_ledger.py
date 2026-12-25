"""Кой месец колко струва."""
import random
from datetime import date, timedelta

import factory as f
import pandas as pd
import pytest

from bills import insights, ledger, usage
from bills import months as mm

D = date
TODAY = D(2026, 12, 23)


def amount(book, month, prop="lyulin", service=None):
    df = book.select(prop, [month])
    return df[df["service"] == service]["amount"].sum() if service else df["amount"].sum()


def forecast(month: str, number: str, **kw) -> str:
    start, end = mm.bounds(month)
    return f.toplo(number, start, end, real=False, due=end, currency="лв.", **kw)


def test_three_billing_calendars_give_the_same_month():
    assert list(mm.spread(D(2026, 11, 4), D(2026, 12, 3))) == ["2026-11"]    # ток
    assert list(mm.spread(D(2026, 10, 16), D(2026, 11, 15))) == ["2026-11"]  # вода
    assert list(mm.spread(D(2026, 11, 1), D(2026, 11, 30))) == ["2026-11"]   # парно


def test_long_period_is_split_by_days():
    shares = mm.spread(D(2026, 10, 5), D(2026, 11, 25))
    assert shares == {"2026-10": pytest.approx(27 / 52), "2026-11": pytest.approx(25 / 52)}


def test_annual_reconciliation_replaces_the_forecasts(store, load):
    """Годината струва колкото изравнителната плюс таксите, а не прогнозните плюс изравнителната."""
    months = mm.span("2024-05", "2025-04")
    heat = {m: 0.5 if m[5:] in ("11", "12", "01", "02", "03") else 0.0 for m in months}
    texts = [forecast(m, f"17000000{i:02d}", hot=0.1, heating=heat[m]) for i, m in enumerate(months, 10)]
    credited = [(f"{m[5:]}.{m[:4]}", f"17000000{i:02d}", round((0.1 + heat[m]) * 100 * 1.2, 2))
                for i, m in enumerate(months, 10)]
    annual = f.toplo_annual("1030000001", D(2024, 5, 1), D(2025, 4, 30), [
        (D(2024, 5, 1), D(2024, 6, 30), 0.0, 0.05, 100.0, 20), (D(2024, 7, 1), D(2025, 4, 30), 3.0, 0.4, 100.0, 20)],
        credited, issued=D(2025, 6, 30))
    load(*texts, annual)
    book = ledger.build(store.documents(), today=TODAY)
    leva = book.rows["amount"].sum() * 1.95583
    assert leva == pytest.approx((3.45 * 100) * 1.2 + 12 * 3 * 1.2, abs=0.05)
    heating = usage.heating(store.documents(), "lyulin")
    assert heating.heating["2024-08"] == 0 and heating.heating["2025-01"] == pytest.approx(0.6)
    assert sum(heating.hot_water.values()) == pytest.approx(0.45)


def test_annual_without_the_forecast_invoices_still_adds_up(store, load):
    credited = [(f"{(m - 1) % 12 + 1:02d}.{2023 + (m > 12)}", f"17000000{m:02d}", 50.0 + m) for m in range(5, 17)]
    load(f.toplo_annual("1030000001", D(2023, 5, 1), D(2024, 4, 30),
                        [(D(2023, 5, 1), D(2024, 4, 30), 3.0, 1.0, 100.0, 20)], credited, issued=D(2024, 6, 30)))
    book = ledger.build(store.documents(), today=TODAY)
    assert book.months[0] == "2023-05" and book.rows["amount"].sum() * 1.95583 == pytest.approx(480)


def test_missing_invoice_is_found_and_can_be_filled_by_hand(store, load):
    def water(n, start, end):
        return f.voda(f"01000000{n:02d}", start, end, 8, issued=end, due=end)
    load(water(1, D(2024, 6, 19), D(2024, 7, 18)), water(3, D(2024, 8, 21), D(2024, 9, 17)))
    book = ledger.build(store.documents(), today=TODAY)
    assert book.missing == {"2024-08": [("lyulin", "water")]}
    assert book.last_complete() == "2024-09" and book.last_complete(months=["2024-07", "2024-08"]) == "2024-07"
    by_hand = [{"month": "2024-08", "service": "water", "property": "lyulin", "label": "", "amount": 12.0}]
    book = ledger.build(store.documents(), expenses=by_hand, today=TODAY)
    assert not book.missing and amount(book, "2024-08") == 12.0


@pytest.fixture
def two_flats(store, load):
    """Люлин от януари 2026, Овча купел от октомври 2026."""
    for m in mm.span("2026-01", "2026-11"):
        start, end = mm.bounds(m)
        load(f.electrohold(f"04000{m.replace('-', '')}", start, end, issued=end, due=end))
    for m in ("2026-10", "2026-11"):
        start, end = mm.bounds(m)
        load(f.voda(f"01{m.replace('-', '')}00", start, end, 2, issued=end, due=end, account="2000000002", address=f.OVCHA))
    return store.documents()


def plan(service, prop, value, per="month", since="2026-03", speed=None):
    return {"service": service, "property": prop, "amount": value, "per": per, "speed_mbps": speed, "valid_from": since}


def test_new_price_does_not_rewrite_old_months(two_flats):
    prices = [plan("phone", "common", 10.0), plan("phone", "common", 12.5, since="2026-09")]
    book = ledger.build(two_flats, prices, today=TODAY)
    assert [amount(book, m, "common") for m in ("2026-08", "2026-09", "2026-11")] == [10.0, 12.5, 12.5]
    first = book.select("common", ["2026-01"]).iloc[0]
    assert (first["amount"], first["source"]) == (10.0, "assumed")  # преди началната дата: приета и обозначена


def test_price_zero_stops_the_cost(two_flats):
    prices = [plan("phone", "common", 10.0), plan("phone", "common", 0.0, since="2026-10")]
    book = ledger.build(two_flats, prices, today=TODAY)
    assert book.select("common")["month"].max() == "2026-09"


def test_new_cost_does_not_appear_in_the_months_before_it(two_flats):
    """„Важи от“ е началото му, освен ако изрично не е отбелязано, че е плащан и преди."""
    new = plan("other", "common", 5.0, since="2026-11")
    book = ledger.build(two_flats, [{**new, "backfill": 0}], today=TODAY)
    assert book.select("common")["month"].tolist() == ["2026-11"]
    book = ledger.build(two_flats, [{**new, "backfill": 1}], today=TODAY)
    assert book.select("common")["month"].min() == "2026-01"


def test_one_month_can_be_overridden(two_flats):
    book = ledger.build(two_flats, [plan("phone", "common", 10.0)], {("phone", "common", "2026-07"): 25.4}, today=TODAY)
    assert amount(book, "2026-07", "common") == 25.4 and amount(book, "2026-08", "common") == 10.0


def test_payment_without_a_regular_price_is_counted(two_flats):
    book = ledger.build(two_flats, [], {("phone", "common", "2026-07"): 25.4}, today=TODAY)
    assert amount(book, "2026-07", "common") == 25.4 and amount(book, "2026-08", "common") == 0.0


def test_costs_do_not_start_before_the_flat_does(two_flats):
    book = ledger.build(two_flats, [plan("internet", "ovcha_kupel", 60.0, "year", since="2026-11")], today=TODAY)
    months = book.select("ovcha_kupel")
    assert set(months["month"]) == {"2026-10", "2026-11"}
    assert months[months["service"] == "internet"]["amount"].tolist() == [5.0, 5.0]


def test_one_off_cost_before_the_first_invoice_is_not_lost(two_flats):
    repair = [{"month": "2025-11", "service": "other", "property": "lyulin", "label": "Ремонт", "amount": 300.0}]
    book = ledger.build(two_flats, expenses=repair, today=TODAY)
    assert book.months[0] == "2025-11" and amount(book, "2025-11") == 300.0


def test_older_bill_written_by_hand_is_not_a_complete_month(two_flats):
    """Вписана е само водата за ноември 2025. Токът започва от януари, затова дотогава месеците не са пълни."""
    water = [{"month": "2025-11", "service": "water", "property": "lyulin", "label": "", "amount": 9.0}]
    book = ledger.build(two_flats, expenses=water, today=TODAY)
    assert book.starts["lyulin"] == "2025-11" and book.late_services(book.months, "lyulin") == {
        ("lyulin", "electricity"): "2026-01"}
    assert "2025" not in insights.by_year(book)
    average = insights.average(book, book.months, "lyulin")
    assert (average.amount, len(average.months), average.full) == (pytest.approx(20.4), 11, True)  # само 2026


@pytest.mark.parametrize("price", [50.0, 5000.0])
def test_one_off_cost_does_not_make_an_unfinished_month_complete(two_flats, price):
    """Ремонт през декември, преди да е дошла нито една фактура за него. Декември още не е „последният пълен месец“."""
    repair = [{"month": "2026-12", "service": "other", "property": "lyulin", "label": "Ремонт", "amount": price}]
    plain = ledger.build(two_flats, [plan("phone", "common", 10.0)], today=TODAY)
    book = ledger.build(two_flats, [plan("phone", "common", 10.0)], expenses=repair, today=TODAY)
    assert book.months[-1] == "2026-12" and amount(book, "2026-12") == price
    assert sorted(book.missing_in("2026-12")) == [("lyulin", "electricity"), ("ovcha_kupel", "water")]
    assert book.last_complete() == plain.last_complete() == "2026-11"
    assert insights.next_year(book, [], []) == insights.next_year(plain, [], [])


@pytest.mark.parametrize("service", ["other", "water"])
def test_cost_in_the_future_waits_for_its_month(two_flats, service):
    later = [{"month": "2027-03", "service": service, "property": "lyulin", "label": "", "amount": 50.0}]
    book = ledger.build(two_flats, expenses=later, today=TODAY)
    assert book.months[-1] == "2026-11" and not book.missing and 50.0 not in book.rows["amount"].tolist()
    assert ledger.build([], expenses=later, today=TODAY).months == ["2026-12"]  # нищо друго не е въведено
    assert ledger.build([], [plan("phone", "common", 10.0, since="2027-02") | {"backfill": 0}], today=TODAY).rows.empty


@pytest.mark.parametrize("amounts, this_year, years", [
    ([], 2026, [2026]), ([{}, {}], 2026, [2026]),
    ([{2026: 19.0}, {}], 2026, [2026]),                         # едната сума още липсва
    ([{2026: 19.0}, {2026: 40.0}], 2026, [2026, 2027]),         # попълнена е: идва и 2027
    ([{2026: 19.0, 2027: 20.0}, {2026: 40.0}], 2026, [2026, 2027]),
    ([{2026: 19.0, 2027: 20.0}, {2026: 40.0, 2027: 41.0}], 2026, [2026, 2027, 2028]),
    ([{2026: 19.0}, {2026: 40.0}], 2028, [2026, 2027, 2028]),   # новата година е тук, макар че 2027 е пропусната
    ([{2026: 19.0, 2027: 0.0}, {2026: 40.0, 2027: 41.0, 2028: 42.0}], 2027, [2026, 2027, 2028, 2029]),  # колата е продадена
    ([{2026: 19.0}, {2027: 40.0}], 2027, [2026, 2027])])
def test_next_tax_year_comes_when_the_last_one_is_filled(amounts, this_year, years):
    assert ledger.tax_years([{"amounts": a} for a in amounts], this_year) == years


def test_taxes(two_flats):
    taxes = [{"property": "lyulin", "amounts": {2026: 48.0}}, {"property": "ovcha_kupel", "amounts": {2026: 6.0}}]
    book = ledger.build(two_flats, taxes=taxes, today=TODAY)
    assert amount(book, "2026-01", "lyulin", "tax") == 4.0
    assert amount(book, "2026-10", "ovcha_kupel", "tax") == 0.5  # на 12, макар сметките му да са от октомври
    assert ledger.tax_amount(taxes[0], 2027) == (48.0, True)     # още не е въведен: последният известен
    assert ledger.tax_amount({"amounts": {2026: 48.0, 2027: 51.0}}, 2027) == (51.0, False)
    assert ledger.tax_amount({"amounts": {2026: 48.0, 2027: 0.0}}, 2027) == (0.0, False)


def test_taxes_before_the_first_entered_year_are_assumed(store, load):
    """Въведена е само 2026. Без това 2025 изглежда по-евтина, макар че данък е имало."""
    for year in (2025, 2026):
        end = D(year, 12, 3)
        load(f.electrohold(f"040000{year}", D(year, 11, 4), end, issued=end, due=end))
    load(f.voda("0100000001", D(2026, 10, 5), D(2026, 11, 4), 2, issued=TODAY, due=TODAY, account="2000000002",
                address=f.OVCHA))
    taxes = [{"property": p, "amounts": {2026: 12.0}} for p in ("lyulin", "common", "ovcha_kupel")]
    book = ledger.build(store.documents(), taxes=taxes, today=TODAY)
    tax = book.rows[book.rows["service"] == "tax"].set_index(["property", "month"])["source"]
    assert (tax["lyulin", "2025-11"], tax["lyulin", "2026-01"]) == ("assumed", "fixed")
    assert tax["common", "2025-12"] == "assumed"
    assert ("ovcha_kupel", "2025-12") not in tax and tax["ovcha_kupel", "2026-01"] == "fixed"  # през 2025 още го е нямало


def test_excel_only_fills_the_gaps(two_flats):
    def old(month, service, value, prop="lyulin"):
        return {"month": month, "property": prop, "service": service, "amount": value, "qty": None}
    excel = pd.DataFrame([old("2025-12", "electricity", 30.0), old("2026-01", "electricity", 999.0),
                          old("2025-12", "phone", 11.0, "common"), old("2026-05", "phone", 999.0, "common"),
                          old("2025-12", "tax", 5.0, "common"), old("2026-05", "tax", 999.0, "common")])
    book = ledger.build(two_flats, [plan("phone", "common", 10.0, since="2026-01")],
                        taxes=[{"property": "lyulin", "amounts": {2026: 48.0}}], excel=excel, today=TODAY)
    assert 999.0 not in book.rows["amount"].tolist()
    assert amount(book, "2025-12") == 30.0 and amount(book, "2025-12", "common") == 16.0


def test_year_over_year_splits_price_and_usage(store, load):
    def power(number, year, kwh, rate):
        return f.electrohold(number, D(year, 7, 4), D(year, 8, 3), issued=D(year, 8, 9), due=D(year, 8, 20),
                             day=((kwh, rate),), night=((0, 0.05),))
    load(power("0400000001", 2025, 100, 0.10), power("0400000002", 2026, 150, 0.12),
         f.electrohold("0400000003", D(2026, 8, 4), D(2026, 9, 3), issued=D(2026, 9, 9), due=D(2026, 9, 20)))
    book = ledger.build(store.documents(), today=TODAY)
    (change,) = insights.year_over_year(book, mm.span("2025-10", "2026-09"))
    assert change.months == ["2026-07"]  # август 2025 липсва, затова август 2026 не се сравнява
    assert change.from_usage + change.from_price == pytest.approx(change.diff)
    assert change.from_usage == pytest.approx(50 * 0.13 * 1.2) and change.from_price == pytest.approx(150 * 0.02 * 1.2)


def test_upcoming_payments(store, load):
    load(f.voda("0100000001", D(2026, 10, 16), D(2026, 11, 15), 8, issued=D(2026, 11, 26), due=D(2026, 12, 26),
                old_balance=-8.67),
         f.toplo("1600000001", D(2026, 11, 1), D(2026, 11, 30), due=D(2027, 1, 14)),
         f.toplo("1600000002", D(2026, 10, 1), D(2026, 10, 31), due=D(2026, 12, 15)))
    due = insights.upcoming(store.documents(), TODAY)
    assert [d["number"] for d in due] == ["0100000001", "1600000001"]
    assert due[0]["to_pay_eur"] == pytest.approx(8.13)  # надплатеното се приспада
    store.set_paid(due[0]["id"], True)
    assert len(insights.upcoming(store.documents(), TODAY)) == 1


def test_overdue_is_shown_only_once_payments_are_marked(store, load):
    """Който не отбелязва плащанията, не бива всяка минала фактура да му свети като просрочена."""
    def heat(n, month, due):
        return f.toplo(f"160000000{n}", *mm.bounds(month), due=due)
    load(heat(1, "2026-08", D(2026, 11, 30)), heat(2, "2026-09", D(2026, 12, 5)), heat(3, "2026-10", D(2026, 12, 15)),
         heat(4, "2026-11", D(2027, 1, 14)))

    def shown(today=TODAY):
        return [d["number"][-1] for d in insights.upcoming(store.documents(), today)]
    assert shown() == ["4"]
    (second,) = [d["id"] for d in store.documents() if d["number"].endswith("2")]
    store.set_paid(second, True)
    assert shown() == ["3", "4"]  # от първата отбелязана нататък; за по-старата не се знае
    assert shown(D(2027, 1, 14)) == ["3", "4"] and shown(D(2027, 1, 15)) == ["4"]  # помни се 30 дни
    assert insights.upcoming(store.documents(), TODAY, "ovcha_kupel") == []


def test_first_mark_keeps_the_bills_that_were_due_sooner(store, load):
    """Парното се плаща първо заради отстъпката. Токът е с по-близък срок и на другия ден не бива да изчезне."""
    load(f.electrohold("0400000001", D(2026, 11, 1), D(2026, 11, 30), issued=D(2026, 12, 14), due=D(2026, 12, 29)),
         f.toplo("1600000001", D(2026, 11, 1), D(2026, 11, 30), due=D(2027, 1, 14)))
    heating = next(d["id"] for d in store.documents() if d["provider"] == "toplofikacia")

    def shown(today):
        return [d["service"] for d in insights.upcoming(store.documents(), today)]
    assert shown(D(2026, 12, 30)) == ["heating"]  # още нищо не е отбелязано
    store.set_paid(heating, True)
    assert shown(D(2026, 12, 30)) == ["electricity"] and shown(D(2027, 1, 29)) == []
    assert next(d for d in store.documents() if d["id"] == heating)["paid_on"] == date.today()
    with store._db() as db:  # отбелязана от по-стара версия: денят не се знае, важи срокът ѝ
        db.execute("UPDATE documents SET paid = 1 WHERE id = ?", (heating,))
    assert shown(D(2026, 12, 30)) == [] and shown(D(2026, 12, 29)) == ["electricity"]
    store.set_paid(heating, False)
    assert shown(D(2026, 12, 30)) == ["heating"]


def test_unpaid_old_balance_is_not_counted_twice(store, load):
    """Октомври още не е платен и влиза като старо салдо в ноември. Той обаче си има свой ред."""
    load(f.voda("0100000001", D(2026, 9, 16), D(2026, 10, 15), 8, issued=D(2026, 10, 26), due=D(2026, 12, 24)),
         f.voda("0100000002", D(2026, 10, 16), D(2026, 11, 15), 8, issued=D(2026, 11, 26), due=D(2026, 12, 26),
                old_balance=16.8))
    assert [d["to_pay_eur"] for d in insights.upcoming(store.documents(), TODAY)] == [16.8, 16.8]


def test_heating_discount_ends_before_the_due_date(store, load):
    load(f.toplo("1600000001", D(2026, 11, 1), D(2026, 11, 30), hot=0.5, fee=10.0, due=D(2027, 1, 14)))
    (bill,) = insights.upcoming(store.documents(), TODAY)
    assert bill["discount"].until == D(2026, 12, 30) and bill["due_date"] == D(2027, 1, 14)
    assert bill["discount"].amount == pytest.approx(0.03 * 0.5 * 100 * 1.2)  # без таксата за дялово разпределение
    (bill,) = insights.upcoming(store.documents(), D(2026, 12, 31))
    assert bill["discount"] is None


@pytest.fixture
def power_for_december(two_flats, store, load):
    """Токът за декември е дошъл, водата в Овча купел още не е."""
    load(f.electrohold("0400202612", D(2026, 12, 1), D(2026, 12, 31), issued=D(2027, 1, 10), due=D(2027, 1, 25),
                       day=((150, 0.1),)))
    return store.documents()


RENT = [plan("entrance", "ovcha_kupel", 40.0, since="2026-10"), plan("entrance", "lyulin", 20.0, since="2026-01")]


def test_bill_that_has_not_come_is_not_a_saving(power_for_december):
    """Водата за декември още я няма. „По-малко от ноември“ заради нея би било лъжа, а токът наистина е повече."""
    book = ledger.build(power_for_december, RENT, today=D(2027, 1, 12))
    assert book.last_complete() == "2026-12" and book.missing_in("2026-12") == [("ovcha_kupel", "water")]
    step = insights.month_step(book, "2026-12")
    more = amount(book, "2026-12", service="electricity") - amount(book, "2026-11", service="electricity")
    assert (step.property, step.service) == ("lyulin", "electricity")
    assert step.diff == step.driver_diff == pytest.approx(more) and more > 0
    assert insights.month_step(book, "2026-12", "ovcha_kupel").diff == 0  # само таксата, водата не се сравнява


def test_unfinished_month_is_not_compared(power_for_december):
    small = [plan("entrance", "ovcha_kupel", 2.0, since="2026-10")]  # с малка такса липсващата вода вече тежи
    book = ledger.build(power_for_december, small, today=D(2027, 1, 12))
    assert not book.is_complete("2026-12", "ovcha_kupel") and insights.month_step(book, "2026-12", "ovcha_kupel") is None
    book = ledger.build([d for d in power_for_december if d["unit"] == "kWh" or d["period_end"] < D(2026, 11, 1)],
                        RENT, today=D(2027, 1, 12))
    assert insights.month_step(book, "2026-12").diff > 0  # и предишният месец може да е без нея


def test_total_for_twelve_months_does_not_drop_with_the_first_new_bill(two_flats, store, load):
    """На 31.12 идва само водата за декември. С нея „12 месеца“ би изгубило цял януари, а декември е почти празен."""
    before = ledger.build(two_flats, RENT, today=D(2026, 12, 30))
    load(f.voda("0120261200", D(2026, 12, 1), D(2026, 12, 31), 2, issued=D(2026, 12, 31), due=D(2027, 1, 20),
                account="2000000002", address=f.OVCHA))
    after = ledger.build(store.documents(), RENT, today=D(2026, 12, 31))
    assert after.months[-1] == "2026-12" and before.last_year() == after.last_year() == mm.span("2025-12", "2026-11")
    assert after.last_year("ovcha_kupel") == mm.span("2026-01", "2026-12")  # там са всички


def test_average_with_the_new_flat(two_flats):
    book = ledger.build(two_flats, RENT, today=TODAY)
    everything = insights.average(book, book.months)
    assert everything.amount == pytest.approx(book.rows["amount"].sum() / 11) and everything.full
    flats, together = insights.since_new_flat(book, book.months)
    assert flats == ["ovcha_kupel"] and together.months == ["2026-10", "2026-11"]
    assert together.amount == pytest.approx((book.total("2026-10") + book.total("2026-11")) / 2)
    assert insights.since_new_flat(book, ["2026-10", "2026-11"]) is None  # през целия период е там
    assert insights.since_new_flat(book, mm.span("2026-01", "2026-09")) is None


def test_forecast_can_be_checked_with_a_calculator(two_flats):
    """Всеки ред е количество по цена плюс такси, или дванайсет месечни суми. Сборът им е прогнозата."""
    prices = [plan("phone", "common", 10.0), plan("phone", "common", 12.0, since="2027-03"), *RENT]
    taxes = [{"property": "lyulin", "amounts": {2026: 48.0, 2027: 60.0}}]
    book = ledger.build(two_flats, prices, taxes=taxes, today=TODAY)
    lines = {(x.property, x.service): x for x in insights.forecast(book, prices, taxes)}
    power = lines["lyulin", "electricity"]
    assert {p.name: p.qty for p in power.parts} == {"day": 1100, "night": 550} and power.known == 11
    whole = sum(p.qty * p.price for p in power.parts) + power.rest
    assert power.amount == pytest.approx(whole * 12 / 11)
    assert power.amount == pytest.approx(12 * amount(book, "2026-11", service="electricity"))
    assert lines["ovcha_kupel", "water"].known == 2 and lines["common", "phone"].monthly == (10.0,) * 3 + (12.0,) * 9
    assert lines["lyulin", "tax"].monthly == (4.0,) + (5.0,) * 11 and lines["lyulin", "tax"].amount == pytest.approx(59)
    assert sum(x.amount for x in lines.values()) == pytest.approx(insights.next_year(book, prices, taxes))


def test_tax_known_only_for_a_later_year_counts_the_same_everywhere(two_flats):
    """Нов обект, въведен направо за 2027. Таблото го приема и за 2026, затова и другите страници."""
    taxes = [{"property": "lyulin", "amounts": {2027: 60.0}}]
    book = ledger.build(two_flats, taxes=taxes, today=TODAY)
    assert amount(book, "2026-11", service="tax") == 5.0
    (cost,) = insights.fixed_costs([], taxes, "2026-12", starts=book.starts)
    assert (cost.yearly, cost.since) == (60.0, "2027")
    (line,) = [x for x in insights.forecast(book, [], taxes) if x.service == "tax"]
    assert line.monthly == (5.0,) * 12
    later = [{"property": "ovcha_kupel", "amounts": {2028: 9.0}}]  # през 2025 апартамента още го е нямало
    assert insights.fixed_costs([], later, "2025-12", starts=book.starts) == []
    alone = ledger.build([], taxes=taxes, today=TODAY)  # само данък, без нито една фактура
    now = alone.months[-1]
    assert amount(alone, now) == 5.0 == insights.fixed_costs([], taxes, now, starts=alone.starts)[0].monthly


def test_next_year_counts_the_new_flat_for_twelve_months(two_flats):
    """Люлин има 11 месеца, Овча купел 2. Досегашното е 11 + 2, напред са 12 + 12."""
    book = ledger.build(two_flats, today=TODAY)
    one, other = amount(book, "2026-11"), amount(book, "2026-11", "ovcha_kupel")
    assert insights.next_year(book, [], []) == pytest.approx(12 * (one + other))
    assert insights.next_year(book, [], [], "ovcha_kupel") == pytest.approx(12 * other)
    assert book.rows["amount"].sum() == pytest.approx(11 * one + 2 * other)


def test_next_year_uses_the_prices_already_known(two_flats):
    """Декември по старата цена, единайсет месеца по новата; ремонтът не се повтаря всяка година."""
    prices = [plan("phone", "common", 10.0), plan("phone", "common", 12.0, since="2027-01")]
    taxes = [{"property": "lyulin", "amounts": {2026: 48.0, 2027: 60.0}}]
    repair = [{"month": "2026-08", "service": "other", "property": "lyulin", "label": "Ремонт", "amount": 300.0}]
    plain = insights.next_year(ledger.build(two_flats, today=TODAY), [], [])
    book = ledger.build(two_flats, prices, taxes=taxes, expenses=repair, today=TODAY)
    assert insights.next_year(book, prices, taxes) == pytest.approx(plain + 10 + 11 * 12 + 4 + 11 * 5)
    assert insights.next_year(book.only(["phone"]), prices, taxes) == pytest.approx(10 + 11 * 12)
    assert insights.next_year(book, prices, taxes, "common") == pytest.approx(10 + 11 * 12)


def test_next_year_takes_the_amounts_entered_in_advance(two_flats):
    """Телефонът за януари вече е въведен: 25 вместо 10. Въведеното за друг апартамент или за минал месец не го пипа."""
    prices = [plan("phone", "common", 10.0), plan("internet", "lyulin", 5.0)]
    plain = insights.next_year(ledger.build(two_flats, today=TODAY), [], [])
    entered = {("phone", "common", "2027-01"): 25.0, ("phone", "common", "2026-08"): 99.0,
               ("internet", "lyulin", "2027-02"): 0.0}
    book = ledger.build(two_flats, prices, entered, today=TODAY)
    assert insights.next_year(book, prices, [], overrides=entered) == pytest.approx(plain + 11 * 10 + 25 + 11 * 5)
    assert insights.next_year(book, prices, [], "lyulin", entered) == pytest.approx(
        insights.next_year(book, [], [], "lyulin") + 11 * 5)


def test_next_year_counts_a_new_cost_only_from_its_first_month(two_flats):
    new = plan("other", "common", 5.0, since="2027-03")
    plain = insights.next_year(ledger.build(two_flats, today=TODAY), [], [])
    book = ledger.build(two_flats, [new], today=TODAY)
    assert insights.next_year(book, [{**new, "backfill": 0}], []) == pytest.approx(plain + 9 * 5)  # март – ноември
    assert insights.next_year(book, [{**new, "backfill": 1}], []) == pytest.approx(plain + 12 * 5)


def test_next_year_is_silent_when_heating_covers_only_the_winter(store, load):
    for m in ("2026-10", "2026-11"):
        start, end = mm.bounds(m)
        load(f.toplo(f"16{m.replace('-', '')}00", start, end, heating=1.0, due=end))
    book = ledger.build(store.documents(), today=TODAY)
    assert insights.next_year(book, [], []) is None


@pytest.mark.parametrize("seed", range(5))
def test_every_invoice_is_counted_exactly_once(store, load, seed):
    """Каквито и да са периодите, сборът в книгата е сборът на фактурите, до стотинка."""
    rng, texts, start = random.Random(seed), [], D(2025, 1, 5)
    for i in range(12):
        end = start + timedelta(days=rng.choice((27, 30, 33, 61, 95)))
        texts.append(f.voda(f"01000000{i + 10}", start, end, rng.randint(-3, 12), issued=end, due=end,
                            currency=rng.choice(("лв", "евро"))))
        start = end + timedelta(days=1)
    load(*texts)
    docs = store.documents()
    book = ledger.build(docs, today=TODAY)
    assert book.rows["amount"].sum() == pytest.approx(sum(d["total_eur"] for d in docs))
    assert book.rows["qty"].sum() == pytest.approx(sum(d["consumption"] for d in docs))
    assert not book.missing


def test_only_real_reports_enter_the_weather_comparison(store, load):
    load(f.toplo("1600000001", D(2026, 11, 1), D(2026, 11, 30), heating=0.6, building=0.1, due=D(2027, 1, 14),
                 degree_days=350),
         forecast("2025-11", "1600000002", heating=0.6))
    (month,) = insights.heating_months(store.documents(), "lyulin")
    assert month.mwh == pytest.approx(0.7) and month.per_degree_day == pytest.approx(0.002)


def test_small_late_invoice_does_not_hide_the_month(two_flats, store, load):
    """Токът за декември е дошъл, водата (2 от общо 60 евро) още не е."""
    load(f.electrohold("0400202612", D(2026, 12, 1), D(2026, 12, 31), issued=D(2027, 1, 10), due=D(2027, 1, 25)))
    prices = [plan("entrance", "ovcha_kupel", 40.0, since="2026-10")]
    book = ledger.build(store.documents(), prices, today=D(2027, 1, 12))
    assert book.missing == {"2026-12": [("ovcha_kupel", "water")]}
    assert book.last_complete() == "2026-12" and book.is_complete("2026-12", "ovcha_kupel")
    assert not ledger.build(store.documents(), today=D(2027, 1, 12)).is_complete("2026-12", "ovcha_kupel")


def test_credit_note_does_not_make_the_month_incomplete(store, load):
    """Изравняване на водата в полза на клиента: месецът е отрицателен, но си има фактура."""
    load(f.voda("0100000001", D(2026, 10, 16), D(2026, 11, 15), -4, issued=D(2026, 11, 26), due=D(2026, 12, 26)))
    book = ledger.build(store.documents(), today=TODAY)
    assert book.total("2026-11") < 0 and book.last_complete() == "2026-11"


def test_filter_by_service(two_flats):
    book = ledger.build(two_flats, [plan("phone", "common", 10.0)], today=TODAY)
    phone = book.only(["phone"])
    assert set(phone.rows["service"]) == {"phone"} and not phone.covered
    assert insights.by_year(phone)["2026"]["11"] == 10.0


def test_year_comparison_skips_months_without_all_bills(store, load):
    """Парно има от 2025, ток чак от 2026: сборът за 2025 би бил привидно нисък."""
    for year in (2025, 2026):
        for m in (10, 11):
            start, end = mm.bounds(f"{year}-{m}")
            load(f.toplo(f"1600{year}{m}", start, end, due=end))
            if year == 2026:
                load(f.electrohold(f"0400{year}{m}", start, end, issued=end, due=end))
    book = ledger.build(store.documents(), today=TODAY)
    assert list(insights.by_year(book)) == ["2026"]
    assert list(insights.by_year(book.only(["heating"]))) == ["2025", "2026"]
