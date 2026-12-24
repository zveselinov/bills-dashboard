"""Потребление: колко харчи всеки апартамент по месеци, в мерките от фактурите. Цените са в евро с ДДС."""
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
    used: Series = field(default_factory=lambda: defaultdict(float))  # m³ през всички водомери на апартамента
    hot: Series = field(default_factory=lambda: defaultdict(float))   # от тях през водомера за топлата, ако се знае кой е
    billed: Series = field(default_factory=lambda: defaultdict(float))  # колко пише във фактурата, преди да се изравни
    days: Series = field(default_factory=lambda: defaultdict(float))
    missing: Series = field(default_factory=dict)                     # m³ за месеците, за които няма фактура
    forecast: set[str] = field(default_factory=set)                   # още няма реален отчет, m³ са от фактурата
    known_on: dict[str, date] = field(default_factory=dict)           # месец -> реалният отчет, от който се знае


@dataclass
class Heating:
    heating: Series = field(default_factory=lambda: defaultdict(float))    # MWh за отопление
    hot_water: Series = field(default_factory=lambda: defaultdict(float))  # MWh за топла вода
    undivided: Series = field(default_factory=lambda: defaultdict(float))  # MWh, за които няма разбивка
    billed: Series = field(default_factory=lambda: defaultdict(float))     # € по прогнозни фактури
    actual: Series = field(default_factory=lambda: defaultdict(float))     # € след изравняване
    reconciled: set[str] = field(default_factory=set)                      # месеци с изравнителна
    # за какво са парите, €: сборът на четирите е точно сметката в таблото
    heating_cost: Series = field(default_factory=lambda: defaultdict(float))
    hot_water_cost: Series = field(default_factory=lambda: defaultdict(float))
    undivided_cost: Series = field(default_factory=lambda: defaultdict(float))
    fees: Series = field(default_factory=lambda: defaultdict(float))       # дялово разпределение


def _of(docs: Iterable[dict], service: str, prop: str) -> list[dict]:
    return water.ordered(d for d in docs if d["provider"] == PROVIDER_OF[service] and d["property"] == prop)


def _within(docs: list[dict], months: Collection[str]) -> list[dict]:
    return [d for d in docs if set(mm.pieces(d["period_start"], d["period_end"])) & set(months)]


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


# ---------- вода ----------

def _own(doc: dict) -> float:
    """m³ по водомерите на апартамента. Във фактурата има и дял от общото потребление на входа."""
    return (doc["consumption"] or 0.0) - doc["details"]["share_m3"]


def water_months(docs: list[dict], prop: str) -> Water:
    """По месеци: истинското потребление за дните на всяка фактура, а не прогнозата в нея."""
    out, mine, hot = Water(), _of(docs, "water", prop), hot_meter(docs, prop)
    flow = water.Flow(mine)
    for d in mine:
        for month, piece in mm.pieces(d["period_start"], d["period_end"]).items():
            meters, share = water.meters_of(d), mm.days(*piece) / mm.days(d["period_start"], d["period_end"])
            real = flow.between(meters, *piece) if meters else None
            if real is not None:
                out.known_on[month] = flow.known_on[piece[1]]
                warm = flow.between([hot], *piece) if hot in meters else 0.0
            else:
                out.forecast.add(month)
                real = _own(d) * share
                warm = sum(m["m3"] for m in d["details"]["meters"] if m["meter"] == hot) * share
            out.used[month] += real
            out.billed[month] += _own(d) * share
            if hot:
                out.hot[month] += warm
            out.days[month] += mm.days(*piece)
    for before, after in pairwise(mine):
        hole = before["period_end"] + water.DAY, after["period_start"] - water.DAY
        for month, piece in mm.pieces(*hole).items() if hole[0] <= hole[1] else ():
            if (real := flow.between(water.meters_of(after), *piece)) is not None:
                out.missing[month] = out.missing.get(month, 0.0) + real
    return out


def monthly(docs: list[dict], service: str, prop: str) -> Series:
    """месец -> всичко за услугата, в мярката от фактурата."""
    if service == "electricity":
        power = electricity(docs, prop)
        return {m: v + power.night[m] for m, v in power.day.items()}
    if service == "water":
        return dict(water_months(docs, prop).used)
    heat, out = heating(docs, prop), {}
    for part in (heat.heating, heat.hot_water, heat.undivided):
        for month, mwh in part.items():
            out[month] = out.get(month, 0.0) + mwh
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
                    out.undivided[part.month] += part.mwh
                    out.undivided_cost[part.month] += part.amount * rate
                    continue
                hot = part.hot_water_mwh / part.mwh if part.mwh else 0.0
                out.hot_water[part.month] += part.hot_water_mwh
                out.heating[part.month] += part.mwh - part.hot_water_mwh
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
            out.hot_water[month] += share * hot
            out.heating[month] += share * rooms
            out.hot_water_cost[month] += share * hot * price
            out.heating_cost[month] += share * rooms * price
            out.fees[month] += share * (d["total_eur"] - (hot + rooms) * price)
    return out


@dataclass(frozen=True)
class HotWater:
    """Колко струва да се затопли водата, в месеците, за които Топлофикация дава и кубиците."""
    m3: float
    cost: float  # €

    @property
    def per_m3(self) -> float:
        return self.cost / self.m3


def hot_water(docs: list[dict], prop: str, months: Collection[str]) -> HotWater | None:
    known = [d["details"] | {"price": prices.of(d)[""]} for d in _within(_of(docs, "heating", prop), months)
             if d["doc_type"] == INVOICE and d["details"].get("hot_water_m3") and d["details"].get("price_mwh")]
    cost = sum(d["hot_water_mwh"] * d["price"] for d in known)
    return HotWater(sum(d["hot_water_m3"] for d in known), cost) if cost else None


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


# ---------- последната фактура, както е на хартията ----------

@dataclass(frozen=True)
class Line:
    """Ред от фактурата: показанията на уреда, ако ги има, и количеството."""
    name: str
    qty: float | None = None     # в мярката на услугата; None: само пари
    old: float | None = None
    new: float | None = None
    amount: float | None = None  # € с ДДС


def last_invoice(docs: list[dict], service: str, prop: str, months: Collection[str]) -> dict | None:
    """Последната фактура за периода. При парното известията и годишната изравнителна са поправки, а не месец."""
    mine = [d for d in _within(_of(docs, service, prop), months) if service != "heating" or d["doc_type"] == INVOICE]
    return max(mine, key=lambda d: d["period_end"], default=None)


def lines(doc: dict, hot: str | None = None) -> list[Line]:
    """Редовете на една фактура. Сборът на количествата е точно количеството по нея. hot: виж hot_meter()."""
    details = doc["details"]
    if doc["provider"] == "electrohold":
        dials = details.get("readings") or {}
        return [Line(name, details[f"{t}_kwh"], *(dials.get(t) or (None, None)))
                for t, name in ((DAY, "Дневна"), (NIGHT, "Нощна"))]
    if doc["provider"] == "sofiyska_voda":
        return _water_lines(doc, hot)
    price = prices.of(doc).get("", 0.0)
    kinds = (("heating", "Отопление на имота"), ("building", "Сградна инсталация"), ("common", "Общи части"),
             ("hot_water", "Топла вода"))
    out = [Line(name, mwh, amount=mwh * price) for kind, name in kinds if (mwh := details.get(f"{kind}_mwh"))]
    rest = doc["total_eur"] - sum(line.amount for line in out)
    return [*out, Line("Дялово разпределение", amount=rest)] if abs(rest) >= 0.005 else out


def _dial(meter: str, hot: str | None) -> str:
    """Как се казва водомерът: „Студена“, „Топла“ или последните цифри от номера, ако не се знае кой какъв е."""
    return f"Водомер …{meter[-4:]}" if hot is None else "Топла" if meter == hot else "Студена"


def readings(docs: list[dict], service: str, prop: str) -> dict[str, Series]:
    """уред -> месец -> показанието в края на фактурата, само истинските отчети. Сверява се с уреда вкъщи."""
    out: dict[str, Series] = {}
    hot = hot_meter(docs, prop) if service == "water" else None
    for d in _of(docs, service, prop):
        month = max(mm.pieces(d["period_start"], d["period_end"]))
        if service == "water":
            known = {_dial(m["meter"], hot): m["to_value"] for m in d["details"]["meters"] if m["to_kind"] == "real"}
        else:
            dials = d["details"].get("readings") or {}
            known = {name: dials[t][1] for t, name in ((DAY, "Дневна"), (NIGHT, "Нощна")) if dials.get(t)}
        for name, value in known.items():
            out.setdefault(name, {})[month] = value
    return dict(sorted(out.items(), key=lambda kv: kv[0] in ("Топла", "Нощна")))


def _water_lines(doc: dict, hot: str | None) -> list[Line]:
    dials: dict[str, tuple[float, float, float]] = {}  # при смяна на цената един водомер е на два реда
    for m in doc["details"]["meters"]:
        first, _, used = dials.get(m["meter"], (m["from_value"], 0.0, 0.0))
        dials[m["meter"]] = first, m["to_value"], used + m["m3"]

    order = sorted(dials, key=lambda meter: meter == hot)
    out = [Line(_dial(meter, hot), dials[meter][2], *dials[meter][:2]) for meter in order]
    if out and abs(billed := _own(doc) - sum(line.qty for line in out)) >= 0.05:  # реален отчет след прогнозни фактури
        out.append(Line("Вече платени по прогноза", billed))
    if abs(doc["details"]["share_m3"]) >= 0.005:
        out.append(Line("Дял от общото за входа", doc["details"]["share_m3"]))
    return out
