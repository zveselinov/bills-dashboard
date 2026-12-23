"""Апартаментите един до друг, с еднаква скала."""
import pandas as pd
import streamlit as st

from bills import charts, insights, panels, theme, ui
from bills import months as mm
from bills.config import COMMON, FIXED, SERVICES
from bills.ledger import group_recurring, monthly_amount, tariff_for
from bills.ui import eur, num

t = theme.tokens()
book = ui.get_ledger()
if book.rows.empty:
    ui.empty_state()
    st.stop()

names = ui.store().properties()
_, months, _ = ui.filters(book, apartments=False)
apartments = [p for p in names if p != COMMON and not book.select(p, months).empty]
if not apartments:
    st.info("Няма разходи по апартаменти за този период.")
    st.stop()

# ---------- една и съща скала, иначе сравнението лъже ----------

missing = ui.missing_invoices(book, months)
totals = book.select(None, months).groupby(["property", "month"])["amount"].sum()
for g in missing:
    totals[(g.property, g.month)] = totals.get((g.property, g.month), 0.0) + (g.amount or 0.0)
highest = max(totals[p].max() for p in apartments) * 1.16
credits = book.select(None, months).query("amount < 0").groupby(["property", "month"])["amount"].sum()
lowest = min(credits.min() * 1.3, 0.0) if len(credits) else 0.0

for start in range(0, len(apartments), 2):
    for column, prop in zip(st.columns(2, gap="medium"), apartments[start:start + 2]):
        rows = book.select(prop, months)
        ghosts = [charts.Ghost(g.month, g.service, g.amount, SERVICES[g.service]) for g in missing if g.property == prop]
        average, full = insights.average_month(book, prop, months)
        data = rows.pivot_table(index="month", columns="service", values="amount", aggfunc="sum").reindex(months)
        data = data[[s for s in SERVICES if s in data]].rename(columns=SERVICES)
        data["Общо"] = data.sum(axis=1)
        data.index = pd.Index([mm.label(m) for m in months], name="Месец")
        with column:
            ui.chart_card(
                names[prop],
                charts.monthly_stack(t, rows, months, height=320, y_max=highest, y_min=lowest, ghosts=ghosts, narrow=True),
                data, f"apartment_{prop}",
                caption=f"Средно {eur(average, 0)} на месец, {eur(12 * average, 0)} на година"
                        + (f" (по {ui.count(full, 'месец', 'месеца')})" if full < 12 else "") if full else None,
                alt=f"Разход по месеци за {names[prop]}",
                on_month=lambda m, p=prop: panels.month_details(m, p), months=months)

# ---------- последният месец, услуга по услуга ----------

month = book.last_complete(None, months)
left, right = st.columns([1.5, 1], gap="medium")
if month:
    present = [p for p in apartments if book.total(month, p)]
    cells = book.select(None, [month]).pivot_table(index="service", columns="property", values="amount", aggfunc="sum")
    body = [[f"{ui.key(t, s)}{SERVICES[s]}"]
            + [num(cells.at[s, p]) if p in cells and pd.notna(cells.at[s, p]) else '<span class="b-muted">няма</span>'
               for p in present]
            for s in SERVICES if s in cells.index and cells.loc[s, [p for p in present if p in cells]].notna().any()]
    sums = {p: book.total(month, p) for p in present}
    fixed = {p: cells[p].reindex(FIXED).sum() for p in present}
    body.append(["от тях постоянни"] + [f"{num(fixed[p])} <span class='b-muted'>({fixed[p] / sums[p]:.0%})</span>"
                                        for p in present])
    body.append(["Общо"] + [num(sums[p]) for p in present])
    with left.card(f"{mm.label(month, full=True).capitalize()}, по услуги"):
        ui.html(ui.table(["€", *(names[p] for p in present)], body, total=True))

# ---------- интернет: еднаква цена, различна скорост ----------

plans = []
for (prop, service), tariffs in group_recurring(ui.store().recurring()).items():
    if service == "internet" and prop in apartments:
        plan, _ = tariff_for(tariffs, months[-1])
        if plan["speed_mbps"]:
            yearly = monthly_amount(plan) * 12
            plans.append((prop, insights.recurring_name(plan), yearly, yearly / plan["speed_mbps"]))
if plans:
    with right.card("Интернет"):
        ui.html(ui.table(["€", "На месец", "На година", "За 1 Mbps"], [
            [f"{names[p]}<br><small class='b-muted'>{name}</small>", num(yearly / 12), num(yearly), num(per)]
            for p, name, yearly, per in plans]))
        cheap, dear = min(plans, key=lambda x: x[3]), max(plans, key=lambda x: x[3])
        if dear[3] / cheap[3] >= 1.3:
            ui.html(f"<p>За същата скорост {names[dear[0]]} излиза <b style='white-space:nowrap'>"
                    f"{num(dear[3] / cheap[3], 1)} пъти по-скъпо</b> от {names[cheap[0]]}.</p>")
