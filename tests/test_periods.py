"""За кой месец е всяка фактура, каквито и да са отчетните дни."""
import random
from collections import Counter
from datetime import date, timedelta
from itertools import pairwise

import pytest

from bills import months as mm
from bills import periods
from bills.pdf import ANNUAL, INVOICE

D, DAY = date, timedelta(days=1)


def bills(*spans: tuple[date, date], account: str = "1", kind: str = INVOICE) -> list[dict]:
    return [{"provider": "electrohold", "account": account, "doc_type": kind, "period_start": a, "period_end": b}
            for a, b in spans]


def months(*docs: dict) -> list[list[str]]:
    return [list(d["months"]) for d in periods.assign(list(docs))]


def read_on(day: int, spread: int, seed: int, count: int = 30) -> list[dict]:
    """Уредът се отчита около едно и също число, но не точно на него."""
    rng = random.Random(f"{day} {spread} {seed}")
    ends = [mm.bounds(m)[0] + (min(day, mm.days_in(m)) - 1 + rng.randint(-spread, spread)) * DAY
            for m in mm.span("2024-01", mm.add("2024-01", count))]
    return bills(*((a + DAY, b) for a, b in pairwise(ends)))


def test_three_billing_calendars_give_the_same_month():
    for period in ((D(2026, 11, 4), D(2026, 12, 3)), (D(2026, 10, 16), D(2026, 11, 15)), (D(2026, 11, 1), D(2026, 11, 30))):
        assert months(*bills(period)) == [["2026-11"]]  # ток, вода, парно


@pytest.mark.parametrize("day", range(1, 32))
def test_every_month_has_exactly_one_bill(day):
    """Около 10-о число „10 дни преди края“ ту е предишният месец, ту следващият: два пъти юни и нито веднъж май."""
    for seed in range(12):
        docs = periods.assign(read_on(day, 4, seed))
        found = [m for d in docs for m in d["months"]]
        assert found == mm.span(found[0], found[-1]) and len(found) == len(docs), seed
        assert all(mm.of(d["period_start"]) <= m <= mm.of(d["period_end"]) for d in docs for m in d["months"])


@pytest.mark.parametrize("day", range(1, 32))
def test_months_without_a_bill_are_the_missing_bills(day):
    for seed in range(12):
        docs, rng = read_on(day, 3, seed), random.Random(seed)
        left = [d for i, d in enumerate(docs) if i in (0, len(docs) - 1) or rng.random() > 0.15]
        found = Counter(m for d in periods.assign(left) for m in d["months"])
        empty = [m for m in mm.span(min(found), max(found)) if m not in found]
        assert len(empty) == len(docs) - len(left) and max(found.values()) == 1, seed
        assert [m for *_, between in periods.holes(left) for m in between] == empty, seed


@pytest.mark.parametrize("day", range(1, 32))
def test_next_bill_does_not_move_the_older_ones(day):
    """Месецът на миналогодишна фактура не бива да се сменя, защото е дошла нова."""
    for seed in range(12):
        docs = read_on(day, 4, seed)
        settled = months(*docs[:periods.FIRST_YEAR])
        assert months(*docs)[:len(settled)] == settled, seed


def test_first_long_bill_is_split_by_the_calendar():
    (doc,) = periods.assign(bills((D(2026, 10, 8), D(2026, 11, 27))))
    assert doc["months"] == {"2026-10": (D(2026, 10, 8), D(2026, 10, 31)), "2026-11": (D(2026, 11, 1), D(2026, 11, 27))}
    assert periods.share(doc, "2026-10") == pytest.approx(24 / 51) and periods.invoiced(doc) == {"2026-10", "2026-11"}
    (doc,) = periods.assign(bills((D(2026, 10, 28), D(2026, 12, 20))))  # четири дни не са фактура за октомври
    assert list(doc["months"]) == ["2026-10", "2026-11", "2026-12"] and periods.invoiced(doc) == {"2026-11", "2026-12"}


def test_bill_for_two_months_between_monthly_ones_takes_only_its_own_two():
    """Март вече има фактура. Дните 16-31 март от следващата са част от сметката за април."""
    monthly, both, after = periods.assign(bills((D(2026, 2, 16), D(2026, 3, 15)), (D(2026, 3, 16), D(2026, 5, 15)),
                                                (D(2026, 5, 16), D(2026, 6, 15))))
    assert [list(d["months"]) for d in (monthly, both, after)] == [["2026-03"], ["2026-04", "2026-05"], ["2026-06"]]
    assert periods.share(both, "2026-04") == pytest.approx(0.5, abs=0.01)
    assert periods.share(both, "2026-04") + periods.share(both, "2026-05") == 1


def test_few_days_over_the_month_are_not_a_second_month():
    """50 дни след фактура за март: това е сметката за април, а не и половин март."""
    assert months(*bills((D(2026, 2, 16), D(2026, 3, 15)), (D(2026, 3, 16), D(2026, 5, 4)),
                         (D(2026, 5, 5), D(2026, 6, 4)))) == [["2026-03"], ["2026-04"], ["2026-05"]]


def test_two_short_bills_can_be_for_one_month():
    """Нов договор от 1 април: осем дни до отчета и цял месец след него. Следващите не се изместват заради тях."""
    assert months(*bills((D(2026, 4, 1), D(2026, 4, 8)), (D(2026, 4, 9), D(2026, 5, 8)),
                         (D(2026, 5, 9), D(2026, 6, 8)))) == [["2026-04"], ["2026-04"], ["2026-05"]]


def test_moved_reading_day_does_not_leave_a_month_half_empty():
    """Отчетът се мести от 3-то на 20-о число. Фактурата за 47 дни е за двата месеца, които покрива."""
    before, moved, after = periods.assign(bills((D(2026, 3, 4), D(2026, 4, 3)), (D(2026, 4, 4), D(2026, 5, 20)),
                                                (D(2026, 5, 21), D(2026, 6, 20))))
    assert [list(d["months"]) for d in (before, moved, after)] == [["2026-03"], ["2026-04", "2026-05"], ["2026-06"]]
    # И когато е за по-малко от 46 дни, никой месец не остава празен
    assert months(*bills((D(2026, 3, 4), D(2026, 4, 3)), (D(2026, 4, 4), D(2026, 5, 18)),
                         (D(2026, 5, 19), D(2026, 6, 18)))) == [["2026-03"], ["2026-04", "2026-05"], ["2026-06"]]


def test_note_goes_where_its_bill_is():
    """Известието е за същите дни, а поправката за няколко месеца се дели по календара. Следващите не ги броят."""
    around = [(D(2026, 4, 9), D(2026, 5, 9)), (D(2026, 5, 10), D(2026, 6, 12)), (D(2026, 6, 13), D(2026, 7, 9))]
    plain = months(*bills(*around))
    assert plain == [["2026-04"], ["2026-05"], ["2026-06"]]
    notes = bills(around[1], (D(2026, 4, 9), D(2026, 7, 9)), kind="credit_note")
    assert months(*bills(*around), *notes) == [*plain, plain[1], ["2026-04", "2026-05", "2026-06"]]
    last_days = bills((D(2026, 7, 8), D(2026, 7, 9)), kind="credit_note")
    assert months(*bills(*around, (D(2026, 7, 10), D(2026, 8, 12))), *last_days) == [*plain, ["2026-07"], ["2026-07"]]


def test_annual_bill_covers_its_year_and_does_not_shift_the_others():
    year = bills((D(2025, 5, 1), D(2026, 4, 30)), kind=ANNUAL)
    monthly = bills(*(mm.bounds(m) for m in mm.span("2025-05", "2026-06")))
    assert months(*year, *monthly) == [mm.span("2025-05", "2026-04"), *([m] for m in mm.span("2025-05", "2026-06"))]


def test_two_meters_in_one_flat_do_not_disturb_each_other():
    """Апартамент и гараж: отчитат се на 3-то и на 17-о число."""
    one = bills(*((mm.bounds(m)[0] + 3 * DAY, mm.bounds(mm.add(m, 1))[0] + 2 * DAY) for m in mm.span("2026-01", "2026-06")))
    other = bills(*((mm.bounds(mm.add(m, -1))[0] + 17 * DAY, mm.bounds(m)[0] + 16 * DAY)
                    for m in mm.span("2026-01", "2026-06")), account="2")
    assert months(*one, *other) == [[m] for m in mm.span("2026-01", "2026-06")] * 2


def test_new_account_right_after_the_old_one_leaves_no_hole():
    """Прехвърлена партида: между двете фактури няма нито един ден без сметка."""
    old, new = bills((D(2026, 3, 10), D(2026, 4, 9))), bills((D(2026, 4, 10), D(2026, 5, 12)), account="2")
    assert months(*old, *new) == [["2026-03"], ["2026-05"]] and periods.holes([*old, *new]) == []


def test_days_of_the_hole_are_shared_equally():
    left, right = bills((D(2026, 6, 19), D(2026, 7, 18)), (D(2026, 9, 18), D(2026, 10, 18)))
    ((before, after, between),) = periods.holes(periods.assign([right, left]))
    assert (before, after) == (left, right)
    assert between == {"2026-08": (D(2026, 7, 19), D(2026, 8, 17)), "2026-09": (D(2026, 8, 18), D(2026, 9, 17))}
