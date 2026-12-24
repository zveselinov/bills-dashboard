"""Водата: колко е минало през водомерите и колко струва месецът, след като прогнозните фактури се изравнят.

Част от фактурите са по „изчислен отчет“, т.е. прогноза. Следващият реален отчет я изравнява: с по-голяма фактура,
а когато прогнозата е била висока, с кредитно известие. Затова една фактура сама по себе си не казва колко вода е
изразходвана: сметката на юни може да е два месеца наведнъж, а на декември да е „отрицателна“.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import pairwise

from . import months as mm
from . import prices

DAY = timedelta(days=1)
Readings = dict[str, dict[date, float]]  # водомер -> {ден: показание в края му}


def ordered(docs: Iterable[dict]) -> list[dict]:
    return sorted(docs, key=lambda d: (d["period_start"], d["period_end"]))


def real_readings(docs: Iterable[dict]) -> Readings:
    """Само истинските отчети, всеки с деня, в края на който е показанието.

    Старото показание се пише ту с последния ден на предишния период, ту с първия на новия. Това е един и същи отчет.
    """
    out: Readings = defaultdict(dict)
    older = []
    for d in docs:
        for m in d["details"]["meters"]:
            values, start = out[m["meter"]], date.fromisoformat(m["from"])
            if m["to_kind"] == "real":
                values[date.fromisoformat(m["to"])] = m["to_value"]
            if m["from_kind"] == "real":
                if d["period_start"] - DAY <= start <= d["period_start"]:
                    values.setdefault(d["period_start"] - DAY, m["from_value"])
                else:  # изравняване: разликата е от реален отчет преди няколко фактури
                    older.append((values, start, m["from_value"]))
    for values, day, value in older:
        if day - DAY not in values:
            values.setdefault(day, value)
    return {meter: dict(sorted(values.items())) for meter, values in out.items() if values}


class Flow:
    """Истинското потребление ден по ден: разликата между два реални отчета, разделена поравно на дните между тях."""

    def __init__(self, docs: Iterable[dict]):
        self.by_meter: dict[str, dict[date, float]] = {}
        self.known_on: dict[date, date] = {}  # ден -> кога е отчетът, от който се знае
        for meter, values in real_readings(docs).items():
            days = self.by_meter[meter] = {}
            for (d1, v1), (d2, v2) in pairwise(values.items()):
                for i in range((d2 - d1).days if v2 >= v1 else 0):
                    day = d1 + (i + 1) * DAY
                    days[day] = (v2 - v1) / (d2 - d1).days
                    self.known_on[day] = max(d2, self.known_on.get(day, d2))

    def between(self, meters: Iterable[str], start: date, end: date) -> float | None:
        """m³ за дните от start до end включително. None, ако за някой от тях още няма реален отчет."""
        total, span = 0.0, [start + i * DAY for i in range(mm.days(start, end))]
        for meter in meters:
            days = self.by_meter.get(meter, {})
            if any(day not in days for day in span):
                return None
            total += sum(days[day] for day in span)
        return total


def meters_of(doc: dict) -> list[str]:
    return list(dict.fromkeys(m["meter"] for m in doc["details"]["meters"]))


# ---------- парите: прогнозните фактури след изравняване ----------

@dataclass(frozen=True)
class Settled:
    """Какво се пада на периода на една фактура, след като следващият реален отчет я е изравнил."""
    amount: float  # €
    m3: float
    closing: dict  # фактурата (или кредитното известие) с реалния отчет


def _real_since(doc: dict) -> date | None:
    """От кой ден е истинската разлика във фактура с реален отчет. None: новото показание е прогнозно."""
    lines = doc["details"]["meters"]
    last = {m["meter"]: m["to_kind"] for m in lines}  # при смяна на цената един водомер е на два реда
    if any(kind != "real" for kind in last.values()):
        return None
    return min((date.fromisoformat(m["from"]) for m in lines if m["from_kind"] == "real"), default=doc["period_start"])


def settled(docs: Iterable[dict]) -> dict[int, Settled]:
    """id на фактура -> дялът ѝ след изравняване, само за фактурите между два реални отчета.

    Сборът на групата остава точно колкото е по фактурите. Дели се по дни и по цената, която е била в сила.
    Ако фактура от групата липсва, нищо не се дели: част от парите не са тук.
    """
    out: dict[int, Settled] = {}
    run: list[dict] = []
    for d in ordered(docs):
        if run and d["period_start"] != run[-1]["period_end"] + DAY:
            run = []
        run.append(d)
        since = _real_since(d)
        if since is None:
            continue
        if len(run) > 1 and since >= run[0]["period_start"] - DAY:
            out |= _divided(run)
        run = []
    return out


def _divided(run: list[dict]) -> dict[int, Settled]:
    days = [mm.days(d["period_start"], d["period_end"]) for d in run]
    rates = [prices.of(d).get("") for d in run]
    weights = [n * (rate if all(rates) else 1.0) for n, rate in zip(days, rates)]
    amount, m3 = sum(d["total_eur"] for d in run), sum(d["consumption"] or 0.0 for d in run)
    return {d["id"]: Settled(amount * w / sum(weights), m3 * n / sum(days), run[-1])
            for d, n, w in zip(run, days, weights)}
