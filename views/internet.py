"""Интернет: цена, скорост и договор за всеки апартамент, с общото на месец и на година."""
from datetime import date

import streamlit as st

from bills import contracts, forms, insights, theme, ui
from bills import months as mm
from bills.config import COMMON
from bills.ui import eur, num

t, store, today = theme.tokens(), ui.store(), date.today()
names, agreements = store.properties(), store.contracts()
plans = [c for c in insights.fixed_costs(store.recurring(), [], mm.of(today), agreements) if c.service == "internet"]
paid = [c for c in plans if c.yearly]

# ---------- колко е общо ----------

yearly = sum(c.yearly for c in plans)
left, right = st.columns([1, 1.05], gap="large", vertical_alignment="center")
with left:
    st.title("Интернет", anchor=False)
    where = f" за {ui.count(len(paid), 'апартамент', 'апартамента')}, по сегашните цени" if paid else ""
    ui.html(ui.meter(yearly, "на година") + f'<p class="b-lead">{eur(yearly / 12)} на месец{where}.</p>')
with right:
    order = [p for p in names if p != COMMON]
    ui.html(ui.bars([(names[c.property], c.yearly, theme.property_color(t, c.property, order))
                     for c in sorted(paid, key=lambda c: -c.yearly)]))
    fast = [(c, c.yearly / c.tariff["speed_mbps"]) for c in paid if c.tariff["speed_mbps"]]
    if len(fast) > 1:
        (best, low), (worst, high) = min(fast, key=lambda x: x[1]), max(fast, key=lambda x: x[1])
        if high / low >= 1.3:
            st.caption(f"1 Mbps на година излиза {eur(low)} в {names[best.property]} и {eur(high)} в "
                       f"{names[worst.property]}: {num(high / low, 1)} пъти по-скъпо за същата скорост.")

# ---------- полетата ----------

shown = list(dict.fromkeys([p for p in names if p != COMMON] + [c.property for c in plans]))
for start in range(0, len(shown), 2):
    for column, prop in zip(st.columns(2, gap="medium"), shown[start:start + 2]):
        contract = contracts.current(agreements, "internet", prop, today)
        until = contract["expires"] if contract else None
        with column.card(names[prop], caption=f"Договорът изтича на {ui.day(until)}, {contracts.left(until, today)}"
                         if until else None):
            forms.internet(prop)

forms.months_with_other_amount(["internet"], "internet")
