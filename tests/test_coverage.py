"""Проверката за липсваща фактура: познава кой месец липсва, отбелязва го и го назовава."""
import re
from datetime import date, timedelta
from itertools import pairwise

import factory as f
import pytest

from bills import coverage, gaps, ledger, theme
from bills import months as mm

D = date
TODAY = D(2026, 12, 24)
NAMES = {"lyulin": "Люлин", "ovcha_kupel": "Овча купел", "common": "Общи"}


def periods(first: date, count: int) -> list[tuple[date, date]]:
    """Поредни отчетни периоди: 16.01 – 15.02, 16.02 – 15.03 ..."""
    starts = [mm.later(first, i) for i in range(count + 1)]
    return [(a, b - timedelta(days=1)) for a, b in pairwise(starts)]


def water(n: int, start: date, end: date) -> str:
    return f.voda(f"01000000{n:02d}", start, end, 6, issued=end + timedelta(days=11), due=end + timedelta(days=41),
                  meters=[("10000001", start, 6 * n, "реален", end, 6 * n + 6, "реален")])


def absent(store, today=TODAY) -> list[tuple[str, str]]:
    book = ledger.build(store.documents(), today=today)
    return [(service, m) for (_, service), months in book.gaps().items() for m in months]


@pytest.mark.parametrize("day", [1, 4, 10, 16, 17, 21, 28])
@pytest.mark.parametrize("hidden", [(3,), (6,), (3, 4), (5, 6, 7), (2, 5)])
def test_every_missing_invoice_is_noticed(store, load, day, hidden):
    """Периодите са по средата на месеца: съседните фактури покриват половината от липсващата между тях."""
    mine = periods(D(2026, 1, day), 10)
    load(*(water(i, *period) for i, period in enumerate(mine) if i not in hidden))
    found = [m for d in reversed(store.documents()) for m in d["months"]]
    expected = {mm.add(found[0], i) for i in hidden}
    assert len(found) == 10 - len(hidden) and {m for _, m in absent(store, today=mine[-1][1])} == expected


def test_invoice_for_two_months_is_not_a_missing_one(store, load):
    """05.10 – 10.12 е една фактура, следващата започва веднага след нея: няма липсваща."""
    load(water(1, D(2026, 9, 5), D(2026, 10, 4)), water(2, D(2026, 10, 5), D(2026, 12, 10)),
         water(3, D(2026, 12, 11), D(2027, 1, 15)))
    assert absent(store, today=D(2027, 1, 30)) == []


def test_correction_does_not_stand_for_the_invoice_itself(store, load):
    """Дебитно известие за ноември без самата фактура за ноември."""
    ends = [mm.bounds(m) for m in ("2026-10", "2026-12")]
    load(*(f.toplo(f"160000000{i}", a, b, due=b) for i, (a, b) in enumerate(ends)),
         f.toplo_note("1800000001", "1600000009", D(2026, 11, 30), "11.2026г. - 11.2026г.", heating=0.05,
                      issued=D(2026, 12, 20)))
    assert absent(store, today=D(2027, 1, 5)) == [("heating", "2026-11")]


# ---------- липсва или още се чака ----------

def two_services(load, last_heating: str) -> None:
    for i, month in enumerate(mm.span("2026-06", "2026-12")):
        start, end = mm.bounds(month)
        load(f.electrohold(f"04000000{i:02d}", start, end, issued=end + timedelta(days=5), due=end + timedelta(days=20),
                           meter=(1000 + 100 * i, 500 + 50 * i)))
        if month <= last_heating:
            load(f.toplo(f"16000000{i:02d}", start, end, due=end + timedelta(days=45)))


@pytest.mark.parametrize("today, awaited", [(D(2027, 1, 8), True), (D(2027, 1, 20), False)])
def test_invoice_that_is_not_due_yet_is_awaited(store, load, today, awaited):
    """Токът за декември вече е дошъл, парното излиза до две седмици след края на месеца."""
    two_services(load, "2026-11")
    docs = store.documents()
    book = ledger.build(docs, today=today)
    (gap,) = gaps.find(book, docs, today)[("lyulin", "heating")].values()
    assert (gap.month, gap.awaited) == ("2026-12", awaited)


def checked(store, today):
    docs = store.documents()
    book, coming = ledger.build(docs, today=today), gaps.expected(ledger.build(docs, today=today), docs, today)
    missing = [g for found in gaps.find(book, docs, today).values() for g in found.values() if not g.awaited]
    found = coverage.flags(missing, coming)
    return found, coverage.grid(theme.DARK, book, found, coming, NAMES, lambda e: f"{e.about:%d.%m}")


def test_month_is_marked_and_named(store, load):
    mine = periods(D(2026, 1, 16), 10)
    load(*(water(i, *period) for i, period in enumerate(mine) if i not in (2, 6, 7)))
    found, html = checked(store, today=D(2026, 11, 20))
    assert [x.text(NAMES) for x in found] == [
        "август – септември 2026: липсват Вода, Люлин", "април 2026: липсва Вода, Люлин"]
    assert coverage.verdict(found) == "Липсват 3 фактури. Отбелязани са в червено"
    assert html.count('class="gap"') == 3 and len(re.findall(r"<b ", html)) == 2
    first = int(re.search(r"<b [^>]*grid-area:1/(\d+)/", html)[1])  # рамката е около колоната на августа
    assert re.search(rf'class="gap" title="Вода, Люлин: август 2026, липсва" style="grid-area:2/{first};', html)
    assert all(x.text(NAMES) in html for x in found)


def test_late_invoice_is_marked_too(store, load):
    load(*(water(i, *period) for i, period in enumerate(periods(D(2026, 5, 16), 5))))
    found, html = checked(store, today=D(2026, 12, 9))  # фактурата за ноември се чакаше около 26.11
    assert [(x.months, x.late) for x in found] == [(("2026-11",), True)]
    assert "ноември 2026: закъснява Вода, Люлин" in html and 'class="wait"' in html  # и декември, който още не е дошъл
    assert coverage.verdict(found) == "Закъснява 1 фактура. Отбелязана е в червено"
    hole = coverage.Flag(("lyulin", "electricity"), ("2026-08", "2026-09"), late=False)
    assert coverage.verdict([*found, hole]) == "Липсват 2 фактури, 1 закъснява. Отбелязани са в червено"


def test_nothing_is_marked_when_nothing_is_missing(store, load):
    load(*(water(i, *period) for i, period in enumerate(periods(D(2026, 5, 16), 5))))
    found, html = checked(store, today=D(2026, 10, 30))
    assert found == [] and coverage.verdict(found) == "Няма липсващи фактури"
    assert "<b " not in html and "gap" not in html and html.count('class="wait"') == 1


def test_only_the_newest_are_named_and_the_rest_are_still_marked(store, load):
    mine = periods(D(2024, 1, 16), 34)
    load(*(water(i, *period) for i, period in enumerate(mine) if i % 4))  # всяка четвърта липсва, без първата
    found, html = checked(store, today=D(2026, 11, 20))
    assert len(found) == 8 and html.count("<small") == coverage.NAMED and len(re.findall(r"<b ", html)) == 8
