"""Постоянни разходи: колко са на месец и на година, и всичко, което се въвежда на ръка."""
from datetime import date
from html import escape

import pandas as pd
import streamlit as st

from bills import insights, theme, ui
from bills import months as mm
from bills.config import COMMON, MONTHS_SHORT, RECURRING, SERVICES
from bills.forms import cell, change_price, editor, money
from bills.forms import month_names as month_choices
from bills.ledger import group_recurring, monthly_amount, tariff_for, tax_amount
from bills.ui import eur, num

t = theme.tokens()
store = ui.store()
names = store.properties()
keys = {name: key for key, name in names.items()}
service_keys = {name: key for key, name in SERVICES.items()}
today = date.today()
this_month = mm.of(today)
recurring, overrides, expenses, taxes = store.recurring(), store.overrides(), store.expenses(), store.taxes()
month_names = month_choices()
month_keys = {name: m for m, name in month_names.items()}


# ---------- колко е всичко, на месец и на година ----------

costs = insights.fixed_costs(recurring, taxes, this_month, store.contracts())
by_property = {p: [c for c in costs if c.property == p] for p in names}
by_property = {p: cs for p, cs in by_property.items() if cs}

if costs:
    yearly = {p: sum(c.yearly for c in cs) for p, cs in by_property.items()}
    left, right = st.columns([1, 1.05], gap="large", vertical_alignment="center")
    with left:
        st.title("Постоянни разходи", anchor=False)
        ui.html(ui.meter(sum(yearly.values()), "на година")
                + f'<p class="b-lead">{eur(sum(yearly.values()) / 12)} на месец, при сегашните цени.</p>')
    with right:
        order = [p for p in names if p != COMMON]
        ui.html(ui.bars([(names[p], y, theme.property_color(t, p, order))
                         for p, y in sorted(yearly.items(), key=lambda kv: -kv[1])]))


def cost_line(key: str, name: str, since: str, monthly: str, per_year: str, style: str = ""):
    """Ред: име, откога важи, на месец, на година и място за бутон. На телефон „откога“ е под името."""
    row = ui.line(f"cost_{key}")
    if ui.is_phone():
        under = f"<br><small class='b-muted'>{since}</small>" if since else ""
        row.html(f"<div class='{style}'>{name}{under}</div>", width="stretch")
    else:
        row.html(f"<div class='{style}'>{name}</div>", width="stretch")
        row.html(f"<div class='b-muted'>{since}</div>", width=170)
    for value in (monthly, per_year):
        row.html(f"<div class='b-r {style}'>{value}</div>", width=64 if ui.is_phone() else 100)
    return row


EDIT = 28 if ui.is_phone() else 36  # ширина на молива; редовете без молив пазят същото място
card = st.card("На месец и на година", caption="По цените, които важат сега. Моливът сменя цена от избран месец нататък.")
if card.header_extras.button("Добави", icon=":material/add:"):
    change_price()
with card, st.container(gap=None):
    if not costs:
        st.write("Още няма въведени разходи. Започни с „Добави“.")
    else:
        heads = ("месец", "година") if ui.is_phone() else ("На месец", "На година")
        cost_line("head", "€", "", *heads, "b-muted").html("&nbsp;", width=EDIT)
    for p, group in by_property.items():
        cost_line(f"sum_{p}", names[p], "", num(sum(c.monthly for c in group)), num(sum(c.yearly for c in group)),
                  "b-strong").html("&nbsp;", width=EDIT)
        for i, c in enumerate(group):
            since = f"данък за {c.since}" if c.tariff is None else (
                f"от {month_names[c.since]}" if c.since <= this_month else f"започва от {month_names[c.since]}")
            if c.tariff and not c.yearly:
                since = f"спрян от {month_names[c.since]}"
            if c.upcoming:
                since += (f"<br>от {month_names[c.upcoming['valid_from']]}: "
                          f"{num(monthly_amount(c.upcoming))} на месец")
            if c.contract and c.contract["expires"]:
                since += f"<br>договор до {ui.day(c.contract['expires'])}"
            row = cost_line(f"{p}_{c.service}_{i}", escape(c.name), since, num(c.monthly), num(c.yearly), "b-indent")
            if c.tariff is None:
                row.html("&nbsp;", width=EDIT)
            elif row.button("", key=f"edit_{p}_{c.service}", icon=":material/edit:", type="tertiary", width=EDIT,
                            help=f"Смени цената: {ui.pair_name(p, c.service, names)}"):
                change_price(c.service, p)
    if costs:
        cost_line("total", "Общо", "", num(sum(c.monthly for c in costs)), num(sum(c.yearly for c in costs)),
                  "b-strong").html("&nbsp;", width=EDIT)


# ---------- по месеци: интернет, такса ----------

groups = {pair: tariffs for pair, tariffs in group_recurring(recurring).items() if pair[1] != "phone"}

if groups:
    first_year = min(int(t["valid_from"][:4]) for tariffs in groups.values() for t in tariffs)
    years = list(range(min(first_year, today.year), today.year + 2))
    card = st.card("Месец с друга сума", caption="Ако за един месец си платил различно, напиши сумата в клетката. "
                   "Изтрий я и се връща редовната цена. Телефонът се въвежда в „Телефон“.")
    year = card.header_extras.segmented_control("Година", years, default=today.year, required=True, key="fixed_year",
                                                label_visibility="collapsed")
    with card:
        pairs = sorted(groups, key=lambda g: (RECURRING.index(g[1]) if g[1] in RECURRING else 9, list(names).index(g[0])))
        year_months, whole_year = mm.span(f"{year}-01", f"{year}-12"), f"Общо {year}"
        regular, rows = {}, []
        for prop, service in pairs:
            name = insights.recurring_name(tariff_for(groups[(prop, service)], year_months[-1])[0])
            row, whole = {"Разход": name if prop == COMMON else f"{name}, {names[prop]}"}, 0.0
            for month, short in zip(year_months, MONTHS_SHORT):
                tariff, early = tariff_for(groups[(prop, service)], month)
                exact = None if early else monthly_amount(tariff)
                regular[(prop, service, month)] = base = None if early else round(exact, 2)
                row[short] = overrides.get((service, prop, month), base)
                whole += overrides.get((service, prop, month), exact) or 0.0  # 100 на година, а не 12 по 8,33
            row[whole_year] = round(whole, 2)
            rows.append(row)

        def save_months(edited: pd.DataFrame) -> None:
            changes = {}
            for (prop, service), (_, row) in zip(pairs, edited.iterrows()):
                for month, short in zip(year_months, MONTHS_SHORT):
                    value = cell(row[short])
                    changes[(service, prop, month)] = None if value == regular[(prop, service, month)] else value
            store.set_overrides(changes)

        frame = pd.DataFrame(rows)
        frame[[*MONTHS_SHORT, whole_year]] = frame[[*MONTHS_SHORT, whole_year]].astype(float)
        editor(frame, f"months_{year}", {
            "Разход": st.column_config.TextColumn(disabled=True, pinned=True, width=222),
            **{m: money(56) for m in MONTHS_SHORT},
            whole_year: money(84, disabled=True),
        }, save_months, cleared="редовната цена")
        manual = [f"{ui.pair_name(p, s, names)} за {mm.label(m, full=True)}: {eur(v)}"
                  + (f" вместо {eur(regular[(p, s, m)])}" if regular.get((p, s, m)) is not None else "")
                  for (s, p, m), v in sorted(overrides.items(), key=lambda kv: kv[0][2])
                  if m.startswith(str(year)) and s != "phone"]
        if manual:
            st.caption("Въведени на ръка: " + "; ".join(manual))

# ---------- данъци ----------

with st.card("Данъци", caption=f"Въведи сумите за {today.year + 1} в колоната ѝ, когато излязат. "
             "Празна година се смята по най-близката въведена."):
    known_years = [y for i in taxes for y in i["amounts"]]
    tax_years = list(range(min([*known_years, today.year - 1]), today.year + 2))
    frame = pd.DataFrame([[i["label"], i["reference"], names[i["property"]], *(i["amounts"].get(y) for y in tax_years)]
                          for i in taxes], columns=["Обект", "Партида", "Апартамент", *map(str, tax_years)])
    frame = frame.astype({str(y): float for y in tax_years})

    def save_taxes(edited: pd.DataFrame) -> None:
        store.replace_taxes([{
            "label": str(r["Обект"]).strip(), "reference": "" if pd.isna(r["Партида"]) else str(r["Партида"]).strip(),
            "property": keys[r["Апартамент"]], "amounts": {y: cell(r[str(y)]) for y in tax_years},
        } for _, r in edited.iterrows()])

    editor(frame, "taxes", {
        "Обект": st.column_config.TextColumn(required=True, width="large"),
        "Партида": st.column_config.TextColumn(),
        "Апартамент": st.column_config.SelectboxColumn(options=list(names.values()), default=names[COMMON], required=True),
        **{str(y): money() for y in tax_years},
    }, save_taxes, num_rows="dynamic")
    tiles = []
    for y in [y for y in tax_years if any(y in i["amounts"] for i in taxes)]:
        due = [tax_amount(i, y) for i in taxes]
        total, old = sum(amount or 0 for amount, _ in due), sum(carried for _, carried in due)
        note = f"; {old} от {len(taxes)} са още по старите суми" if old else ""
        tiles += [(f"За {y}, на година", eur(total), f"{ui.count(len(taxes), 'обект', 'обекта')}{note}"),
                  (f"За {y}, на месец", eur(total / 12), "сумата на 12")]
    if tiles:
        ui.html(ui.stats(tiles))

# ---------- еднократни ----------

with st.card("Еднократни разходи", caption="Ремонт, такса, или фактура, която апът не разпознава. "
             "За липсваща фактура избери Ток, Вода или Топлофикация и месеца, за който е."):
    frame = pd.DataFrame([[month_names[e["month"]], SERVICES[e["service"]], names[e["property"]], e["label"], e["amount"]]
                          for e in expenses], columns=["Месец", "Разход", "Апартамент", "Описание", "Сума, €"])
    frame = frame.astype({"Сума, €": float, **{c: "object" for c in ("Месец", "Разход", "Апартамент", "Описание")}})

    def save_expenses(edited: pd.DataFrame) -> None:
        store.replace_expenses([{
            "month": month_keys[r["Месец"]], "service": service_keys[r["Разход"]], "property": keys[r["Апартамент"]],
            "label": "" if pd.isna(r["Описание"]) else str(r["Описание"]).strip(), "amount": cell(r["Сума, €"]),
        } for _, r in edited.iterrows()])

    editor(frame, "expenses", {
        "Месец": st.column_config.SelectboxColumn(options=list(month_keys), default=month_names[this_month], required=True),
        "Разход": st.column_config.SelectboxColumn(options=list(SERVICES.values()), default=SERVICES["other"],
                                                   required=True),
        "Апартамент": st.column_config.SelectboxColumn(options=list(names.values()), required=True),
        "Описание": st.column_config.TextColumn(width="large"),
        "Сума, €": money(negative=True, required=True),
    }, save_expenses, num_rows="dynamic")
    if replaced := ui.get_ledger().replaced:
        listed = "; ".join(f"{ui.pair_name(e['property'], e['service'], names)} за {mm.label(e['month'], full=True)}"
                           for e in replaced)
        st.caption(f":material/info: Вече има фактура: {listed}. Ръчната сума не се брои и редът може да се изтрие.")
