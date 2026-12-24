"""Телефон: платено по месеци и години, с кого е договорът и кога изтича."""
from datetime import date
from html import escape

import pandas as pd
import streamlit as st

from bills import charts, contracts, forms, phone, theme, ui
from bills import months as mm
from bills.config import MONTHS_SHORT
from bills.ui import eur, num, parse_amount

t = theme.tokens()
store, today = ui.store(), date.today()
this_month = mm.of(today)
recurring, overrides = store.recurring(), store.overrides()
excel = ui.excel()[0] if ui.excel_enabled() else None
agreements = contracts.history(store.contracts(), *phone.PHONE)
paid = phone.payments(recurring, overrides, excel, phone.beginning(agreements, ui.get_ledger().months[0]), today)
by_hand = {m: p.amount for m, p in paid.items() if p.source == "manual"}
contract = contracts.current(agreements, *phone.PHONE, today)
after = contracts.following(agreements, contract) if contract else None
urgent = contract is not None and contracts.is_urgent(agreements, contract, today)
usual = phone.usual(recurring, this_month)

# ---------- колко е общо и по години ----------

until_now = {m: p for m, p in paid.items() if m <= this_month}
total = sum(p.amount for p in until_now.values())


def lead() -> str:
    if not until_now:
        return "Въведи договора или сумата за някой месец."
    text = f"От {mm.label(min(until_now), full=True)} досега, средно {eur(total / len(until_now))} на месец."
    extra = sum(p.extra for p in until_now.values())
    return f"{text} Над договора: {eur(extra)}." if extra >= 0.01 else text


def by_year() -> list[tuple[str, str, str]]:
    """Последните години, най-новата е първа. По-старите са в таблицата."""
    out = []
    for year in sorted({m[:4] for m in until_now}, reverse=True)[:3]:
        mine = [p.amount for m, p in until_now.items() if m[:4] == year]
        out.append((f"За {year}", eur(sum(mine)), f"средно {eur(sum(mine) / len(mine))} на месец"))
    return out


left, right = st.columns([1, 1.25], gap="large")
with left:
    st.title("Телефон", anchor=False)
    ui.html(ui.meter(total, "общо до момента") + f'<p class="b-lead">{lead()}</p>')
    if until_now:
        ui.html(ui.stats(by_year()))

# ---------- договорът ----------


def term_bar(c: dict) -> str:
    """Колко от срока е минал: лента с двете дати под нея."""
    gone = min(max((today - c["signed"]).days / (c["expires"] - c["signed"]).days, 0), 1)
    return (f'<div class="b-term{" soon" if urgent else ""}"><div><u style="width:{gone:.1%}"></u></div>'
            f"<p><span>подписан {ui.day(c['signed'])}</span><span>край {ui.day(c['expires'])}</span></p></div>")


with right.card("Договор"):
    if contract is None:
        st.write("С кого е договорът и кога изтича? Въведи го веднъж. Таблото ще напомня два месеца преди края.")
        if st.button("Въведи договора", type="primary", icon=":material/add:"):
            forms.edit_contract(*phone.PHONE)
    else:
        ends = contract["expires"]
        term = f"за {contracts.term(contract['signed'], ends)} месеца" if contract["signed"] and ends else ""
        ui.html(ui.stats([
            ("Оператор", contract["operator"], term),
            ("Изтича", ui.day(ends), contracts.left(ends, today)) if ends else ("Изтича", "без срок", "дата: с „Поправи“"),
            ("По договор", eur(usual) if usual is not None else "няма цена", "на месец"),
        ]))
        if contract["signed"] and ends:
            ui.html(term_bar(contract))
        if contract["note"]:
            ui.html(f"<p class='b-muted' style='margin:0'>{escape(contract['note'])}</p>")
        if after:
            st.write(f"След него: **{after['operator']}** от {ui.day(after['signed'])}"
                     + (f" до {ui.day(after['expires'])}." if after["expires"] else "."))
        elif urgent and ends < today:
            st.warning("Договорът е изтекъл. Подновен или сменен се въвежда с „Нов договор“. Ако е станал безсрочен, "
                       "махни крайната дата с „Поправи“.", icon=":material/event_busy:")
        elif urgent:
            st.warning("Подновяваш го или сменяш оператора? Въведи новия с „Нов договор“, този остава в историята.",
                       icon=":material/event_busy:")
        row = st.container(horizontal=True, gap="small")
        if row.button("Нов договор", icon=":material/add:", help="Подновен или с друг оператор"):
            forms.edit_contract(*phone.PHONE)
        if row.button("Поправи", icon=":material/edit:", help="Оператор, дати, бележка"):
            forms.edit_contract(*phone.PHONE, contract)
        if row.button("Цена", icon=":material/euro:", help="Нова месечна такса от избран месец"):
            forms.change_price(*phone.PHONE)
        if ends:
            row.download_button(
                "В календара", contracts.calendar(contract, f"Изтича договорът за телефон с {contract['operator']}"),
                file_name=f"telefon-{ends.isoformat()}.ics", mime="text/calendar", icon=":material/event:",
                on_click="ignore", help="Събитие с напомняне 30 и 7 дни по-рано, за Outlook, Google или телефона")

# ---------- въвеждане ----------

first_year = int(min([this_month, *paid])[:4])
with st.card("Колко платих", caption="Въведеното остава за всеки месец, дори цената или операторът да се сменят."):
    options = list(reversed(mm.span(f"{first_year - 3}-01", this_month)))
    saved = st.session_state.setdefault("phone_saved", 0)  # нов ключ след запис: полетата минават на следващия месец
    row = st.container(horizontal=True, vertical_alignment="bottom")
    month = row.selectbox("Месец", options, index=options.index(phone.awaited(overrides, today) or this_month),
                          format_func=lambda m: mm.label(m, full=True), width=200, key=f"phone_month_{saved}")
    now = paid.get(month)
    text = row.text_input("Платено, €", value=num(now.amount) if now else "", width=130, key=f"phone_paid_{month}_{saved}")
    amount = parse_amount(text)
    if row.button("Запази", type="primary", disabled=amount is None, key="phone_save"):
        store.set_overrides({(*phone.PHONE, month): amount})
        st.session_state["phone_saved"] += 1
        st.toast(f"Записано: {mm.label(month, full=True)}, {eur(amount)}")
        st.rerun()
    name = mm.label(month, full=True).capitalize()
    if month in by_hand:
        note = f"{name} е въведен: {eur(by_hand[month])}. Новата сума го сменя."
    elif now and now.source == "excel":
        note = f"{name} е от стария Excel."
    else:
        note = f"{name} още не е въведен" + (f", засега се смята по договора: {eur(now.amount)}." if now else ".")
    st.caption(note + (" Сума в лева се пише „22 лв“ и се обръща сама." if month < "2026-01" else ""))

    years = [str(y) for y in range(today.year, first_year - 1, -1)]
    whole = "Общо"
    rows = []
    for year in years:
        cells = [paid.get(m) for m in mm.span(f"{year}-01", f"{year}-12")]
        rows.append([year, *(None if p is None else round(p.amount, 2) for p in cells),
                     round(sum(p.amount for p in cells if p), 2)])
    frame = pd.DataFrame(rows, columns=["Година", *MONTHS_SHORT, whole]).astype({c: float for c in (*MONTHS_SHORT, whole)})

    def save_years(edited: pd.DataFrame) -> None:
        """Пише само пипнатите клетки: останалите продължават да следват договора или стария Excel."""
        changes = {}
        for year, (_, before), (_, after) in zip(years, frame.iterrows(), edited.iterrows()):
            for i, short in enumerate(MONTHS_SHORT, 1):
                if forms.cell(before[short]) != (value := forms.cell(after[short])):
                    changes[(*phone.PHONE, f"{year}-{i:02d}")] = value
        store.set_overrides(changes)

    forms.editor(frame, "phone_years", {
        "Година": st.column_config.TextColumn(disabled=True, pinned=True, width=70),
        **{m: forms.money(64) for m in MONTHS_SHORT},
        whole: forms.money(84, disabled=True),
    }, save_years, cleared="по договора", total=f"Общо до момента {eur(total)}")
    source = "от стария Excel и по договора" if any(p.source == "excel" for p in paid.values()) else "по договора"
    told = f"Въведени: {mm.ranges(list(by_hand))}. Останалите са {source}." if by_hand else (
        f"Още няма въведен месец, сумите са {source}.")
    st.caption(f"{told} Всяка клетка може да се поправи, а изтритата пак се смята сама.")

    if old := {m: a for m, a in phone.from_excel(excel).items() if m not in by_hand}:
        row = st.container(horizontal=True, vertical_alignment="center")
        row.caption(f"В стария Excel има платено за {ui.count(len(old), 'месец', 'месеца')}, "
                    f"{mm.label(min(old), full=True)} – {mm.label(max(old), full=True)}, общо {eur(sum(old.values()))}.")
        if row.button("Запиши ги тук", icon=":material/save:", help="Остават и ако Excel файловете бъдат изтрити"):
            store.set_overrides({(*phone.PHONE, m): a for m, a in old.items()})
            st.toast(f"Записани: {ui.count(len(old), 'месец', 'месеца')} от Excel")
            st.rerun()

# ---------- как се е движило ----------

known = [m for m, p in paid.items() if p.source != "assumed"]
if known:  # преди договора и първата въведена сума е само предположение
    shown = {m: p for m, p in paid.items() if m >= min(min(known), mm.add(this_month, -11))}
    starts = {mm.of(c["signed"]): c["operator"] for c in agreements if c["signed"]}
    table = pd.DataFrame({"Платено, €": {m: p.amount for m, p in shown.items()},
                          "По договор, €": {m: p.price for m, p in shown.items()},
                          "Над договора, €": {m: p.extra for m, p in shown.items()}}, dtype=float)
    table.index = pd.Index([mm.label(m) for m in shown], name="Месец")
    ui.chart_card("Телефонът по месеци", charts.payments(t, shown, {m: o for m, o in starts.items() if m in shown}),
                  table, "phone", alt="Платено за телефон по месеци")

# ---------- всички договори ----------

if len(agreements) > 1:
    with st.card("Всички договори"), st.container(gap=None):
        for c in reversed(agreements):
            row = ui.line(f"contract_{c['id']}")
            dates = f"{ui.day(c['signed']) if c['signed'] else '?'} – {ui.day(c['expires']) if c['expires'] else 'без срок'}"
            state = "сегашният" if c == contract else "предстои" if c["signed"] and c["signed"] > today else ""
            row.html(f"<b>{escape(c['operator'])}</b> <span class='b-muted'>{state}</span><br>"
                     f"<small class='b-muted'>{escape(c['note'])}</small>", width="stretch")
            row.html(f"<div class='b-r'>{dates}</div>", width="content")
            if row.button("", key=f"contract_edit_{c['id']}", icon=":material/edit:", type="tertiary", help="Поправи"):
                forms.edit_contract(*phone.PHONE, c)
