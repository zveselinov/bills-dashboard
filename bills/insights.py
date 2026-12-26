"""Какво стои зад числата: цена или потребление, студ или повече топлене, какво предстои."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from math import isnan
from typing import NamedTuple

from . import contracts, usage
from . import months as mm
from .config import COMMON, RECURRING, SERVICES
from .ledger import (
    ACTIVE_MONTHS,
    Ledger,
    group_recurring,
    monthly_amount,
    price_in,
    tariff_for,
    tax_amount,
    tax_year,
)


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


class Bill(NamedTuple):
    """Ред от книгата: само това, което трябва за сравнението."""
    part: str
    amount: float
    qty: float    # nan: не се знае
    price: float  # nan: не се знае


def year_over_year(ledger: Ledger, months: list[str], prop: str | None = None) -> list[Change]:
    """Сравнява само месеци, за които има фактура и в двете години.

    Така липсваща фактура или услуга, която е започнала по-късно, не изглежда като поскъпване.
    """
    rows = ledger.select(prop, [*months, *(mm.add(m, -12) for m in months)])
    bills: dict[tuple[str, str, str], list[Bill]] = defaultdict(list)
    for p, service, month, *bill in zip(*(rows[c] for c in ("property", "service", "month", *Bill._fields))):
        bills[p, service, month].append(Bill(*bill))

    out = []
    for (p, service), covered in ledger.covered.items():
        same = [m for m in months if all(x in covered and (p, service, x) in bills for x in (m, mm.add(m, -12)))]
        if not same:
            continue
        pairs = [(bills[p, service, mm.add(m, -12)], bills[p, service, m]) for m in same]
        (before, q0), (now, q1) = (_sums([b for pair in pairs for b in pair[i]]) for i in (0, 1))
        average = before / q0 if q0 > 0 else 0.0
        used = sum(_from_usage(*pair, average) for pair in pairs)
        out.append(Change(p, service, same, before, now, q0, q1, used, now - before - used))
    return sorted(out, key=lambda c: -abs(c.diff))


def _sums(bills: list[Bill]) -> tuple[float, float]:
    return sum(b.amount for b in bills), sum(b.qty for b in bills if not isnan(b.qty))


def _from_usage(old: list[Bill], new: list[Bill], average: float) -> float:
    """Колко € идват от различното количество, по цените отпреди година.

    Дневната и нощната тарифа се сравняват поотделно: повече дневен ток вместо нощен не е поскъпване.
    average: цената, ако за някоя част не се знае. Ръчно вписана сума няма количество и не казва нищо за него.
    """
    if any(all(isnan(b.qty) for b in bills) for bills in (old, new)):
        return 0.0
    more: dict[str, float] = defaultdict(float)
    for bills, sign in ((new, 1), (old, -1)):
        for b in bills:
            more[b.part] += 0.0 if isnan(b.qty) else sign * b.qty
    rates: dict[str, float] = {}
    for b in sorted((b for b in old if not isnan(b.price)), key=lambda b: -abs(b.qty)):
        rates.setdefault(b.part, b.price)  # сменена в периода цена: важи тази, по която е платено повече
    if more.keys() <= rates.keys():
        return sum(qty * rates[part] for part, qty in more.items())
    return sum(more.values()) * (next(iter(rates.values())) if len(rates) == 1 else average)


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


@dataclass
class Discount:
    until: date
    percent: float
    amount: float  # €


def discount(d: dict) -> Discount | None:
    """Отстъпката на Топлофикация за плащане до 30 дни: срокът ѝ е преди срока на фактурата. Без дяловото разпределение."""
    if not (terms := d["details"].get("discount")):
        return None
    share = 1 - d["details"].get("fee_net", 0.0) / d["net"] if d["net"] else 1.0
    return Discount(date.fromisoformat(terms["until"]), terms["percent"], d["total_eur"] * share * terms["percent"] / 100)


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
    """Спрямо предишния месец. Сметка, която още я няма в единия, не се брои и в другия: закъснялата вода не е икономия."""
    previous = mm.add(month, -1)
    if previous not in ledger.months or previous < ledger.starts.get(prop, "") or not (
            ledger.is_complete(previous, prop) and ledger.is_complete(month, prop)):
        return None
    absent = {*ledger.missing_in(month, prop), *ledger.missing_in(previous, prop)}
    now, old = ({pair: amount for pair, amount in ledger.bills(m, prop).items() if pair not in absent}
                for m in (month, previous))
    if not now or not old:
        return None
    diff = {pair: now.get(pair, 0.0) - old.get(pair, 0.0) for pair in sorted({*now, *old})}
    driver = max(diff, key=lambda pair: abs(diff[pair]))
    return Step(month, previous, sum(diff.values()), *driver, diff[driver])


def by_year(ledger: Ledger, prop: str | None = None) -> dict[str, dict[str, float]]:
    """година -> {'01': сума, ...}, само за месеци, в които ги има всички сметки."""
    since = ledger.full_since(ledger.months, prop)
    out: dict[str, dict[str, float]] = {}
    for month, total in ledger.select(prop).groupby("month")["amount"].sum().items():
        if month >= since and ledger.is_complete(month, prop):
            out.setdefault(month[:4], {})[month[5:]] = float(total)
    return out


@dataclass(frozen=True)
class Average:
    """Средният месец и от кои месеци е."""
    amount: float
    months: list[str]
    full: bool = True  # False: още няма нито един месец с всички сметки


def average(ledger: Ledger, months: list[str], prop: str | None = None) -> Average:
    """Само от месеците, за които ги има всички сметки. Докато няма такива, от всички с данни."""
    since, have = ledger.full_since(months, prop), set(ledger.select(prop, months)["month"])
    counted = [m for m in months if m in have and m >= since and ledger.is_complete(m, prop)]
    used = counted or [m for m in months if m in have]
    return Average(sum(ledger.total(m, prop) for m in used) / max(len(used), 1), used, bool(counted))


def since_new_flat(ledger: Ledger, months: list[str]) -> tuple[list[str], Average] | None:
    """Апартамент, появил се по средата на периода: (кой, средният месец с него). Общото средно е по-ниско от него."""
    flats = {p: start for p, start in ledger.starts.items() if p != COMMON}
    joined = max(flats.values(), default="")
    if not flats or not months[0] < joined <= months[-1]:
        return None
    together = [m for m in average(ledger, months).months if m >= joined]
    if not together:
        return None
    return [p for p, start in flats.items() if start == joined], Average(
        sum(ledger.total(m) for m in together) / len(together), together)


class Priced(NamedTuple):
    """Количество по последната известна цена."""
    name: str  # дневна, нощна или празно
    qty: float
    price: float


@dataclass(frozen=True)
class Ahead:
    """Един разход през следващите 12 месеца и от какво е сметнат."""
    property: str
    service: str
    amount: float
    known: int = 12                  # мерена услуга: от колко месеца се съди
    parts: tuple[Priced, ...] = ()   # количеството за тези месеци
    rest: float = 0.0                # и таксите за тях, които не зависят от количеството
    monthly: tuple[float, ...] = ()  # постоянен разход: по колко е всеки от дванайсетте месеца


def at_current_prices(bills: list[Bill]) -> tuple[tuple[Priced, ...], float]:
    """(същите количества по последната цена, останалото). Таксите и сметките без количество остават, каквито са били.

    bills: по реда на месеците.
    """
    qty, latest, rest = defaultdict(float), {}, 0.0
    for b in bills:
        if isnan(b.price):
            rest += b.amount
        else:
            qty[b.part] += b.qty
            latest[b.part] = b.price
            rest += b.amount - b.qty * b.price
    return tuple(Priced(part, qty[part], latest[part]) for part in latest), rest


@dataclass(frozen=True)
class Outlook:
    """Следващите 12 месеца, разход по разход."""
    lines: list[Ahead]
    without: list[str]  # апартаментите, чието парно още не може да се предвиди

    @property
    def amount(self) -> float:
        return sum(x.amount for x in self.lines)


def forecast(ledger: Ledger, recurring: list[dict], taxes: list[dict], prop: str | None = None,
             overrides: Mapping[tuple[str, str, str], float] | None = None) -> Outlook | None:
    """Следващите 12 месеца: ток, вода и парно колкото през последната година, но по сегашните цени.

    Постоянните разходи са по вече известните цени за всеки месец, а въведеното за месец напред (overrides) е точната му
    сума. Еднократните не се повтарят. Сметка само с два месеца данни влиза с дванайсет такива. Това не важи за парното:
    два зимни месеца не са година. Без пълни 12 месеца прогноза няма, а ако е така само в новия апартамент, е без него.
    """
    last = ledger.last_complete(prop) or ledger.months[-1]  # сметките за новия месец идват една по една
    past, ahead = mm.span(mm.add(last, -11), last), mm.span(mm.add(last, 1), mm.add(last, 12))
    bills: dict[tuple[str, str], list[tuple[str, Bill]]] = defaultdict(list)  # книгата е подредена по месеци
    for p, service, month, source, *bill in zip(
            *(ledger.rows[c] for c in ("property", "service", "month", "source", *Bill._fields))):
        if source in ("pdf", "excel", "manual"):
            bills[p, service].append((month, Bill(*bill)))
    out, without = [], []
    for (p, service), covered in ledger.covered.items():
        known = [m for m in past if m in covered]
        if prop not in (None, p) or not known or known[-1] < mm.add(last, -ACTIVE_MONTHS):  # спряна партида
            continue
        if service == "heating" and len(known) < 12:
            without.append(p)
            continue
        parts, rest = at_current_prices([bill for month, bill in bills[p, service] if month in known])
        whole = sum(x.qty * x.price for x in parts) + rest
        out.append(Ahead(p, service, 12 * whole / len(known), len(known), parts, rest))
    if without and not any(x.service == "heating" for x in out):
        return None
    groups, written = group_recurring(recurring), overrides or {}
    for p, service in dict.fromkeys([*groups, *((p, s) for s, p, m in written if m in _lately(last))]):
        if prop in (None, p) and service in ledger.services:
            tariffs = groups.get((p, service))  # без цена, само с платеното: и нататък колкото последно
            usual = next((written[service, p, m] for m in _lately(last) if (service, p, m) in written), 0.0)
            monthly = tuple(written.get((service, p, m), price_in(tariffs, m) if tariffs else usual) for m in ahead)
            out.append(Ahead(p, service, sum(monthly), monthly=monthly))
    for p in dict.fromkeys(item["property"] for item in taxes):
        if prop in (None, p) and "tax" in ledger.services:
            monthly = tuple(sum(tax_amount(item, int(m[:4]), ledger.starts.get(p, ""))[0] or 0.0 for item in taxes
                                if item["property"] == p) / 12 for m in ahead)
            out.append(Ahead(p, "tax", sum(monthly), monthly=monthly))
    return Outlook([x for x in out if abs(x.amount) >= 0.005], without)


def next_year(ledger: Ledger, recurring: list[dict], taxes: list[dict], prop: str | None = None,
              overrides: Mapping[tuple[str, str, str], float] | None = None) -> float | None:
    """Сборът на forecast(); None, ако не може да се прецени."""
    ahead = forecast(ledger, recurring, taxes, prop, overrides)
    return ahead and ahead.amount


@dataclass
class FixedCost:
    """Постоянен разход при цената, която важи сега."""
    property: str
    service: str
    name: str
    monthly: float
    yearly: float
    since: str              # месец, от който е цената, или годината на данъка
    tariff: dict | None     # None за данък и когато се въвежда само платеното
    upcoming: dict | None = None  # вече въведена цена от бъдещ месец
    contract: dict | None = None


def recurring_name(tariff: dict, operator: str = "") -> str:
    """„Интернет 75 Mbps“, „Телефон A1“: скоростта и операторът са част от името."""
    speed = tariff.get("speed_mbps")
    detail = f"{speed:g} Mbps" if speed else operator if tariff["service"] == "phone" else ""
    return f"{SERVICES[tariff['service']]} {detail}".strip()


def _lately(month: str) -> tuple[str, str]:
    """Месецът и предишният: в началото на месеца платеното за него още не е въведено."""
    return month, mm.add(month, -1)


def _without_price(tariff: dict | None, running: dict | None, paid: Mapping[str, float], month: str) -> tuple[float, str]:
    """(колко е на месец, откога е), когато за месеца няма въведена цена. Нула: още не е започнал.

    Цената може да е въведена чак от следващия договор, а дотогава да се пише само платеното. Разходът пак го има.
    tariff: следващата известна цена. running: договорът, който действа през месеца.
    """
    if last := next((m for m in _lately(month) if m in paid), None):
        since = last
        while mm.add(since, -1) in paid:
            since = mm.add(since, -1)
        return paid[last], since
    if tariff and running:
        return monthly_amount(tariff), contracts.first_bill(running["signed"]) if running["signed"] else month
    return 0.0, tariff["valid_from"] if tariff else month


def fixed_costs(recurring: list[dict], taxes: list[dict], month: str, agreements: Sequence[dict] = (),
                starts: Mapping[str, str] | None = None,
                overrides: Mapping[tuple[str, str, str], float] | None = None) -> list[FixedCost]:
    """Постоянните разходи през месеца. starts: първият месец на всеки апартамент, виж ledger.tax_year().

    overrides: платеното, въведено по месеци.
    """
    out, groups = [], group_recurring(recurring)
    paid: dict[tuple[str, str], dict[str, float]] = defaultdict(dict)
    for (service, prop, m), amount in (overrides or {}).items():
        paid[prop, service][m] = amount
    for prop, service in dict.fromkeys([*groups, *(pair for pair, known in paid.items() if known.keys() & _lately(month))]):
        tariffs = groups.get((prop, service), [])
        contract = contracts.current(agreements, service, prop, mm.bounds(month)[1])
        tariff, early = tariff_for(tariffs, month) if tariffs else (None, True)
        if tariff is None or (early and not tariff.get("backfill", True)):
            running = contracts.running(agreements, service, prop, month)
            monthly, since = _without_price(tariff, running, paid[prop, service], month)
        else:
            monthly, since = monthly_amount(tariff), tariff["valid_from"]
        later = [t for t in tariffs if t["valid_from"] > month
                 and (t is not tariff or abs(monthly_amount(t) - monthly) >= 0.005)]
        about = tariff or {"service": service}
        out.append(FixedCost(prop, service, recurring_name(about, contract["operator"] if contract else ""), monthly,
                             12 * monthly, since, tariff, min(later, key=lambda t: t["valid_from"], default=None), contract))
    year = int(month[:4])
    for prop in dict.fromkeys(item["property"] for item in taxes):
        since = None if starts is None else starts.get(prop, "")  # апартамент само с данък няма първи месец
        due = [(tax_year(item, year, since), amount) for item in taxes
               if item["property"] == prop and (amount := tax_amount(item, year, since)[0])]
        if due:
            total = sum(amount for _, amount in due)
            name = SERVICES["tax"] + (f", {len(due)} обекта" if len(due) > 1 else "")
            out.append(FixedCost(prop, "tax", name, total / 12, total, str(min(known for known, _ in due)), None))
    order = {s: i for i, s in enumerate(RECURRING)}
    return sorted(out, key=lambda c: (order.get(c.service, 99), -c.yearly))
