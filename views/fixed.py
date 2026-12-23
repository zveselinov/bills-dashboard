"""Постоянни разходи: колко са на месец и на година, и всичко, което се въвежда на ръка."""
from datetime import date
from html import escape

import pandas as pd
import streamlit as st

from bills import insights, theme, ui
from bills import months as mm
from bills.config import COMMON, MONTHS_SHORT, RECURRING, SERVICES
from bills.ledger import group_recurring, monthly_amount, tariff_for, tax_amount
from bills.ui import eur, num, parse_amount

t = theme.tokens()
store = ui.store()
names = store.properties()
keys = {name: key for key, name in names.items()}
service_keys = {name: key for key, name in SERVICES.items()}
today = date.today()
this_month = mm.of(today)
recurring, overrides, expenses, taxes = store.recurring(), store.overrides(), store.expenses(), store.taxes()
MONEY = {"format": "%.2f", "step": 0.01}
PER = {"месец": "month", "година": "year"}

# Месецът се избира от списък: клетките за дата зависят от езика на браузъра и приемат година 0027.
# 6 месеца напред: при писане „март“ първото съвпадение е най-близкият до днес март
used = [*ui.get_ledger().months[:1], *(r["valid_from"] for r in recurring), *(e["month"] for e in expenses)]
choices = mm.span(min([f"{today.year - 1}-01", *used]), max([mm.add(this_month, 6), *used]))
month_names = {m: mm.label(m, full=True) for m in reversed(choices)}
month_keys = {name: m for m, name in month_names.items()}


# ---------- промяна на цена ----------

def both(monthly: float) -> str:
    return f"**{eur(monthly)}** на месец, **{eur(12 * monthly)}** на година"


def change_price(service: str | None = None, prop: str | None = None) -> None:
    """Прозорец за нова или поправена цена. Без услуга: добавя нов разход."""
    title = "Нов постоянен разход" if service is None else ui.pair_name(prop, service, names)
    st.dialog(title)(_price_form)(service, prop)


def _price_form(service: str | None, prop: str | None) -> None:
    if service is None:
        left, right = st.columns(2)
        service = left.selectbox("Разход", RECURRING, format_func=SERVICES.get, index=None, placeholder="Избери")
        prop = right.selectbox("За", list(names), format_func=names.get, index=None, placeholder="Избери")
        if service is None or prop is None:
            return
    known = sorted((r for r in store.recurring() if (r["service"], r["property"]) == (service, prop)),
                   key=lambda r: r["valid_from"])
    now = tariff_for(known, this_month)[0] if known else {"amount": None, "per": "month", "speed_mbps": None}

    left, right = st.columns([1.2, 1], vertical_alignment="bottom")
    amount = parse_amount(left.text_input("Сума, €", value="" if now["amount"] is None else num(now["amount"]),
                                          key=f"price_{service}_{prop}"))
    per = right.segmented_control("За колко време е сумата", list(PER), required=True, key=f"per_{service}_{prop}",
                                  default=next(name for name, key in PER.items() if key == now["per"]),
                                  label_visibility="collapsed")
    speed = None
    if service == "internet":
        speed = parse_amount(st.text_input("Скорост, Mbps", value=f"{now['speed_mbps']:g}" if now["speed_mbps"] else "",
                                           key=f"speed_{service}_{prop}"))
    since = month_keys[st.selectbox("Важи от", list(month_keys), key=f"since_{service}_{prop}",
                                    index=list(month_keys.values()).index(this_month))]
    backfill = not known and st.checkbox("Плащах толкова и преди това", key=f"backfill_{service}_{prop}",
                                         help="Попълва и по-старите месеци, за които няма друга сума")

    if amount is None:
        st.caption("Напиши сумата, например 12,50.")
    else:
        monthly = monthly_amount({"amount": amount, "per": PER[per]})
        st.markdown(both(monthly) if amount else "0 спира разхода от този месец нататък.")
        if any(r["valid_from"] == since for r in known):
            st.caption(f"Поправя цената, въведена от {month_names[since]}.")
        elif earlier := [r for r in known if r["valid_from"] < since]:
            st.caption(f"До {mm.label(mm.add(since, -1), full=True)} остава досегашната цена, "
                       f"{eur(monthly_amount(earlier[-1]))} на месец.")
    if st.button("Запази", type="primary", disabled=amount is None, key=f"set_{service}_{prop}"):
        store.set_tariff(service, prop, amount, PER[per], since, speed or None, backfill)
        st.toast(f"Запазено: {ui.pair_name(prop, service, names)}")
        st.rerun()

    if known:
        st.markdown("**Въведени цени**")
        with st.container(gap=None):
            for r in reversed(known):
                row = ui.line(f"tariff_{r['id']}")
                speed_text = f", {r['speed_mbps']:g} Mbps" if r["speed_mbps"] else ""
                row.html(f"от {month_names[r['valid_from']]}{speed_text}", width="stretch")
                row.html(f"<div class='b-r'>{eur(r['amount'])} на {'година' if r['per'] == 'year' else 'месец'}</div>",
                         width="content")
                if row.button("", key=f"drop_{r['id']}", icon=":material/delete:", type="tertiary", help="Изтрий цената"):
                    store.delete_tariff(r["id"])
                    st.rerun()


# ---------- колко е всичко, на месец и на година ----------

costs = insights.fixed_costs(recurring, taxes, this_month)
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
            row = cost_line(f"{p}_{c.service}_{i}", escape(c.name), since, num(c.monthly), num(c.yearly), "b-indent")
            if c.tariff is None:
                row.html("&nbsp;", width=EDIT)
            elif row.button("", key=f"edit_{p}_{c.service}", icon=":material/edit:", type="tertiary", width=EDIT,
                            help=f"Смени цената: {ui.pair_name(p, c.service, names)}"):
                change_price(c.service, p)
    if costs:
        cost_line("total", "Общо", "", num(sum(c.monthly for c in costs)), num(sum(c.yearly for c in costs)),
                  "b-strong").html("&nbsp;", width=EDIT)


# ---------- таблици за писане ----------

def shown(value, empty: str = "празно") -> str:
    if value is None or pd.isna(value):
        return empty
    return num(value) if isinstance(value, float) else str(value)


def pending(before: pd.DataFrame, after: pd.DataFrame, cleared: str) -> str:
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
                changes.append(f"{shown(was.iloc[0])}, {column}: {shown(old)} → {shown(new, cleared)}")
    more = f" и още {len(changes) - 3}" if len(changes) > 3 else ""
    return f"Незапазено: {'; '.join(changes[:3])}{more}"


def editor(frame: pd.DataFrame, name: str, columns: dict, save, cleared: str = "празно", **kwargs) -> None:
    """Таблица с бутони „Запази“ и „Откажи“. Нищо не се пише в базата, преди да е натиснат „Запази“.

    cleared: какво означава изтрита клетка.
    """
    version = st.session_state.setdefault(f"{name}_version", 0)
    edited = st.data_editor(frame, key=f"{name}_{version}", hide_index=True, column_config=columns, placeholder="", **kwargs)
    changed = not edited.reset_index(drop=True).equals(frame.reset_index(drop=True))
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
        row.caption(pending(frame, edited, cleared))


def cell(value) -> float | None:
    return None if value is None or pd.isna(value) else round(float(value), 2)


# ---------- по месеци: телефон, интернет, такса ----------

first_year = min([int(r["valid_from"][:4]) for r in recurring] + [int(m[:4]) for _, _, m in overrides] + [today.year])
years = list(range(first_year, today.year + 2))
groups = group_recurring(recurring)

if groups:
    card = st.card("Месец с друга сума", caption="Ако за един месец си платил повече, например за телефон, "
                   "напиши сумата в клетката. Изтрий я и се връща редовната цена.")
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
            **{m: st.column_config.NumberColumn(min_value=0.0, width=56, **MONEY) for m in MONTHS_SHORT},
            whole_year: st.column_config.NumberColumn(disabled=True, width=84, format="%.2f"),
        }, save_months, cleared="редовната цена")
        manual = [f"{ui.pair_name(p, s, names)} за {mm.label(m, full=True)}: {eur(v)}"
                  + (f" вместо {eur(regular[(p, s, m)])}" if regular.get((p, s, m)) is not None else "")
                  for (s, p, m), v in sorted(overrides.items(), key=lambda kv: kv[0][2]) if m.startswith(str(year))]
        if manual:
            st.caption("Въведени на ръка: " + "; ".join(manual))

# ---------- данъци ----------

with st.card("Данъци", caption=f"Въведи сумите за {today.year + 1} в колоната ѝ, когато излязат. "
             "Дотогава се ползват последните известни."):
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
        **{str(y): st.column_config.NumberColumn(min_value=0.0, **MONEY) for y in tax_years},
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
        "Сума, €": st.column_config.NumberColumn(required=True, **MONEY),
    }, save_expenses, num_rows="dynamic")
    if replaced := ui.get_ledger().replaced:
        listed = "; ".join(f"{ui.pair_name(e['property'], e['service'], names)} за {mm.label(e['month'], full=True)}"
                           for e in replaced)
        st.caption(f":material/info: Вече има фактура: {listed}. Ръчната сума не се брои и редът може да се изтрие.")
