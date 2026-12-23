"""Какво стои зад числата: цена или потребление, студ или повече топлене, какво предстои."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from . import months as mm
from .config import PROVIDERS, RECURRING, SERVICES
from .ledger import Ledger, group_recurring, monthly_amount, tariff_for, tax_amount
from .store import to_eur


@dataclass
class Change:
    """Една услуга, сравнена със СЪЩИТЕ месеци предната година."""
    property: str
    service: str
    months: list[str]
    before: float
    now: float
    qty_before: float
    qty_now: float
    from_usage: float  # колко евро идват от различно потребление
    from_price: float  # останалото: цена и такси

    @property
    def diff(self) -> float:
        return self.now - self.before


def year_over_year(ledger: Ledger, months: list[str], prop: str | None = None) -> list[Change]:
    """Сравнява само месеци, за които има фактура и в двете години.

    Така липсваща фактура или услуга, която е започнала по-късно, не изглежда като поскъпване.
    """
    out = []
    for (p, service), covered in ledger.covered.items():
        if prop and p != prop:
            continue
        pairs = [m for m in months if m in covered and mm.add(m, -12) in covered]
        rows = ledger.rows[(ledger.rows["property"] == p) & (ledger.rows["service"] == service)]
        by_month = {m: g for m, g in rows.groupby("month")}
        pairs = [m for m in pairs if m in by_month and mm.add(m, -12) in by_month]
        if not pairs:
            continue

        old_rows = rows[rows["month"].isin([mm.add(m, -12) for m in pairs])]
        new_rows = rows[rows["month"].isin(pairs)]
        before, now = float(old_rows["amount"].sum()), float(new_rows["amount"].sum())
        q0, q1 = float(old_rows["qty"].sum()), float(new_rows["qty"].sum())
        average = before / q0 if q0 > 0 else 0.0
        usage = 0.0
        for m in pairs:
            old = by_month[mm.add(m, -12)]
            priced = old.dropna(subset=["price"])
            price = float(priced.loc[priced["qty"].abs().idxmax(), "price"]) if len(priced) else average
            usage += (float(by_month[m]["qty"].sum()) - float(old["qty"].sum())) * price
        out.append(Change(p, service, pairs, before, now, q0, q1, usage, now - before - usage))
    return sorted(out, key=lambda c: -abs(c.diff))


@dataclass
class HeatingMonth:
    month: str
    kwh: float
    degree_days: float
    temp_c: float | None

    @property
    def per_degree_day(self) -> float:
        return self.kwh / self.degree_days


def heating_months(docs: list[dict], prop: str) -> list[HeatingMonth]:
    """Само месеци с реален отчет: при прогнозните киловатчасовете не са твои."""
    out = []
    for d in docs:
        det = d["details"]
        if d["property"] != prop or d["provider"] != "toplofikacia" or det.get("report") != "real":
            continue
        kwh = 1000 * sum(det.get(f"{k}_mwh") or 0.0 for k in ("heating", "building", "common"))
        if kwh and det.get("degree_days"):
            out.append(HeatingMonth(mm.of(d["period_end"]), kwh, det["degree_days"], det.get("temp_c")))
    return sorted(out, key=lambda h: h.month)


def upcoming(docs: list[dict], today: date, prop: str | None = None) -> list[dict]:
    """Фактури, чийто срок още не е минал и не са отбелязани като платени."""
    out = []
    for d in docs:
        if d["paid"] or not d["property"] or not d["due_date"] or d["due_date"] < today:
            continue
        if prop and d["property"] != prop:
            continue
        to_pay = d["details"].get("to_pay")  # при водата включва старо салдо
        amount = to_eur(d["total"] if to_pay is None else to_pay, d["currency"])
        if amount > 0:
            out.append({**d, "service": PROVIDERS[d["provider"]][0], "to_pay_eur": amount})
    return sorted(out, key=lambda d: (d["due_date"], -d["to_pay_eur"]))


@dataclass
class Step:
    """Разликата между два месеца и услугата, която я обяснява най-много."""
    month: str
    previous: str
    diff: float
    property: str
    service: str
    driver_diff: float


def month_step(ledger: Ledger, month: str, prop: str | None = None) -> Step | None:
    previous = mm.add(month, -1)
    if previous not in ledger.months or previous < ledger.starts.get(prop, "") or not ledger.is_complete(previous, prop):
        return None
    now = ledger.select(prop, [month]).groupby(["property", "service"])["amount"].sum()
    old = ledger.select(prop, [previous]).groupby(["property", "service"])["amount"].sum()
    if now.empty or old.empty:
        return None
    diff = now.sub(old, fill_value=0.0)
    driver = diff.abs().idxmax()
    return Step(month, previous, float(diff.sum()), driver[0], driver[1], float(diff[driver]))


def by_year(ledger: Ledger, prop: str | None = None) -> dict[str, dict[str, float]]:
    """година -> {'01': сума, ...}, само за месеци, в които ги има всички сметки."""
    since = ledger.full_since(ledger.months, prop)
    out: dict[str, dict[str, float]] = {}
    for month, total in ledger.select(prop).groupby("month")["amount"].sum().items():
        if month >= since and ledger.is_complete(month, prop):
            out.setdefault(month[:4], {})[month[5:]] = float(total)
    return out


def average_month(ledger: Ledger, prop: str, months: list[str]) -> tuple[float, int]:
    """Средният пълен месец на един апартамент и от колко месеца е. (0, 0), ако няма нито един."""
    since = ledger.full_since(months, prop)
    totals = [ledger.total(m, prop) for m in months if m >= since and ledger.is_complete(m, prop)]
    return (sum(totals) / len(totals), len(totals)) if totals else (0.0, 0)


def next_year(ledger: Ledger, prop: str | None = None) -> float:
    """Следващите 12 месеца, ако всеки апартамент продължи да харчи колкото средно през последната година.

    Апартамент само с два месеца данни влиза с дванайсет такива, затова сумата е по-голяма от досегашната.
    """
    months = mm.span(mm.add(ledger.months[-1], -11), ledger.months[-1])
    return 12 * sum(average_month(ledger, p, months)[0] for p in ledger.starts if prop in (None, p))


@dataclass
class FixedCost:
    """Постоянен разход при цената, която важи сега."""
    property: str
    service: str
    name: str
    monthly: float
    yearly: float
    since: str              # месец, от който е цената, или годината на данъка
    tariff: dict | None     # None за данък
    upcoming: dict | None = None  # вече въведена цена от бъдещ месец


def recurring_name(tariff: dict) -> str:
    """„Интернет 75 Mbps“: скоростта е част от името."""
    speed = tariff.get("speed_mbps")
    return SERVICES[tariff["service"]] + (f" {speed:g} Mbps" if speed else "")


def fixed_costs(recurring: list[dict], taxes: list[dict], month: str) -> list[FixedCost]:
    out = []
    for (prop, service), tariffs in group_recurring(recurring).items():
        tariff, _ = tariff_for(tariffs, month)
        monthly = monthly_amount(tariff)
        later = [t for t in tariffs if t["valid_from"] > month and t is not tariff]
        out.append(FixedCost(prop, service, recurring_name(tariff), monthly, 12 * monthly, tariff["valid_from"], tariff,
                             min(later, key=lambda t: t["valid_from"], default=None)))
    year = int(month[:4])
    for item in taxes:
        amount, _ = tax_amount(item, year)
        if amount:
            known = max(y for y in item["amounts"] if y <= year)
            out.append(FixedCost(item["property"], "tax", item["label"], amount / 12, amount, str(known), None))
    order = {s: i for i, s in enumerate(RECURRING)}
    return sorted(out, key=lambda c: (order.get(c.service, 99), -c.yearly))
