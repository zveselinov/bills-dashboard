"""За кой месец е всяка фактура и кои месеци са останали без.

Отчетните периоди не са календарни: ток 04.11-03.12, вода 16.10-15.11, парно 01.11-30.11. „10 дни преди края“ дава
ноември и за трите, т.е. точно една фактура на месец за всяка партида, а сумата в графиката съвпада със сумата по нея.

Уредът обаче не се отчита винаги на една и съща дата. Когато е около 10-о число, по това правило две поредни фактури
се падат на един месец, а съседният остава празен. Затова след първата всяка е за следващия месец по ред, стига той
да не е далеч от нейните дни.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import date, timedelta
from itertools import pairwise

from . import months as mm

DAY = timedelta(days=1)
BEFORE_END = 10 * DAY
LONGEST = 45           # за повече дни е за няколко месеца (водата понякога идва на 2-3) и се дели между тях
EARLIER = 7 * DAY      # с толкова фактурата може да е след края на месеца, за който е по ред
LATER = 5 * DAY        # и с толкова преди началото му
USUAL = 30.44          # дни в месеца
FIRST_YEAR = 12        # по толкова фактури се избира месецът на първата
COVERED_SHARE = 0.45   # дълга фактура е и за крайните си месеци, ако обхваща поне такава част от дните им

Period = tuple[date, date]
Months = dict[str, Period]  # месец -> за кои дни от периода


def assign(docs: list[dict]) -> list[dict]:
    """Във всеки документ записва months: месеците, които носят разхода му, и за кои дни е всеки."""
    accounts: dict[tuple[str, str], set[Period]] = defaultdict(set)
    for d in docs:
        accounts[d["provider"], d["account"]].add((d["period_start"], d["period_end"]))
    found = {account: _in_turn(periods) for account, periods in accounts.items()}
    for d in docs:
        d["months"] = found[d["provider"], d["account"]][d["period_start"], d["period_end"]]
    return docs


def share(doc: dict, month: str) -> float:
    """Каква част от фактурата носи месецът."""
    return mm.days(*doc["months"][month]) / mm.days(doc["period_start"], doc["period_end"])


def _alone(period: Period) -> Months:
    """Само по нейните дни. Дългата се дели по календара."""
    start, end = period
    own = mm.of(_anchor(period))
    if mm.days(start, end) <= LONGEST:
        return {own: period}
    return {m: (max(start, mm.bounds(m)[0]), end if m == own else mm.bounds(m)[1]) for m in mm.span(mm.of(start), own)}


def _anchor(period: Period) -> date:
    """Денят, по който се съди за месеца."""
    return max(period[0], period[1] - BEFORE_END)


def _near(period: Period, month: str) -> bool:
    first, last = mm.bounds(month)
    return first - LATER <= _anchor(period) <= last + EARLIER and mm.of(period[0]) <= month <= mm.of(period[1])


def _in_turn(periods: Iterable[Period]) -> dict[Period, Months]:
    """Фактурите на една партида. Изравнителна или известие за вече фактурирани дни не е следващата по ред."""
    periods = sorted(periods, key=lambda p: (p[1], p[0]))
    turn: list[Period] = []
    for start, end in periods:
        if not turn or start + (end - start) / 2 > turn[-1][1]:
            turn.append((start, end))
    first = _alone(turn[0])
    if len(first) == 1:  # и тя може да е на границата между два месеца: взима се този, с който следващите се нареждат
        own, year = max(first), turn[:FIRST_YEAR]
        options = [m for m in (own, mm.add(own, -1), mm.add(own, 1)) if _near(turn[0], m)]
        first = {min(options, key=lambda m: _strain(year, _follow(year, {m: turn[0]}))): turn[0]}
    return {period: _alone(period) for period in periods} | dict(zip(turn, _follow(turn, first)))


def _strain(periods: list[Period], months: list[Months]) -> tuple[int, int]:
    """(колко месеца са с две фактури или с половин, на колко дни общо са фактурите от месеците си)"""
    broken = sum(max(before) >= min(after) or (len(after) > 1 and mm.days(*period) <= LONGEST)
                 for period, (before, after) in zip(periods[1:], pairwise(months)))
    off = 0  # към следващия месец тежи двойно: повечето дни са от предишния
    for period, mine in zip(periods, months):
        (first, _), (_, last) = mm.bounds(min(mine)), mm.bounds(max(mine))
        off += max(2 * (first - _anchor(period)).days, (_anchor(period) - last).days, 0)
    return broken, off


def _follow(periods: list[Period], first: Months) -> list[Months]:
    """Месеците на всяка фактура, като се тръгне от избраните за първата."""
    out = [first]
    load = mm.days(*first[max(first)])  # за колко дни са фактурите за последния месец дотук
    for before, period in pairwise(periods):
        last, days = max(out[-1]), mm.days(*period)
        own, missing = max(_alone(period)), round(((period[0] - before[1]).days - 1) / USUAL)
        following = mm.add(last, 1 + missing)
        if own == last and load + days <= LONGEST:  # две къси за един месец: сменен уред или нов договор
            mine = {own: period}
        elif days <= LONGEST and _near(period, following):
            mine = {following: period}
        else:  # и месецът, който иначе би останал празен, получава своя дял
            since = max(following, mm.add(own, 1 - max(1, round(days / USUAL)))) if missing else following
            mine = _parts(period, mm.span(since, own) or [own])
        load = mm.days(*mine[max(mine)]) + (load if max(mine) == last else 0)
        out.append(mine)
    return out


def _parts(period: Period, months: list[str]) -> Months:
    """Дните поравно между поредните месеци."""
    days = mm.days(*period)
    cuts = [period[0] + round(days * i / len(months)) * DAY for i in range(len(months) + 1)]
    return {m: (start, end - DAY) for m, start, end in zip(months, cuts, cuts[1:])}


# ---------- месеците без фактура ----------

def invoiced(doc: dict) -> set[str]:
    """За кои месеци е фактурата. Няколкото дни в края на дългата не са фактура за този месец."""
    return {m for m, piece in doc["months"].items()
            if len(doc["months"]) == 1 or mm.days(*piece) / mm.days_in(m) >= COVERED_SHARE}


def holes(docs: Iterable[dict]) -> list[tuple[dict, dict, Months]]:
    """(фактурата преди, фактурата след, месеците между тях) за всяко място, на което има дни без фактура.

    Гледат се дните: месец между две фактури, долепени една до друга, не е пропуснат, дори да е останал празен.
    """
    out, last = [], None
    for d in sorted(docs, key=lambda d: (d["period_start"], d["period_end"])):
        if last and (d["period_start"] - last["period_end"]).days > 1:
            between = mm.span(mm.add(max(invoiced(last)), 1), mm.add(min(invoiced(d)), -1))
            if between:
                out.append((last, d, _parts((last["period_end"] + DAY, d["period_start"] - DAY), between)))
        if last is None or d["period_end"] > last["period_end"]:
            last = d
    return out
