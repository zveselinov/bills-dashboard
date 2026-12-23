"""Липсващите и очакваните фактури: коя липсва, за колко е била и кога идва следващата."""
from __future__ import annotations

import calendar
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import pairwise
from statistics import mean, median

from . import months as mm
from .config import METERED, PROVIDERS, UNITS
from .ledger import ACTIVE_MONTHS, Ledger, Pair
from .pdf import INVOICE

GRACE_DAYS = 7     # толкова може да закъснее фактура, преди да се смята за липсваща
UNDATED_GRACE = 15  # същото за парното: датата му е последният ден на месеца, а излиза по-късно
RECENT = 6         # от колко последни фактури се съди кога идва следващата

Hole = tuple[date, date]


@dataclass(frozen=True)
class Gap:
    """Месец без фактура и каква сума би трябвало да е на нея."""
    property: str
    service: str
    month: str
    amount: float | None  # € с ДДС; None: няма по какво да се прецени
    qty: float | None     # по водомер или електромер; None: сумата е само обичайната
    period: Hole | None = None

    @property
    def by_meter(self) -> bool:
        return self.qty is not None

    @property
    def unit(self) -> str:
        return UNITS[self.service]


def grouped(items: list[Gap]) -> list[list[Gap]]:
    """Последователните липсващи месеци на една партида заедно; най-новите първи."""
    runs: list[list[Gap]] = []
    for g in sorted(items, key=lambda g: (g.property, g.service, g.month)):
        last = runs[-1][-1] if runs else None
        if last and (last.property, last.service, mm.add(last.month, 1)) == (g.property, g.service, g.month):
            runs[-1].append(g)
        else:
            runs.append([g])
    return sorted(runs, key=lambda run: run[-1].month, reverse=True)


def find(book: Ledger, docs: list[dict]) -> dict[Pair, dict[str, Gap]]:
    """(апартамент, услуга) -> месец -> Gap, за всички липсващи месеци в книгата."""
    out: dict[Pair, dict[str, Gap]] = {}
    for pair, months in book.gaps().items():
        exact = _by_meter(pair, docs, months)
        out[pair] = {m: exact.get(m) or Gap(*pair, m, _usual(book, pair, m), None) for m in months}
    return out


# ---------- точната сума, от показанията около дупката ----------

def _by_meter(pair: Pair, docs: list[dict], months: list[str]) -> dict[str, Gap]:
    mine = sorted((d for d in docs if d["property"] == pair[0] and PROVIDERS[d["provider"]][0] == pair[1]),
                  key=lambda d: (d["period_start"], d["period_end"]))
    holes = [(a, b) for a, b in pairwise(mine) if (b["period_start"] - a["period_end"]).days > 1]
    measure = {"water": _water, "electricity": _electricity}.get(pair[1])
    out: dict[str, Gap] = {}
    for before, after in holes if measure else []:
        found = measure(before, after, mine, holes)
        if found is None:
            continue
        period = _hole(before, after)
        shares = {m: s for m, s in mm.spread(*period).items() if m in months}
        for m, share in shares.items():
            part = share / sum(shares.values())
            out[m] = Gap(*pair, m, found[1] * part, found[0] * part, period)
    return out


def _hole(before: dict, after: dict) -> Hole:
    return before["period_end"] + timedelta(days=1), after["period_start"] - timedelta(days=1)


def _days(period: Hole) -> int:
    return (period[1] - period[0]).days + 1


def _to_eur(doc: dict) -> float:
    """Нетна сума от фактурата -> евро с ДДС."""
    vat = round(doc["vat"] / doc["net"], 2) if doc["net"] else 0.2
    return (1 + vat) * (doc["total_eur"] / doc["total"] if doc["total"] else 1)


def _electricity(before: dict, after: dict, *_) -> tuple[float, float] | None:
    """Новото показание преди дупката е начало, старото след нея е край."""
    left, right = before["details"].get("readings") or {}, after["details"].get("readings") or {}
    if not all((left.get("day"), left.get("night"), right.get("day"), right.get("night"))):
        return None
    day, night = right["day"][0] - left["day"][1], right["night"][0] - left["night"][1]
    if day < 0 or night < 0:  # сменен електромер
        return None

    def price(doc: dict, tariff: str) -> float | None:
        rates = [t["rate"] for t in doc["details"]["tariffs"] if t["tariff"].startswith(tariff)]
        return mean(rates) * _to_eur(doc) if rates else None

    def network(doc: dict) -> float:
        return (doc["details"]["network_net"] or 0.0) / doc["consumption"] * _to_eur(doc) if doc["consumption"] else 0.0

    day_price = [p for d in (before, after) if (p := price(d, "Днев"))]
    night_price = [p for d in (before, after) if (p := price(d, "Нощ"))]
    if not day_price or not night_price:
        return None
    grid = mean([network(before), network(after)])
    return day + night, day * mean(day_price) + night * mean(night_price) + (day + night) * grid


def _water(before: dict, after: dict, mine: list[dict], holes: list[tuple[dict, dict]]) -> tuple[float, float] | None:
    """Между два истински отчета сборът на фактурите е точно разликата по водомер. Каквото не стига, липсва.

    Затова работи и когато съседните фактури са по изчислен отчет: следващата изравнителна знае истината.
    """
    period = _hole(before, after)
    readings: dict[str, dict[date, float]] = defaultdict(dict)
    for d in mine:
        for m in d["details"]["meters"]:
            for side in ("from", "to"):
                if m[f"{side}_kind"] == "real":
                    readings[m["meter"]][date.fromisoformat(m[side])] = m[f"{side}_value"]
    if not readings:
        return None
    common = set.intersection(*(set(v) for v in readings.values()))
    start = max((d for d in common if d <= period[0]), default=None)
    end = min((d for d in common if d >= period[1]), default=None)
    if start is None or end is None:
        return None

    used = sum(v[end] - v[start] for v in readings.values())
    # отчетът в деня на смяната се пише и като край на едната, и като начало на другата фактура
    slack = timedelta(days=1)
    inside = [d for d in mine if d["period_start"] >= start and d["period_end"] <= end + slack]
    billed = sum(d["consumption"] - d["details"]["share_m3"] for d in inside)
    empty = [_hole(a, b) for a, b in holes]
    empty = [h for h in empty if h[0] >= start and h[1] <= end + slack]
    m3 = (used - billed) * _days(period) / sum(_days(h) for h in empty) if empty else -1.0
    prices = [sum(d["details"]["prices"].values()) * _to_eur(d) for d in (before, after) if d["details"]["prices"]]
    if m3 < 0 or not prices:
        return None
    m3 = round(m3, 2)
    return m3, m3 * mean(prices)


# ---------- обичайната сума, когато няма показания ----------

def _usual(book: Ledger, pair: Pair, month: str) -> float | None:
    """Средното от съседните месеци. Проверено срещу истинските фактури, греши по-малко от „колкото лани“.

    Без следващ месец парното не се преценява: между октомври и ноември скача три пъти.
    """
    rows = book.select(pair[0])
    known = rows[rows["service"] == pair[1]].groupby("month")["amount"].sum()
    known = known[known.index.isin(book.covered.get(pair, ()))]
    around = [*known[known.index < month].tail(1), *known[known.index > month].head(1)]
    return float(mean(around)) if len(around) == 2 or (around and pair[1] != "heating") else None


# ---------- какво предстои ----------

@dataclass(frozen=True)
class Expected:
    """Следваща фактура, съдено по това кога са идвали досегашните."""
    property: str
    service: str
    month: str
    about: date
    late: bool
    later: bool = False  # датата е краят на самия период, тоест излиза някъде след нея


def expected(book: Ledger, docs: list[dict], today: date) -> list[Expected]:
    """За всяка партида: следващата фактура, а ако има и вече закъснели, и тях."""
    regular: dict[Pair, list[dict]] = defaultdict(list)
    for d in docs:
        if d["property"] and d["doc_type"] == INVOICE:
            regular[(d["property"], PROVIDERS[d["provider"]][0])].append(d)
    out = []
    for pair, mine in regular.items():
        mine.sort(key=lambda d: d["period_end"])
        end = mine[-1]["period_end"]
        if mm.of(end) < mm.add(mm.of(today), -2 * ACTIVE_MONTHS):  # партидата е закрита
            continue
        lag = timedelta(days=round(median((d["issue_date"] - d["period_end"]).days for d in mine[-RECENT:])))
        grace = timedelta(days=GRACE_DAYS if lag else UNDATED_GRACE)
        while True:
            end = _month_later(end)
            month, about = mm.of(end - timedelta(days=10)), end + lag
            if month not in book.covered.get(pair, ()):
                out.append(Expected(*pair, month, about, late=today > about + grace, later=not lag))
            if about >= today:
                break
    order = {s: i for i, s in enumerate(METERED)}
    return sorted(out, key=lambda e: (e.about, e.property, order[e.service]))


def _month_later(day: date) -> date:
    """31.10 -> 30.11 -> 31.12; 15.11 -> 15.12"""
    year, month = map(int, mm.add(mm.of(day), 1).split("-"))
    last = calendar.monthrange(year, month)[1]
    end_of_month = day.day == calendar.monthrange(day.year, day.month)[1]
    return date(year, month, last if end_of_month else min(day.day, last))
