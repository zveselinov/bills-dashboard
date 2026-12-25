"""Потреблението и цените: в мерките от фактурите, по тарифи и без случайни скокове."""
from datetime import date

import factory as f
import pytest

from bills import insights, ledger, prices, usage
from bills import months as mm

D = date
TODAY = D(2026, 12, 24)


def power(n, month, day, night, meter, rates=(0.1, 0.05), prop=f.LYULIN, client="300000000001"):
    start, end = mm.bounds(month)
    return f.electrohold(f"04000000{n:02d}", start, end, issued=end, due=end, day=((day, rates[0]),),
                         night=((night, rates[1]),), meter=meter, address=prop, client=client)


# ---------- последната фактура, както е на хартията ----------

def test_electricity_lines_are_the_dials_on_the_invoice(store, load):
    load(power(1, "2026-09", 100, 40, (1000, 500)), power(2, "2026-10", 120, 50, (1100, 540)))
    docs = store.documents()
    last = usage.last_invoice(docs, "electricity", "lyulin", ["2026-09", "2026-10"])
    assert last["number"] == "0400000002" and [(x.name, x.old, x.new, x.qty) for x in usage.lines(last)] == [
        ("Дневна", 1100, 1220, 120), ("Нощна", 540, 590, 50)]
    assert usage.last_invoice(docs, "electricity", "lyulin", ["2026-09"])["number"] == "0400000001"
    assert usage.last_invoice(docs, "electricity", "lyulin", ["2026-08"]) is None
    assert usage.readings(docs, "electricity", "lyulin") == {
        "Дневна": {"2026-09": 1100, "2026-10": 1220}, "Нощна": {"2026-09": 540, "2026-10": 590}}


def test_heating_lines_add_up_to_the_invoice(store, load):
    start, end = mm.bounds("2026-11")
    load(f.toplo("1600000001", start, end, hot=0.2, heating=0.5, building=0.1, fee=4.0, due=end),
         f.toplo_note("1800000001", "1600000001", end, "11.2026г. - 11.2026г.", heating=0.05, issued=D(2026, 12, 20)))
    last = usage.last_invoice(store.documents(), "heating", "lyulin", ["2026-11"])
    lines = usage.lines(last)
    assert last["doc_type"] == "invoice"  # известието е поправка, а не месец
    assert [(x.name, x.qty) for x in lines] == [
        ("Отопление на имота", 0.5), ("Сградна инсталация", 0.1), ("Топла вода", 0.2), ("Дялово разпределение", None)]
    assert sum(x.amount for x in lines) == pytest.approx(last["total_eur"]) and lines[-1].amount == pytest.approx(4.8)


def test_month_is_in_the_unit_of_the_invoice(store, load):
    start, end = mm.bounds("2026-10")
    load(power(2, "2026-10", 120, 50, (1100, 540)),
         f.toplo("1600000001", start, end, hot=0.2, heating=0.5, building=0.1, due=end),
         f.voda("0100000001", start, end, 6, issued=end, due=end,
                meters=[("10000001", start, 1, "реален", end, 7, "реален")]))
    docs = store.documents()
    assert {s: usage.monthly(docs, s, "lyulin")["2026-10"] for s in ("electricity", "water", "heating")} == {
        "electricity": 170, "water": 6, "heating": pytest.approx(0.8)}


# ---------- цени ----------

def test_parts_add_up_to_the_invoice_and_the_price_is_the_common_one(store, load):
    """На 1 юли цената се сменя по средата на периода: 90 kWh са по старата и 10 по новата."""
    load(f.electrohold("0400000001", D(2026, 6, 4), D(2026, 7, 3), issued=D(2026, 7, 9), due=D(2026, 7, 20),
                       day=((90, 0.1), (10, 0.2)), night=((50, 0.05),)))
    (doc,) = store.documents()
    parts = {p.name: p for p in prices.parts(doc)}
    assert sum(p.amount for p in parts.values()) == pytest.approx(doc["total_eur"])
    assert (parts["day"].qty, parts["night"].qty) == (100, 50)
    assert parts["day"].price == pytest.approx(0.13 * 1.2) and parts["night"].price == pytest.approx(0.08 * 1.2)


def test_more_daytime_electricity_is_not_a_price_rise(store, load):
    """Същите 140 kWh и същите цени, но 40 от тях вече са дневни. Средната цена расте, тарифата не е мръднала."""
    load(power(1, "2025-10", 100, 40, (100, 50)), power(2, "2026-10", 140, 0, (900, 500)))
    docs = store.documents()
    (change,) = insights.year_over_year(ledger.build(docs, today=TODAY), ["2026-10"])
    assert change.diff == pytest.approx(40 * 0.05 * 1.2, abs=0.01) and abs(change.from_price) < 0.01
    found = usage.price_months(docs, "electricity", ["lyulin"])
    assert found["day"]["2025-10"] == pytest.approx(found["day"]["2026-10"])


def test_price_is_the_same_for_both_flats(store, load):
    load(power(1, "2026-10", 100, 40, (100, 50)),
         power(2, "2026-10", 10, 4, (0, 0), prop=f.NAMELESS, client="300000000002"),
         f.voda("0100000001", *mm.bounds("2026-10"), 2, issued=D(2026, 11, 1), due=D(2026, 12, 1), account="2000000002",
                address=f.OVCHA))
    docs = store.documents()
    assert {d["property"] for d in docs} == {"lyulin", "ovcha_kupel"}
    assert usage.price_months(docs, "electricity", ["lyulin", "ovcha_kupel"]) == {
        "day": {"2026-10": pytest.approx(0.156)}, "night": {"2026-10": pytest.approx(0.096)}}


# ---------- парно ----------

def test_heating_money_is_split_without_a_remainder(store, load):
    start, end = mm.bounds("2026-11")
    load(f.toplo("1600000001", start, end, hot=0.2, heating=0.5, building=0.1, fee=4.0, due=end),
         f.toplo_note("1800000001", "1600000001", end, "11.2026г. - 11.2026г.", heating=0.05, issued=D(2026, 12, 20)))
    docs = store.documents()
    heat, book = usage.heating(docs, "lyulin"), ledger.build(docs, today=TODAY)
    assert heat.hot_water_cost["2026-11"] == pytest.approx(0.2 * 120)
    assert heat.heating_cost["2026-11"] == pytest.approx(0.65 * 120) and heat.fees["2026-11"] == pytest.approx(4.8)
    whole = heat.hot_water_cost["2026-11"] + heat.heating_cost["2026-11"] + heat.fees["2026-11"]
    assert whole == pytest.approx(book.total("2026-11"))


def test_change_in_heating_tells_hot_water_from_radiators(store, load):
    for year, hot, rooms in ((2025, 0.1, 0.5), (2026, 0.4, 0.6)):
        start, end = mm.bounds(f"{year}-11")
        load(f.toplo(f"160000{year}", start, end, hot=hot, heating=rooms, due=end))
    docs = store.documents()
    (change,) = insights.year_over_year(ledger.build(docs, today=TODAY), ["2026-11"])
    assert insights.heating_split(docs, change) == (pytest.approx(0.3 * 120), pytest.approx(0.1 * 120))


def test_heating_correction_counts_against_the_weather(store, load):
    start, end = mm.bounds("2026-11")
    load(f.toplo("1600000001", start, end, heating=0.6, due=end, degree_days=350),
         f.toplo_note("1800000001", "1600000001", end, "11.2026г. - 11.2026г.", heating=0.1, issued=D(2026, 12, 20)))
    (month,) = insights.heating_months(store.documents(), "lyulin")
    assert month.mwh == pytest.approx(0.7) and month.per_degree_day == pytest.approx(0.002)


# ---------- необичайно ----------

@pytest.mark.parametrize("last, seen", [(12, False), (13.5, False), (24, True)])
def test_leak_is_noticed_and_an_ordinary_month_is_not(store, load, last, seen):
    value, months = 100, mm.span("2026-04", "2026-11")
    for i, month in enumerate(months):
        start, end = mm.bounds(month)
        m3 = last if month == months[-1] else 10
        load(f.voda(f"01000000{i:02d}", start, end, m3, issued=end, due=end,
                    meters=[("10000001", start, value, "реален", end, value + m3, "реален")]))
        value += m3
    found = insights.spikes(store.documents(), "lyulin")
    assert [(s.what, s.month) for s in found] == ([("water", "2026-11")] if seen else [])


def test_new_level_is_told_twice_and_not_forever(store, load):
    """Топлата вода скача от 50 на 400 kWh и остава толкова: първите два месеца се казва, на третия вече не."""
    told = []
    for i, month in enumerate(mm.span("2025-10", "2026-09")):
        start, end = mm.bounds(month)
        load(f.toplo(f"16000000{i:02d}", start, end, hot=0.4 if month >= "2026-06" else 0.05, due=end))
        told += [s.month for s in insights.spikes(store.documents(), "lyulin")]
    assert told == ["2026-06", "2026-07"]


def test_short_history_does_not_raise_an_alarm(store, load):
    load(power(1, "2026-09", 10, 5, (1000, 500)), power(2, "2026-10", 300, 90, (1010, 505)))
    assert insights.spikes(store.documents(), "lyulin") == []


# ---------- за година напред ----------

def test_next_year_is_at_the_latest_price(store, load):
    """Единайсет месеца по 0,10 и последният по 0,20: напред всичките са по 0,20."""
    day = night = 0
    for i, month in enumerate(mm.span("2025-12", "2026-11")):
        rates = (0.2, 0.05) if month == "2026-11" else (0.1, 0.05)
        load(power(i, month, 100, 40, (1000 + day, 500 + night), rates))
        day, night = day + 100, night + 40
    book = ledger.build(store.documents(), today=TODAY)
    assert insights.next_year(book, [], []) == pytest.approx(12 * book.total("2026-11"), abs=0.1)


def test_next_year_is_still_there_when_the_new_month_has_only_one_bill(store, load):
    """Токът за декември идва две седмици преди парното. Дотогава прогнозата е по последните пълни 12 месеца."""
    for i, month in enumerate(mm.span("2025-12", "2026-11")):
        start, end = mm.bounds(month)
        load(power(i, month, 100, 40, (1000 + 100 * i, 500 + 40 * i)),
             f.toplo(f"16000000{i:02d}", start, end, hot=0.2, heating=0.3, due=end))
    book = ledger.build(store.documents(), today=TODAY)
    before = insights.next_year(book, [], [])
    assert before == pytest.approx(12 * book.total("2026-11"), abs=0.1)  # с таксата за дялово разпределение
    load(power(12, "2026-12", 100, 40, (2200, 980)))
    assert insights.next_year(ledger.build(store.documents(), today=D(2027, 1, 10)), [], []) == pytest.approx(before)
