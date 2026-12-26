"""Апартаментите един до друг, с еднаква скала."""
import streamlit as st

from bills import charts, insights, panels, theme, ui, usage
from bills import months as mm
from bills.config import COMMON, FIXED, METERED, SERVICES, UNITS
from bills.ui import eur, num

t = theme.tokens()
book = ui.get_ledger()
if book.rows.empty:
    ui.empty_state()
    ui.stop()

names = ui.store().properties()
period = ui.choose_period(book)
months = period.months
apartments = [p for p in names if p != COMMON and book.known(p) & set(months)]
if not apartments:
    st.info("Няма разходи по апартаменти за този период.")
    panels.flats_card()
    ui.stop()

# ---------- една и съща скала, иначе сравнението лъже ----------

absent = ui.without_invoice(book, months)
amounts = {p: {m: book.by_service(m, p) for m in months} for p in apartments}
extents = {(p, m): charts.extent(services) for p, mine in amounts.items() for m, services in mine.items()}
ghostly = {key: sum(g.amount or 0.0 for g in absent if (g.property, g.month) == key) for key in extents}
highest = (max(top + ghostly[key] for key, (_, top) in extents.items()) or 1.0) * 1.16
lowest = min(low for low, _ in extents.values()) * 1.3


def flat(prop: str) -> None:
    ghosts = [charts.Ghost(g.month, g.service, g.amount, SERVICES[g.service], g.awaited)
              for g in absent if g.property == prop]
    average = insights.average(book, period.ending(book.last_complete(prop) or months[-1]), prop)
    full = len(average.months)  # от два зимни месеца с парно не се вижда колко е годината
    span = f", {eur(12 * average.amount, 0)} на година" if full >= 12 else f" (по {ui.count(full, 'месец', 'месеца')})"
    ui.chart_card(
        names[prop],
        lambda: charts.monthly_stack(t, amounts[prop], height=320, y_max=highest, y_min=lowest, ghosts=ghosts, narrow=True),
        lambda: ui.by_service(amounts[prop]), f"apartment_{prop}",
        caption=f"Средно {eur(average.amount, 0)} на месец{span}" if average.full else None,
        alt=f"Разход по месеци за {names[prop]}",
        on_month=lambda m: panels.month_details(m, prop), months=months)


for start in range(0, len(apartments), 2):
    for column, prop in zip(st.columns(2, gap="medium"), apartments[start:start + 2]):
        with column:
            flat(prop)

# ---------- последният месец, услуга по услуга ----------

month = book.last_complete(None, months)
# Четири имена вече не се побират в половин страница
left, right = st.columns([1.5, 1], gap="medium") if len(apartments) <= 3 else (st.container(), st.container())
if month:
    present = [p for p in apartments if book.total(month, p)]
    cells = {p: book.by_service(month, p) for p in present}
    late = {(g.property, g.service): "чака се" if g.awaited else "липсва" for g in ui.without_invoice(book, [month])}

    def cell(s: str, p: str) -> str:
        return num(cells[p][s]) if s in cells[p] else f'<span class="b-muted">{late.get((p, s), "няма")}</span>'

    body = [[f"{ui.key(t, s)}{SERVICES[s]}", *(cell(s, p) for p in present)] for s in SERVICES
            if any((p, s) in late or s in cells[p] for p in present)]
    sums = {p: book.total(month, p) for p in present}
    fixed = {p: sum(cells[p].get(s, 0.0) for s in FIXED) for p in present}
    body.append(["от тях постоянни"] + [f"{num(fixed[p])} <span class='b-muted'>({fixed[p] / sums[p]:.0%})</span>"
                                        if fixed[p] else '<span class="b-muted">няма</span>' for p in present])
    body.append(["Общо"] + [num(sums[p]) for p in present])
    with left.card(f"{mm.label(month, full=True).capitalize()}, по услуги"):
        ui.html(ui.table(["€", *(names[p] for p in present)], body, total=True))

# ---------- потреблението едно до друго ----------

def usual(service: str, p: str) -> str:
    """Средно на месец за периода, в мярката от фактурата."""
    used = [v for m, v in ui.measured(usage.monthly, service, p).items() if m in months]
    return ui.measure(sum(used) / len(used), UNITS[service]) if used else '<span class="b-muted">няма</span>'


metered = [s for s in METERED if any(book.covered.get((p, s), set()) & set(months) for p in apartments)]
if metered:
    body = [[f"{ui.key(t, s)}{SERVICES[s]}", *(usual(s, p) for p in apartments)] for s in metered]
    with right.card("Потребление, средно на месец"):
        ui.html(ui.table(["", *(names[p] for p in apartments)], body))
        st.page_link("views/usage.py", label="По месеци и с последните фактури", icon=":material/electric_meter:")

panels.flats_card()
