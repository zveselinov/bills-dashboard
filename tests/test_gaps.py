"""Липсващи и очаквани фактури: сметнатата сума трябва да е сумата на фактурата, която сме скрили."""
from datetime import date

import factory as f
import pytest

from bills import gaps, ingest, ledger, panels
from bills import months as mm
from bills.pdf.electrohold import _meter_line

D = date
TODAY = D(2026, 12, 23)


def found(store, today=TODAY, **kw):
    docs = store.documents()
    return gaps.find(ledger.build(docs, today=today, **kw), docs, today)


@pytest.fixture
def water(load):
    """Реален отчет през юни и септември; юли и август са „на око“, септември изравнява."""
    def month(n, start, end, m3, v1, k1, v2, k2, since=None):
        return f.voda(f"01000000{n:02d}", start, end, m3, issued=end, due=end,
                      meters=[("10000001", since or start, v1, k1, end, v2, k2)])
    return {
        "2024-06": month(1, D(2024, 5, 19), D(2024, 6, 18), 7, 265, "реален", 272, "реален"),
        "2024-07": month(2, D(2024, 6, 19), D(2024, 7, 18), 8, 272, "реален", 280, "изчислен"),
        "2024-08": month(3, D(2024, 7, 19), D(2024, 8, 20), 9, 280, "изчислен", 289, "изчислен"),
        "2024-09": month(4, D(2024, 8, 21), D(2024, 9, 17), 2, 272, "реален", 291, "реален", since=D(2024, 6, 19)),
    }


def test_missing_water_is_what_the_meter_says(store, load, water):
    hidden = water.pop("2024-08")
    load(*water.values())
    gap = found(store)[("lyulin", "water")]["2024-08"]
    load(hidden)
    real = store.find_document("sofiyska_voda", "0100000003")
    assert gap.by_meter and gap.qty == 9 and gap.amount == pytest.approx(real["total"], abs=0.02)
    assert gap.period == (D(2024, 7, 19), D(2024, 8, 20)) and not found(store)


def test_two_missing_in_a_row_share_the_difference(store, load, water):
    load(water["2024-06"], water["2024-09"])
    gap = found(store)[("lyulin", "water")]
    assert set(gap) == {"2024-07", "2024-08"} and sum(g.qty for g in gap.values()) == pytest.approx(17)
    # 63 дни без фактура: поравно, а не според това колко от тях са в календарния месец
    assert [g.period for g in gap.values()] == [(D(2024, 6, 19), D(2024, 7, 20)), (D(2024, 7, 21), D(2024, 8, 20))]
    assert gap["2024-07"].qty == pytest.approx(17 * 32 / 63) and gap["2024-08"].qty == pytest.approx(17 * 31 / 63)
    by_hand = [{"month": "2024-07", "service": "water", "property": "lyulin", "label": "", "amount": 17.0}]
    (left,) = found(store, expenses=by_hand)[("lyulin", "water")].values()  # едната е вписана на ръка
    assert left == gap["2024-08"]


def test_total_written_for_several_months_is_split_between_them(store, load, water, monkeypatch):
    load(water["2024-06"], water["2024-09"])
    (run,) = gaps.grouped(list(found(store)[("lyulin", "water")].values()))
    assert [g.month for g in run] == ["2024-07", "2024-08"]
    monkeypatch.setattr(panels.ui, "store", lambda: store)
    panels._fill(run, 30.01)
    parts = {e["month"]: e["amount"] for e in store.expenses()}
    assert set(parts) == {"2024-07", "2024-08"} and round(sum(parts.values()), 2) == 30.01
    assert not found(store, expenses=store.expenses())


def power(n, start, end, day, night, meter):
    return f.electrohold(f"04000000{n:02d}", start, end, issued=end, due=end, day=((day, 0.1),), night=((night, 0.05),),
                         meter=meter)


def test_missing_electricity_is_between_the_readings(store, load):
    load(power(1, D(2026, 7, 4), D(2026, 8, 3), 100, 40, (12900, 990)))
    load(power(3, D(2026, 9, 4), D(2026, 10, 3), 120, 45, (13070, 1055)))  # 13000 -> 13070 и 1030 -> 1055
    (gap,) = found(store)[("lyulin", "electricity")].values()
    assert (gap.month, gap.qty) == ("2026-08", 95)
    assert gap.amount == pytest.approx((70 * 0.1 + 25 * 0.05 + 95 * 0.03) * 1.2, abs=0.02)


def test_replaced_meter_falls_back_to_the_usual_amount(store, load):
    load(power(1, D(2026, 7, 4), D(2026, 8, 3), 100, 40, (12900, 990)),
         power(3, D(2026, 9, 4), D(2026, 10, 3), 120, 40, (0, 0)))
    (gap,) = found(store)[("lyulin", "electricity")].values()
    before, after = (store.find_document("electrohold", f"04000000{n}")["total"] for n in ("01", "03"))
    assert not gap.by_meter and gap.amount == pytest.approx((before + after) / 2)


def test_late_heating_has_no_guess(store, load):
    """Октомври не казва нищо за ноември: парното скача три пъти."""
    load(f.toplo("1600000001", D(2026, 10, 1), D(2026, 10, 31), due=D(2026, 12, 15)),
         power(1, D(2026, 10, 4), D(2026, 11, 3), 100, 40, (1000, 500)),
         power(2, D(2026, 11, 4), D(2026, 12, 3), 100, 40, (1100, 540)))
    assert found(store)[("lyulin", "heating")]["2026-11"].amount is None


@pytest.mark.parametrize("line, readings", [
    ("12 345 12 456 111 0 111", (12345, 12456)), ("0 120 120 0 120", (0, 120)), ("999 1 001 2 0 2", (999, 1001)),
    ("9 990 11 002 1 012 0 1 012", (9990, 11002)), ("1 2 3 4 5", None)])
def test_meter_line_with_spaces_for_thousands(line, readings):
    assert _meter_line(line) == readings


def test_amount_by_hand_gives_way_to_the_invoice(store, load, water):
    """Вписваш сумата, после намираш фактурата: не се брои два пъти."""
    hidden = water.pop("2024-08")
    load(*water.values())
    by_hand = [{"month": "2024-08", "service": "water", "property": "lyulin", "label": "", "amount": 13.5}]
    book = ledger.build(store.documents(), expenses=by_hand, today=TODAY)
    assert book.total("2024-08") == 13.5 and not book.replaced and not book.missing
    load(hidden)
    book = ledger.build(store.documents(), expenses=by_hand, today=TODAY)
    assert book.replaced == by_hand and set(book.rows["source"]) == {"pdf"}
    assert book.rows["amount"].sum() == pytest.approx(sum(d["total_eur"] for d in store.documents()))


def coming(store, today):
    docs = store.documents()
    return [(e.service, e.month, e.about, e.late) for e in gaps.expected(ledger.build(docs, today=today), docs, today)]


def test_expected_invoices(store, load):
    for i, month in enumerate(mm.span("2026-08", "2026-11"), 1):  # парно: издадена на последния ден
        start, end = mm.bounds(month)
        load(f.toplo(f"160000000{i}", start, end, due=end))
    load(f.electrohold("0400000001", D(2026, 11, 4), D(2026, 12, 3), issued=D(2026, 12, 10), due=D(2026, 12, 29)))
    assert coming(store, TODAY) == [("heating", "2026-12", D(2026, 12, 31), False),
                                    ("electricity", "2026-12", D(2027, 1, 10), False)]
    late = coming(store, D(2027, 1, 20))
    assert ("heating", "2026-12", D(2026, 12, 31), True) in late     # трябваше да е тук
    assert ("electricity", "2026-12", D(2027, 1, 10), True) in late
    assert ("heating", "2027-01", D(2027, 1, 31), False) in late     # и следващата
    assert coming(store, D(2027, 12, 1)) == []                       # закрита партида не напомня вечно
    soon = coming(store, D(2027, 1, 12))  # още може да дойде: следващата след нея не се споменава
    assert soon == [("heating", "2026-12", D(2026, 12, 31), False), ("electricity", "2026-12", D(2027, 1, 10), False)]

    def due(today):  # коя вече е време да се качи
        docs = store.documents()
        return [e.service for e in gaps.expected(ledger.build(docs, today=today), docs, today) if e.out]
    assert due(D(2027, 1, 12)) == []  # токът се бави два дни, а парното носи дата 31.12, но излиза по-късно
    assert due(D(2027, 1, 13)) == ["electricity"] and due(D(2027, 1, 16)) == ["heating", "electricity"]


def test_invoices_read_by_an_older_parser_are_refreshed_once(store, load, folder):
    load(power(1, D(2026, 7, 4), D(2026, 8, 3), 100, 40, (12900, 990)))
    with store._db() as db:  # както я е записала предишната версия
        db.execute("UPDATE documents SET details = json_remove(details, '$.readings', '$.version')")
    old = ingest.outdated(store, folder)
    assert [d["number"] for d in old] == ["0400000001"]
    ingest.read_again(store, docs=old, root=folder)
    assert store.documents()[0]["details"]["readings"] == {"day": [12900, 13000], "night": [990, 1030]}
    assert ingest.outdated(store, folder) == []
