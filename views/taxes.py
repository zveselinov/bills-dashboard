"""Данъци: сумите по обекти и години, а под тях всичко записано, обобщено по години."""
from datetime import date
from html import escape

import streamlit as st

from bills import forms, theme, ui
from bills.config import COMMON
from bills.ledger import tax_amount, tax_years
from bills.ui import eur, num, parse_amount, signed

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
SHOWN = 3 if phone else 5  # толкова години се виждат наведнъж, до другите се стига с бутоните отдолу
version = st.session_state.setdefault("taxes_version", 0)  # нов ключ след запис: полетата показват записаното
older = st.session_state.setdefault("taxes_older", 0)


def field(item: dict, year: int) -> str:
    return f"tax_{item['id']}_{year}_{version}"


def as_typed(item: dict, years: list[int]) -> dict:
    """Обектът със сумите, както са в полетата в момента, още преди „Запази“."""
    texts = {y: st.session_state[field(item, y)] for y in years if field(item, y) in st.session_state}
    amounts = item["amounts"] | {y: parse_amount(text) for y, text in texts.items()}
    return {**item, "amounts": {y: a for y, a in amounts.items() if a is not None}}


every = saved_years = tax_years(items, today.year)
while (now := tax_years([as_typed(i, every) for i in items], today.year)) != every:  # попълнена е и последната година
    every = now
first = max(saved_years[0], saved_years[-1] - SHOWN + 1) - older
last = min(every[-1], first + SHOWN - 1) if older else every[-1]
years = list(range(first, last + 1))
YEAR = 110 if not phone else 84 if len(years) <= SHOWN else 62  # ширина на полето
EDIT = 28 if phone else 36                                      # и на молива

card = st.card("Суми по обекти")
after = every[-1] + 1
card.caption(f"Пиши в полетата и натисни „Запази“. {after} се добавя сама, щом попълниш {after - 1} (0, ако няма данък), "
             f"най-късно на 1 януари {after}. Сивите суми още не са въведени и са от най-близката година.")
if card.header_extras.button("Добави обект", icon=":material/add:"):
    forms.edit_tax()


def cells(row, values: list[str], style: str = "") -> None:
    """Числата са под полетата за същата година."""
    for value in values:
        row.html(f"<div class='b-r {style}'>{value}</div>", width=YEAR)
    if not phone:  # мястото на молива; на телефон той е горе, до името
        row.html("&nbsp;", width=EDIT)


def show_year(year: int, step: int, key: str) -> None:
    """Бутон за година, която не се вижда."""
    word = "Покажи" if every[0] <= year <= every[-1] else "Добави"
    if st.button(f"{word} {year}", icon=":material/add:", type="tertiary", key=key):
        if changes or wrong:  # скрито поле би загубило написаното
            st.toast("Първо запази написаното или го откажи", icon=":material/help:")
        else:
            st.session_state["taxes_older"] += step
            st.rerun()


changes, texts, wrong = {}, [], []
sums, known = dict.fromkeys(years, 0.0), set()  # години с поне една въведена сума
with card, st.container(gap=None, key="taxes_table"):
    if items:
        head = ui.line("tax_head")
        head.html("<div class='b-muted'>€</div>", width="stretch")
        cells(head, [str(y) for y in years], "b-muted")
    for item in items:
        about = ", ".join(escape(x) for x in (item["reference"], names[item["property"]]) if x)
        row = ui.line(f"tax_{item['id']}")
        row.html(f"{escape(item['label'])}<br><small class='b-muted'>{about}</small>", width="stretch")
        fields = ui.line(f"tax_fields_{item['id']}") if phone else row  # на телефон полетата са под името
        typed = as_typed(item, years)
        for year in years:
            saved, (amount, assumed) = item["amounts"].get(year), due(typed, year)
            text = fields.text_input(f"{item['label']}, {year}", value="" if saved is None else num(saved), width=YEAR,
                                     placeholder=num(amount) if assumed else "", label_visibility="collapsed",
                                     autocomplete="off", key=field(item, year)).strip()
            if text and parse_amount(text) is None:
                wrong.append(text)
            elif (new := parse_amount(text)) != saved:
                changes[item["id"], year] = new
                texts.append(f"{item['label']} за {year}: {'празно' if saved is None else num(saved)} → "
                             f"{'празно' if new is None else num(new)}")
            sums[year] += amount or 0.0  # общото е с написаното, още преди да се запази
            known |= set() if assumed or amount is None else {year}
        if row.button("", key=f"tax_edit_{item['id']}", icon=":material/edit:", type="tertiary", width=EDIT,
                      help="Име, партида, апартамент или изтриване"):
            forms.edit_tax(item)
    if items:
        whole = ui.line("tax_total")
        whole.html(f"<div class='b-strong'>Общо</div><small class='b-muted'>{'месец' if phone else 'на месец'}</small>",
                   width="stretch")
        cells(whole, [f"<span class='{'b-strong' if y in known else 'b-muted'}'>{num(sums[y])}</span><br>"
                      f"<small class='b-muted'>{num(sums[y] / 12)}</small>" if sums[y] else "" for y in years])
        with st.container(horizontal=True):
            show_year(first - 1, 1, "taxes_year_old")
            if last < every[-1]:
                show_year(last + 1, -1, "taxes_year_new")

if items:
    with card:
        forms.save_bar("taxes", changes, texts, wrong, store.set_taxes)

# ---------- записаното, по години ----------

def recorded(year: int, among: list[dict], p: str | None = None) -> str:
    """Сборът на въведеното за годината; празно, ако няма нищо."""
    known = [i["amounts"][year] for i in among if year in i["amounts"] and p in (None, i["property"])]
    return num(sum(known)) if known else ""


def by_year(years: list[int], flats: list[str]) -> list[list[str]]:
    """Ред за всяка година: за всеки апартамент, общо, на месец и разликата за обектите, които са в двете години."""
    body = []
    for year in years:
        mine = [i for i in items if year in i["amounts"]]
        both = [i["amounts"][year] - i["amounts"][year - 1] for i in mine if year - 1 in i["amounts"]]
        change = signed(sum(both), unit="").strip() if both else ""
        some = f"{len(mine)} от {len(items)}{'' if phone else ' обекта'}" if len(mine) < len(items) else ""
        whole = f"<b>{recorded(year, mine)}</b>"
        body.append([f"<b>{year}</b><br><small class='b-muted'>{some}</small>" if some else f"<b>{year}</b>",
                     *(recorded(year, mine, p) for p in flats)] + (
            [f"{whole}<br><small class='b-muted'>{change}</small>"] if phone else
            [whole, num(sum(i["amounts"][year] for i in mine) / 12), change]))
    if len(years) > 1:
        sums = [sum(sum(i["amounts"].values()) for i in items if i["property"] == p) for p in flats]
        body.append(["Общо", *map(num, sums), num(sum(sums)), *([] if phone else ["", ""])])
    return body


if saved_ones := sorted({y for i in items for y in i["amounts"]}, reverse=True):
    flats = [p for p in names if any(i["amounts"] for i in items if i["property"] == p)]
    with st.card("По години", caption="Записаното в базата, в евро. Разликата с предната година е само за обектите, които "
                 "са въведени и в двете."):
        ui.html(ui.table(["", *(names[p] for p in flats), "Общо", *([] if phone else ["На месец", "Разлика"])],
                         by_year(saved_ones, flats), total=len(saved_ones) > 1, tight=True))
