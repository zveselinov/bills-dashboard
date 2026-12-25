"""Плащанията по месеци за телефона, интернета и таксите: какво е платено и какво още предстои по договора.

Въведеното на ръка се помни отделно от цената, затова остава, дори после цената или операторът да се сменят.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

import pandas as pd

from . import contracts
from . import months as mm
from .config import COMMON
from .ledger import monthly_amount, tariff_for

Subscription = tuple[str, str]  # (услуга, апартамент): редът е като в ключа на ръчните суми
Overrides = Mapping[tuple[str, str, str], float]

PHONE: Subscription = ("phone", COMMON)
AT_ONCE = (3, 6, 12, 24)  # за толкова месеца се плаща наведнъж


@dataclass(frozen=True)
class Payment:
    amount: float
    source: str          # manual, fixed, excel, assumed: както в месечната книга; expected: месецът още не е дошъл
    price: float | None  # по договор за същия месец; None: не се знае

    @property
    def paid(self) -> bool:
        """Бъдещ месец се брои за платен само ако е въведен."""
        return self.source != "expected"

    @property
    def extra(self) -> float:
        """Колко е платено над договора."""
        return max(self.amount - self.price, 0.0) if self.price is not None else 0.0


def entered(overrides: Overrides, service: str, prop: str) -> dict[str, float]:
    """месец -> платено, само въведеното на ръка"""
    return {month: amount for (*pair, month), amount in sorted(overrides.items()) if pair == [service, prop]}


def with_changes(overrides: Overrides, changes: Mapping[tuple[str, str, str], float | None]) -> Overrides:
    """Ръчните суми заедно с написаното, още преди да е записано. None: сумата е изтрита и важи тази по договора."""
    return {where: amount for where, amount in {**overrides, **changes}.items() if amount is not None}


def from_excel(excel: pd.DataFrame | None, service: str, prop: str) -> dict[str, float]:
    if excel is None or excel.empty:
        return {}
    rows = excel[(excel["service"] == service) & (excel["property"] == prop)]
    return {m: round(float(a), 2) for m, a in rows.groupby("month")["amount"].sum().items()}


def tariffs_of(recurring: list[dict], service: str, prop: str) -> list[dict]:
    """Въведените цени, най-старата е първа."""
    return sorted((r for r in recurring if (r["service"], r["property"]) == (service, prop)), key=lambda r: r["valid_from"])


def usual(recurring: list[dict], service: str, prop: str, month: str) -> float | None:
    """Колко е на месец по договор."""
    tariffs = tariffs_of(recurring, service, prop)
    return round(monthly_amount(tariff_for(tariffs, month)[0]), 2) if tariffs else None


def last_month(agreements: list[dict], service: str, prop: str, today: date) -> str:
    """Докъде стигат месеците: до последната сметка по договора. Без крайна дата: до края на идната година."""
    end = contracts.runs_until(agreements, service, prop)
    return max(mm.of(today), contracts.last_bill(end) if end else f"{today.year + 1}-12")


def beginning(agreements: list[dict], tariffs: list[dict], service: str, prop: str, start: str) -> str:
    """Докъде назад се връща приетата цена: до януари на годината на първия договор, а без договор на първата цена.

    start: първият месец на апартамента в таблото. Преди него няма какво да се приема.
    """
    if prop != COMMON and start:
        start = contracts.service_start(agreements, service, prop, start)
    year = contracts.first_year(agreements, service, prop)
    return max(start, year or (f"{tariffs[0]['valid_from'][:4]}-01" if tariffs else ""))


def history(service: str, prop: str, recurring: list[dict], overrides: Overrides, excel: pd.DataFrame | None,
            agreements: list[dict], start: str, today: date) -> dict[str, Payment]:
    """месец -> платено или очаквано, от първата известна година до последната сметка по договора.

    До днес важат същите правила като в таблото. Нататък сумата е по договор и още не е платена (expected).
    Нули в самото начало значат, че услугата още я е нямало, затова такива месеци не се показват.
    """
    tariffs = tariffs_of(recurring, service, prop)
    by_hand, old = entered(overrides, service, prop), from_excel(excel, service, prop)
    first = beginning(agreements, tariffs, service, prop, start)
    while by_hand.get(first) == 0:
        first = mm.add(first, 1)
    before = {m for m, amount in by_hand.items() if not amount and m < first}
    by_hand = {m: amount for m, amount in by_hand.items() if m not in before}
    starts = [*by_hand, *old, *(t["valid_from"] for t in tariffs[:1])]
    if tariffs and tariffs[0].get("backfill", True):
        starts.append(first)
    if not starts:
        return {}

    now, until = mm.of(today), last_month(agreements, service, prop, today)
    out = {}
    for month in mm.span(min(starts), max([until, *by_hand])):
        if month in before:
            continue
        tariff, early = tariff_for(tariffs, month) if tariffs else (None, True)
        price = None if early else monthly_amount(tariff)
        if month in by_hand:
            out[month] = Payment(by_hand[month], "manual", price)
        elif month > now:
            if price and month <= until:
                out[month] = Payment(price, "expected", price)
        elif price is not None:
            out[month] = Payment(price, "fixed", price)
        elif month in old:
            out[month] = Payment(old[month], "excel", None)
        elif tariff and tariff.get("backfill", True) and month >= first:
            out[month] = Payment(monthly_amount(tariff), "assumed", None)
    return out


def months_at_once(amount: float, tariff: dict | None) -> int | None:
    """За колко месеца е платеното: 60 € при 60 € на година са за 12, а не дванайсет пъти по-скъп месец.

    Годишна цена почти винаги се плаща на вноски, затова там стига и тримесечна. При месечна висока сметка е по-вероятна от
    предплащане, докато не стане колкото за половин година.
    """
    price = monthly_amount(tariff) if tariff else 0.0
    if not price or amount < price * (2.5 if tariff["per"] == "year" else 6):
        return None
    return min(AT_ONCE, key=lambda n: abs(math.log(amount / (n * price))))


def split(amount: float, month: str, count: int) -> dict[str, float]:
    """Платеното наведнъж, разделено поравно от този месец нататък. Стотинките от закръглянето са в последния."""
    part = round(amount / count, 2)
    months = mm.span(month, mm.add(month, count - 1))
    return {**dict.fromkeys(months, part), months[-1]: round(amount - part * (count - 1), 2)}


def awaited(overrides: Overrides, today: date) -> str | None:
    """За кой месец от телефона да попита таблото: текущия, или предишния, ако само той е пропуснат от редицата."""
    months, now = entered(overrides, *PHONE), mm.of(today)
    before = mm.add(now, -1)
    if before not in months and mm.add(before, -1) in months:
        return before
    return None if now in months else now
