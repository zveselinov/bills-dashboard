"""Потребление: колко харчи всеки апартамент на ден и по месеци, показанията на уредите и цените."""
import pandas as pd
import streamlit as st

from bills import charts, insights, panels, theme, ui, usage
from bills import months as mm
from bills.config import METERED
from bills.prices import DAY, NIGHT
from bills.ui import eur, num, percent

t = theme.tokens()
book, docs = ui.get_ledger(), ui.documents()
if not book.covered:
    ui.empty_state()
    st.stop()

names = ui.store().properties()
prop, months, _ = ui.filters(book)
chosen = [p for p in names if prop in (None, p) and any((p, s) in book.covered for s in METERED)]
if not chosen:
    st.info(f"За „{names[prop]}“ няма фактури с потребление. Избери апартамент или „Всички“.")
    st.stop()


def frame(columns: dict[str, dict[str, float]]) -> pd.DataFrame:
    df = pd.DataFrame({name: {m: values.get(m) for m in months} for name, values in columns.items()})
    df.index = pd.Index([mm.label(m) for m in months], name="Месец")
    return df


def within(values: dict[str, float]) -> dict[str, float]:
    return {m: v for m, v in values.items() if m in months}


def color(p: str) -> str:
    return theme.property_color(t, p, list(names))


def heading(service: str, who: list[str]) -> None:
    """„Вода, Люлин“. Когато са няколко апартамента, името е на всяко число, на графиката и на показанията."""
    title = ui.pair_name(who[0], service, names) if len(who) == 1 else ui.service_name(service)
    ui.html(f'<h2 style="margin:1.2rem 0 0;font-size:1.3rem">{ui.key(t, service)}{title}</h2>')


def last_month(values: dict[str, float], days: dict[str, float]) -> tuple[str, float]:
    """(месец, на ден) за последния месец от периода."""
    month = max(within(values))
    return month, values[month] / days[month]


def without_invoice(service: str, p: str) -> dict[str, float]:
    """Месеци без фактура, за които количеството се знае от уреда."""
    return {g.month: g.qty for g in ui.missing_invoices(book, months, p) if g.service == service and g.by_meter}


# ---------- ток ----------

def electricity() -> bool:
    uses = {p: use for p in chosen if (use := usage.electricity_use(docs, p, months))}
    if not uses:
        return False
    who = list(uses)
    power = {p: usage.electricity(docs, p) for p in who}
    whole = {p: {m: v + power[p].night[m] for m, v in within(power[p].day).items()} for p in who}
    night = {p: sum(within(power[p].night).values()) / (sum(whole[p].values()) or 1) for p in who}
    heading("electricity", who)
    if len(who) > 1:
        ui.html(ui.stats([(names[p], f"{num(use.per_day, 1)} kWh на ден",
                           f"{num(use.qty, 0)} kWh за {use.days} дни, {night[p]:.0%} нощна") for p, use in uses.items()],
                         [color(p) for p in who]))
        series = [(names[p], whole[p], color(p)) for p in who]
        columns = {f"{names[p]}, kWh": whole[p] for p in who}
        ghosts = [(names[p], without_invoice("electricity", p), color(p)) for p in who]
    else:
        p, use = who[0], uses[who[0]]
        month, latest = last_month(whole[p], power[p].days)
        tiles = [("На ден", f"{num(use.per_day, 1)} kWh", f"{num(use.qty, 0)} kWh за {use.days} дни"),
                 ("Последният месец", f"{num(latest, 1)} kWh", f"на ден, {mm.label(month, full=True)}"),
                 ("Нощна тарифа", f"{night[p]:.0%}", "от потреблението")]
        if before := usage.electricity_year_ago(docs, p, months):
            tiles.insert(1, ("Година по-рано", f"{num(before, 1)} kWh", "на ден, за същите месеци"))
        ui.html(ui.stats(tiles))
        by_day, by_night = within(power[p].day), within(power[p].night)
        series = [("Дневна", by_day, t.electricity), ("Нощна", by_night, t.electricity_night)]
        columns = {"Дневна, kWh": by_day, "Нощна, kWh": by_night}
        ghosts = [("", without_invoice("electricity", p), t.electricity)]

    def told(m: str, total: float) -> str:
        daily = f", {num(total / power[who[0]].days[m], 1)} на ден" if len(who) == 1 else ""
        return f"<b>{num(total, 0)} kWh</b>  общо{daily}"

    left, right = st.columns([1.5, 1], gap="medium")
    with left:
        ui.chart_card("Ток по месеци, kWh", charts.bars(t, months, series, "kWh", ghosts=ghosts, told=told), frame(columns),
                      "power_kwh", digits=0)
    with right.card("Показания на електромера", caption="По фактурите. Разликата е потреблението."):
        panels.readings(uses, "kWh")
    return True


# ---------- вода ----------

def water() -> bool:
    uses = {p: use for p in chosen if (use := usage.water_use(docs, p, months))}
    if not uses:
        return False
    who = list(uses)
    flow = {p: usage.water_months(docs, p) for p in who}
    used = {p: within(flow[p].used) for p in who}
    ghosts = {p: {m: flow[p].missing.get(m, qty) for m, qty in without_invoice("water", p).items()} for p in who}
    before = {p: usage.water_year_ago(docs, p, use) for p, use in uses.items()}

    def cubic(value: float) -> str:
        return f"{num(value, 0 if float(value).is_integer() else 1)} m³"

    heading("water", who)
    if len(who) > 1:
        ui.html(ui.stats([
            (names[p], f"{num(1000 * use.per_day, 0)} литра на ден", f"{cubic(use.qty)} за {use.days} дни"
             + (f", година по-рано {num(1000 * before[p], 0)}" if before[p] else "")) for p, use in uses.items()],
            [color(p) for p in who]))
        series = [(names[p], used[p], color(p)) for p in who]
        missing = [(names[p], ghosts[p], color(p)) for p in who]
    else:
        p, use = who[0], uses[who[0]]
        month, latest = last_month(used[p], flow[p].days)
        tiles = [("На ден", f"{num(1000 * use.per_day, 0)} литра", f"{cubic(use.qty)} за {use.days} дни")]
        if before[p]:
            tiles.append(("Година по-рано", f"{num(1000 * before[p], 0)} литра", "на ден, за същите дни"))
        if abs(latest - use.per_day) >= 0.001:  # при един-единствен отчет е същото число
            tiles.append(("Последният месец", f"{num(1000 * latest, 0)} литра", f"на ден, {mm.label(month, full=True)}"))
        ui.html(ui.stats(tiles))
        series, missing = [(names[p], used[p], t.water)], [("", ghosts[p], t.water)]

    def told(m: str, total: float) -> str:
        if len(who) > 1:
            return f"<b>{num(total, 1)} m³</b>  общо"
        return f"{num(1000 * total / flow[who[0]].days[m], 0)} литра на ден"

    forecast = any(m in flow[p].forecast for p in who for m in used[p])
    left, right = st.columns([1.5, 1], gap="medium")
    with left:
        ui.chart_card("Вода по месеци, m³", charts.bars(t, months, series, "m³", 1, ghosts=missing, told=told),
                      frame({f"{names[p]}, m³": used[p] for p in who}), "water_m3", digits=1,
                      caption="Колкото са отчели водомерите, а не прогнозата във фактурата."
                              + (" За последните месеци още няма реален отчет." if forecast else ""))
    with right.card("Показания на водомерите", caption="По фактурите, само реалните отчети. Разликата е потреблението."):
        panels.readings(uses, "m³")
    return True


# ---------- парно ----------

def heating() -> bool:
    heat = {p: usage.heating(docs, p) for p in chosen}
    parts = {p: [within(h.heating), within(h.hot_water), within(h.undivided)] for p, h in heat.items()}
    whole = {p: {m: sum(x.get(m, 0.0) for x in xs) for m in months if any(m in x for x in xs)} for p, xs in parts.items()}
    who = [p for p in chosen if sum(whole[p].values())]
    if not who:
        return False
    heading("heating", who)
    if len(who) > 1:
        ui.html(ui.stats([(names[p], f"{num(sum(whole[p].values()), 0)} kWh",
                           f"{num(sum(parts[p][0].values()), 0)} отопление, {num(sum(parts[p][1].values()), 0)} топла вода")
                          for p in who], [color(p) for p in who]))
        ui.chart_card("Топлоенергия по месеци, kWh",
                      charts.bars(t, months, [(names[p], whole[p], color(p)) for p in who], "kWh"),
                      frame({f"{names[p]}, kWh": whole[p] for p in who}), "heat_kwh", digits=0)
        return True

    p = who[0]
    rooms, taps, mixed = parts[p]
    hot = usage.hot_water(docs, p, months)
    tiles = [("Отопление", f"{num(sum(rooms.values()), 0)} kWh", f"{sum(v > 0 for v in rooms.values())} мес. с отопление"),
             ("Топла вода", f"{num(sum(taps.values()), 0)} kWh", f"{num(hot.m3, 0)} m³" if hot else f"{len(taps)} мес.")]
    if hot:
        cold = max(usage.price_months(docs, "water", [p]).get("", {}).items(), default=(None, 0.0))[1]
        tiles.append(("1 m³ топла вода", eur(hot.per_m3 + cold), f"{eur(hot.per_m3)} топлене, {eur(cold)} вода" if cold
                      else "само топленето"))
    ui.html(ui.stats(tiles))
    series = [("Отопление", rooms, t.heating), ("Топла вода", taps, t.heating_water)]
    if mixed:
        series.append(("Без разбивка", mixed, t.fixed))
    left, right = st.columns([1.5, 1], gap="medium")
    with left:
        ui.chart_card("Топлоенергия по месеци, kWh", charts.bars(
            t, months, series, "kWh", told=lambda m, total: f"<b>{num(total, 0)} kWh</b>  общо"),
            frame({f"{name}, kWh": values for name, values, _ in series}), "heat_kwh", digits=0)
    with right.card("За какво са парите за парно", caption="С ДДС, за избрания период"):
        cost = [("Отопление", heat[p].heating_cost, t.heating), ("Топла вода", heat[p].hot_water_cost, t.heating_water),
                ("Без разбивка", heat[p].undivided_cost, t.fixed), ("Дялово разпр.", heat[p].fees, t.fixed)]
        sums = [(name, sum(within(values).values()), shade) for name, values, shade in cost]
        ui.html(ui.bars([row for row in sums if row[1] >= 0.01]))
        whole_cost = sum(value for _, value, _ in sums)
        if sums[1][1] and not sums[2][1]:
            st.markdown(f"Топлата вода е **{sums[1][1] / whole_cost:.0%}** от сметките.")
    weather(p)
    reconciled(p, heat[p])
    return True


def weather(p: str) -> None:
    """Отоплението спрямо студа: повече ли топлиш, или просто е било по-студено."""
    known = insights.heating_months(docs, p)
    visible = [h for h in known if h.month in months]
    if not visible:
        return
    by_month = {h.month: h for h in known}
    last = visible[-1]
    before = by_month.get(mm.add(last.month, -12))
    intensity = {h.month: h.per_degree_day for h in visible}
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
            felt = "толкова студено" if abs(colder) < 0.05 else (
                f"{abs(colder):.0%} по-{'студено' if colder > 0 else 'топло'}")
            times = last.per_degree_day / before.per_degree_day
            text += (f"\n\nГодина по-рано: {num(before.kwh, 0)} kWh при {num(before.degree_days, 0)}. "
                     f"Времето е било {felt}, а на денградус топлиш **{num(times, 1)} пъти** "
                     f"{'повече' if times >= 1 else 'спрямо тогава'}.")
        st.markdown(text)


def reconciled(p: str, heat: usage.Heating) -> None:
    fixed_months = sorted(m for m in heat.reconciled if m in months)
    if not fixed_months:
        return
    invoiced = {m: heat.billed[m] for m in fixed_months}
    actual = {m: heat.actual[m] for m in fixed_months}
    ui.chart_card(
        "Прогнозно срещу реално парно, €", charts.bars(
            t, months, [("След изравняване", actual, t.heating)], "€", 2, height=280,
            line=("По прогнозни фактури", invoiced), label_last=False),
        frame({"По прогнозни фактури, €": invoiced, "След изравняване, €": actual}), "heat_reconciled",
        caption=f"Фактурирани {eur(sum(invoiced.values()))}, реално {eur(sum(actual.values()))}. "
                "В сметките влиза реалното.")


# ---------- цени ----------

PRICES = (("electricity", "Ток, €/kWh", 4), ("water", "Вода, €/m³", 2), ("heating", "Парно, €/MWh", 2))
PARTS = {DAY: "дневна", NIGHT: "нощна", "": ""}


def price_card(service: str, title: str, digits: int, prices: dict[str, dict[str, float]]) -> None:
    """Цената и колко се е променила за година. Токът е по тарифи: средната цена мърда и без поскъпване."""
    changes = []
    for part, values in prices.items():
        month = max(within(values))
        if before := values.get(mm.add(month, -12)):
            changes.append(f"{percent(values[month], before, 1)} {PARTS[part]}".strip())
    shades = {NIGHT: t.electricity_night}
    series = [(PARTS[part].capitalize() or "Цена", within(values), shades.get(part, theme.service_color(t, service)))
              for part, values in prices.items()]
    ui.chart_card(title, charts.lines(t, months, series, title.split(", ")[1], digits, steps=True, height=260),
                  frame({name: values for name, values, _ in series}), f"price_{service}", digits=digits,
                  caption=f"{', '.join(changes)} за година" if changes else None)


def all_prices() -> None:
    found = {service: {part: v for part, v in usage.price_months(docs, service, chosen).items() if within(v)}
             for service, *_ in PRICES}
    cards = [row for row in PRICES if found[row[0]]]
    if not cards:
        return
    ui.html('<h2 style="margin:1.2rem 0 0;font-size:1.3rem">Цени</h2>')
    st.caption("Колко струва още един kWh или кубик, с ДДС и таксите към него: пренос и достъп за тока, канал и "
               "пречистване за водата. Дяловото разпределение е отделна такса и не влиза.")
    for column, (service, title, digits) in zip(st.columns(len(cards), gap="medium"), cards):
        with column:
            price_card(service, title, digits, found[service])


if not any([electricity(), water(), heating()]):
    st.info("Няма потребление за избрания период.")
all_prices()
