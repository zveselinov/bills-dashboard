"""Табло: колко струва месецът, как се движи разходът и защо."""
from datetime import date

import pandas as pd
import streamlit as st

from bills import charts, gaps, insights, panels, theme, ui
from bills import months as mm
from bills.config import COMMON, SERVICES
from bills.ui import eur, num, signed

t = theme.tokens()
book, docs = ui.get_ledger(), ui.documents()
if book.rows.empty:
    ui.empty_state()
    st.stop()

store, today = ui.store(), date.today()
names = store.properties()
prop, months, book = ui.filters(book, services=True)
rows = book.select(prop, months)
if rows.empty:
    st.info("За този избор няма разходи.")
    st.stop()
month = book.last_complete(prop, months) or rows["month"].max()


def where(p: str) -> str:
    return "" if p == COMMON else f" в {names[p]}"


# ---------- последният пълен месец ----------

def lead() -> str:
    step = insights.month_step(book, month, prop)
    if step is None:
        return ""
    previous = mm.label(step.previous, full=True).split()[0]
    if abs(step.diff) < 1:
        return f"Почти колкото през {previous}."
    direction = "повече" if step.diff > 0 else "по-малко"
    text = f"{eur(abs(step.diff))} {direction} от {previous}."
    if abs(step.driver_diff) >= 1 and abs(step.driver_diff - step.diff) >= 0.01:  # иначе повтаря първото изречение
        text += (f" Най-голямата промяна е {ui.service_name(step.service)}{where(step.property)}: "
                 f"{signed(step.driver_diff)}.")
    return text


now = book.select(prop, [month])
left, right = st.columns([1, 1.05], gap="large", vertical_alignment="center")
with left:
    st.title(mm.label(month, full=True).capitalize(), anchor=False)
    ui.html(ui.meter(now["amount"].sum()) + f'<p class="b-lead">{lead()}</p>')
with right:
    by_service = now.groupby("service")["amount"].sum()
    ui.html(ui.bars([(ui.recurring_label(s, prop, month), by_service[s], theme.service_color(t, s))
                     for s in by_service.sort_values(ascending=False).index]))

# Средното е само от месеци, в които ги има всички сметки
since = book.full_since(months, prop)
with_data = [m for m in months if m in set(rows["month"])]
complete = [m for m in with_data if m >= since and book.is_complete(m, prop)]
counted = complete or with_data
average = rows[rows["month"].isin(counted)]["amount"].sum() / len(counted)
if not complete:
    basis = "още няма пълен месец"
elif since > months[0]:
    basis = f"{mm.label(complete[0])} – {mm.label(complete[-1])}"
else:
    basis = "от 1 пълен месец" if len(complete) == 1 else f"от {len(complete)} пълни месеца"
# Апартамент, който се е появил по средата: средното за целия период е по-ниско от месец с него
joined = max((start for p, start in book.starts.items() if p != COMMON and prop is None), default="")
new = [names[p] for p, start in book.starts.items() if p != COMMON and start == joined]
if prop is None and months[0] < joined <= months[-1] and (since_joined := [m for m in counted if m >= joined]):
    together = rows[rows["month"].isin(since_joined)]["amount"].sum() / len(since_joined)
    basis += f", с {' и '.join(new)}: {eur(together, 0)}"
due = [d for d in insights.upcoming(docs, today, prop) if d["service"] in set(book.rows["service"])]
tiles = []
if prop is None:
    by_property = now.groupby("property")["amount"].sum()
    tiles += [(names[p], eur(by_property[p]), mm.label(month, full=True)) for p in names if p in by_property]
tiles += [
    ("Общо за периода", eur(rows["amount"].sum(), 0), f"{mm.label(months[0])} – {mm.label(months[-1])}"),
    ("Средно на месец", eur(average, 0), basis),
]
ahead = insights.next_year(book, store.recurring(), store.taxes(), prop, store.overrides())
last_12 = months == mm.span(mm.add(book.months[-1], -11), book.months[-1])
if ahead and last_12 and abs(ahead / rows["amount"].sum() - 1) > 0.02:
    whole = f", с {' и '.join(new)} за цялата година" if prop is None and months[0] < joined else ""
    tiles.append(("За година напред", eur(ahead, 0), f"по сегашните цени{whole}"))
ui.html(ui.stats(tiles))
panels.contract_warnings(today)
panels.spike_warnings(docs, book.months, prop)
ui.notices(book, months, prop)

# ---------- графиката ----------

absent = ui.without_invoice(book, months, prop)
ghosts = [charts.Ghost(g.month, g.service, g.amount, ui.pair_name(g.property, g.service, names, prop), g.awaited)
          for g in absent]
faded = {g.month for g in absent if g.amount is None and not book.is_complete(g.month, prop)}
marks: dict[str, str] = {}
for (p, service), covered in sorted(book.covered.items()):
    start = min(covered)
    if prop in (None, p) and start > months[0]:
        whole = start == book.starts[p]  # целият апартамент започва тогава, не само услугата
        marks[start] = f"+ {names[p]}" if whole else marks.get(start, f"+ {ui.pair_name(p, service, names, prop)}")

data = rows.pivot_table(index="month", columns="service", values="amount", aggfunc="sum").reindex(months)
data = data[[s for s in SERVICES if s in data]].rename(columns=SERVICES)
data["Общо"] = data.sum(axis=1)
data.index = pd.Index([mm.label(m) for m in months], name="Месец")
ui.chart_card(
    "Разход по месеци",
    charts.monthly_stack(t, rows, months, ghosts=ghosts, faded=faded, marks=marks, average=average),
    data, "monthly", caption="По месец на потребление, прогнозните фактури са изравнени по реалните отчети. "
                             "Кликни месец, за да видиш какво е зад него.",
    alt=f"Натрупани колони: разход по месеци от {mm.label(months[0])} до {mm.label(months[-1])}",
    on_month=lambda m: panels.month_details(m, prop), months=months)

# ---------- какво липсва, какво идва и какво се плаща ----------

# Липсващите са за цялата история, независимо от избрания период
all_missing = ui.missing_invoices(book, book.months, prop)
coming = [e for e in gaps.expected(ui.get_ledger(), docs, today)
          if prop in (None, e.property) and e.service in set(book.rows["service"])]
left, right = st.columns([1.35, 1], gap="medium")
with left.card("Фактури"):
    if all_missing:
        st.markdown(f"**{ui.count(len(all_missing), 'фактура липсва', 'фактури липсват')}**")
        panels.missing_rows(all_missing, "overview", limit=3)
    if coming:
        panels.expected_table(coming, today)
    if not all_missing and not coming:
        st.caption("Няма липсващи фактури.")

with right.card("Предстоящи плащания"):
    if not due:
        st.caption("Няма фактури с предстоящ срок.")
    else:
        st.write(f"**{eur(sum(d['to_pay_eur'] for d in due))}** по {ui.count(len(due), 'фактура', 'фактури')}")
    with st.container(gap=None):
        for d in due:
            row = ui.line(f"due_{d['id']}")
            row.html(f"<span class='b-muted'>до {d['due_date']:%d.%m}</span>", width=68)
            name = ui.pair_name(d["property"], d["service"], names, prop)
            if offer := d["discount"]:
                name += (f"<br><small class='b-muted'>до {offer.until:%d.%m} е с {offer.percent}% отстъпка, "
                         f"{eur(offer.amount)} по-малко</small>")
            row.html(name, width="stretch")
            row.html(f"<div class='b-r b-strong'>{eur(d['to_pay_eur'])}</div>", width="content")
            if row.button("", key=f"paid_{d['id']}", icon=":material/check:", type="tertiary", help="Платена е"):
                store.set_paid(d["id"], True)
                st.rerun()
        if prop in (None, COMMON) and "phone" in book.services:
            panels.phone_line(today)
    panels.contract_lines(today, prop)

# ---------- спрямо миналата година ----------

by_year = insights.by_year(book, prop)
if len(by_year) > 1:
    compare = pd.DataFrame({y: {n: by_year[y].get(f"{i:02d}") for i, n in enumerate(mm.MONTHS_FULL, 1)}
                            for y in sorted(by_year)})
    if len(same := compare.dropna()):  # едната година е с повече месеци, затова се събират само общите
        compare.loc["Общо" if len(same) == 12 else f"Общо, {len(same)} мес."] = same.sum()
    compare.index.name = "Месец"
    newest = max(by_year)  # нов апартамент през последната година: линията скача от него, а не от цените
    joins = {start: f"+ {names[p]}" for p, start in book.starts.items()
             if prop is None and p != COMMON and f"{newest}-01" < start <= f"{newest}-12"}
    ui.chart_card("Година срещу година", charts.years(t, by_year, marks=joins), compare, "years",
                  caption="Само месеци, за които ги има всички сметки. За една услуга избери я от филтъра горе.",
                  alt="Разход по месеци от януари до декември, по една линия за всяка година")

changes = insights.year_over_year(book, months[-12:], prop)
if changes:
    with st.card("Спрямо същите месеци година по-рано"):
        top = changes[0]
        if abs(top.diff) >= 5:
            cause = "по-голямо потребление" if top.from_usage > 0 else "по-малко потребление"
            if abs(top.from_price) > abs(top.from_usage):
                cause = "по-висока цена" if top.from_price > 0 else "по-ниска цена"
            text = (f"Най-много се промени {ui.service_name(top.service)}{where(top.property)}: "
                    f"**{signed(top.diff)}**, главно заради {cause}.")
            if top.service == "heating" and (split := insights.heating_split(docs, top)):
                text += f" От тях {signed(split[0])} са за топла вода и {signed(split[1])} за отопление."
            st.write(text)
        body = []
        for c in changes:
            span = mm.label(c.months[0]) if len(c.months) == 1 else f"{mm.label(c.months[0])} – {mm.label(c.months[-1])}"
            body.append([
                f'{ui.key(t, c.service)}{ui.pair_name(c.property, c.service, names, prop)}'
                f'<br><small class="b-muted">{span}, {len(c.months)} мес.</small>',
                num(c.before), num(c.now), f"<b>{signed(c.diff, unit='')}</b>",
                signed(c.from_usage, unit=""), signed(c.from_price, unit="")])
        ui.html(ui.table(["€", "Преди", "Сега", "Разлика", "от потребление", "от цена"], body))
