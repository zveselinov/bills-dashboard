"""Потребление и цени: киловатчасове, кубици и какво струва единицата."""
import pandas as pd
import streamlit as st

from bills import charts, insights, theme, ui, usage
from bills import months as mm
from bills.config import METERED
from bills.ui import eur, num, percent

t = theme.tokens()
book, docs = ui.get_ledger(), ui.documents()
if not book.covered:
    ui.empty_state()
    st.stop()

names = ui.store().properties()
prop, months, _ = ui.filters(book)
measured = [p for p in names if any((p, s) in book.covered for s in METERED)]
if prop is None:
    prop = measured[0]
    st.caption(f"Показан е {names[prop]}. Друг апартамент се избира отгоре.")
if prop not in measured:
    st.info(f"За „{names[prop]}“ няма фактури с потребление.")
    st.stop()


def frame(columns: dict[str, dict[str, float]]) -> pd.DataFrame:
    df = pd.DataFrame({name: {m: values.get(m) for m in months} for name, values in columns.items()})
    df.index = pd.Index([mm.label(m) for m in months], name="Месец")
    return df


def within(values: dict[str, float]) -> dict[str, float]:
    return {m: v for m, v in values.items() if m in months}


def last_price(prices: dict[str, float], digits: int, unit: str) -> tuple[str, str, str]:
    """Последната цена и промяната ѝ за една година."""
    if not within(prices):
        return "Последна цена", "няма", "без потребление"
    month = max(within(prices))
    before = prices.get(mm.add(month, -12))
    change = f"{percent(prices[month], before)} за година" if before else mm.label(month, full=True)
    return "Последна цена", f"{num(prices[month], digits)} {unit}", change


def days_of(values: dict[str, float]) -> int:
    return sum(mm.days_in(m) for m in values)


def section(service: str, tiles: list[tuple[str, str, str]]) -> None:
    ui.html(f'<h2 style="margin:1.2rem 0 0;font-size:1.3rem">{ui.key(t, service)}{ui.service_name(service)}</h2>'
            + ui.stats(tiles))


def without_invoice(service: str) -> dict[str, float]:
    """Месеци без фактура, за които количеството се знае от уреда."""
    return {g.month: g.qty for g in ui.missing_invoices(book, months, prop) if g.service == service and g.by_meter}


shown = False

# ---------- ток ----------

power = usage.electricity(docs, prop)
day, night = within(power.day), within(power.night)
if day:
    shown = True
    total = sum(day.values()) + sum(night.values())
    section("electricity", [
        ("Потребление", f"{num(total, 0)} kWh", f"{len(day)} мес."),
        ("На ден", f"{num(total / days_of(day), 1)} kWh", "средно"),
        ("Нощна тарифа", f"{sum(night.values()) / total:.0%}" if total else "0%", "от потреблението"),
        last_price(power.price, 4, "€/kWh"),
    ])
    left, right = st.columns([1.5, 1], gap="medium")
    with left:
        ui.chart_card("Потребление на ток, kWh", charts.bars(
            t, months, [("Дневна", day, t.electricity), ("Нощна", night, t.electricity_night)], "kWh",
            ghosts=without_invoice("electricity")),
            frame({"Дневна, kWh": day, "Нощна, kWh": night}), "power_kwh")
    with right:
        ui.chart_card("Крайна цена на тока, €/kWh", charts.lines(
            t, months, [("Цена", within(power.price), t.electricity)], "€/kWh", 4),
            frame({"€/kWh": power.price}), "power_price", caption="С мрежа и ДДС; зависи и от дела на нощната")

# ---------- вода ----------

supply = usage.water(docs, prop)
billed = within(supply.billed)
if billed:
    shown = True
    metered = within(supply.metered)
    base = metered or billed
    section("water", [
        ("Фактурирано", f"{num(sum(billed.values()), 1)} m³", f"{len(billed)} мес."),
        ("На ден", f"{num(1000 * sum(base.values()) / days_of(base), 0)} литра",
         "по водомер" if metered else "по фактури"),
        last_price(supply.price, 2, "€/m³"),
    ])
    left, right = st.columns([1.5, 1], gap="medium")
    with left:
        ui.chart_card("Потребление на вода, m³", charts.bars(
            t, months, [("Фактурирано", billed, t.water)], "m³", 1,
            line=("По водомер", metered) if metered else None, ghosts=without_invoice("water")),
            frame({"Фактурирано, m³": billed, "По водомер, m³": metered}), "water_m3",
            caption="Скоковете са изравняване след прогнозни отчети; линията е реалното потребление")
    with right:
        ui.chart_card("Цена на водата, €/m³", charts.lines(
            t, months, [("Цена", within(supply.price), t.water)], "€/m³", 2, steps=True),
            frame({"€/m³": supply.price}), "water_price", caption="С канал, пречистване и ДДС")

# ---------- парно ----------

heat = usage.heating(docs, prop)
rooms, taps, mixed = within(heat.heating), within(heat.hot_water), within(heat.undivided)
if rooms or taps or mixed:
    shown = True
    cold = insights.heating_months(docs, prop)
    tiles = [("Отопление", f"{num(sum(rooms.values()), 0)} kWh", f"{sum(v > 0 for v in rooms.values())} мес. с отопление"),
             ("Топла вода", f"{num(sum(taps.values()), 0)} kWh", f"{len(taps)} мес.")]
    if within(heat.price):
        tiles.append(last_price(heat.price, 2, "€/MWh"))
    section("heating", tiles)
    left, right = st.columns([1.5, 1], gap="medium")
    with left:
        series = [("Отопление", rooms, t.heating), ("Топла вода", taps, t.heating_water)]
        if mixed:
            series.append(("Без разбивка", mixed, t.fixed))
        ui.chart_card("Топлоенергия, kWh", charts.bars(t, months, series, "kWh"),
                      frame({f"{name}, kWh": values for name, values, _ in series}), "heat_kwh")
    with right:
        ui.chart_card("Цена на парното, €/MWh", charts.lines(
            t, months, [("Цена", within(heat.price), t.heating)], "€/MWh", 2, steps=True),
            frame({"€/MWh": heat.price}), "heat_price", caption="С ДДС, без таксата за дялово разпределение")

    cold = [h for h in cold if h.month in months or mm.add(h.month, 12) in months]
    visible = [h for h in cold if h.month in months]
    if visible:
        by_month = {h.month: h for h in cold}
        intensity = {h.month: h.per_degree_day for h in visible}
        last = visible[-1]
        before = by_month.get(mm.add(last.month, -12))
        left, right = st.columns([1.5, 1], gap="medium")
        with left:
            ui.chart_card("Отопление спрямо студа", charts.bars(
                t, months, [("kWh на денградус", intensity, t.heating)], "kWh", 2, height=280),
                frame({"kWh на денградус": intensity,
                       "Отопление, kWh": {h.month: h.kwh for h in visible},
                       "Денградуси": {h.month: h.degree_days for h in visible},
                       "Външна температура, °C": {h.month: h.temp_c for h in visible}}),
                "heat_intensity", caption="kWh за всеки денградус: колко топлиш, независимо от времето")
        with right.card("Студ или повече топлене?"):
            text = (f"{mm.label(last.month, full=True).capitalize()}: **{num(last.kwh, 0)} kWh** отопление "
                    f"при {num(last.degree_days, 0)} денградуса.")
            if before:
                colder = last.degree_days / before.degree_days - 1
                weather = "толкова студено" if abs(colder) < 0.05 else (
                    f"{abs(colder):.0%} по-{'студено' if colder > 0 else 'топло'}")
                times = last.per_degree_day / before.per_degree_day
                text += (f"\n\nГодина по-рано: {num(before.kwh, 0)} kWh при {num(before.degree_days, 0)}. "
                         f"Времето е било {weather}, а на денградус топлиш **{num(times, 1)} пъти** "
                         f"{'повече' if times >= 1 else 'спрямо тогава'}.")
            st.markdown(text)

    fixed_months = sorted(m for m in heat.reconciled if m in months)
    if fixed_months:
        invoiced = {m: heat.billed[m] for m in fixed_months}
        actual = {m: heat.actual[m] for m in fixed_months}
        ui.chart_card(
            "Прогнозно срещу реално парно, €", charts.bars(
                t, months, [("След изравняване", actual, t.heating)], "€", 2, height=280,
                line=("По прогнозни фактури", invoiced), label_last=False),
            frame({"По прогнозни фактури, €": invoiced, "След изравняване, €": actual}), "heat_reconciled",
            caption=f"Фактурирани {eur(sum(invoiced.values()))}, реално {eur(sum(actual.values()))}. "
                    "В сметките влиза реалното.")

if not shown:
    st.info("Няма потребление за избрания период.")
