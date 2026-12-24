"""Потребление: колко харчи всеки апартамент по месеци и на ден. Мерките са от уредите, цените са в евро с ДДС."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from datetime import date
from itertools import pairwise

from . import months as mm
from . import prices, water
from .config import PROVIDERS
from .ledger import annual_by_month
from .pdf import ANNUAL, INVOICE
from .prices import DAY, NIGHT

Series = dict[str, float]  # месец -> стойност
PROVIDER_OF = {service: provider for provider, (service, _) in PROVIDERS.items()}


@dataclass
class Electricity:
    day: Series = field(default_factory=lambda: defaultdict(float))
    night: Series = field(default_factory=lambda: defaultdict(float))
    days: Series = field(default_factory=lambda: defaultdict(float))  # колко дни са във фактурите за месеца


@dataclass
class Water:
    used: Series = field(default_factory=lambda: defaultdict(float))  # m³ през водомерите на апартамента
    days: Series = field(default_factory=lambda: defaultdict(float))
    missing: Series = field(default_factory=dict)                     # същото за месеците, за които няма фактура
    forecast: set[str] = field(default_factory=set)                   # още няма реален отчет, m³ са от фактурата
    known_on: dict[str, date] = field(default_factory=dict)           # месец -> реалният отчет, от който се знае


@dataclass
class Heating:
    heating: Series = field(default_factory=lambda: defaultdict(float))    # kWh за отопление
    hot_water: Series = field(default_factory=lambda: defaultdict(float))  # kWh за топла вода
    undivided: Series = field(default_factory=lambda: defaultdict(float))  # kWh, за които няма разбивка
    billed: Series = field(default_factory=lambda: defaultdict(float))     # € по прогнозни фактури
    actual: Series = field(default_factory=lambda: defaultdict(float))     # € след изравняване
    reconciled: set[str] = field(default_factory=set)                      # месеци с изравнителна
    # за какво са парите, €: сборът на четирите е точно сметката в таблото
    heating_cost: Series = field(default_factory=lambda: defaultdict(float))
    hot_water_cost: Series = field(default_factory=lambda: defaultdict(float))
    undivided_cost: Series = field(default_factory=lambda: defaultdict(float))
    fees: Series = field(default_factory=lambda: defaultdict(float))       # дялово разпределение


@dataclass(frozen=True)
class Dial:
    """Показанията на един уред (или на една тарифа) в началото и в края."""
    name: str
    first: float
    last: float
    start: date  # първият ден, който влиза в разликата
    end: date

    @property
    def qty(self) -> float:
        return self.last - self.first


@dataclass(frozen=True)
class Use:
    """Колко е изразходвано и за колко дни. Без dials числата са по фактурите, а не по уреда."""
    qty: float
    start: date
    end: date
    dials: tuple[Dial, ...] = ()

    @property
    def days(self) -> int:
        return mm.days(self.start, self.end)

    @property
    def per_day(self) -> float:
        return self.qty / self.days


def _of(docs: Iterable[dict], service: str, prop: str) -> list[dict]:
    return water.ordered(d for d in docs if d["provider"] == PROVIDER_OF[service] and d["property"] == prop)


def _within(docs: list[dict], months: Collection[str]) -> list[dict]:
    return [d for d in docs if set(mm.pieces(d["period_start"], d["period_end"])) & set(months)]


def _on_invoices(docs: list[dict]) -> Use | None:
    """Без показания: количеството по фактурите за дните, за които са."""
    if not docs:
        return None
    return Use(sum(d["consumption"] or 0.0 for d in docs), docs[0]["period_start"], docs[-1]["period_end"])


# ---------- ток ----------

def electricity(docs: list[dict], prop: str) -> Electricity:
    out = Electricity()
    for d in _of(docs, "electricity", prop):
        whole = mm.days(d["period_start"], d["period_end"])
        for month, piece in mm.pieces(d["period_start"], d["period_end"]).items():
            days = mm.days(*piece)
            out.days[month] += days
            out.day[month] += d["details"]["day_kwh"] * days / whole
            out.night[month] += d["details"]["night_kwh"] * days / whole
    return out


def electricity_use(docs: list[dict], prop: str, months: Collection[str]) -> Use | None:
    """Разликата по електромера от първата до последната фактура за тези месеци.

    Липсваща фактура по средата не пречи, електромерът е отчел и нея. При смяна на електромера има по един ред за всеки.
    """
    mine = _within(_of(docs, "electricity", prop), months)
    runs: list[list[dict]] = []
    for d in mine:
        now = d["details"].get("readings") or {}
        if not (now.get(DAY) and now.get(NIGHT)):
            return _on_invoices(mine)
        before = runs[-1][-1] if runs else None
        same = before and all(now[t][0] >= before["details"]["readings"][t][1] for t in (DAY, NIGHT))
        if same and mm.days(before["period_end"], d["period_start"]) == 2:  # съседни периоди: показанието трябва да съвпада
            same = all(now[t][0] == before["details"]["readings"][t][1] for t in (DAY, NIGHT))
        if same:
            runs[-1].append(d)
        else:
            runs.append([d])
    dials = tuple(
        Dial(name, run[0]["details"]["readings"][t][0], run[-1]["details"]["readings"][t][1],
             run[0]["period_start"], run[-1]["period_end"])
        for run in runs for t, name in ((DAY, "Дневна"), (NIGHT, "Нощна")))
    return Use(sum(d.qty for d in dials), mine[0]["period_start"], mine[-1]["period_end"], dials) if mine else None


def electricity_year_ago(docs: list[dict], prop: str, months: Collection[str]) -> float | None:
    """На ден за същите месеци предната година, ако за всички тях има фактури."""
    mine = _of(docs, "electricity", prop)
    have = {m for d in mine for m in mm.pieces(d["period_start"], d["period_end"])}
    before = {mm.add(m, -12) for m in have & set(months)}
    use = electricity_use(docs, prop, before) if before <= have else None
    return use.per_day if use else None


# ---------- вода ----------

def _own(doc: dict) -> float:
    """m³ по водомерите на апартамента. Във фактурата има и дял от общото потребление на входа."""
    return (doc["consumption"] or 0.0) - doc["details"]["share_m3"]


def water_months(docs: list[dict], prop: str) -> Water:
    """По месеци: истинското потребление за дните на всяка фактура, а не прогнозата в нея."""
    out, mine = Water(), _of(docs, "water", prop)
    flow = water.Flow(mine)
    for d in mine:
        for month, piece in mm.pieces(d["period_start"], d["period_end"]).items():
            real = flow.between(water.meters_of(d), *piece) if water.meters_of(d) else None
            if real is not None:
                out.known_on[month] = flow.known_on[piece[1]]
            else:
                out.forecast.add(month)
                real = _own(d) * mm.days(*piece) / mm.days(d["period_start"], d["period_end"])
            out.used[month] += real
            out.days[month] += mm.days(*piece)
    for before, after in pairwise(mine):
        hole = before["period_end"] + water.DAY, after["period_start"] - water.DAY
        for month, piece in mm.pieces(*hole).items() if hole[0] <= hole[1] else ():
            if (real := flow.between(water.meters_of(after), *piece)) is not None:
                out.missing[month] = out.missing.get(month, 0.0) + real
    return out


def hot_meter(docs: list[dict], prop: str) -> str | None:
    """Кой от водомерите е за топлата вода: този, който показва колкото е отчела и Топлофикация.

    Във фактурата за вода не пише. None: водомерът е един, няма поне три общи месеца или числата не се връзват.
    """
    flow = water.Flow(_of(docs, "water", prop))
    heated = {mm.of(d["period_end"]): m3 for d in _of(docs, "heating", prop) if (m3 := d["details"].get("hot_water_m3"))}
    off = {}
    for meter in flow.by_meter:
        both = [(used, m3) for month, m3 in heated.items() if (used := flow.between([meter], *mm.bounds(month))) is not None]
        if len(both) >= 3:
            total = sum(m3 for _, m3 in both)
            off[meter] = abs(sum(used for used, _ in both) - total) / total
    best = min(off, key=off.get, default=None)
    clear = len(off) > 1 and off[best] <= 0.2 and all(v >= 0.4 for meter, v in off.items() if meter != best)
    return best if clear else None


def water_use(docs: list[dict], prop: str, months: Collection[str]) -> Use | None:
    """Разликата между първия и последния реален отчет в периода, за всеки водомер."""
    mine, hot = _of(docs, "water", prop), hot_meter(docs, prop)
    shown = _within(mine, months)
    if not shown:
        return None
    first, last = shown[0]["period_start"] - water.DAY, shown[-1]["period_end"]
    dials = []
    for meter, values in water.real_readings(mine).items():
        until = [day for day in values if day <= last]
        inside = [day for day in until if day >= first]
        points = inside if len(inside) > 1 else until[-2:]  # само един отчет в периода: от предишния до него
        if len(points) > 1 and points[-1] > first:
            kind = "" if hot is None else "Топла, " if meter == hot else "Студена, "
            dials.append(Dial(f"{kind}…{meter[-4:]}", values[points[0]], values[points[-1]], points[0] + water.DAY,
                              points[-1]))
    if not dials:
        return Use(sum(map(_own, shown)), shown[0]["period_start"], shown[-1]["period_end"])
    return Use(sum(d.qty for d in dials), min(d.start for d in dials), max(d.end for d in dials), tuple(dials))


def water_year_ago(docs: list[dict], prop: str, use: Use) -> float | None:
    """На ден за същите дни предната година."""
    mine = _of(docs, "water", prop)
    start, end = mm.later(use.start, -12), mm.later(use.end, -12)
    meters = {m for d in mine if d["period_end"] >= start and d["period_start"] <= end for m in water.meters_of(d)}
    qty = water.Flow(mine).between(meters, start, end) if meters else None
    return None if qty is None else qty / mm.days(start, end)


# ---------- парно ----------

def heating(docs: list[dict], prop: str) -> Heating:
    out = Heating()
    mine = _of(docs, "heating", prop)
    by_number = {d["number"]: d for d in mine}
    credited = {c["number"]: c["amount"] for d in mine if d["doc_type"] == ANNUAL for c in d["details"]["credited"]}

    for d in mine:
        rate = d["total_eur"] / d["total"] if d["total"] else 1
        det = d["details"]
        if d["doc_type"] == ANNUAL:
            for part in annual_by_month(d, by_number):
                out.reconciled.add(part.month)
                out.actual[part.month] += part.amount * rate
                if part.hot_water_mwh is None:
                    out.undivided[part.month] += 1000 * part.mwh
                    out.undivided_cost[part.month] += part.amount * rate
                    continue
                hot = part.hot_water_mwh / part.mwh if part.mwh else 0.0
                out.hot_water[part.month] += 1000 * part.hot_water_mwh
                out.heating[part.month] += 1000 * (part.mwh - part.hot_water_mwh)
                out.hot_water_cost[part.month] += part.amount * rate * hot
                out.heating_cost[part.month] += part.amount * rate * (1 - hot)
            for c in det["credited"]:
                out.billed[c["month"]] += c["amount"] * rate
            continue
        shares = mm.spread(d["period_start"], d["period_end"])
        if d["number"] in credited:  # от сторнираната прогнозна фактура остава само таксата
            for month, share in shares.items():
                out.fees[month] += (d["total"] - credited[d["number"]]) * rate * share
            continue
        hot = det.get("hot_water_mwh") or 0.0
        rooms = sum(det.get(f"{k}_mwh") or 0.0 for k in ("heating", "building", "common"))
        price = prices.of(d).get("", 0.0)
        for month, share in shares.items():
            out.hot_water[month] += 1000 * share * hot
            out.heating[month] += 1000 * share * rooms
            out.hot_water_cost[month] += share * hot * price
            out.heating_cost[month] += share * rooms * price
            out.fees[month] += share * (d["total_eur"] - (hot + rooms) * price)
    return out


@dataclass(frozen=True)
class HotWater:
    """Колко струва да се затопли водата, в месеците, за които Топлофикация дава и кубиците."""
    m3: float
    kwh: float
    price: float  # € за kWh

    @property
    def per_m3(self) -> float:
        return self.kwh / self.m3 * self.price


def hot_water(docs: list[dict], prop: str, months: Collection[str]) -> HotWater | None:
    known = [d for d in _within(_of(docs, "heating", prop), months)
             if d["doc_type"] == INVOICE and d["details"].get("hot_water_m3") and d["details"].get("price_mwh")]
    if not known:
        return None
    kwh = sum(1000 * d["details"]["hot_water_mwh"] for d in known)
    cost = sum(d["details"]["hot_water_mwh"] * prices.of(d)[""] for d in known)
    return HotWater(sum(d["details"]["hot_water_m3"] for d in known), kwh, cost / kwh) if kwh else None


# ---------- цени ----------

def price_months(docs: list[dict], service: str, props: Collection[str]) -> dict[str, Series]:
    """част от сметката -> месец -> цена. Доставчикът и тарифата са едни и същи за всички апартаменти."""
    best: dict[tuple[str, str], tuple[float, float]] = {}
    for prop in props:
        for d in _of(docs, service, prop):
            if d["doc_type"] == ANNUAL or not d["consumption"]:
                continue
            for part, price in prices.of(d).items():
                for month in mm.pieces(d["period_start"], d["period_end"]):
                    best[part, month] = max(best.get((part, month), (0.0, 0.0)), (abs(d["consumption"]), price))
    out: dict[str, Series] = {}
    for (part, month), (_, price) in sorted(best.items()):
        out.setdefault(part, {})[month] = price
    return out
