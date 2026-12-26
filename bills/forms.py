"""Всичко, което се въвежда на ръка: платеното по месеци, цените, апартаментите, договорите и таблиците за писане."""
from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from datetime import date, timedelta
from html import escape

import pandas as pd
import streamlit as st

from . import addresses, contracts, payments, theme, ui
from . import months as mm
from .config import COMMON, MONTHS_SHORT, PROVIDERS, SERVICES
from .ledger import monthly_amount, tariff_for
from .payments import Subscription
from .ui import eur, num, parse_amount

PER = {"месец": "month", "година": "year"}
UNSEEN = 1.5  # секунди: толкова трябва, за да се прочете въпрос, преди отговорът да се брои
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


def save_bar(name: str, changes: Mapping, told: list[str], wrong: list[str], save: Callable[[Mapping], None],
             total: str = "", question: str = "") -> None:
    """„Запази“, „Откажи“ и какво точно ще се запише. Нищо не отива в базата, преди да е натиснат „Запази“.

    Бутонът е винаги активен. Клик в него направо от полето първо предава написаното, а неактивен бутон губи клика и
    трябва да се натисне втори път. total: сборът, когато няма какво да се записва. question: какво да се види преди
    записа, ако се е появило току-що.
    """
    row = st.container(horizontal=True, vertical_alignment="center", key=f"save_bar_{name}")
    pressed = row.button("Запази", type="primary", key=f"{name}_save")
    if pressed and question:
        st.toast(question, icon=":material/help:")
    elif pressed and changes and not wrong:
        store_and_refresh(name, changes, save)
    if (changes or wrong) and row.button("Откажи", type="tertiary", key=f"{name}_cancel"):
        st.session_state[f"{name}_version"] += 1
        st.rerun()
    if wrong:
        row.markdown(f":red[„{wrong[0]}“ не е сума. Напиши я така: 12,50]")
    elif told:
        more = f" и още {len(told) - 2}" if len(told) > 2 else ""
        row.caption(f"Незапазено: {'; '.join(told[:2])}{more}")
    else:
        if pressed:
            st.toast("Няма нищо ново за записване")
        if total:
            row.html(f"<div class='b-r'>{total}</div>", width="stretch")


def store_and_refresh(name: str, changes: Mapping, save: Callable[[Mapping], None], done: str = "Запазено") -> None:
    save(changes)
    st.session_state[f"{name}_version"] += 1  # нов ключ: полетата показват записаното
    st.toast(done)
    st.rerun()


# ---------- колко платих, месец по месец ----------

def month_key(service: str, prop: str, month: str, version: int = 0, entered: bool = False) -> str:
    """Ключът на полето. По „now“ и „soon“ CSS-ът различава този месец и бъдещите, които още не са въведени."""
    now = mm.of(date.today())
    when = "now" if month == now else "soon" if month > now and not entered else "past"
    return f"pay_{when}_{service}_{prop}_{month}_{version}"


def paid_by_month(name: str, pairs: list[Subscription], confirmed: dict[tuple[str, str, str], float] | None = None) -> None:
    """„Колко платих“: по едно поле за всеки месец, от първата година до края на последния договор.

    Нов договор сам добавя редове до края си. Сивата сума още не е въведена: до днес се смята за платена по договора, а
    за бъдещ месец е само колко се очаква. Написаното е платено, и когато е предварително.
    confirmed: суми за записване без друго питане.
    """
    store, now, small = ui.store(), mm.of(date.today()), ui.is_phone()
    names, overrides, agreements = store.properties(), store.overrides(), store.contracts()
    version = st.session_state.setdefault(f"{name}_version", 0)
    older = st.session_state.setdefault(f"{name}_older", 0)
    known = {pair: ui.payments_of(*pair) for pair in pairs}
    since = {pair: int(min([now, *months])[:4]) for pair, months in known.items()}
    first = min(since.values()) - older
    changes, told, wrong = {}, [], []

    with st.container(gap=None, key=f"payments_{name}"):
        if not small:
            head = st.container(horizontal=True, key=f"payrow_{name}_head")
            for text in ("", *MONTHS_SHORT, "Общо"):
                head.html(f"<div class='b-r b-muted'>{text}</div>")
        for service, prop in pairs:
            if len(pairs) > 1:
                color = theme.property_color(theme.tokens(), prop, [p for p in names if p != COMMON])
                ui.html(f"<div class='b-flat'><span class='b-key' style='background:{color}'></span>"
                        f"{escape(_pair_title(service, prop, pairs, names))}</div>")
            saved = payments.entered(overrides, service, prop)
            by_contract = {m: p.amount for m, p in ui.payments_of(service, prop, {}).items()}
            end = contracts.runs_until(agreements, service, prop)
            closing = int(contracts.last_bill(end)[:4]) if end else None  # краят може да е в първите дни на следващата
            last = max([payments.last_month(agreements, service, prop, date.today()), *known[service, prop]])
            for year in range(int(last[:4]), (first if older else since[service, prop]) - 1, -1):
                row = st.container(horizontal=True, key=f"{'paysmall' if small else 'payrow'}_{service}_{prop}_{year}")
                until = f"до {end:%d.%m}{'' if end.year == year else f'.{end:%y}'}" if year == closing else ""
                row.html(f"<div class='{'b-strong' if str(year) == now[:4] else ''}'>{year}</div>"
                         + (f"<small class='b-muted'>{until}</small>" if until else ""))
                done = ahead = None
                for month, short in zip(mm.span(f"{year}-01", f"{year}-12"), MONTHS_SHORT):
                    if month > last:
                        break
                    was = saved.get(month)
                    full = f"{_pair_title(service, prop, pairs, names)}, {mm.label(month, full=True)}"
                    text = row.text_input(
                        short if small else full, value="" if was is None else num(was),
                        placeholder=num(by_contract[month]) if month in by_contract else "",
                        label_visibility="visible" if small else "collapsed", autocomplete="off",
                        key=month_key(service, prop, month, version, was is not None)).strip()
                    typed = parse_amount(text)
                    if text and typed is None:
                        wrong.append(text)
                        typed = was
                    elif typed != was:
                        changes[(service, prop, month)] = typed
                        told.append(f"{full}: {'празно' if was is None else num(was)} → "
                                    f"{'по договора' if typed is None else num(typed)}")
                    amount = by_contract.get(month) if typed is None else typed
                    if amount is not None and (typed is not None or month <= now):
                        done = (done or 0.0) + amount
                    elif amount is not None:
                        ahead = (ahead or 0.0) + amount
                row.html(_year_total(done, ahead))
        if st.button(f"Добави {first - 1}", icon=":material/add:", type="tertiary", key=f"{name}_add_year",
                     help="Още една по-стара година, за да се впише платеното тогава"):
            st.session_state[f"{name}_older"] += 1
            st.rerun()

    if confirmed and not wrong:
        store_and_refresh(name, {**changes, **confirmed}, store.set_overrides,
                          f"Записано: {eur(sum(confirmed.values()))}")
    at_once = next(((where, typed, count) for where, typed in changes.items()
                    if typed and (count := payments.months_at_once(typed, _tariff_in(*where)))), None)
    asked = st.session_state.get(f"{name}_asked")
    if at_once != (asked and asked[0]):
        asked = st.session_state[f"{name}_asked"] = at_once and (at_once, time.monotonic())
    if at_once:
        _offer_split(name, *at_once, changes)
    # Клик в „Запази“ направо от полето: въпросът се е появил заедно с клика и още не е видян
    unseen = at_once and time.monotonic() - asked[1] < UNSEEN
    # Общият сбор е само за телефона: при интернета и таксите годишните суми вдясно стигат
    total = _paid_total(payments.PHONE, payments.with_changes(overrides, changes)) if pairs == [payments.PHONE] else ""
    save_bar(name, changes, told, wrong, store.set_overrides, total,
             question="Виж дали сумата е само за един месец" if unseen else "")


def _tariff_in(service: str, prop: str, month: str) -> dict | None:
    tariffs = payments.tariffs_of(ui.store().recurring(), service, prop)
    return tariff_for(tariffs, month)[0] if tariffs else None


def _pair_title(service: str, prop: str, pairs: list[Subscription], names: dict[str, str]) -> str:
    """„Люлин“, а когато в таблицата има повече от една услуга: „Входна такса, Люлин“."""
    if prop == COMMON:
        return SERVICES[service]
    return names[prop] if len({s for s, _ in pairs}) == 1 and len(pairs) > 1 else f"{SERVICES[service]}, {names[prop]}"


def _year_total(done: float | None, ahead: float | None) -> str:
    """Платеното за годината; какво още предстои е отделно, за да е сборът на редовете колкото „общо до момента“."""
    more = f"<small class='b-muted'>още {num(ahead)}</small>" if ahead else ""
    paid = f"<b>{num(done)}</b>" if done is not None else ""
    return f"<div class='b-r'>{paid}{'<br>' if paid and more else ''}{more}</div>"


def _paid_total(pair: Subscription, overrides: Mapping) -> str:
    """„Общо до момента 240,00 €, още 40,00 € до края на договора“"""
    every = ui.payments_of(*pair, overrides).values()
    done, ahead = sum(p.amount for p in every if p.paid), sum(p.amount for p in every if not p.paid)
    rest = ""
    if ahead and contracts.runs_until(ui.store().contracts(), *pair):
        rest = f", <span class='b-muted'>още {eur(ahead)} до края на договора</span>"
    return f"<b>Общо до момента {eur(done)}</b>{rest}"


def _offer_split(name: str, where: tuple[str, str, str], amount: float, usual: int, changes: Mapping) -> None:
    """Платено наведнъж за няколко месеца: разделя се между тях, иначе се брои и тук, и по договора за всеки от тях."""
    service, prop, month = where
    with st.container(border=True, key=f"{name}_split"):
        st.markdown(f"**{eur(amount)} за {mm.label(month, full=True)}** са повече от една месечна сума. За колко месеца си "
                    "платил наведнъж?")
        row = st.container(horizontal=True, vertical_alignment="center")
        count = row.segmented_control("Месеци", payments.AT_ONCE, default=usual, required=True, label_visibility="collapsed",
                                      key=f"{name}_split_{month}_{amount}")
        parts = payments.split(amount, month, count)
        if row.button(f"Раздели на {count} месеца", icon=":material/splitscreen:", key=f"{name}_split_go"):
            spread = {(service, prop, m): part for m, part in parts.items()}
            store_and_refresh(name, {**changes, **spread}, ui.store().set_overrides,
                              f"Записано: {eur(amount)} за {mm.ranges(list(parts))}")
        row.caption(f"По {eur(parts[month])} за {mm.ranges(list(parts))}. Ако е само за този месец, натисни „Запази“.")


# ---------- таблици за писане ----------

def _shown(value) -> str:
    if value is None or pd.isna(value):
        return "празно"
    return num(value) if isinstance(value, float) else str(value)


def _pending(before: pd.DataFrame, after: pd.DataFrame) -> str:
    """Какво точно ще се запише: „март 2026, Сума: 10,00 → 15,30“. Сгрешена цифра се вижда преди „Запази“."""
    if len(after) > len(before):
        return f"Незапазено: {ui.count(len(after) - len(before), 'нов ред', 'нови реда')}"
    if len(after) < len(before):
        return f"Незапазено: {ui.count(len(before) - len(after), 'изтрит ред', 'изтрити реда')}"
    changes = []
    for (_, was), (_, now) in zip(before.iterrows(), after.iterrows()):
        for column in before.columns:
            old, new = was[column], now[column]
            if old != new and not (pd.isna(old) and pd.isna(new)):
                changes.append(f"{_shown(was.iloc[0])}, {column}: {_shown(old)} → {_shown(new)}")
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


def editor(frame: pd.DataFrame, name: str, columns: dict, save, **kwargs) -> None:
    """Таблица с бутони „Запази“ и „Откажи“. Нищо не се пише в базата, преди да е натиснат „Запази“.

    Числовите колони се показват през money().
    """
    version = st.session_state.setdefault(f"{name}_version", 0)
    text = as_text(frame)
    before = as_numbers(text, frame).reset_index(drop=True)
    edited = as_numbers(st.data_editor(text, key=f"{name}_{version}", hide_index=True, column_config=columns, placeholder="",
                                       **kwargs), frame).reset_index(drop=True)
    changed = not edited.equals(before)
    row = st.container(horizontal=True, vertical_alignment="center", key=f"save_bar_{name}")
    if row.button("Запази", key=f"{name}_save", type="primary") and changed:
        save(edited)
        st.session_state[f"{name}_version"] += 1
        st.toast("Запазено")
        st.rerun()
    if changed and row.button("Откажи", key=f"{name}_cancel", type="tertiary"):
        st.session_state[f"{name}_version"] += 1
        st.rerun()
    if changed:
        row.caption(_pending(before, edited))


def cell(value) -> float | None:
    return None if value is None or pd.isna(value) else round(float(value), 2)


# ---------- цена ----------

def change_price(service: str | None = None, prop: str | None = None) -> None:
    """Прозорец за нова или поправена цена. Без услуга: добавя нов разход."""
    names = ui.store().properties()
    title = "Нов постоянен разход" if service is None else ui.pair_name(prop, service, names)
    ui.window(title, _price_form, service, prop)


def _price_form(service: str | None, prop: str | None) -> None:
    store, this_month, choices = ui.store(), mm.of(date.today()), month_names()
    names = store.properties()
    if service is None:
        left, right = st.columns(2)
        service = left.selectbox("Разход", LISTED, format_func=SERVICES.get, index=None, placeholder="Избери")
        prop = right.selectbox("За", list(names), format_func=names.get, index=None, placeholder="Избери")
        if service is None or prop is None:
            return
    known = payments.tariffs_of(store.recurring(), service, prop)
    price, wrong = _price_fields(service, known, f"{service}_{prop}", this_month)
    since = st.selectbox("Цената важи от", list(choices), format_func=choices.get, key=f"since_{service}_{prop}",
                         index=list(choices).index(this_month))
    backfill = _backfill(known, f"{service}_{prop}")
    if price["amount"] is not None:
        st.markdown(_told(price))
        if changed := _is_new(known, price, since):
            st.caption(changed)
    if st.button("Запази", type="primary", key=f"set_{service}_{prop}"):
        if price["amount"] is None:
            st.error(f"„{wrong}“ не е сума. Напиши я така: 12,50" if wrong else "Напиши сумата, например 12,50.")
        else:
            if _is_new(known, price, since):
                store.set_tariff(service, prop, price["amount"], price["per"], since, price["speed_mbps"], backfill)
            st.toast(f"Запазено: {ui.pair_name(prop, service, names)}")
            st.rerun()
    if known:
        st.markdown("**Въведени цени**")
        _history(known)


def _price_fields(service: str, known: list[dict], key: str, month: str) -> tuple[dict, str]:
    """(сума и за колко време е тя, а за интернета и скоростта; написаното, ако не е сума). Попълнени са за месеца."""
    now = tariff_for(known, month)[0] if known else {
        "amount": None, "per": "year" if service == "internet" else "month", "speed_mbps": None}
    left, right = st.columns([1.2, 1], vertical_alignment="bottom")
    text = left.text_input("Сума, €", value="" if now["amount"] is None else num(now["amount"]), autocomplete="off",
                           key=f"price_{key}").strip()
    amount = parse_amount(text)
    per = right.segmented_control("За колко време е сумата", list(PER), required=True, key=f"per_{key}",
                                  default=next(name for name, value in PER.items() if value == now["per"]),
                                  label_visibility="collapsed")
    speed = now["speed_mbps"]
    if service == "internet":
        speed = parse_amount(st.text_input("Скорост, Mbps", value=f"{speed:g}" if speed else "", key=f"speed_{key}")) or None
    return {"amount": amount, "per": PER[per], "speed_mbps": speed}, text if amount is None else ""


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
                st.toast(f"Изтрита: цената от {mm.label(r['valid_from'], full=True)}")
                st.rerun()


# ---------- данъци ----------

def edit_tax(item: dict | None = None) -> None:
    """Без item: нов обект."""
    ui.window("Поправи обекта" if item else "Нов обект", _tax_form, item)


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
    pressed = row.button("Запази", type="primary", key=f"tax_save_{key}")
    if pressed and not label:
        st.error("Напиши за какво е данъкът.")
    elif pressed:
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


# ---------- апартамент ----------

NEW_FLAT = "Нов апартамент"
MARKUP = "<>[]*`$\\"  # в надписите значат друго: получер текст, връзка, формула
LONGEST = 40         # знака в името; толкова се побират над графиките


def _flat_name(typed: str, key: str | None = None) -> tuple[str, str]:
    """(името, какво не е наред с него). key: апартаментът, който се преименува."""
    name = " ".join(typed.split())
    if not name:
        return "", "Напиши името, например „Младост“."
    if odd := [c for c in MARKUP if c in name]:
        return name, f"Името е без {' '.join(odd)}"
    if ui.store().named(name) not in (None, key) or name.casefold() in (ui.EVERYONE.casefold(), NEW_FLAT.casefold()):
        return name, f"Името „{name}“ е заето. Напиши друго."
    return name, ""


def choose_flat(accounts: list[dict]) -> None:
    """За кой апартамент са фактурите от тези партиди: за познат или за нов, чието име се пише тук."""
    ui.window("Нов адрес" if accounts[0]["property"] is None else "Към друг апартамент", _flat_form, accounts)


def _flat_form(accounts: list[dict]) -> None:
    store, t = ui.store(), theme.tokens()
    names, now = store.properties(), accounts[0]["property"]
    flats = {name: k for k, name in names.items() if k != COMMON}
    key, bills = f"{accounts[0]['provider']}_{accounts[0]['account']}", 0
    with st.container(gap=None):
        for a in accounts:
            mine = [d for d in ui.documents() if (d["provider"], d["account"]) == (a["provider"], a["account"])]
            service, provider = PROVIDERS[a["provider"]]
            ui.line(f"place_{a['provider']}_{a['account']}").html(
                f"{ui.key(t, service)}{escape(a['address'] or 'без адрес')}<br><small class='b-muted'>{provider}, партида "
                f"{escape(a['account'])}, {ui.count(len(mine), 'фактура', 'фактури').replace(' ', ui.NBSP)}, "
                f"{eur(sum(d['total_eur'] for d in mine))}</small>")
            bills += len(mine)
    choice = st.segmented_control(
        "За кой апартамент е?", [NEW_FLAT, *flats] if now is None else [*flats, NEW_FLAT],
        default=NEW_FLAT if now is None else names[now], required=True, wrap=True, key=f"flat_for_{key}")
    name, problem = choice, ""
    if choice == NEW_FLAT:
        offers = (addresses.suggest(a["address"], names.values()) for a in accounts)
        name, problem = _flat_name(st.text_input("Име на новия апартамент", value=next(filter(None, offers), "")[:LONGEST],
                                                 placeholder="например Младост", max_chars=LONGEST, key=f"flat_name_{key}"))
        st.caption("Интернетът, входната такса и данъците му се въвеждат в своите табове.")
    if st.button("Запази", type="primary", key=f"flat_save_{key}"):
        if problem:
            st.error(problem)
            return
        prop = flats.get(choice) or store.add_property(name)
        for a in accounts:
            store.assign_account(a["provider"], a["account"], prop)
        store.resolve_accounts()  # и другите доставчици за същия адрес
        st.session_state["ask_flat"] = bool(ui.unknown_addresses())  # има ли и друг непознат, следва въпросът за него
        st.toast(f"{f'Добавен е {name}' if choice == NEW_FLAT else f'Запазено за {name}'}: "
                 f"{ui.count(bills, 'фактура', 'фактури')}")
        st.rerun()


def edit_flat(key: str | None = None) -> None:
    """Без key: нов апартамент, още преди първата му фактура."""
    ui.window("Име на апартамента" if key else NEW_FLAT, _flat_name_form, key)


def _flat_name_form(key: str | None) -> None:
    store = ui.store()
    was = store.properties()[key] if key else ""
    typed = st.text_input("Име", value=was, placeholder="например Младост", max_chars=LONGEST,
                          key=f"flat_rename_{key or 'new'}")
    if key is None:
        st.caption("Ако е кварталът от адреса, фактурите се познават сами. Иначе апът пита при първата от тях.")
    name, problem = _flat_name(typed, key)
    row = st.container(horizontal=True)
    pressed = row.button("Запази", type="primary", key=f"flat_rename_save_{key or 'new'}")
    if key:
        used = store.is_used(key)
        if row.button("Изтрий", icon=":material/delete:", type="tertiary", key=f"flat_drop_{key}", disabled=used,
                      help="Не може, докато за него има фактура, договор, цена или данък" if used else "Маха го от списъка"):
            store.delete_property(key)
            st.toast(f"Изтрит: {was}")
            st.rerun()
    if pressed and problem:
        st.error(problem)
    elif pressed:
        store.rename_property(key, name) if key else store.add_property(name)
        st.toast(f"Запазено: {name}")
        st.rerun()


# ---------- оператор ----------

OTHER = "Друг оператор…"


def match_operator(typed: str, options: list[str]) -> str:
    """Написаното в списъка с договора. „yet“ + Enter е Yettel, а не нов оператор „yet“."""
    name = contracts.same_operator(typed, options)
    found = [o for o in options if contracts.plain(o).startswith(contracts.plain(typed))]
    return found[0] if name not in options and len(found) == 1 else name


def _operator(value: str, key: str) -> str:
    """Оператор от списъка в базата. Нов се пише тук и влиза в списъка заедно с договора."""
    known = ui.store().operators()
    typed = st.selectbox("Оператор", [*known, OTHER], index=known.index(value) if value in known else None,
                         accept_new_options=True, placeholder="Избери", key=key) or ""
    name = match_operator(typed, [*known, OTHER]) if typed else ""
    if name == OTHER:
        typed = st.text_input("Име на оператора", placeholder="както е в договора", key=f"{key}_name").strip()
        name = contracts.same_operator(typed, known)
    if name and name not in known:
        st.caption(f"{name} влиза в списъка с операторите.")
    elif name != typed:
        st.caption(f"Вече е в списъка: {name}.")
    return name


def edit_operator(name: str | None = None) -> None:
    """Без name: нов оператор."""
    ui.window("Оператор" if name else "Нов оператор", _operator_form, name)


def _operator_form(was: str | None) -> None:
    store, key = ui.store(), was or "new"
    others = [o for o in store.operators() if o != was]
    mine = [ui.contract_subject(c) for c in store.contracts() if c["operator"] == was]
    typed = st.text_input("Име", value=was or "", placeholder="както е в договора", key=f"operator_name_{key}").strip()
    name = contracts.same_operator(typed, others)
    if typed and name in others:
        st.caption(f"{name} вече е в списъка." + (" Договорите минават към него." if mine else ""))
    elif mine:
        st.caption(f"Новото име важи и за договорите с него: {', '.join(mine)}.")
    row = st.container(horizontal=True)
    if row.button("Запази", type="primary", key=f"operator_save_{key}"):
        if not typed:
            st.error("Напиши името на оператора.")
        else:
            store.save_operator(name, was)
            st.toast(f"Запазено: {name}")
            st.rerun()
    if was and row.button("Изтрий", icon=":material/delete:", type="tertiary", key=f"operator_drop_{key}",
                          disabled=bool(mine), help="Не може, докато има договор с него" if mine else "Маха го от списъка"):
        store.delete_operator(was)
        st.toast(f"Изтрит: {was}")
        st.rerun()


# ---------- договор ----------

def _date(label: str, key: str, place, on_change: Callable[[], None]) -> date | None:
    """Приема и писане „14.03.2027“, и избор от календара. Първата стойност е в session_state."""
    return place.date_input(label, value=None, format="DD.MM.YYYY", min_value=date(2015, 1, 1), key=key,
                            on_change=on_change, max_value=date(date.today().year + 10, 12, 31))


def edit_contract(service: str, prop: str, contract: dict | None = None) -> None:
    """Без contract: нов договор, а досегашният остава в историята."""
    ui.window("Поправи договора" if contract else "Нов договор", _contract_form, service, prop, contract)


TERMS = {12: "12 месеца", 24: "24 месеца", 0: "без срок"}

Dates = tuple[date | None, date | None]


def _term_of(signed: date | None, expires: date | None) -> int | None:
    """Кой от бутоните за срока отговаря на двете дати. None: друг срок, или едната дата я няма."""
    if expires is None:
        return 0
    return next((n for n in (12, 24) if signed and (
        contracts.end_after(signed, n) == expires or contracts.start_before(expires, n) == signed)), None)


def _next_start(last: dict | None, today: date) -> date | None:
    """Новият договор започва в деня след края на досегашния, а ако е изтекъл отдавна: днес. За първия не се знае."""
    if last is None:
        return None
    if last["expires"] and last["expires"] >= today - timedelta(days=contracts.REMIND_DAYS):
        return last["expires"] + timedelta(days=1)
    return today


def _contract_dates(service: str, contract: dict | None, last: dict | None, key: str) -> tuple[Dates, str]:
    """((начало, край), какво не е наред). И двете дати се пишат.

    Коя да е от тях, докато не е написана, се смята от другата и от срока. Написаната от човек никога не се мести сама.
    """
    state = st.session_state
    start, end, term, filled = (f"{name}_{key}" for name in ("signed", "expires", "term", "filled"))
    usual = 12 if service == "internet" else 24

    def fill(this: str, months: int) -> None:
        state[this] = (contracts.end_after(state[start], months) if this == end
                       else contracts.start_before(state[end], months))
        state[filled] = this  # сметната е, а не написана

    if start not in state:  # прозорецът се отваря
        state[start], state[end] = (contract["signed"], contract["expires"]) if contract else (
            _next_start(last, date.today()), None)
        state[filled], state[term] = None, _term_of(state[start], state[end])
        if contract is None:  # новият е за колкото досегашния
            state[term] = (last and _term_of(last["signed"], last["expires"])) or usual
            if state[start]:
                fill(end, state[term])

    def typed(this: str, other: str) -> None:
        if state[filled] == this:
            state[filled] = None
        if state[this] is None and state[filled] == other:  # другата е сметната от изтритата
            state[other] = state[filled] = None
        elif state[this] and (state[filled] == other or (state[other] is None and (this == end or state[term] != 0))):
            fill(other, state[term] or usual)
        if state[start] and state[end]:
            state[term] = _term_of(state[start], state[end])
        elif state[end] or state[term]:
            state[term] = None

    def chosen() -> None:
        if state[term] == 0:
            if state[filled] == start:
                state[start] = None
            state[end] = state[filled] = None
        elif state[start] and state[filled] != start:
            fill(end, state[term])
        elif state[end]:
            fill(start, state[term])

    left, right = st.columns(2)
    signed = _date("Начало на договора", start, left, lambda: typed(start, end))
    expires = _date("Край на договора", end, right, lambda: typed(end, start))
    st.segmented_control("Срок", list(TERMS), format_func=TERMS.get, required=True, key=term, on_change=chosen,
                         help="Попълва края от началото. Ако знаеш само края, смята началото от него")
    if state[filled] == start:
        st.caption("Началото е сметнато от края и срока. Ако в договора е друго, поправи го: от него зависи от кой месец "
                   "се брои.")
    if expires is None:
        return (signed, None), "" if state[term] == 0 else "Напиши края на договора или избери „без срок“."
    wrong = signed is not None and expires < signed
    return (signed, expires), "Краят е преди началото. Провери датите." if wrong else ""


def _contract_form(service: str, prop: str, contract: dict | None) -> None:
    store, today = ui.store(), date.today()
    everyone, tariffs = store.contracts(), payments.tariffs_of(store.recurring(), service, prop)
    last = next(reversed(contracts.history(everyone, service, prop)), None)
    base, key = contract or last, f"{service}_{prop}_{contract['id'] if contract else 'new'}"
    st.caption(ui.contract_subject({"service": service, "property": prop}))

    operator = _operator(base["operator"] if base else "", f"operator_{key}")
    (signed, expires), wrong_dates = _contract_dates(service, contract, last, key)

    # Преместен напред край не е поправка, а подновяване: старият договор и цената му трябва да останат
    replaced = contract
    if contract and not wrong_dates and (since := contracts.renewed_from(contract, signed, expires)):
        near = signed != contract["signed"] or (contract["expires"] - today).days <= contracts.REMIND_DAYS
        if st.checkbox(f"Подновен е: нов договор от {ui.day(since)}, а досегашният до {ui.day(contract['expires'])} остава "
                       "в историята", value=near, key=f"keep_{key}",
                       help="Без отметка само се поправят датите на този договор"):
            signed, replaced = since, None

    first = contracts.first_bill(signed or today)
    price, wrong, new_price = None, "", False
    if contract is None:
        price, wrong = _price_fields(service, tariffs, key, first)
        in_force = tariff_for(tariffs, first)[0] if tariffs else {}
        new_price = price["amount"] is not None and any(price[k] != in_force.get(k) for k in price)
    note = st.text_input("План или бележка", value=contract["note"] if contract else "", placeholder="по желание",
                         key=f"note_{key}")

    if not wrong_dates:
        draft = {"id": replaced["id"] if replaced else 1 + max((c["id"] for c in everyone), default=0),
                 "service": service, "property": prop, "signed": signed, "expires": expires}
        until = mm.label(payments.last_month([c for c in everyone if c is not replaced] + [draft], service, prop, today),
                         full=True)
        if expires:
            st.markdown(f"{f'{contracts.length(signed, expires)}, до' if signed else 'До'} **{ui.long_day(expires)}**, "
                        f"{contracts.left(expires, today)}.")
        told = [_months_told(signed and first, expires and until)]
        flat = ui.get_ledger().starts.get(prop, "") if signed and prop != COMMON else ""
        if first < flat:
            told.append(f"Първата фактура за апартамента е чак за {mm.label(flat, full=True)}, провери началото.")
        if new_price:
            told.append(f"Новата цена е {eur(monthly_amount(price))} на месец.")
        st.caption(" ".join(filter(None, told)))
    problem = ("Избери оператора или напиши новия." if not operator else wrong_dates or
               (f"„{wrong}“ не е сума. Напиши я така: 12,50" if wrong else ""))
    row = st.container(horizontal=True)
    pressed = row.button("Запази", type="primary", key=f"save_{key}")
    if contract:
        _delete_contract(row, contract, tariffs, key)
    if pressed and problem:
        st.error(problem)
    elif pressed:
        store.save_contract(service, prop, operator, signed, expires, note, replaced and replaced["id"])
        if new_price:
            store.set_tariff(service, prop, price["amount"], price["per"], first, price["speed_mbps"])
        st.toast(f"Запазено: договор с {operator}. „Колко платих“ стига до {until}.", duration="long")
        st.rerun()


def _months_told(first: str | None, until: str | None) -> str:
    """„Месеците по него: юни 2026 – май 2027.“: от датите само не личи от коя сметка нататък е новият договор."""
    since = first and mm.label(first, full=True)
    if since and until:
        return f"Месеците по него: {since} – {until}."
    return f"Месеците по него са от {since} нататък." if since else f"Месеците по него са до {until}." if until else ""


def _delete_contract(row, contract: dict, tariffs: list[dict], key: str) -> None:
    """Цената, въведена заедно с договора, иначе би останала да важи и без него."""
    start = contracts.first_bill(contract["signed"]) if contract["signed"] else ""
    with_it = next((r for r in tariffs[1:] if r["valid_from"] == start), None)
    with row.popover("Изтрий", icon=":material/delete:", type="tertiary"):
        st.write("Въведените плащания остават.")
        also = with_it is not None and st.checkbox(
            f"Изтрий и цената от {mm.label(start, full=True)}, {eur(monthly_amount(with_it))} на месец", value=True,
            key=f"drop_price_{key}")
        if st.button("Изтрий договора", type="primary", key=f"drop_{key}"):
            ui.store().delete_contract(contract["id"], with_it["id"] if also else None)
            st.toast(f"Изтрит: договор с {contract['operator']}")
            st.rerun()
