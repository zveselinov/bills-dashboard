"""Интернет: договорът и цената за всеки апартамент и платеното по месеци до края му."""
from datetime import date
from html import escape

import streamlit as st

from bills import contracts, forms, insights, panels, theme, ui
from bills import months as mm
from bills.config import COMMON
from bills.ui import eur, num

t, store, today = theme.tokens(), ui.store(), date.today()
names, agreements = store.properties(), store.contracts()
plans = [c for c in insights.fixed_costs(store.recurring(), [], mm.of(today), agreements, overrides=store.overrides())
         if c.service == "internet"]
paid = [c for c in plans if c.yearly]
unpriced = [name for p, name in names.items() if p not in {c.property for c in plans}
            and contracts.current(agreements, "internet", p, today)]

# ---------- колко е общо ----------

yearly = sum(c.yearly for c in plans)
left, right = st.columns([1, 1.05], gap="large", vertical_alignment="center")
with left:
    st.title("Интернет", anchor=False)
    where = f" за {ui.count(len(paid), 'апартамент', 'апартамента')}, по сегашните цени" if paid else ""
    more = f" За {escape(ui.listed(unpriced))} още няма въведена цена." if unpriced else ""
    ui.html(ui.meter(yearly, "на година") + f'<p class="b-lead">{eur(yearly / 12)} на месец{where}.{more}</p>')
with right:
    order = [p for p in names if p != COMMON]
    ui.html(ui.bars([(names[c.property], c.yearly, theme.property_color(t, c.property, order))
                     for c in sorted(paid, key=lambda c: -c.yearly)]))
    fast = [(c, c.yearly / c.tariff["speed_mbps"]) for c in paid if c.tariff and c.tariff["speed_mbps"]]
    if len(fast) > 1:
        (best, low), (worst, high) = min(fast, key=lambda x: x[1]), max(fast, key=lambda x: x[1])
        if high / low >= 1.3:
            st.caption(f"1 Mbps на година излиза {eur(low)} в {names[best.property]} и {eur(high)} в "
                       f"{names[worst.property]}: {num(high / low, 1)} пъти по-скъпо за същата скорост.")

# ---------- договорите ----------

shown = list(dict.fromkeys([p for p in names if p != COMMON] + [c.property for c in plans]
                           + [c["property"] for c in agreements if c["service"] == "internet"]))
for start in range(0, len(shown), 2):
    for column, prop in zip(st.columns(2, gap="medium"), shown[start:start + 2]):
        panels.contract_card(column.card(names[prop]), "internet", prop, today)

# ---------- въвеждане ----------

# Нов апартамент без интернет не бива да добавя две празни години
begun = [p for p in shown if ui.payments_of("internet", p) or contracts.history(agreements, "internet", p)]
with st.card("Колко платих", caption="Пиши направо в месеца. Сивата сума е по договора: годишната, разделена на 12."):
    if begun:
        forms.paid_by_month("internet", [("internet", p) for p in begun])
    else:
        st.write("Месеците се появяват, щом въведеш договор или цена.")

panels.contract_history("internet", today)
panels.operators_card()
