"""Постоянни разходи: колко са всички на месец и на година, входната такса и еднократните разходи."""
from datetime import date
from html import escape

import pandas as pd
import streamlit as st

from bills import forms, insights, panels, theme, ui
from bills import months as mm
from bills.config import COMMON, SERVICES
from bills.forms import cell, editor, money
from bills.ledger import monthly_amount
from bills.ui import eur, num

t = theme.tokens()
store = ui.store()
names = store.properties()
keys = {name: key for key, name in names.items()}
service_keys = {name: key for key, name in SERVICES.items()}
today = date.today()
this_month = mm.of(today)
expenses, month_names = store.expenses(), forms.month_names()
month_keys = {name: m for m, name in month_names.items()}


# ---------- колко е всичко, на месец и на година ----------

costs = insights.fixed_costs(store.recurring(), store.taxes(), this_month, store.contracts(), ui.get_ledger().starts,
                             store.overrides())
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


def in_force(c: insights.FixedCost) -> str:
    """Откога е цената."""
    if c.service == "tax":
        return f"за {c.since}"
    since, ahead = mm.label(c.since, full=True), c.since > this_month
    if not c.yearly:
        return "още не е започнал" if ahead else f"спрян от {since}"
    return f"от {since} и преди това" if ahead and c.tariff.get("backfill") else f"от {since}"


EDIT = 28 if ui.is_phone() else 36  # ширина на бутона; редовете без бутон пазят същото място
card = st.card("На месец и на година", caption="По цените, които важат сега. Телефонът, интернетът и данъците се "
               "поправят в своите табове.")
if card.header_extras.button("Добави", icon=":material/add:"):
    forms.change_price()
with card, st.container(gap=None):
    if not costs:
        st.write("Още няма въведени разходи. Започни с „Добави“.")
    else:
        heads = ("месец", "година") if ui.is_phone() else ("На месец", "На година")
        cost_line("head", "€", "", *heads, "b-muted").html("&nbsp;", width=EDIT)
    for p, group in by_property.items():
        cost_line(f"sum_{p}", escape(names[p]), "", num(sum(c.monthly for c in group)), num(sum(c.yearly for c in group)),
                  "b-strong").html("&nbsp;", width=EDIT)
        for c in group:
            since = in_force(c)
            if c.upcoming:
                since += (f"<br>от {mm.label(c.upcoming['valid_from'], full=True)}: "
                          f"{num(monthly_amount(c.upcoming))} на месец")
            if c.contract and c.contract["expires"]:
                since += f"<br>договор до {ui.day(c.contract['expires'])}"
            row = cost_line(f"{p}_{c.service}", escape(c.name), since, num(c.monthly), num(c.yearly), "b-indent")
            if c.service in panels.PAGE_OF:
                title, page = panels.PAGE_OF[c.service]
                if row.button("", key=f"open_{p}_{c.service}", icon=":material/arrow_forward:", type="tertiary", width=EDIT,
                              help=f"Към „{title}“"):
                    st.switch_page(page)
            elif row.button("", key=f"edit_{p}_{c.service}", icon=":material/edit:", type="tertiary", width=EDIT,
                            help=f"Смени цената: {ui.pair_name(p, c.service, names)}"):
                forms.change_price(c.service, p)
    if costs:
        cost_line("total", "Общо", "", num(sum(c.monthly for c in costs)), num(sum(c.yearly for c in costs)),
                  "b-strong").html("&nbsp;", width=EDIT)

# ---------- таксите по месеци ----------

if listed := [(service, p) for service in forms.LISTED for p in names
              if any((c.service, c.property) == (service, p) for c in costs)]:
    title = "Входна такса по месеци" if {service for service, _ in listed} == {"entrance"} else "Таксите по месеци"
    with st.card(title, caption="Сивата сума е редовната. Пиши в месеца само ако си платил друга."):
        forms.paid_by_month("fixed", listed)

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
