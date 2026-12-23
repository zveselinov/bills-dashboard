"""Потребление по месеци: ток, вода, парно. Всички суми са в евро с ДДС."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from itertools import pairwise

from . import months as mm
from .ledger import annual_by_month
from .pdf import ANNUAL, INVOICE

Series = dict[str, float]  # месец -> стойност


@dataclass
class Electricity:
    day: Series = field(default_factory=lambda: defaultdict(float))
    night: Series = field(default_factory=lambda: defaultdict(float))
    price: Series = field(default_factory=dict)  # крайна цена за kWh с мрежа и ДДС


@dataclass
class Water:
    billed: Series = field(default_factory=lambda: defaultdict(float))
    metered: Series = field(default_factory=dict)  # по истински показания на водомерите
    price: Series = field(default_factory=dict)


@dataclass
class Heating:
    heating: Series = field(default_factory=lambda: defaultdict(float))    # kWh за отопление
    hot_water: Series = field(default_factory=lambda: defaultdict(float))  # kWh за топла вода
    undivided: Series = field(default_factory=lambda: defaultdict(float))  # kWh, за които няма разбивка
    price: Series = field(default_factory=dict)                            # € за MWh
    billed: Series = field(default_factory=lambda: defaultdict(float))     # € по прогнозни фактури
    actual: Series = field(default_factory=lambda: defaultdict(float))     # € след изравняване
    reconciled: set[str] = field(default_factory=set)                      # месеци с изравнителна


def _of(docs: list[dict], provider: str, prop: str) -> list[dict]:
    return sorted((d for d in docs if d["provider"] == provider and d["property"] == prop),
                  key=lambda d: d["period_end"])


def _gross(doc: dict, net: float) -> float:
    """Нетна цена от фактурата -> евро с ДДС."""
    rate = doc["vat"] / doc["net"] if doc["net"] else 0.2
    return net * (1 + rate) * (doc["total_eur"] / doc["total"] if doc["total"] else 1)


def electricity(docs: list[dict], prop: str) -> Electricity:
    out = Electricity()
    for d in _of(docs, "electrohold", prop):
        for month, share in mm.spread(d["period_start"], d["period_end"]).items():
            out.day[month] += d["details"]["day_kwh"] * share
            out.night[month] += d["details"]["night_kwh"] * share
            if d["consumption"]:
                out.price[month] = d["total_eur"] / d["consumption"]
    return out


def water(docs: list[dict], prop: str) -> Water:
    out = Water()
    readings: dict[str, dict[date, float]] = defaultdict(dict)
    for d in _of(docs, "sofiyska_voda", prop):
        for month, share in mm.spread(d["period_start"], d["period_end"]).items():
            out.billed[month] += d["consumption"] * share
            if prices := d["details"]["prices"]:
                out.price[month] = _gross(d, sum(prices.values()))
        for m in d["details"]["meters"]:
            for side in ("from", "to"):
                if m[f"{side}_kind"] == "real":
                    readings[m["meter"]][date.fromisoformat(m[side])] = m[f"{side}_value"]
    out.metered = _between_readings(readings)
    return out


def _between_readings(readings: dict[str, dict[date, float]]) -> Series:
    """Кубиците между два истински отчета, разпределени по дни.

    Фактурите често са по „изчислен отчет“ и се изравняват през 3 месеца, затова скачат.
    """
    total: Series = defaultdict(float)
    days: dict[str, set[date]] = defaultdict(set)
    for values in readings.values():
        points = sorted(values.items())
        for (d1, v1), (d2, v2) in pairwise(points):
            if v2 < v1:
                continue
            start = d1 + timedelta(days=1)
            for month, share in mm.day_split(start, d2).items():
                total[month] += (v2 - v1) * share
            for i in range((d2 - start).days + 1):
                day = start + timedelta(days=i)
                days[mm.of(day)].add(day)
    return {m: v for m, v in total.items() if len(days[m]) >= 0.9 * mm.days_in(m)}


def heating(docs: list[dict], prop: str) -> Heating:
    out = Heating()
    mine = _of(docs, "toplofikacia", prop)
    by_number = {d["number"]: d for d in mine}
    reversed_numbers = {c["number"] for d in mine if d["doc_type"] == ANNUAL for c in d["details"]["credited"]}

    for d in mine:
        rate = d["total_eur"] / d["total"] if d["total"] else 1
        if d["doc_type"] == ANNUAL:
            for part in annual_by_month(d, by_number):
                out.reconciled.add(part.month)
                out.actual[part.month] += part.amount * rate
                if part.hot_water_mwh is None:
                    out.undivided[part.month] += 1000 * part.mwh
                else:
                    out.hot_water[part.month] += 1000 * part.hot_water_mwh
                    out.heating[part.month] += 1000 * (part.mwh - part.hot_water_mwh)
            for c in d["details"]["credited"]:
                out.billed[c["month"]] += c["amount"] * rate
            continue
        det = d["details"]
        if d["doc_type"] == INVOICE and det.get("price_mwh"):
            out.price[mm.of(d["period_end"])] = _gross(d, det["price_mwh"])
        if d["number"] in reversed_numbers:
            continue
        for month, share in mm.spread(d["period_start"], d["period_end"]).items():
            out.hot_water[month] += 1000 * share * (det.get("hot_water_mwh") or 0)
            out.heating[month] += 1000 * share * sum(det.get(f"{k}_mwh") or 0 for k in ("heating", "building", "common"))
    return out
