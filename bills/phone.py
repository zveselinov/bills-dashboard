"""Телефонът: колко е платено всеки месец. Въведеното на ръка се помни отделно от цената по договор."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd

from . import contracts
from . import months as mm
from .config import COMMON
from .ledger import monthly_amount, tariff_for

SERVICE, PROPERTY = PHONE = ("phone", COMMON)

Overrides = dict[tuple[str, str, str], float]


@dataclass(frozen=True)
class Payment:
    amount: float
    source: str          # manual, fixed, excel, assumed: както в месечната книга
    price: float | None  # по договор за същия месец; None: не се знае

    @property
    def extra(self) -> float:
        """Колко е платено над договора."""
        return max(self.amount - self.price, 0.0) if self.price is not None else 0.0


def entered(overrides: Overrides) -> dict[str, float]:
    """месец -> платено, само въведеното на ръка"""
    return {month: amount for (*pair, month), amount in sorted(overrides.items()) if tuple(pair) == PHONE}


def from_excel(excel: pd.DataFrame | None) -> dict[str, float]:
    if excel is None or excel.empty:
        return {}
    rows = excel[excel["service"] == SERVICE]
    return {m: round(float(a), 2) for m, a in rows.groupby("month")["amount"].sum().items()}


def usual(recurring: list[dict], month: str) -> float | None:
    """Колко е на месец по договор."""
    tariffs = [r for r in recurring if (r["service"], r["property"]) == PHONE]
    return round(monthly_amount(tariff_for(tariffs, month)[0]), 2) if tariffs else None


def beginning(agreements: list[dict], first: str) -> str:
    """Докъде назад се връща цената: до годината на първия договор, но не преди първия месец на таблото."""
    return max(first, contracts.beginnings(agreements).get((PROPERTY, SERVICE), ""))


def payments(recurring: list[dict], overrides: Overrides, excel: pd.DataFrame | None, first: str,
             today: date) -> dict[str, Payment]:
    """месец -> платено, от първия известен месец до днес. Важат същите правила като в таблото.

    first: виж beginning(). Дотам се връща цена, отбелязана като „плащах толкова и преди това“.
    Нули в самото начало значат, че телефонът още го е нямало, затова такива месеци не се показват.
    """
    tariffs = sorted((r for r in recurring if (r["service"], r["property"]) == PHONE), key=lambda r: r["valid_from"])
    by_hand, old = entered(overrides), from_excel(excel)
    while by_hand.get(first) == 0:
        first = mm.add(first, 1)
    before = {m for m, amount in by_hand.items() if not amount and m < first}
    by_hand = {m: amount for m, amount in by_hand.items() if m not in before}
    starts = [*by_hand, *old, *(t["valid_from"] for t in tariffs[:1])]
    if tariffs and tariffs[0].get("backfill", True):
        starts.append(first)
    if not starts:
        return {}
    out = {}
    for month in mm.span(min(starts), max([mm.of(today), *by_hand])):
        if month in before:
            continue
        tariff, early = tariff_for(tariffs, month) if tariffs else (None, True)
        price = None if early else monthly_amount(tariff)
        if month in by_hand:
            out[month] = Payment(by_hand[month], "manual", price)
        elif month > mm.of(today):
            continue
        elif price is not None:
            out[month] = Payment(price, "fixed", price)
        elif month in old:
            out[month] = Payment(old[month], "excel", None)
        elif tariff and tariff.get("backfill", True) and month >= first:
            out[month] = Payment(monthly_amount(tariff), "assumed", None)
    return out


def awaited(overrides: Overrides, today: date) -> str | None:
    """За кой месец да попита таблото: текущия, или предишния, ако само той е пропуснат от редицата."""
    months, now = entered(overrides), mm.of(today)
    before = mm.add(now, -1)
    if before not in months and mm.add(before, -1) in months:
        return before
    return None if now in months else now
