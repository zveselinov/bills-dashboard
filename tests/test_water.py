"""Водата: прогнозните фактури се изравняват по реалния отчет, а литрите на ден са от водомера."""
import random
from datetime import date, timedelta

import factory as f
import pytest

from bills import insights, ledger, usage, water
from bills import months as mm

D = date
TODAY = D(2026, 12, 24)
REAL, GUESS = "реален", "изчислен"


def bill(n, start, end, m3, *meters, **kw):
    return f.voda(f"01000000{n:02d}", start, end, m3, issued=end, due=end, meters=meters, **kw)


@pytest.fixture
def summer(load):
    """Два месеца по прогноза от 10 m³, а реалният отчет показва 15 m³ за трите: третата фактура е кредитно известие."""
    load(bill(1, D(2025, 6, 1), D(2025, 6, 30), 6, ("10000001", D(2025, 6, 1), 100, REAL, D(2025, 6, 30), 106, REAL)),
         bill(2, D(2025, 7, 1), D(2025, 7, 31), 10, ("10000001", D(2025, 6, 30), 106, REAL, D(2025, 7, 31), 116, GUESS)),
         bill(3, D(2025, 8, 1), D(2025, 8, 31), 10, ("10000001", D(2025, 7, 31), 116, GUESS, D(2025, 8, 31), 126, GUESS)),
         bill(4, D(2025, 9, 1), D(2025, 9, 30), -5, ("10000001", D(2025, 7, 1), 106, REAL, D(2025, 9, 30), 121, REAL),
              kind="КРЕДИТНО ИЗВЕСТИЕ"))


def monthly(store, column="amount", **kw):
    book = ledger.build(store.documents(), today=TODAY, **kw)
    return book.rows.groupby("month")[column].sum()


def test_forecast_invoices_are_settled_by_the_real_reading(store, summer):
    qty, paid, docs = monthly(store, "qty"), monthly(store), store.documents()
    per_day = 15 / 92
    assert qty["2025-06"] == pytest.approx(6)
    assert [qty[m] for m in ("2025-07", "2025-08", "2025-09")] == pytest.approx([31 * per_day, 31 * per_day, 30 * per_day])
    assert (paid > 0).all() and paid.sum() == pytest.approx(sum(d["total_eur"] for d in docs))
    assert paid["2025-09"] / qty["2025-09"] == pytest.approx(1.75 * 1.2, abs=0.01)


def test_credit_note_is_not_cheaper_water_next_year(store, load, summer):
    """Кредитното известие от септември е за юли и август. Година по-късно водата е същата и не е „поевтиняла“."""
    for i, month in enumerate(("2026-07", "2026-08", "2026-09")):
        start, end = mm.bounds(month)
        load(bill(10 + i, start, end, 5, ("10000001", start, 121 + 5 * i, REAL, end, 126 + 5 * i, REAL)))
    book = ledger.build(store.documents(), today=TODAY)
    (change,) = insights.year_over_year(book, mm.span("2026-01", "2026-12"))
    assert change.months == ["2026-07", "2026-08", "2026-09"]
    assert abs(change.diff) < 0.05 and abs(change.from_usage) < 0.05


def test_nothing_is_divided_when_an_invoice_is_missing(store, load):
    load(bill(2, D(2025, 7, 1), D(2025, 7, 31), 10, ("10000001", D(2025, 6, 30), 106, REAL, D(2025, 7, 31), 116, GUESS)),
         bill(4, D(2025, 9, 1), D(2025, 9, 30), -5, ("10000001", D(2025, 7, 1), 106, REAL, D(2025, 9, 30), 121, REAL)))
    qty = monthly(store, "qty")
    assert water.settled(store.documents()) == {} and (qty["2025-07"], qty["2025-09"]) == (10, -5)


def test_settlement_follows_the_price_of_each_month(store, load):
    """Юли е по старата цена, август по новата, двойна. Кубиците са по дни, парите и по цена."""
    dear = bill(3, D(2025, 8, 1), D(2025, 8, 31), 0, ("10000001", D(2025, 7, 1), 106, REAL, D(2025, 8, 31), 116, REAL))
    for old, new in (("1.000 0", "2.000 0"), ("0.400 0", "0.800 0"), ("0.350 0", "0.700 0")):
        dear = dear.replace(old, new)
    load(bill(2, D(2025, 7, 1), D(2025, 7, 31), 10,
              ("10000001", D(2025, 6, 30), 106, REAL, D(2025, 7, 31), 116, GUESS)), dear)
    qty, paid = monthly(store, "qty"), monthly(store)
    assert qty["2025-07"] == pytest.approx(qty["2025-08"]) and paid["2025-08"] == pytest.approx(2 * paid["2025-07"])


def test_litres_per_day_are_the_difference_on_the_meter(store, summer):
    use = usage.water_use(store.documents(), "lyulin", mm.span("2025-06", "2025-09"))
    assert (use.qty, use.days, use.start, use.end) == (21, 122, D(2025, 6, 1), D(2025, 9, 30))
    assert [(d.name, d.first, d.last) for d in use.dials] == [("…0001", 100, 121)]
    used = usage.water_months(store.documents(), "lyulin").used
    assert sum(used.values()) == pytest.approx(21) and used["2025-08"] == pytest.approx(15 / 92 * 31)


def test_days_come_from_the_invoice_and_not_from_the_calendar(store, load):
    """Първа фактура за 05.10 – 25.11: 52 дни, а не двата цели месеца."""
    load(bill(1, D(2026, 10, 5), D(2026, 11, 25), 2,
              ("10000002", D(2026, 10, 5), 4, "дистанционен", D(2026, 11, 25), 6, REAL)))
    use = usage.water_use(store.documents(), "lyulin", ["2026-10", "2026-11"])
    assert use.days == 52 and 1000 * use.per_day == pytest.approx(38.5, abs=0.05)
    flow = usage.water_months(store.documents(), "lyulin")
    assert flow.days == {"2026-10": 27, "2026-11": 25} and sum(flow.used.values()) == pytest.approx(2)


def test_one_reading_in_the_period_counts_from_the_previous_one(store, summer):
    use = usage.water_use(store.documents(), "lyulin", ["2025-09"])
    assert (use.qty, use.days) == (15, 92)


def test_forecast_without_a_later_reading_is_marked(store, load):
    load(bill(2, D(2026, 10, 1), D(2026, 10, 31), 10.5,
              ("10000001", D(2026, 9, 30), 106, REAL, D(2026, 10, 31), 116, GUESS)))
    docs = store.documents()
    flow = usage.water_months(docs, "lyulin")
    assert flow.forecast == {"2026-10"} and flow.used["2026-10"] == 10.5
    use = usage.water_use(docs, "lyulin", ["2026-10"])
    assert use.dials == () and use.per_day == pytest.approx(10.5 / 31)


def test_missing_month_is_still_known_from_the_meter(store, load):
    load(bill(2, D(2025, 7, 1), D(2025, 7, 31), 10, ("10000001", D(2025, 6, 30), 106, REAL, D(2025, 7, 31), 116, GUESS)),
         bill(4, D(2025, 9, 1), D(2025, 9, 30), -5, ("10000001", D(2025, 7, 1), 106, REAL, D(2025, 9, 30), 121, REAL)))
    assert usage.water_months(store.documents(), "lyulin").missing == {"2025-08": pytest.approx(15 / 92 * 31)}


def test_replaced_meter_keeps_both_readings(store, load):
    load(bill(1, D(2026, 9, 1), D(2026, 9, 30), 6, ("10000001", D(2026, 9, 1), 100, REAL, D(2026, 9, 30), 106, REAL)),
         bill(2, D(2026, 10, 1), D(2026, 10, 31), 7, ("10000009", D(2026, 10, 1), 0, REAL, D(2026, 10, 31), 7, REAL)))
    use = usage.water_use(store.documents(), "lyulin", ["2026-09", "2026-10"])
    assert (use.qty, use.days) == (13, 61) and [d.name for d in use.dials] == ["…0001", "…0009"]


def test_same_days_a_year_ago(store, load):
    for i, (month, old, new) in enumerate((("2025-10", 100, 109), ("2025-11", 109, 112),
                                           ("2026-10", 190, 196), ("2026-11", 196, 202))):
        start, end = mm.bounds(month)
        load(bill(i, start, end, new - old, ("10000001", start, old, REAL, end, new, REAL)))
    docs = store.documents()
    use = usage.water_use(docs, "lyulin", ["2026-10", "2026-11"])
    assert usage.water_year_ago(docs, "lyulin", use) == pytest.approx(12 / 61)
    old = usage.water_use(docs, "lyulin", ["2025-10", "2025-11"])
    assert usage.water_year_ago(docs, "lyulin", old) is None


@pytest.mark.parametrize("seed", range(8))
def test_settlement_never_changes_the_sum(store, load, seed):
    """Случайна история от реални и прогнозни отчети: парите и кубиците се делят, но не се губят и не се измислят."""
    rng, day, value, shown, texts = random.Random(seed), D(2025, 1, 1), 100.0, 100.0, []
    since, kind = (day, value), REAL
    for i in range(16):
        end = day + timedelta(days=rng.choice((27, 29, 31, 34)))
        value += rng.uniform(2, 9)
        if rng.random() < 0.4:
            text = bill(i + 10, day, end, round(value - shown, 2), ("10000001", since[0], since[1], REAL, end, value, REAL))
            since, shown, kind = (end + timedelta(days=1), value), value, REAL
        else:
            guess = shown + rng.randint(3, 12)
            text = bill(i + 10, day, end, round(guess - shown, 2),
                        ("10000001", day, shown, kind, end, guess, GUESS))
            shown, kind = guess, GUESS
        texts.append(text)
        day = end + timedelta(days=1)
    load(*texts)
    docs = store.documents()
    assert len(docs) == 16
    book = ledger.build(docs, today=TODAY)
    assert book.rows["amount"].sum() == pytest.approx(sum(d["total_eur"] for d in docs))
    assert book.rows["qty"].sum() == pytest.approx(sum(d["consumption"] for d in docs))
    for group in {s.closing["id"] for s in water.settled(docs).values()}:
        mine = [s for s in water.settled(docs).values() if s.closing["id"] == group]
        assert len({round(s.m3 > 0) for s in mine}) == 1  # между два отчета няма месец на минус до месец на плюс


@pytest.mark.parametrize("heated, names", [(3, ["Студена, …0001", "Топла, …0002"]), (4.5, ["…0001", "…0002"])])
def test_hot_water_meter_is_the_one_the_heating_company_confirms(store, load, heated, names):
    """Първият водомер е с 6 m³ на месец, вторият с 3. Ако Топлофикация казва 4,5, не е ясно кой е и не се гадае."""
    for i, month in enumerate(mm.span("2026-07", "2026-10")):
        start, end = mm.bounds(month)
        load(bill(i, start, end, 9, ("10000001", start, 6 * i, REAL, end, 6 * i + 6, REAL),
                  ("10000002", start, 3 * i, REAL, end, 3 * i + 3, REAL)),
             f.toplo(f"160000000{i}", start, end, due=end)
             + f"15. количество топла вода за имота измерено от фирма {f.bg(heated, 3)} м3\n")
    use = usage.water_use(store.documents(), "lyulin", mm.span("2026-07", "2026-10"))
    assert [d.name for d in use.dials] == names


def test_leak_found_by_a_late_reading_is_still_told(store, load):
    """Половин година по 6 m³, после три месеца, за които реалният отчет идва накрая и показва двойно."""
    months = mm.span("2025-10", "2026-03")
    for i, month in enumerate(months):
        start, end = mm.bounds(month)
        load(bill(i, start, end, 6, ("10000001", start, 6 * i, REAL, end, 6 * i + 6, REAL)))
    load(bill(10, D(2026, 4, 1), D(2026, 4, 30), 6, ("10000001", D(2026, 3, 31), 36, REAL, D(2026, 4, 30), 42, GUESS)),
         bill(11, D(2026, 5, 1), D(2026, 5, 31), 6, ("10000001", D(2026, 4, 30), 42, GUESS, D(2026, 5, 31), 48, GUESS)))
    assert insights.spikes(store.documents(), "lyulin") == []
    load(bill(12, D(2026, 6, 1), D(2026, 6, 30), 24, ("10000001", D(2026, 4, 1), 36, REAL, D(2026, 6, 30), 72, REAL)))
    (found,) = insights.spikes(store.documents(), "lyulin")
    assert (found.what, found.month) == ("water", "2026-06") and found.now == pytest.approx(36 / 91)
