"""Потребление: колко е на месец, в мерките от фактурите. До всяка графика е последната фактура, за да се сверят."""
from dataclasses import dataclass, field

import pandas as pd
import streamlit as st

from bills import charts, insights, panels, theme, ui, usage
from bills import months as mm
from bills.config import METERED, UNITS
from bills.prices import DAY, NIGHT
from bills.ui import eur, num, percent

t = theme.tokens()
book, docs = ui.get_ledger(), ui.documents()
if not book.covered:
    ui.empty_state()
    ui.stop()

names = ui.store().properties()
prop, period = ui.filters(book)
chosen = [p for p in names if prop in (None, p) and any((p, s) in book.covered for s in METERED)]
if not chosen:
    st.info(f"За „{names[prop]}“ няма фактури с потребление. Избери апартамент или „Всички“.")
    ui.stop()

Series = dict[str, float]  # месец -> стойност


@dataclass
class Flat:
    """Една услуга в един апартамент, за цялата история."""
    prop: str
    parts: list[tuple[str, Series, str]]                           # частите на колоната: (име, количество, цвят)
    missing: Series = field(default_factory=dict)                  # месеци без фактура, количеството е по уреда
    more: dict[str, tuple[Series, int]] = field(default_factory=dict)  # още колони в таблицата: (стойности, знаци)
    notes: Series = field(default_factory=dict)                    # фактурирано количество, ако е друго
    hot: str | None = None                                         # водомерът за топлата вода

    @property
    def whole(self) -> Series:
        out = dict(self.missing)
        for _, values, _ in self.parts:
            for month, value in values.items():
                out[month] = out.get(month, 0.0) + value
        return out


windows: dict[str, list[str]] = {}  # услуга -> месеците ѝ, виж window()


def window(service: str, flats: list[Flat]) -> list[str]:
    """„12 месеца“ са последните дванайсет с данни за самата услуга: токът за месеца идва две седмици след водата."""
    last = max((max(f.whole) for f in flats if f.whole), default="")
    windows[service] = period.ending(last) if last in period.months else period.months
    return windows[service]


def frame(columns: dict[str, Series], months: list[str]) -> pd.DataFrame:
    df = pd.DataFrame({name: {m: values.get(m) for m in months} for name, values in columns.items()})
    df.index = pd.Index([mm.label(m) for m in months], name="Месец")
    return df


def within(values: Series, months: list[str]) -> Series:
    return {m: v for m, v in values.items() if m in months}


def paid(service: str, p: str, months: list[str]) -> Series:
    """месец -> € за услугата, както в таблото."""
    return {m: amount for m in months if (amount := book.bills(m, p).get((p, service))) is not None}


def without_invoice(service: str, p: str) -> Series:
    return {g.month: g.qty for g in ui.without_invoice(book, book.months, p) if g.service == service and g.by_meter}


# ---------- еднакво за тока, водата и парното ----------

def tiles(service: str, flat: Flat, months: list[str]) -> str:
    """Средно на месец, последният месец и общо: количество и пари."""
    unit, whole, cost = UNITS[service], flat.whole, paid(service, flat.prop, months)
    mine = within(whole, months)
    last, before = max(mine), [whole.get(mm.add(m, -12)) for m in mine]
    latest = (mm.label(last, full=True).capitalize(), ui.measure(mine[last], unit),
              eur(cost[last]) if last in cost else "фактурата липсва")
    if len(mine) == 1 or not cost:
        return ui.stats([latest])
    ago = "лани" if last == max(whole) else "година по-рано"
    was = "" if None in before else f", {ago} {ui.measure(sum(before) / len(before), unit)}"
    without = ", без липсващата фактура" if len(cost) < len(mine) else ""
    return ui.stats([
        ("Средно на месец", ui.measure(sum(mine.values()) / len(mine), unit), eur(sum(cost.values()) / len(cost)) + was),
        latest,
        (f"Общо за {len(mine)} месеца", ui.measure(sum(mine.values()), unit), eur(sum(cost.values())) + without)])


def show(service: str, flats: list[Flat]) -> list[Flat]:
    """По една карта за апартамент: числата, графиката и последната фактура. Сам апартамент е на цяла ширина."""
    months = window(service, flats)
    flats = [f for f in flats if within(f.whole, months)]
    if not flats:
        return []
    single, roomy = len(flats) == 1, any(len(f.parts) > 1 for f in flats)
    title = ui.pair_name(flats[0].prop, service, names) if single else ui.service_name(service)
    ui.html(f'<h2 style="margin:1.2rem 0 0;font-size:1.3rem">{ui.key(t, service)}{title}</h2>')
    top = max(v for f in flats for v in within(f.whole, months).values())
    for start in range(0, len(flats), 2):
        pair = flats[start:start + 2]
        for column, flat in zip([st.container()] if single else st.columns(2, gap="medium"), pair):
            with column:
                card(service, flat, "По месеци" if single else names[flat.prop], months, top, single, roomy)
    return flats


def card(service: str, flat: Flat, title: str, months: list[str], top: float, wide: bool, roomy: bool) -> None:
    unit, cost, whole = UNITS[service], paid(service, flat.prop, months), flat.whole
    parts = [(name, within(values, months), color) for name, values, color in flat.parts]

    def told(m: str) -> str:
        lines = [f"<b>{ui.measure(whole[m], unit)}</b>  общо"] if len(parts) > 1 else []
        if m in flat.notes:
            lines.append(f"фактурирани {ui.measure(flat.notes[m], unit)}, изравнени по водомера")
        return "<br>".join([*lines, f"<b>{eur(cost.get(m, 0.0))}</b>  с ДДС"])

    def short(value: float) -> str:
        """Над колоната: без мярката и с два знака."""
        return ui.measure(value, unit, 2 if unit == "MWh" else None).removesuffix(ui.NBSP + unit)

    columns = {f"{name}, {unit}": (values, ui.PLACES[unit]) for name, values, _ in parts}
    if len(parts) > 1:
        columns[f"Общо, {unit}"] = within(whole, months), ui.PLACES[unit]
    columns |= {"Сума, €": (cost, 2)} | flat.more

    def chart():
        return charts.bars(t, months, parts, unit, ui.PLACES[unit], ghosts=flat.missing, told=told, y_max=top, roomy=roomy,
                           height=290 if wide else 260, label=short)

    bill = usage.last_invoice(docs, service, flat.prop, months)

    def invoice() -> None:
        panels.last_invoice(bill, usage.lines(bill, flat.hot))
        mine = list(bill["months"])
        booked = sum(cost.get(m, 0.0) for m in mine)
        if set(mine) <= set(months) and abs(booked - bill["total_eur"]) >= 0.01:
            st.caption(f"След изравняването за {mm.ranges(mine)} в сметките влизат {eur(booked)}.")

    ui.chart_card(
        f"{title}, {unit}", chart, lambda: frame({name: values for name, (values, _) in columns.items()}, months),
        f"{service}_{flat.prop}", digits={name: places for name, (_, places) in columns.items()},
        lead=tiles(service, flat, months),
        aside=invoice if bill else None, wide=wide, alt=f"{ui.pair_name(flat.prop, service, names)}: {unit} по месеци")


# ---------- ток, вода, парно ----------

def dials(service: str, p: str) -> dict[str, tuple[Series, int]]:
    return {f"{name}, показание": (values, 0) for name, values in ui.measured(usage.readings, service, p).items()}


def electricity(p: str) -> Flat:
    power = ui.measured(usage.electricity, p)
    return Flat(p, [("Дневна", power.day, t.electricity), ("Нощна", power.night, t.electricity_night)],
                without_invoice("electricity", p), dials("electricity", p))


def water(p: str) -> Flat:
    flow, hot = ui.measured(usage.water_months, p), ui.measured(usage.hot_meter, p)
    missing = {m: flow.missing.get(m, qty) for m, qty in without_invoice("water", p).items()}
    parts = [("Вода", flow.used, t.water)]
    if hot:
        parts = [("Студена", {m: v - flow.hot[m] for m, v in flow.used.items()}, t.water),
                 ("Топла", flow.hot, t.hot_water)]
    other = {m: v for m, v in flow.billed.items() if abs(v - flow.used[m]) >= 0.5}
    return Flat(p, parts, missing, dials("water", p), other, hot)


def heating(p: str) -> Flat:
    heat = ui.measured(usage.heating, p)
    weather = {h.month: h for h in ui.measured(insights.heating_months, p)}
    parts = [("Отопление", heat.heating, t.heating), ("Топла вода", heat.hot_water, t.hot_water)]
    if within(heat.undivided, period.months):
        parts.append(("Без разбивка", heat.undivided, t.fixed))
    return Flat(p, parts, more={
        "Навън, °C": ({m: h.temp_c for m, h in weather.items()}, 1),
        "Денградуси": ({m: h.degree_days for m, h in weather.items()}, 0)} if weather else {})


def heating_details(p: str, months: list[str]) -> None:
    """За какво са парите, колко струва топлата вода и дали отоплението е повече заради студа."""
    heat = ui.measured(usage.heating, p)
    cost = [("Отопление", heat.heating_cost, t.heating), ("Топла вода", heat.hot_water_cost, t.hot_water),
            ("Без разбивка", heat.undivided_cost, t.fixed), ("Дялово разпр.", heat.fees, t.fixed)]
    sums = [(name, sum(within(values, months).values()), color) for name, values, color in cost]
    left, middle, right = st.columns(3, gap="medium")
    with left.card("За какво са парите за парно"):
        ui.html(ui.bars([row for row in sums if row[1] >= 0.01]))
    if hot := usage.hot_water(docs, p, months):
        cold = max(ui.measured(usage.price_months, "water", (p,)).get("", {}).items(), default=(None, 0.0))[1]
        with middle.card("Колко струва 1 m³ топла вода"):
            ui.html(f'<p class="b-big">{eur(hot.per_m3 + cold)}</p>')
            text = f"{eur(hot.per_m3)} за топленето" + (f" и {eur(cold)} за самата вода." if cold else ".")
            if not sums[2][1] and (whole := sum(value for _, value, _ in sums)):
                text += f" Топлата вода е {sums[1][1] / whole:.0%} от парното, {ui.measure(hot.m3, 'm³')} за периода."
            st.write(text)
    known = {h.month: h for h in ui.measured(insights.heating_months, p)}
    if visible := [m for m in months if m in known]:
        with right.card("Студ или повече топлене?"):
            st.markdown(weather_text(known[visible[-1]], known.get(mm.add(visible[-1], -12))))


def weather_text(now: insights.HeatingMonth, before: insights.HeatingMonth | None) -> str:
    text = f"{mm.label(now.month, full=True).capitalize()}: **{ui.measure(now.mwh, 'MWh')}** отопление."
    if before is None:
        return text
    colder, times = now.degree_days / before.degree_days - 1, now.per_degree_day / before.per_degree_day
    felt = "Студът е бил същият" if abs(colder) < 0.05 else (
        f"Времето е било с {abs(colder):.0%} по-{'студено' if colder > 0 else 'топло'}")
    return (f"{text} Година по-рано: {ui.measure(before.mwh, 'MWh')}.\n\n{felt}, а при еднакъв студ отоплението е "
            f"**{num(times, 1)} пъти** {'повече' if times >= 1 else 'спрямо тогава'}.")


def reconciled(p: str, months: list[str]) -> None:
    heat = ui.measured(usage.heating, p)
    fixed_months = sorted(m for m in heat.reconciled if m in months)
    if not fixed_months:
        return
    invoiced = {m: heat.billed[m] for m in fixed_months}
    actual = {m: heat.actual[m] for m in fixed_months}
    ui.chart_card(
        "Прогнозно срещу реално парно, €", lambda: charts.bars(
            t, months, [("След изравняване", actual, t.heating)], "€", 2, height=280,
            line=("По прогнозни фактури", invoiced)),
        lambda: frame({"По прогнозни фактури, €": invoiced, "След изравняване, €": actual}, months), "heat_reconciled",
        caption=f"Фактурирани {eur(sum(invoiced.values()))}, реално {eur(sum(actual.values()))}. "
                "В сметките влиза реалното.")


# ---------- цени ----------

PRICES = (("electricity", "Ток, €/kWh", 4), ("water", "Вода, €/m³", 2), ("heating", "Парно, €/MWh", 2))
PARTS = {DAY: "дневна", NIGHT: "нощна", "": ""}


def price_card(service: str, title: str, digits: int, prices: dict[str, Series]) -> None:
    """Цената и колко се е променила за година. Токът е по тарифи: средната цена мърда и без поскъпване."""
    changes, months = [], windows[service]
    for part, values in prices.items():
        month = max(within(values, months))
        if before := values.get(mm.add(month, -12)):
            changes.append(f"{percent(values[month], before, 1)} {PARTS[part]}".strip())
    shades = {NIGHT: t.electricity_night}
    series = [(PARTS[part].capitalize() or "Цена", within(values, months), shades.get(part, theme.service_color(t, service)))
              for part, values in prices.items()]
    ui.chart_card(title, lambda: charts.lines(t, months, series, title.split(", ")[1], digits, steps=True, height=260),
                  lambda: frame({name: values for name, values, _ in series}, months), f"price_{service}", digits=digits,
                  caption=f"{', '.join(changes)} за година" if changes else None)


def all_prices() -> None:
    found = {service: {part: values for part, values in ui.measured(usage.price_months, service, tuple(chosen)).items()
                       if within(values, windows[service])} for service, *_ in PRICES}
    cards = [row for row in PRICES if found[row[0]]]
    if not cards:
        return
    ui.html('<h2 style="margin:1.2rem 0 0;font-size:1.3rem">Цени</h2>')
    st.caption("Колко струва още един kWh или кубик, с ДДС и таксите към него: пренос и достъп за тока, канал и "
               "пречистване за водата. Дяловото разпределение е отделна такса и не влиза.")
    for column, (service, title, digits) in zip(st.columns(len(cards), gap="medium"), cards):
        with column:
            price_card(service, title, digits, found[service])


heated = []
if not any([show("electricity", [electricity(p) for p in chosen]), show("water", [water(p) for p in chosen]),
            heated := show("heating", [heating(p) for p in chosen])]):
    st.info("Няма потребление за избрания период.")
if len(heated) == 1:
    heating_details(heated[0].prop, windows["heating"])
    reconciled(heated[0].prop, windows["heating"])
all_prices()
