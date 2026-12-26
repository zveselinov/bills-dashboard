"""Табло: колко струва месецът, какво иска внимание, как се движи разходът и защо."""
from datetime import date
from html import escape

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
    ui.stop()

store, today = ui.store(), date.today()
names = store.properties()
if not book.covered:
    row = st.container(horizontal=True, vertical_alignment="center")
    row.info("Още няма фактури, виждат се само постоянните разходи.", icon=":material/upload_file:", width="stretch")
    row.page_link("views/invoices.py", label="Качи фактури")
with st.container(horizontal=True, vertical_alignment="center", gap="medium"):
    prop = ui.choose_apartment()
    book = ui.choose_services(book)
have = set(book.select(prop)["month"])
if not have:
    if prop in names and not store.is_used(prop):  # добавен е, но още нищо не е въведено за него
        st.info(f"За {names[prop]} още няма нищо. Качи първата му фактура във „Фактури“ или въведи интернет, такса и "
                "данъци в техните табове.")
    else:
        st.info("За този избор няма разходи.")
    ui.stop()
known = [m for m in book.months if m in have or book.missing_in(m, prop)]  # месец само с липсваща фактура също се вижда
newest = book.last_complete(prop) or known[-1]
coming = [e for e in gaps.expected(ui.get_ledger(), docs, today)
          if prop in (None, e.property) and e.service in book.services]


# ---------- един месец: колко, за кого и за какво ----------

def word(month: str) -> str:
    """„ноември“: годината се вижда от заглавието."""
    return mm.label(month, full=True).split()[0]


def choose_month() -> str:
    """Стрелките до името на месеца. Докато не са пипнати, месецът е последният с всички сметки."""
    state = st.session_state
    month = state.get("month") if state.get("month") in known else newest
    at = known.index(month)
    row = st.container(horizontal=True, vertical_alignment="center", gap="small", key="month_choice")
    for step, icon, name in ((-1, "chevron_left", "back"), (1, "chevron_right", "next")):
        there = known[at + step] if 0 <= at + step < len(known) else None
        row.button("", icon=f":material/{icon}:", key=f"month_{name}", disabled=there is None,
                   help=mm.label(there, full=True).capitalize() if there else None,
                   on_click=state.update, kwargs={"month": there})
    row.title(mm.label(month, full=True).capitalize(), anchor=False, width="content")
    if month != newest:
        row.button(f"Към {word(newest)}", type="tertiary", key="month_newest", on_click=state.update, kwargs={"month": None})
    return month


def absent_in(month: str) -> str:
    """„Още се чака токът в Люлин, около 26,00 €. Липсва водата в Люлин.“ Празно, ако всички сметки са тук."""
    absent, told = ui.without_invoice(book, [month], prop), []
    for awaited, one, many in ((True, "още се чака", "още се чакат"), (False, "липсва", "липсват")):
        if mine := [g for g in absent if g.awaited == awaited]:
            told.append(f"{one if len({g.service for g in mine}) == 1 else many} {panels.absent_text(mine, prop)}")
    return "; ".join(told)


def standing(month: str) -> str:
    """Дошли ли са всички сметки за месеца: сумата отдолу се чете по друг начин, ако нещо го няма."""
    if text := absent_in(month):
        return f"{text[0].upper()}{text[1:]}."
    if month != newest:
        return "Всички сметки за месеца са тук."
    text, after = "Последният месец с всички сметки.", mm.add(month, 1)
    if after in known and (rest := absent_in(after)):
        return f"{text} За {word(after)} {rest}."
    if first := next((e for e in coming if e.month > month), None):
        expected = f"първата се чака {panels.when(first)}" if first.about >= today else "още няма нито една"
        return f"{text} За {word(first.month)} {expected}."
    return text


def lead(month: str) -> str:
    step = insights.month_step(book, month, prop)
    if step is None:
        return ""
    previous = word(step.previous)
    if abs(step.diff) < 1:
        return f"Почти колкото през {previous}."
    text = f"{eur(abs(step.diff))} {'повече' if step.diff > 0 else 'по-малко'} от {previous}"
    if prop is None and (joined := [p for p, start in book.starts.items() if p != COMMON and start == month]):
        came = eur(sum(book.total(month, p) for p in joined))
        return f"{text}. От този месец е и {ui.listed([names[p] for p in joined])}: {came}."
    text += "."
    if abs(step.driver_diff) >= 1 and abs(step.driver_diff - step.diff) >= 0.01:  # иначе повтаря първото изречение
        text += f" Най-много се промени {service_in(step.service, step.property)}: {signed(step.driver_diff)}."
    return text


def service_in(service: str, p: str) -> str:
    return ui.service_name(service) + ("" if p == COMMON or prop else f" в {names[p]}")


def flats(month: str) -> list[tuple[str, str, str]]:
    """Сумата за всеки апартамент и с колко е различна от предишния месец."""
    out = []
    for p in names:
        if not (amount := book.total(month, p)):
            continue
        step = insights.month_step(book, month, p)
        note = "" if step is None else (f"колкото през {word(step.previous)}" if abs(step.diff) < 0.5 else
                                        f"{signed(step.diff)} от {word(step.previous)}")
        if p == COMMON:
            note = ", ".join(ui.service_name(s).lower() for s in SERVICES
                             if s in set(book.select(p, [month])["service"]))
        out.append((names[p], eur(amount), note))
    return out


left, right = st.columns([1.12, 1], gap="large", vertical_alignment="bottom")
with left:
    month = choose_month()
    st.caption(standing(month))
    now = book.select(prop, [month])
    ui.html(ui.meter(now["amount"].sum()) + f'<p class="b-lead">{escape(lead(month))}</p>')
    if prop is None and len(split := flats(month)) > 1:
        ui.html(ui.stats(split))
with right:
    by_service = now.groupby("service")["amount"].sum().sort_values(ascending=False)
    ui.html(ui.bars([(ui.recurring_label(s, prop, month), amount, theme.service_color(t, s))
                     for s, amount in by_service.items()]))
    if st.button(f"Виж сметките за {word(month)}", icon=":material/receipt_long:", key="month_open"):
        panels.month_details(month, prop)

# ---------- какво чака действие ----------

# Липсващите са за цялата история, независимо от избрания период
panels.attention(ui.missing_invoices(book, book.months, prop), coming, today, prop, book.services)

# ---------- по месеци ----------

card = st.card("Разход по месеци", caption="Кликни месец, за да видиш сметките му.")
with card:
    period = ui.choose_period(book, prop)
months, whole = period.months, period.whole
rows = book.select(prop, months)
if rows.empty:
    card.info("За този период няма разходи.")
    ui.stop()
average = insights.average(book, whole, prop)
if not average.full:
    basis = "още няма пълен месец"
elif average.months[0] > whole[0]:
    basis = f"{mm.label(average.months[0])} – {mm.label(average.months[-1])}"
else:
    basis = "от 1 пълен месец" if len(average.months) == 1 else f"от {len(average.months)} пълни месеца"
unpaid = len(ui.without_invoice(book, whole, prop))
span = mm.label(whole[0]) if len(whole) == 1 else f"{mm.label(whole[0])} – {mm.label(whole[-1])}"
tiles = [("Общо", eur(sum(book.total(m, prop) for m in whole), 0),
          span + (f", без {ui.count(unpaid, 'фактура', 'фактури')}" if unpaid else "")),
         ("Средно на месец", eur(average.amount, 0), basis)]
if prop is None and (joined := insights.since_new_flat(book, whole)):
    new, together = joined
    tiles.append((f"Средно с {ui.listed([names[p] for p in new])}", eur(together.amount, 0),
                  f"от {mm.label(together.months[0])} насам"))
if period.choice == ui.LAST_12 and (ahead := insights.forecast(book, store.recurring(), store.taxes(), prop,
                                                              store.overrides())) and ahead.amount:
    tiles.append(("За година напред", eur(ahead.amount, 0),
                  "по сегашните цени" + (f", без {panels.without_heating(ahead, names)}" if ahead.without else "")))
with card:
    ui.html(ui.stats(tiles))
    row = st.container(horizontal=True, vertical_alignment="center")
    if row.button("Как е сметнато?", icon=":material/calculate:", type="tertiary", key="explain"):
        panels.explain(book, period, prop)
    with row:
        ui.notices(book, period, prop)

absent = ui.without_invoice(book, months, prop)
ghosts = [charts.Ghost(g.month, g.service, g.amount, ui.pair_name(g.property, g.service, names, prop), g.awaited)
          for g in absent]
faded = {g.month for g in absent if g.amount is None and not book.is_complete(g.month, prop)}
begun: dict[str, list[str]] = {start: [] for start in sorted(book.starts.values()) if start > months[0]}
for p, start in book.starts.items():
    if p != COMMON and prop in (None, p) and start in begun:
        begun[start].append(names[p])
for (p, service), covered in sorted(book.covered.items()):  # услуга, започнала по-късно от самия апартамент
    if prop in (None, p) and (start := min(covered)) > max(months[0], book.starts[p]) and not begun.get(start):
        begun[start] = [ui.pair_name(p, service, names, prop)]
marks = {start: f"+ {ui.listed(who)}" for start, who in begun.items() if who}

data = rows.pivot_table(index="month", columns="service", values="amount", aggfunc="sum").reindex(months)
data = data[[s for s in SERVICES if s in data]].rename(columns=SERVICES)
data["Общо"] = data.sum(axis=1)
data.index = pd.Index([mm.label(m) for m in months], name="Месец")
ui.chart_card(
    "Разход по месеци",
    charts.monthly_stack(t, rows, months, ghosts=ghosts, faded=faded, marks=marks, average=average.amount, chosen=month),
    data, "monthly", card=card,
    alt=f"Натрупани колони: разход по месеци от {mm.label(months[0])} до {mm.label(months[-1])}",
    on_month=lambda m: panels.month_details(m, prop), months=months)

# ---------- какво предстои ----------

ends = panels.contract_lines(today, prop, book.services)
if coming or ends:
    left, right = st.columns(2, gap="medium") if coming and ends else (st.container(),) * 2
    if coming:
        with left.card("Следващи фактури"):
            panels.expected_table(coming, today, "Кога се чака")
    if ends:
        with right.card("Договори"):
            ui.html(ends)

# ---------- спрямо миналата година ----------

by_year = insights.by_year(book, prop)
if len(by_year) > 1:
    compare = pd.DataFrame({y: {n: by_year[y].get(f"{i:02d}") for i, n in enumerate(mm.MONTHS_FULL, 1)}
                            for y in sorted(by_year)})
    if len(same := compare.dropna()):  # едната година е с повече месеци, затова се събират само общите
        compare.loc["Общо" if len(same) == 12 else f"Общо, {len(same)} мес."] = same.sum()
    compare.index.name = "Месец"
    last = max(by_year)  # нов апартамент през последната година: линията скача от него, а не от цените
    joins = {start: f"+ {ui.listed([names[p] for p, s in book.starts.items() if s == start and p != COMMON])}"
             for p, start in book.starts.items() if prop is None and p != COMMON and f"{last}-01" < start <= f"{last}-12"}
    ui.chart_card("Година срещу година", charts.years(t, by_year, marks=joins), compare, "years",
                  caption="Само месеци, за които ги има всички сметки. За една услуга избери я от филтъра горе.",
                  alt="Разход по месеци от януари до декември, по една линия за всяка година")

changes = insights.year_over_year(book, whole[-12:], prop)
if changes:
    with st.card("Спрямо същите месеци година по-рано", caption="„От потребление“ е разликата в количеството по "
                 "миналогодишната цена, а „от цена“ е останалото."):
        top = changes[0]
        if abs(top.diff) >= 5:
            cause = "по-голямо потребление" if top.from_usage > 0 else "по-малко потребление"
            if abs(top.from_price) > abs(top.from_usage):
                cause = "по-висока цена" if top.from_price > 0 else "по-ниска цена"
            text = (f"Най-много се промени {service_in(top.service, top.property)}: **{signed(top.diff)}**, главно заради "
                    f"{cause}.")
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
