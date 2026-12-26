"""Апартаментите един до друг, с еднаква скала."""
import pandas as pd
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
apartments = [p for p in names if p != COMMON and not book.select(p, months).empty]
if not apartments:
    st.info("Няма разходи по апартаменти за този период.")
    panels.flats_card()
    ui.stop()

# ---------- една и съща скала, иначе сравнението лъже ----------

absent = ui.without_invoice(book, months)
totals = book.select(None, months).groupby(["property", "month"])["amount"].sum()
for g in absent:
    totals[(g.property, g.month)] = totals.get((g.property, g.month), 0.0) + (g.amount or 0.0)
highest = max(totals[p].max() for p in apartments) * 1.16
credits = book.select(None, months).query("amount < 0").groupby(["property", "month"])["amount"].sum()
lowest = min(credits.min() * 1.3, 0.0) if len(credits) else 0.0

for start in range(0, len(apartments), 2):
    for column, prop in zip(st.columns(2, gap="medium"), apartments[start:start + 2]):
        rows = book.select(prop, months)
        ghosts = [charts.Ghost(g.month, g.service, g.amount, SERVICES[g.service], g.awaited)
                  for g in absent if g.property == prop]
        average = insights.average(book, period.ending(book.last_complete(prop) or months[-1]), prop)
        full = len(average.months)
        data = rows.pivot_table(index="month", columns="service", values="amount", aggfunc="sum").reindex(months)
        data = data[[s for s in SERVICES if s in data]].rename(columns=SERVICES)
        data["Общо"] = data.sum(axis=1)
        data.index = pd.Index([mm.label(m) for m in months], name="Месец")
        with column:
            ui.chart_card(
                names[prop],
                charts.monthly_stack(t, rows, months, height=320, y_max=highest, y_min=lowest, ghosts=ghosts, narrow=True),
                data, f"apartment_{prop}",
                caption=f"Средно {eur(average.amount, 0)} на месец, {eur(12 * average.amount, 0)} на година"
                        + (f" (по {ui.count(full, 'месец', 'месеца')})" if full < 12 else "") if average.full else None,
                alt=f"Разход по месеци за {names[prop]}",
                on_month=lambda m, p=prop: panels.month_details(m, p), months=months)

# ---------- последният месец, услуга по услуга ----------

month = book.last_complete(None, months)
# Четири имена вече не се побират в половин страница
left, right = st.columns([1.5, 1], gap="medium") if len(apartments) <= 3 else (st.container(), st.container())
if month:
    present = [p for p in apartments if book.total(month, p)]
    cells = book.select(None, [month]).pivot_table(index="service", columns="property", values="amount", aggfunc="sum")
    late = {(g.property, g.service): "чака се" if g.awaited else "липсва" for g in ui.without_invoice(book, [month])}

    def cell(s: str, p: str) -> str:
        known = s in cells.index and p in cells and pd.notna(cells.at[s, p])
        return num(cells.at[s, p]) if known else f'<span class="b-muted">{late.get((p, s), "няма")}</span>'

    body = [[f"{ui.key(t, s)}{SERVICES[s]}", *(cell(s, p) for p in present)] for s in SERVICES
            if any((p, s) in late or (s in cells.index and p in cells and pd.notna(cells.at[s, p])) for p in present)]
    sums = {p: book.total(month, p) for p in present}
    fixed = {p: cells[p].reindex(FIXED).sum() for p in present}
    body.append(["от тях постоянни"] + [f"{num(fixed[p])} <span class='b-muted'>({fixed[p] / sums[p]:.0%})</span>"
                                        if fixed[p] else '<span class="b-muted">няма</span>' for p in present])
    body.append(["Общо"] + [num(sums[p]) for p in present])
    with left.card(f"{mm.label(month, full=True).capitalize()}, по услуги"):
        ui.html(ui.table(["€", *(names[p] for p in present)], body, total=True))

# ---------- потреблението едно до друго ----------

def usual(service: str, p: str) -> str:
    """Средно на месец за периода, в мярката от фактурата."""
    used = [v for m, v in usage.monthly(ui.documents(), service, p).items() if m in months]
    return ui.measure(sum(used) / len(used), UNITS[service]) if used else '<span class="b-muted">няма</span>'


metered = [s for s in METERED if any(book.covered.get((p, s), set()) & set(months) for p in apartments)]
if metered:
    body = [[f"{ui.key(t, s)}{SERVICES[s]}", *(usual(s, p) for p in apartments)] for s in metered]
    with right.card("Потребление, средно на месец"):
        ui.html(ui.table(["", *(names[p] for p in apartments)], body))
        st.page_link("views/usage.py", label="По месеци и с последните фактури", icon=":material/electric_meter:")

panels.flats_card()
