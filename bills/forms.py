"""Всичко, което се въвежда на ръка: таблиците за писане, цената на постоянен разход и договорът с оператор."""
from __future__ import annotations

from collections.abc import Collection
from datetime import date

import pandas as pd
import streamlit as st

from . import contracts, ui
from . import months as mm
from .config import COMMON, MONTHS_SHORT, SERVICES
from .insights import recurring_name
from .ledger import group_recurring, monthly_amount, tariff_for
from .ui import eur, num, parse_amount

PER = {"месец": "month", "година": "year"}
LISTED = ("entrance", "other")  # постоянните разходи без собствен таб


def month_names() -> dict[str, str]:
    """„2026-12“ -> „декември 2026“, най-новият е първи.

    Месецът се избира от списък: клетките за дата зависят от езика на браузъра и приемат година 0027. Стига до 6 месеца
    напред: при писане „март“ първото съвпадение е най-близкият до днес март.
    """
    store, today = ui.store(), date.today()
    used = [*ui.get_ledger().months[:1], *(r["valid_from"] for r in store.recurring()),
            *(e["month"] for e in store.expenses())]
    choices = mm.span(min([f"{today.year - 1}-01", *used]), max([mm.add(mm.of(today), 6), *used]))
    return {m: mm.label(m, full=True) for m in reversed(choices)}


LOOKALIKES = str.maketrans("АВЕКМНОРСТХ", "ABEKMHOPCTX")  # „А1“ на кирилица е същият оператор


def _operator(known: list[dict], value: str, key: str) -> str | None:
    """Операторите от списъка и вече въвежданите; нов се пише направо в полето."""
    options = list(dict.fromkeys([*contracts.OPERATORS, *(c["operator"] for c in known)]))
    typed = st.selectbox("Оператор", options, index=options.index(value) if value else None, accept_new_options=True,
                         placeholder="Избери или напиши", key=key)
    name = match_operator(typed, options) if typed else None
    if name != typed:
        st.caption(f"Ще се запише като {name}.")
    return name


def match_operator(typed: str, options: list[str]) -> str:
    """„yet“ + Enter е Yettel, а не нов оператор „yet“."""
    def plain(text: str) -> str:
        return text.strip().upper().translate(LOOKALIKES)
    found = [o for o in options if plain(o).startswith(plain(typed))]
    return found[0] if len(found) == 1 else typed.strip()


def _date(where, label: str, value: date | None, key: str) -> date | None:
    """Приема и писане „14.03.2027“, и избор от календара."""
    st.session_state.setdefault(key, value)
    return where.date_input(label, value=None, format="DD.MM.YYYY", min_value=date(2015, 1, 1),
                            max_value=date(date.today().year + 10, 12, 31), key=key)


# ---------- таблици за писане ----------

def _shown(value, empty: str = "празно") -> str:
    if value is None or pd.isna(value):
        return empty
    return num(value) if isinstance(value, float) else str(value)


def _pending(before: pd.DataFrame, after: pd.DataFrame, cleared: str) -> str:
    """Какво точно ще се запише: „Телефон, дек: 10,00 → 15,30“. Сгрешена цифра се вижда преди „Запази“."""
    if len(after) > len(before):
        return f"Незапазено: {ui.count(len(after) - len(before), 'нов ред', 'нови реда')}"
    if len(after) < len(before):
        return f"Незапазено: {ui.count(len(before) - len(after), 'изтрит ред', 'изтрити реда')}"
    changes = []
    for (_, was), (_, now) in zip(before.iterrows(), after.iterrows()):
        for column in before.columns:
            old, new = was[column], now[column]
            if old != new and not (pd.isna(old) and pd.isna(new)):
                changes.append(f"{_shown(was.iloc[0])}, {column}: {_shown(old)} → {_shown(new, cleared)}")
    more = f" и още {len(changes) - 3}" if len(changes) > 3 else ""
    return f"Незапазено: {'; '.join(changes[:3])}{more}"


AMOUNT = r"\s*\d[\d\s]*([.,]\d{0,2})?\s*€?\s*"


def money(width: int | None = None, negative: bool = False, **kwargs):
    """Колона с пари за editor().

    Текст, а не число: клетката за числа на Streamlit приема само десетичния знак на браузъра. С браузър на английски
    „18,40“ се отхвърля, без да се каже нищо.
    """
    return st.column_config.TextColumn(width=width, alignment="right", **kwargs,
                                       validate=f"^{'[-−]?' if negative else ''}{AMOUNT}$")


def as_text(frame: pd.DataFrame) -> pd.DataFrame:
    """Числовите колони -> „1 234,50“, празното остава празно."""
    out = frame.copy()
    for column in frame.select_dtypes("number"):
        out[column] = pd.Series([None if pd.isna(v) else num(v) for v in frame[column]], frame.index, dtype=object)
    return out


def as_numbers(edited: pd.DataFrame, like: pd.DataFrame) -> pd.DataFrame:
    """Обратно в числа: „18,40“, „18.40“ и „1 234,50 €“ на всеки език."""
    def number(text) -> float | None:
        if text is None or pd.isna(text):
            return None
        amount = parse_amount(str(text).strip().lstrip("-−"))
        return -amount if amount and str(text).strip()[0] in "-−" else amount

    out = edited.copy()
    for column in like.select_dtypes("number"):
        out[column] = pd.Series([number(v) for v in edited[column]], edited.index, dtype=float)
    return out


def editor(frame: pd.DataFrame, name: str, columns: dict, save, cleared: str = "празно", total: str = "", **kwargs) -> None:
    """Таблица с бутони „Запази“ и „Откажи“. Нищо не се пише в базата, преди да е натиснат „Запази“.

    Числовите колони се показват през money(). cleared: какво означава изтрита клетка. total: сборът под таблицата.
    """
    version = st.session_state.setdefault(f"{name}_version", 0)
    text = as_text(frame)
    before = as_numbers(text, frame).reset_index(drop=True)
    edited = as_numbers(st.data_editor(text, key=f"{name}_{version}", hide_index=True, column_config=columns, placeholder="",
                                       **kwargs), frame).reset_index(drop=True)
    changed = not edited.equals(before)
    row = st.container(horizontal=True, vertical_alignment="center")
    if row.button("Запази", key=f"{name}_save", type="primary", disabled=not changed):
        save(edited)
        st.session_state[f"{name}_version"] += 1
        st.toast("Запазено")
        st.rerun()
    if changed and row.button("Откажи", key=f"{name}_cancel", type="tertiary"):
        st.session_state[f"{name}_version"] += 1
        st.rerun()
    if changed:
        row.caption(_pending(before, edited, cleared))
    elif total:
        row.html(f"<div class='b-r b-strong'>{total}</div>", width="stretch")


def cell(value) -> float | None:
    return None if value is None or pd.isna(value) else round(float(value), 2)


# ---------- цена ----------

def change_price(service: str | None = None, prop: str | None = None) -> None:
    """Прозорец за нова или поправена цена. Без услуга: добавя нов разход."""
    names = ui.store().properties()
    title = "Нов постоянен разход" if service is None else ui.pair_name(prop, service, names)
    st.dialog(title)(_price_form)(service, prop)


def _price_form(service: str | None, prop: str | None) -> None:
    store, this_month, choices = ui.store(), mm.of(date.today()), month_names()
    names = store.properties()
    if service is None:
        left, right = st.columns(2)
        service = left.selectbox("Разход", LISTED, format_func=SERVICES.get, index=None, placeholder="Избери")
        prop = right.selectbox("За", list(names), format_func=names.get, index=None, placeholder="Избери")
        if service is None or prop is None:
            return
    known = tariffs(service, prop)
    price = _price_fields(known, f"{service}_{prop}")
    since = st.selectbox("Цената важи от", list(choices), format_func=choices.get, key=f"since_{service}_{prop}",
                         index=list(choices).index(this_month))
    backfill = _backfill(known, f"{service}_{prop}")
    if price["amount"] is None:
        st.caption("Напиши сумата, например 12,50.")
    else:
        st.markdown(_told(price))
        if changed := _is_new(known, price, since):
            st.caption(changed)
    if st.button("Запази", type="primary", disabled=price["amount"] is None, key=f"set_{service}_{prop}"):
        if _is_new(known, price, since):
            store.set_tariff(service, prop, price["amount"], price["per"], since, None, backfill)
        st.toast(f"Запазено: {ui.pair_name(prop, service, names)}")
        st.rerun()
    if known:
        st.markdown("**Въведени цени**")
        _history(known)


def tariffs(service: str, prop: str) -> list[dict]:
    """Въведените цени, най-старата е първа."""
    mine = [r for r in ui.store().recurring() if (r["service"], r["property"]) == (service, prop)]
    return sorted(mine, key=lambda r: r["valid_from"])


def _price_fields(known: list[dict], key: str) -> dict:
    """Сума и за колко време е тя."""
    now = tariff_for(known, mm.of(date.today()))[0] if known else {"amount": None, "per": "month", "speed_mbps": None}
    left, right = st.columns([1.2, 1], vertical_alignment="bottom")
    amount = parse_amount(left.text_input("Сума, €", value="" if now["amount"] is None else num(now["amount"]),
                                          key=f"price_{key}"))
    per = right.segmented_control("За колко време е сумата", list(PER), required=True, key=f"per_{key}",
                                  default=next(name for name, value in PER.items() if value == now["per"]),
                                  label_visibility="collapsed")
    return {"amount": amount, "per": PER[per], "speed_mbps": now["speed_mbps"]}


def _backfill(known: list[dict], key: str) -> bool:
    return not known and st.checkbox("Плащах толкова и преди това", key=f"backfill_{key}",
                                     help="Попълва и по-старите месеци, за които няма друга сума")


def _told(price: dict) -> str:
    monthly = monthly_amount(price)
    if not price["amount"]:
        return "0 спира разхода от този месец нататък."
    return f"**{eur(monthly)}** на месец, **{eur(12 * monthly)}** на година"


def _is_new(known: list[dict], price: dict, since: str) -> str:
    """Какво ще стане с досегашната цена. Празно: сумата и скоростта са същите, няма какво да се запише."""
    in_force, early = tariff_for(known, since) if known else (price, True)
    if not early and all(price[k] == in_force[k] for k in price):
        return ""
    when = mm.label(since, full=True)
    if any(r["valid_from"] == since for r in known):
        return f"Поправя цената, въведена от {when}. Ако е нова, избери откога важи."
    if earlier := [r for r in known if r["valid_from"] < since]:
        return (f"До {mm.label(mm.add(since, -1), full=True)} остава досегашната цена, "
                f"{eur(monthly_amount(earlier[-1]))} на месец.")
    return f"Важи от {when}."


def _history(known: list[dict]) -> None:
    with st.container(gap=None):
        for r in reversed(known):
            row = ui.line(f"tariff_{r['id']}")
            speed_text = f", {r['speed_mbps']:g} Mbps" if r["speed_mbps"] else ""
            row.html(f"от {mm.label(r['valid_from'], full=True)}{speed_text}", width="stretch")
            row.html(f"<div class='b-r'>{eur(r['amount'])} на {'година' if r['per'] == 'year' else 'месец'}</div>",
                     width="content")
            if row.button("", key=f"drop_{r['id']}", icon=":material/delete:", type="tertiary", help="Изтрий цената"):
                ui.store().delete_tariff(r["id"])
                st.rerun()


# ---------- интернет ----------

def internet(prop: str) -> None:
    """Всичко за интернета на един апартамент, направо в страницата. Нищо не се пише преди „Запази“."""
    store, today = ui.store(), date.today()
    this_month, choices, everyone = mm.of(today), month_names(), store.contracts()
    known, contract = tariffs("internet", prop), contracts.current(everyone, "internet", prop, today)
    now = tariff_for(known, this_month)[0] if known else {"speed_mbps": None, "valid_from": this_month}
    key = f"internet_{prop}_{st.session_state.setdefault(f'internet_{prop}', 0)}"  # нов ключ след запис

    price = _price_fields(known, key)
    left, right = st.columns([1.2, 1])
    speed = left.text_input("Скорост, Mbps", value=f"{now['speed_mbps']:g}" if now["speed_mbps"] else "", key=f"speed_{key}")
    price["speed_mbps"] = parse_amount(speed) or None
    since = right.selectbox("Цената важи от", list(choices), format_func=choices.get, key=f"since_{key}",
                            index=list(choices).index(now["valid_from"]))
    left, right = st.columns([1.2, 1])
    with left:
        operator = _operator(everyone, contract["operator"] if contract else "", f"operator_{key}")
    expires = _date(right, "Договорът изтича на", contract["expires"] if contract else None, f"expires_{key}")
    backfill = _backfill(known, key)

    new_price = _is_new(known, price, since) if price["amount"] is not None else ""
    new_contract = bool(operator) and (operator, expires) != (
        (contract["operator"], contract["expires"]) if contract else (None, None))
    if price["amount"] is not None:
        st.markdown(_told(price))
    if new_price:
        st.caption(new_price)
    if expires and not operator:
        st.caption("Избери и оператора, за да се запази крайната дата.")
    if st.button("Запази", type="primary", key=f"save_{key}", disabled=not new_price and not new_contract):
        if new_price:
            store.set_tariff("internet", prop, price["amount"], price["per"], since, price["speed_mbps"], backfill)
        if new_contract:
            store.save_contract("internet", prop, operator, contract and contract["signed"], expires,
                                contract["note"] if contract else "", contract and contract["id"])
        st.session_state[f"internet_{prop}"] += 1
        st.toast(f"Запазено: {ui.pair_name(prop, 'internet', store.properties())}")
        st.rerun()
    if len(known) > 1:
        st.markdown("**Цените през годините**")
        _history(known)


# ---------- един месец с друга сума ----------

def months_with_other_amount(services: Collection[str], name: str) -> None:
    """Постоянните разходи по месеци. В клетката се пише сума само за нея, изтритата връща редовната цена."""
    store, today = ui.store(), date.today()
    names, overrides = store.properties(), store.overrides()
    groups = {pair: rows for pair, rows in group_recurring(store.recurring()).items() if pair[1] in services}
    if not groups:
        return
    first_year = min(int(t["valid_from"][:4]) for rows in groups.values() for t in rows)
    years = list(range(min(first_year, today.year), today.year + 2))
    card = st.card("Месец с друга сума", caption="Ако за един месец си платил различно, напиши сумата в клетката. "
                   "Изтрий я и се връща редовната цена.")
    year = card.header_extras.segmented_control("Година", years, default=today.year, required=True, key=f"{name}_year",
                                                label_visibility="collapsed")
    order = list(services)
    pairs = sorted(groups, key=lambda g: (order.index(g[1]), list(names).index(g[0])))
    year_months, whole_year = mm.span(f"{year}-01", f"{year}-12"), f"Общо {year}"
    regular, rows = {}, []
    for prop, service in pairs:
        title = recurring_name(tariff_for(groups[(prop, service)], year_months[-1])[0])
        row, whole = {"Разход": title if prop == COMMON else f"{title}, {names[prop]}"}, 0.0
        for month, short in zip(year_months, MONTHS_SHORT):
            tariff, early = tariff_for(groups[(prop, service)], month)
            exact = None if early else monthly_amount(tariff)
            regular[(prop, service, month)] = base = None if early else round(exact, 2)
            row[short] = overrides.get((service, prop, month), base)
            whole += overrides.get((service, prop, month), exact) or 0.0  # 100 на година, а не 12 по 8,33
        row[whole_year] = round(whole, 2)
        rows.append(row)

    def save(edited: pd.DataFrame) -> None:
        changes = {}
        for (prop, service), (_, row) in zip(pairs, edited.iterrows()):
            for month, short in zip(year_months, MONTHS_SHORT):
                value = cell(row[short])
                changes[(service, prop, month)] = None if value == regular[(prop, service, month)] else value
        store.set_overrides(changes)

    frame = pd.DataFrame(rows)
    frame[[*MONTHS_SHORT, whole_year]] = frame[[*MONTHS_SHORT, whole_year]].astype(float)
    with card:
        editor(frame, f"months_{name}_{year}", {
            "Разход": st.column_config.TextColumn(disabled=True, pinned=True, width=222),
            **{m: money(56) for m in MONTHS_SHORT},
            whole_year: money(84, disabled=True),
        }, save, cleared="редовната цена", total=f"Общо за {year}: {eur(sum(r[whole_year] for r in rows))}")
        manual = [f"{ui.pair_name(p, s, names)} за {mm.label(m, full=True)}: {eur(v)}"
                  + (f" вместо {eur(regular[(p, s, m)])}" if regular.get((p, s, m)) is not None else "")
                  for (s, p, m), v in sorted(overrides.items(), key=lambda kv: kv[0][2])
                  if m.startswith(str(year)) and (p, s) in groups]
        if manual:
            st.caption("Въведени на ръка: " + "; ".join(manual))


# ---------- данъци ----------

def edit_tax(item: dict | None = None) -> None:
    """Без item: нов обект."""
    st.dialog("Поправи обекта" if item else "Нов обект")(_tax_form)(item)


def _tax_form(item: dict | None) -> None:
    store, year = ui.store(), date.today().year
    names, key = store.properties(), item["id"] if item else "new"
    label = st.text_input("Обект", value=item["label"] if item else "", placeholder="Апартамент, гараж или кола",
                          key=f"tax_label_{key}").strip()
    left, right = st.columns(2)
    prop = left.selectbox("За", list(names), format_func=names.get, key=f"tax_property_{key}",
                          index=list(names).index(item["property"] if item else COMMON))
    reference = right.text_input("Партида", value=item["reference"] if item else "", placeholder="по желание",
                                 key=f"tax_reference_{key}")
    amount = None if item else parse_amount(st.text_input(f"Данък за {year}, €", key=f"tax_amount_{key}"))
    row = st.container(horizontal=True)
    if row.button("Запази", type="primary", disabled=not label, key=f"tax_save_{key}"):
        saved = store.save_tax_item(label, reference, prop, item and item["id"])
        if amount is not None:
            store.set_taxes({(saved, year): amount})
        st.toast(f"Запазено: {label}")
        st.rerun()
    if item:
        with row.popover("Изтрий", icon=":material/delete:", type="tertiary"):
            st.write("Изтриват се и сумите му за всички години.")
            if st.button("Изтрий обекта", type="primary", key=f"tax_drop_{key}"):
                store.delete_tax_item(item["id"])
                st.toast(f"Изтрит: {item['label']}")
                st.rerun()


# ---------- договор ----------

def edit_contract(service: str, prop: str, contract: dict | None = None) -> None:
    """Без contract: нов договор, а досегашният остава в историята."""
    st.dialog("Поправи договора" if contract else "Нов договор")(_contract_form)(service, prop, contract)


def _contract_form(service: str, prop: str, contract: dict | None) -> None:
    store, today = ui.store(), date.today()
    everyone = store.contracts()
    now = contracts.current(everyone, service, prop, today)
    base = contract or now or {"operator": "", "note": ""}
    key = f"{service}_{prop}_{contract['id'] if contract else 'new'}"

    operator = _operator(everyone, base["operator"], f"operator_{key}")
    left, right = st.columns(2)
    # Първият договор вече е подписан някога; следващият по подразбиране е от днес
    signed = _date(left, "Подписан на", contract["signed"] if contract else today if now else None, f"signed_{key}")
    expires = _date(right, "Изтича на", contract["expires"] if contract else None, f"expires_{key}")
    if signed and not expires:
        row = st.container(horizontal=True, vertical_alignment="center", gap="small")
        row.caption("Срок от подписването:")
        for months in (12, 24):
            row.button(f"{months} месеца", key=f"term_{months}_{key}", on_click=st.session_state.update,
                       args=[{f"expires_{key}": mm.later(signed, months)}])

    tariffs = [r for r in store.recurring() if (r["service"], r["property"]) == (service, prop)]
    start = mm.of(signed or today)
    price = old = None
    if contract is None and start >= max((r["valid_from"] for r in tariffs), default=""):
        old = monthly_amount(tariff_for(tariffs, start)[0]) if tariffs else None
        price = parse_amount(st.text_input("Месечна такса, €", value="" if old is None else num(old), key=f"fee_{key}"))
    note = st.text_input("План или бележка", value=contract["note"] if contract else "", placeholder="по желание",
                         key=f"note_{key}")

    wrong = signed and expires and expires <= signed
    if wrong:
        st.error("Договорът изтича преди да е подписан. Провери датите.")
    elif expires:
        term = f"Срок {contracts.term(signed, expires)} месеца. " if signed else ""
        st.markdown(f"{term}Изтича на {ui.long_day(expires)}, **{contracts.left(expires, today)}**.")
    if price is not None and price != old:
        st.caption(f"Новата такса важи от {mm.label(start, full=True)}. По-старите месеци не се променят.")
    row = st.container(horizontal=True)
    if row.button("Запази", type="primary", disabled=not operator or bool(wrong), key=f"save_{key}"):
        store.save_contract(service, prop, operator, signed, expires, note, contract and contract["id"])
        if price is not None and price != old:
            store.set_tariff(service, prop, price, "month", start)
        st.toast(f"Запазено: договор с {operator}")
        st.rerun()
    if contract and row.button("Изтрий договора", type="tertiary", icon=":material/delete:", key=f"drop_{key}"):
        store.delete_contract(contract["id"])
        st.rerun()
