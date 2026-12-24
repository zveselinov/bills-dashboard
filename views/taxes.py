"""Данъци: сумите по обекти и години, с общото под тях."""
from datetime import date
from html import escape

import streamlit as st

from bills import forms, theme, ui
from bills.config import COMMON
from bills.ledger import tax_amount
from bills.ui import eur, num, parse_amount

t, store, today = theme.tokens(), ui.store(), date.today()
names, items, starts = store.properties(), store.taxes(), ui.get_ledger().starts


def due(item: dict, year: int) -> tuple[float | None, bool]:
    """(сума, приета ли е по друга година), както влиза в таблото."""
    return tax_amount(item, year, starts.get(item["property"], ""))


# ---------- колко е общо ----------

this_year = {i["id"]: due(i, today.year) for i in items}
total = sum(amount or 0 for amount, _ in this_year.values())
entered = {y for i in items for y in i["amounts"] if y <= today.year}


def lead() -> str:
    if not items:
        return "Добави апартаментите, гаража и колата, и сумата за всеки."
    text = f"{eur(total / 12)} на месец."
    if len(entered) > 1:
        paid = sum(a for i in items for y, a in i["amounts"].items() if y <= today.year)
        text += f" Общо от {min(entered)} досега: {eur(paid)}."
    if old := sum(assumed for _, assumed in this_year.values()):
        text += f" За {ui.count(old, 'обект', 'обекта')} още няма сума за {today.year} и е приета старата."
    return text


left, right = st.columns([1, 1.05], gap="large", vertical_alignment="center")
with left:
    st.title("Данъци", anchor=False)
    ui.html(ui.meter(total, f"за {today.year}") + f'<p class="b-lead">{lead()}</p>')
with right:
    by_flat = {p: sum(this_year[i["id"]][0] or 0 for i in items if i["property"] == p) for p in names}
    order = [p for p in names if p != COMMON]
    ui.html(ui.bars([(names[p], v, theme.property_color(t, p, order))
                     for p, v in sorted(by_flat.items(), key=lambda kv: -kv[1]) if v]))

# ---------- сумите ----------

phone = ui.is_phone()
YEAR, EDIT = 84 if phone else 110, 28 if phone else 36  # ширина на полето и на молива
first = min([*entered, today.year - 1])
years = list(range(max(first, today.year - 2), today.year + 2))
version = st.session_state.setdefault("taxes_version", 0)  # нов ключ след запис: полетата показват записаното

card = st.card("Суми по обекти", caption="Пиши направо в полетата. Сивите суми още не са въведени: "
               "дотогава се смята по най-близката година.")
if card.header_extras.button("Добави обект", icon=":material/add:"):
    forms.edit_tax()


def cells(row, values: list[str], style: str = "") -> None:
    """Числата са под полетата за същата година."""
    for value in values:
        row.html(f"<div class='b-r {style}'>{value}</div>", width=YEAR)
    if not phone:  # мястото на молива; на телефон той е горе, до името
        row.html("&nbsp;", width=EDIT)


changes, texts, wrong = {}, [], []
sums, known = dict.fromkeys(years, 0.0), set()  # години с поне една въведена сума
with card, st.container(gap=None):
    if items:
        head = ui.line("tax_head")
        head.html("<div class='b-muted'>€</div>", width="stretch")
        cells(head, [str(y) for y in years], "b-muted")
    for item in items:
        about = ", ".join(escape(x) for x in (item["reference"], names[item["property"]]) if x)
        row = ui.line(f"tax_{item['id']}")
        row.html(f"{escape(item['label'])}<br><small class='b-muted'>{about}</small>", width="stretch")
        fields = ui.line(f"tax_fields_{item['id']}") if phone else row  # на телефон полетата са под името
        edited = dict(item["amounts"])
        for year in years:
            saved, (amount, assumed) = item["amounts"].get(year), due(item, year)
            text = fields.text_input(f"{item['label']}, {year}", value="" if saved is None else num(saved), width=YEAR,
                                     placeholder=num(amount) if assumed else "", label_visibility="collapsed",
                                     key=f"tax_{item['id']}_{year}_{version}").strip()
            typed = parse_amount(text)
            if text and typed is None:
                wrong.append(text)
            elif typed != saved:
                changes[(item["id"], year)] = typed
                texts.append(f"{item['label']} за {year}: {'празно' if saved is None else num(saved)} → "
                             f"{'празно' if typed is None else num(typed)}")
                edited = {y: a for y, a in {**edited, year: typed}.items() if a is not None}
        for year in years:  # общото е с написаното, още преди да се запази
            amount, assumed = due({**item, "amounts": edited}, year)
            sums[year] += amount or 0.0
            known |= set() if assumed or amount is None else {year}
        if row.button("", key=f"tax_edit_{item['id']}", icon=":material/edit:", type="tertiary", width=EDIT,
                      help="Име, партида, апартамент или изтриване"):
            forms.edit_tax(item)
    if items:
        whole = ui.line("tax_total")
        whole.html("<div class='b-strong'>Общо</div><small class='b-muted'>на месец</small>", width="stretch")
        cells(whole, [f"<span class='{'b-strong' if y in known else 'b-muted'}'>{num(sums[y])}</span><br>"
                      f"<small class='b-muted'>{num(sums[y] / 12)}</small>" if sums[y] else "" for y in years])

if items:
    with card:
        row = st.container(horizontal=True, vertical_alignment="center")
        if row.button("Запази", type="primary", disabled=not changes or bool(wrong), key="taxes_save"):
            store.set_taxes(changes)
            st.session_state["taxes_version"] += 1
            st.toast("Запазено")
            st.rerun()
        if (changes or wrong) and row.button("Откажи", type="tertiary", key="taxes_cancel"):
            st.session_state["taxes_version"] += 1
            st.rerun()
        if wrong:
            row.markdown(f":red[„{wrong[0]}“ не е сума. Напиши я така: 12,50]")
        elif texts:
            more = f" и още {len(texts) - 2}" if len(texts) > 2 else ""
            row.caption(f"Незапазено: {'; '.join(texts[:2])}{more}")
