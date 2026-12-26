"""Телефон: платено по месеци и години, с кого е договорът и кога изтича."""
from datetime import date

import pandas as pd
import streamlit as st

from bills import charts, contracts, forms, panels, payments, theme, ui
from bills import months as mm
from bills.payments import PHONE
from bills.ui import eur

t = theme.tokens()
store, today = ui.store(), date.today()
this_month = mm.of(today)
paid = {m: p for m, p in ui.payments_of(*PHONE).items() if p.paid}

# ---------- колко е общо и по години ----------


def lead() -> str:
    if not paid:
        return "Въведи договора или сумата за някой месец."
    until = f"до {mm.label(max(paid), full=True)}" if max(paid) > this_month else "досега"  # платено предварително
    text = f"От {mm.label(min(paid), full=True)} {until}, средно {eur(total / len(paid))} на месец."
    extra = sum(p.extra for p in paid.values())
    return f"{text} Над договора: {eur(extra)}." if extra >= 0.01 else text


def by_year() -> list[tuple[str, str, str]]:
    """Последните години, най-новата е първа. По-старите са в таблицата."""
    out = []
    for year in sorted({m[:4] for m in paid}, reverse=True)[:3]:
        mine = [p.amount for m, p in paid.items() if m[:4] == year]
        out.append((f"За {year}", eur(sum(mine)), f"по {eur(sum(mine) / len(mine))} на месец"))
    return out


total = sum(p.amount for p in paid.values())
left, right = st.columns([1, 1.25], gap="large")
with left:
    st.title("Телефон", anchor=False)
    ui.html(ui.meter(total, "общо до момента") + f'<p class="b-lead">{lead()}</p>')
    if paid:
        ui.html(ui.stats(by_year()))
panels.contract_card(right.card("Договор"), *PHONE, today)

# ---------- въвеждане ----------

with st.card("Колко платих", caption="Пиши направо в месеца. Сивата сума е по договора и още не е въведена."):
    confirmed = {}
    month = payments.awaited(store.overrides(), today)
    usual = payments.usual(store.recurring(), *PHONE, month) if month else None
    if usual:
        row = st.container(horizontal=True, vertical_alignment="center", key="phone_awaited")
        row.markdown(f"**{mm.label(month, full=True).capitalize()}** още не е въведен, по договор е {eur(usual)}.")
        if row.button(f"Запиши {eur(usual)}", icon=":material/check:", key="phone_confirm",
                      help="Платеното е колкото по договора. Ако е друго, напиши го в полето"):
            confirmed = {(*PHONE, month): usual}
    forms.paid_by_month("phone", [PHONE], confirmed)

    excel = ui.excel()[0] if ui.excel_enabled() else None
    by_hand = payments.entered(store.overrides(), *PHONE)
    if old := {m: a for m, a in payments.from_excel(excel, *PHONE).items() if m not in by_hand}:
        row = st.container(horizontal=True, vertical_alignment="center")
        row.caption(f"В стария Excel има платено за {ui.count(len(old), 'месец', 'месеца')}, "
                    f"{mm.label(min(old), full=True)} – {mm.label(max(old), full=True)}, общо {eur(sum(old.values()))}.")
        if row.button("Запиши ги тук", icon=":material/save:", help="Остават и ако Excel файловете бъдат изтрити"):
            store.set_overrides({(*PHONE, m): a for m, a in old.items()})
            st.toast(f"Записани: {ui.count(len(old), 'месец', 'месеца')} от Excel")
            st.rerun()

# ---------- как се е движило ----------

certain = [m for m, p in paid.items() if p.source != "assumed"]
if certain:  # преди договора и първата въведена сума е само предположение
    shown = {m: p for m, p in paid.items() if m >= min(min(certain), mm.add(this_month, -11))}
    starts = {contracts.first_bill(c["signed"]): c["operator"]
              for c in contracts.history(store.contracts(), *PHONE) if c["signed"]}
    table = pd.DataFrame({"Платено, €": {m: p.amount for m, p in shown.items()},
                          "По договор, €": {m: p.price for m, p in shown.items()},
                          "Над договора, €": {m: p.extra for m, p in shown.items()}}, dtype=float)
    table.index = pd.Index([mm.label(m) for m in shown], name="Месец")
    ui.chart_card("Телефонът по месеци", charts.payments(t, shown, {m: o for m, o in starts.items() if m in shown}),
                  table, "phone", alt="Платено за телефон по месеци")

panels.contract_history("phone", today)
panels.operators_card()
