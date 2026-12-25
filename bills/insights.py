"""Какво стои зад числата: цена или потребление, студ или повече топлене, какво предстои."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

import pandas as pd

from . import contracts, usage
from . import months as mm
from .config import PROVIDERS, RECURRING, SERVICES
from .ledger import ACTIVE_MONTHS, Ledger, group_recurring, monthly_amount, tariff_for, tax_amount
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
        used = sum(_from_usage(by_month[mm.add(m, -12)], by_month[m], average) for m in pairs)
        out.append(Change(p, service, pairs, before, now, q0, q1, used, now - before - used))
    return sorted(out, key=lambda c: -abs(c.diff))


def _from_usage(old: pd.DataFrame, new: pd.DataFrame, average: float) -> float:
    """Колко € идват от различното количество, по цените отпреди година.

    Дневната и нощната тарифа се сравняват поотделно: повече дневен ток вместо нощен не е поскъпване.
    average: цената, ако за някоя част не се знае. Ръчно вписана сума няма количество и не казва нищо за него.
    """
    if old["qty"].isna().all() or new["qty"].isna().all():
        return 0.0
    more = new.groupby("part")["qty"].sum().sub(old.groupby("part")["qty"].sum(), fill_value=0.0)
    priced = old.dropna(subset=["price"])
    rates = priced.loc[priced["qty"].abs().groupby(priced["part"]).idxmax()].set_index("part")["price"]
    if set(more.index) <= set(rates.index):
        return float((more * rates.reindex(more.index)).sum())
    return float(more.sum()) * (float(rates.iloc[0]) if len(rates) == 1 else average)


@dataclass
class HeatingMonth:
    month: str
    mwh: float
    degree_days: float
    temp_c: float | None

    @property
    def per_degree_day(self) -> float:
        return self.mwh / self.degree_days


def heating_months(docs: list[dict], prop: str) -> list[HeatingMonth]:
    """Само месеци с реален отчет: при прогнозните енергията не е твоята. С поправките от известията."""
    mwh = usage.heating(docs, prop).heating
    out = []
    for d in docs:
        det, month = d["details"], mm.of(d["period_end"])
        if (d["property"] == prop and d["provider"] == "toplofikacia" and det.get("report") == "real"
                and det.get("degree_days") and mwh.get(month)):
            out.append(HeatingMonth(month, mwh[month], det["degree_days"], det.get("temp_c")))
    return sorted(out, key=lambda h: h.month)


def heating_split(docs: list[dict], change: Change) -> tuple[float, float] | None:
    """Колко от промяната на парното е от топлата вода и колко от отоплението, €. None, ако за някой месец не се знае."""
    heat = usage.heating(docs, change.property)
    before = [mm.add(m, -12) for m in change.months]
    if any(heat.undivided_cost.get(m) for m in [*change.months, *before]):
        return None

    def more(cost: dict[str, float]) -> float:
        return sum(cost.get(m, 0.0) for m in change.months) - sum(cost.get(m, 0.0) for m in before)
    return more(heat.hot_water_cost), more(heat.heating_cost)


def upcoming(docs: list[dict], today: date, prop: str | None = None) -> list[dict]:
    """Фактури, чийто срок още не е минал и не са отбелязани като платени.

    При водата „обща дължима сума“ включва старото салдо. Надплатеното се приспада, но старото задължение е
    предишната фактура, която си има свой ред: ако се прибави и тук, ще се брои два пъти.
    """
    out = []
    for d in docs:
        if d["paid"] or not d["property"] or not d["due_date"] or d["due_date"] < today:
            continue
        if prop and d["property"] != prop:
            continue
        amount = to_eur(d["total"] + min(d["details"].get("old_balance") or 0.0, 0.0), d["currency"])
        if amount > 0:
            out.append({**d, "service": PROVIDERS[d["provider"]][0], "to_pay_eur": amount, "discount": _discount(d, today)})
    return sorted(out, key=lambda d: (d["due_date"], -d["to_pay_eur"]))


@dataclass
class Discount:
    until: date
    percent: float
    amount: float  # €


def _discount(d: dict, today: date) -> Discount | None:
    """Отстъпката на Топлофикация за плащане до 30 дни: срокът ѝ е преди срока на фактурата. Без дяловото разпределение."""
    terms = d["details"].get("discount")
    if not terms or (until := date.fromisoformat(terms["until"])) < today:
        return None
    share = 1 - d["details"].get("fee_net", 0.0) / d["net"] if d["net"] else 1.0
    return Discount(until, terms["percent"], d["total_eur"] * share * terms["percent"] / 100)


# ---------- необичайно потребление: теч, забравен уред, сгрешен отчет ----------

SPIKE = 1.4        # толкова пъти над обичайното
SPIKE_MONTHS = 6   # от поне толкова месеца се съди какво е обичайно
LEAST = {"electricity": 45.0, "water": 1.5, "hot_water": 0.06}  # по-малка разлика на месец (kWh, m³, MWh) не си струва


@dataclass(frozen=True)
class Spike:
    property: str
    what: str     # electricity, water, hot_water
    month: str
    now: float    # колко е за месеца
    usual: float  # колко щеше да е за толкова дни, ако беше като през предишните 12 месеца


def spikes(docs: list[dict], prop: str) -> list[Spike]:
    """Последният месец на тока, водата и топлата вода, ако е доста над обичайното. Отоплението зависи от времето.

    На третия висок месец поред мълчи: това вече е новото обичайно, а не изненада.
    """
    power, water, heat = usage.electricity(docs, prop), usage.water_months(docs, prop), usage.heating(docs, prop)
    series = {"electricity": (usage.monthly(docs, "electricity", prop), power.days),
              "water": ({m: v for m, v in water.used.items() if m not in water.forecast}, water.days),
              "hot_water": (heat.hot_water, {m: mm.days_in(m) for m in heat.hot_water})}

    def spike(what: str, month: str) -> Spike | None:
        qty, days = series[what]
        before = [m for m in qty if mm.add(month, -12) <= m < month]
        if month not in qty or len(before) < SPIKE_MONTHS:
            return None
        now, usual = qty[month], days[month] * sum(qty[m] for m in before) / sum(days[m] for m in before)
        return Spike(prop, what, month, now, usual) if now >= SPIKE * usual and now - usual >= LEAST[what] else None

    def told(what: str, month: str, last: str) -> bool:
        """Вече е предупредено. Месеци от един и същи отчет на водомера се узнават наведнъж, а не един след друг."""
        same = what == "water" and water.known_on.get(month) == water.known_on[last]
        return spike(what, month) is not None and not same

    out = []
    for what, (qty, _) in series.items():
        last = max(qty, default="")
        if last and (found := spike(what, last)) and not all(told(what, mm.add(last, -i), last) for i in (1, 2)):
            out.append(found)
    return out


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


def at_current_prices(rows: pd.DataFrame) -> float:
    """Колко биха стрували същите количества по последната известна цена. Таксите остават, каквито са били."""
    priced = rows.dropna(subset=["price"]).sort_values("month")
    latest = priced.groupby("part")["price"].last()
    dearer = priced["qty"] * (priced["part"].map(latest) - priced["price"])
    return float(rows["amount"].sum() + dearer.sum())


def next_year(ledger: Ledger, recurring: list[dict], taxes: list[dict], prop: str | None = None,
              overrides: Mapping[tuple[str, str, str], float] | None = None) -> float | None:
    """Следващите 12 месеца: ток, вода и парно колкото през последната година, но по сегашните цени.

    Постоянните разходи са по вече известните цени за всеки месец, а въведеното за месец напред (overrides) е точната му
    сума. Еднократните не се повтарят. Сметка само с два месеца данни влиза с дванайсет такива. Това не важи за парното:
    два зимни месеца не са година, затова без пълни 12 месеца парно прогноза няма.
    """
    last = ledger.last_complete(prop) or ledger.months[-1]  # сметките за новия месец идват една по една
    past, ahead = mm.span(mm.add(last, -11), last), mm.span(mm.add(last, 1), mm.add(last, 12))
    rows = ledger.rows[ledger.rows["source"].isin(["pdf", "excel", "manual"])]
    total = 0.0
    for (p, service), covered in ledger.covered.items():
        known = [m for m in past if m in covered]
        if prop not in (None, p) or not known or known[-1] < mm.add(last, -ACTIVE_MONTHS):  # спряна партида
            continue
        if service == "heating" and len(known) < 12:
            return None
        mine = rows[(rows["property"] == p) & (rows["service"] == service) & rows["month"].isin(known)]
        total += 12 * at_current_prices(mine) / len(known)
    for (p, service), tariffs in group_recurring(recurring).items():
        if prop in (None, p) and service in ledger.services:
            total += sum((overrides or {}).get((service, p, m), monthly_amount(tariff_for(tariffs, m)[0])) for m in ahead)
    if "tax" in ledger.services:
        total += sum((tax_amount(item, int(m[:4]))[0] or 0.0) / 12
                     for item in taxes if prop in (None, item["property"]) for m in ahead)
    return total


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
    contract: dict | None = None


def recurring_name(tariff: dict, operator: str = "") -> str:
    """„Интернет 75 Mbps“, „Телефон A1“: скоростта и операторът са част от името."""
    speed = tariff.get("speed_mbps")
    detail = f"{speed:g} Mbps" if speed else operator if tariff["service"] == "phone" else ""
    return f"{SERVICES[tariff['service']]} {detail}".strip()


def fixed_costs(recurring: list[dict], taxes: list[dict], month: str, agreements: Sequence[dict] = ()) -> list[FixedCost]:
    out = []
    for (prop, service), tariffs in group_recurring(recurring).items():
        tariff, _ = tariff_for(tariffs, month)
        monthly = monthly_amount(tariff)
        later = [t for t in tariffs if t["valid_from"] > month and t is not tariff]
        contract = contracts.current(agreements, service, prop, mm.bounds(month)[1])
        out.append(FixedCost(prop, service, recurring_name(tariff, contract["operator"] if contract else ""), monthly,
                             12 * monthly, tariff["valid_from"], tariff,
                             min(later, key=lambda t: t["valid_from"], default=None), contract))
    year = int(month[:4])
    for prop in dict.fromkeys(item["property"] for item in taxes):
        due = [(item, amount) for item in taxes if item["property"] == prop and (amount := tax_amount(item, year)[0])]
        if due:
            total = sum(amount for _, amount in due)
            known = min(max(y for y in item["amounts"] if y <= year) for item, _ in due)
            name = SERVICES["tax"] + (f", {len(due)} обекта" if len(due) > 1 else "")
            out.append(FixedCost(prop, "tax", name, total / 12, total, str(known), None))
    order = {s: i for i, s in enumerate(RECURRING)}
    return sorted(out, key=lambda c: (order.get(c.service, 99), -c.yearly))
