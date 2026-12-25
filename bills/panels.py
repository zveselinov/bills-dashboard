"""Панели за повече от една страница: липсващи фактури, договорът с оператор, телефонът за месеца, един месец отблизо."""
from __future__ import annotations

from collections.abc import Collection
from datetime import date
from html import escape
from itertools import groupby

import streamlit as st

from . import contracts, forms, gaps, insights, library, payments, prices, theme, ui, usage
from . import months as mm
from .config import COMMON, DOC_TYPES, PROVIDERS, SERVICES, UNITS
from .ledger import Ledger, monthly_amount, tariff_for
from .pdf import ANNUAL, INVOICE
from .ui import eur, num

PAGE_OF = {"phone": ("Телефон", "views/phone.py"), "internet": ("Интернет", "views/internet.py"),
           "tax": ("Данъци", "views/taxes.py")}  # разходите със свой таб
SOON = 3  # толкова дни преди срока фактурата за плащане е в червено
SOURCE = {"fixed": "редовна цена", "manual": "въведено на ръка", "excel": "от стария Excel",
          "assumed": "по първата известна цена"}


def missing_rows(items: list[gaps.Gap], where: str, limit: int = 6, about: str = "") -> None:
    """Липсващите фактури с очакваната сума. Сумата може да се впише направо от реда. about: какво да пише под името."""
    names = ui.store().properties()
    t = theme.tokens()
    runs = gaps.grouped(items)
    for run in runs[:limit]:
        g = run[0]
        key = f"{where}_{g.service}_{g.property}_{g.month}"
        period = mm.ranges([x.month for x in run])
        row = ui.line(key)
        row.html(f"{ui.key(t, g.service)}{escape(ui.pair_name(g.property, g.service, names))}, {period}<br>"
                 f"<small class='b-muted'>{f'{about}, ' if about else ''}{ui.estimate(run) or 'сумата не е ясна'}</small>",
                 width="stretch")
        with row.popover("Впиши", help="Впиши сумата, ако фактурата я няма"):
            known = None not in [x.amount for x in run]
            text = st.text_input("Сума с ДДС, €" if len(run) == 1 else f"Общо за {len(run)} месеца, с ДДС, €",
                                 value=num(sum(x.amount for x in run)) if known else "", key=f"amount_{key}")
            amount = ui.parse_amount(text)
            pressed = st.button("Запази", type="primary", key=f"save_{key}")
            if pressed and not amount:
                st.error("Напиши сумата, например 12,50.")
            elif pressed:
                _fill(run, amount)
                st.toast(f"Записано: {eur(amount)}")
                st.rerun()
            st.caption("Ако после намериш фактурата, само я качи. Тя замества тази сума.")
    if len(runs) > limit:
        st.caption(f"и още {len(runs) - limit}, виж „Фактури“")


def _fill(run: list[gaps.Gap], amount: float) -> None:
    """Общата сума се дели по месеците както очакваните суми; стотинките от закръглянето са в последния."""
    weights = [x.amount or 1.0 for x in run] if all(x.amount for x in run) else [1.0] * len(run)
    parts = [round(amount * w / sum(weights), 2) for w in weights]
    parts[-1] = round(amount - sum(parts[:-1]), 2)
    label = "по показания" if all(x.by_meter for x in run) else "без фактура"
    for x, part in zip(run, parts):
        ui.store().add_expense(x.month, x.service, x.property, label, part)


def when(e: gaps.Expected) -> str:
    return f"{'след' if e.later else 'около'} {e.about:%d.%m}"


def expected_table(items: list[gaps.Expected], today: date, title: str = "Следваща фактура") -> None:
    """Кога идва следващата фактура от всеки доставчик."""
    names = ui.store().properties()
    t = theme.tokens()
    rows = []
    for e in items:
        text = when(e)
        if e.late:
            text = f'<b style="color:{t.urgent}">закъснява</b>, чакахме я {text}'
        elif e.out:
            text = "би трябвало вече да е излязла"
        elif e.about <= today and not e.later:
            text = "всеки момент"
        rows.append([f"{ui.key(t, e.service)}{escape(ui.pair_name(e.property, e.service, names))}", text])
    ui.html(ui.table([title, ""], rows))


# ---------- таблото: какво има да се плати и какво чака действие ----------

def to_pay(docs: list[dict], today: date, prop: str | None, services: Collection[str]) -> None:
    """Неплатените фактури със срока на всяка. „Платих“ маха реда, а сгрешеното се връща оттам."""
    store, names, red = ui.store(), ui.store().properties(), theme.tokens().urgent
    due = [d for d in insights.upcoming(docs, today, prop) if d["service"] in services]
    if due:
        st.markdown(f"**{eur(sum(d['to_pay_eur'] for d in due))}** по {ui.count(len(due), 'фактура', 'фактури')}")
    else:
        st.caption("Няма неплатени фактури.")
    with st.container(gap=None):
        for d in due:
            row, late = ui.line(f"due_{d['id']}"), d["due_date"] < today
            term = f"срокът мина на {d['due_date']:%d.%m}" if late else f"до {ui.due(d['due_date'], today)}"
            if late or (d["due_date"] - today).days <= SOON:
                term = f'<b style="color:{red}">{term}</b>'
            term = f"за {_month_names(d)}, {term}"
            if offer := d["discount"]:
                term += f"<br>до {offer.until:%d.%m}: {eur(offer.amount)} отстъпка"
            row.html(f"{escape(ui.pair_name(d['property'], d['service'], names, prop))}<br>"
                     f"<small class='b-muted'>{term}</small>", width="stretch")
            row.html(f"<div class='b-r b-strong'>{eur(d['to_pay_eur'])}</div>", width="content")
            if row.button("Платих", key=f"paid_{d['id']}", help="Отбелязва я като платена"):
                store.set_paid(d["id"], True)
                st.session_state["just_paid"] = d["id"]
                st.rerun()
        if prop in (None, COMMON) and "phone" in services:
            phone_line(today)
        if last := next((d for d in docs if d["id"] == st.session_state.get("just_paid") and d["paid"]), None):
            row = ui.line("just_paid")
            row.html(f"<small class='b-muted'>Платена: {escape(ui.pair_name(last['property'], service_of(last), names))}, "
                     f"{eur(last['total_eur'])}</small>", width="stretch")
            if row.button("Върни", icon=":material/undo:", type="tertiary", key="undo_paid", help="Не е платена още"):
                store.set_paid(last["id"], False)
                st.rerun()


def _month_names(d: dict) -> str:
    """„ноември“, „октомври – ноември“: месеците на фактурата, без годината."""
    months = [mm.label(m, full=True).split()[0] for m in mm.pieces(d["period_start"], d["period_end"])]
    return months[0] if len(months) == 1 else f"{months[0]} – {months[-1]}"


def service_of(d: dict) -> str:
    return PROVIDERS[d["provider"]][0]


# какво -> (услуга, име, мярка, къде да се търси причината)
SPIKES = {"electricity": ("electricity", "Ток", "kWh", "Виж кой уред е работил повече."),
          "water": ("water", "Вода", "m³", "Виж за теч."),
          "hot_water": ("heating", "Топла вода", "MWh", "Виж за теч или сгрешен отчет.")}


def attention(missing: list[gaps.Gap], coming: list[gaps.Expected], today: date, prop: str | None,
              services: Collection[str]) -> None:
    """„Иска внимание“: всеки ред е с бутона, който го решава. Без нито един картата я няма."""
    store = ui.store()
    names, everyone, book = store.properties(), store.contracts(), ui.get_ledger()
    ready = [e for e in coming if e.out]
    asked = {(e.property, e.service, e.month) for e in ready}
    missing = [g for g in missing if (g.property, g.service, g.month) not in asked]
    spikes = [x for x in ui.spikes(prop)
              if x.month in book.months[-2:] and SPIKES[x.what][0] in services]  # спряна партида не напомня вечно
    ending = [c for c in contracts.ending(everyone, today) if prop in (None, c["property"]) and c["service"] in services
              and contracts.is_urgent(everyone, c, today)]
    unknown = book.unassigned if prop is None else []
    if not (ready or spikes or ending or unknown or missing):
        return
    with st.card("Иска внимание"), st.container(gap=None):
        def line(key: str, icon: str, text: str):
            row = ui.line(f"todo_{key}")
            row.markdown(f":orange[:material/{icon}:] {text}", width="stretch")
            return row

        for e in ready:
            row = line(f"{e.service}_{e.property}_{e.month}", "receipt_long",
                       f"**{ui.pair_name(e.property, e.service, names)}**: фактурата за {mm.label(e.month, full=True)} "
                       + ("закъснява, чакахме я " if e.late else "вече трябва да е излязла, ") + f"{when(e)}.")
            row.page_link("views/invoices.py", label="Качи я", icon=":material/upload_file:")
        if unknown:
            row = line("unknown", "location_off", f"{ui.count(len(unknown), 'фактура е', 'фактури са')} за непознат адрес и "
                                                  f"не {'влиза' if len(unknown) == 1 else 'влизат'} в сметките.")
            row.page_link("views/invoices.py", label="Избери апартамент", icon=":material/arrow_forward:")
        for x in spikes:
            _, name, unit, hint = SPIKES[x.what]
            line(f"{x.what}_{x.property}", "trending_up",
                 f"**{name}, {names[x.property]}**: през {mm.label(x.month, full=True)} са {ui.measure(x.now, unit)}, а "
                 f"обикновено са около {ui.measure(x.usual, unit)}. {hint}")
        for c in ending:
            row = line(f"contract_{c['id']}", "event_busy",
                       f"**{contract_name(c)}**: договорът {'изтече' if c['expires'] < today else 'изтича'} на "
                       f"{ui.day(c['expires'])}, {contracts.left(c['expires'], today)}.")
            if row.button("Нов договор", icon=":material/add:", key=f"renew_{c['id']}"):
                forms.edit_contract(c["service"], c["property"])
        missing_rows(missing, "overview", limit=3, about="липсва фактура")


def last_invoice(d: dict, lines: list[usage.Line]) -> None:
    """Последната фактура ред по ред, както е на хартията. Числата от графиката се сверяват на място."""
    unit = d["unit"]

    def amount(value: float | None) -> str:
        if value is None:
            return ""
        return num(value, ui.PLACES[unit] if unit != "m³" else 0 if abs(value - round(value)) < 0.005 else 2)

    row = ui.line(f"last_{d['id']}")
    leva = "" if d["currency"] == "EUR" else f", {num(d['total'])} лв."
    kind = "" if d["doc_type"] == INVOICE else f"{DOC_TYPES[d['doc_type']].lower()} "
    row.html(f"<b>Последната фактура</b><br><small class='b-muted'>{ui.period(d['period_start'], d['period_end'])}, "
             f"{kind}№ {d['number']}{leva}</small>", width="stretch")
    _pdf_button(row, d)
    row.html(f"<div class='b-r b-strong'>{eur(d['total_eur'])}</div>", width="content")

    dials, money = any(x.old is not None for x in lines), any(x.amount is not None for x in lines)
    body = [[escape(x.name), *([num(v, 0) if v is not None else "" for v in (x.old, x.new)] if dials else []), amount(x.qty),
             *([eur(x.amount) if x.amount is not None else ""] if money else [])] for x in lines]
    body.append(["Общо", *(["", ""] if dials else []), amount(d["consumption"]), *([eur(d["total_eur"])] if money else [])])
    ui.html(ui.table(["", *(["Старо", "Ново"] if dials else []), unit, *(["С ДДС"] if money else [])], body, total=True))


# ---------- договори и телефон ----------

def contract_name(c: dict) -> str:
    """„Телефон, A1“, „Интернет Люлин, Vivacom“"""
    return f"{ui.contract_subject(c)}, {c['operator']}"


def contract_lines(today: date, prop: str | None, services: Collection[str]) -> str:
    """Таблица кога изтича всеки договор, най-близкият е първи. Празно: няма нито един с край."""
    everyone, rows = ui.store().contracts(), []
    for c in contracts.ending(everyone, today):
        if prop in (None, c["property"]) and c["service"] in services:
            after = contracts.following(everyone, c)
            then = f"<br><small class='b-muted'>после {escape(after['operator'])}</small>" if after else ""
            rows.append([escape(contract_name(c)) + then,
                         f"{ui.day(c['expires'])}<br><small class='b-muted'>{contracts.left(c['expires'], today)}</small>"])
    return ui.table(["С кого", "Изтича"], rows) if rows else ""


def contract_card(card, service: str, prop: str, today: date) -> None:
    """С кого е договорът, докога е и колко струва, с всичко, което може да се направи с него."""
    everyone, tariffs = ui.store().contracts(), payments.tariffs_of(ui.store().recurring(), service, prop)
    contract = contracts.current(everyone, service, prop, today)
    after = contracts.following(everyone, contract) if contract else None
    urgent = contract is not None and contracts.is_urgent(everyone, contract, today)
    ends = contract["expires"] if contract else None
    price = tariff_for(tariffs, mm.of(today))[0] if tariffs else None
    key = f"{service}_{prop}"
    facts = []
    if contract:
        term = f"за {contracts.length(contract['signed'], ends)}" if contract["signed"] and ends else ""
        facts += [("Оператор", contract["operator"], term),
                  ("Край на договора", *((ui.day(ends), contracts.left(ends, today)) if ends else ("без срок", "")))]
    if price and price["per"] == "year":
        facts.append(("Цена", eur(price["amount"]), f"на година, {eur(monthly_amount(price))} на месец"))
    elif price:
        facts.append(("Цена", eur(price["amount"]), "на месец"))
    if price and price["speed_mbps"]:
        facts.append(("Скорост", f"{price['speed_mbps']:g} Mbps",
                      f"{eur(12 * monthly_amount(price) / price['speed_mbps'])} на година за 1 Mbps"))
    with card:
        if facts:
            ui.html(ui.stats(facts, even=len(facts) == 4))
        if contract is None:
            st.write("С кого е договорът и докога е? С него месеците в „Колко платих“ стигат до края му, а таблото напомня "
                     "два месеца по-рано.")
        elif contract["signed"] and ends:
            ui.html(_term_bar(contract, today, urgent))
        if contract and contract["note"]:
            ui.html(f"<p class='b-muted' style='margin:0'>{escape(contract['note'])}</p>")
        if after:
            then = payments.usual(tariffs, service, prop, contracts.first_bill(contracts.begins(after)))
            st.write(f"След него: **{after['operator']}**" + (f" от {ui.day(after['signed'])}" if after["signed"] else "")
                     + (f" до {ui.day(after['expires'])}" if after["expires"] else "")
                     + (f", {eur(then)} на месец." if then is not None else "."))
        elif urgent and ends < today:
            st.warning("Договорът е изтекъл. Подновен или сменен се въвежда с „Нов договор“. Ако е станал безсрочен, "
                       "избери „без срок“ в „Поправи“.", icon=":material/event_busy:")
        elif urgent:
            st.warning("Подновяваш го или сменяш оператора? Въведи новия с „Нов договор“. Месеците му се добавят в „Колко "
                       "платих“, а този остава в историята.", icon=":material/event_busy:")
        row = st.container(horizontal=True, gap="small")
        if row.button("Нов договор" if contract else "Въведи договора", icon=":material/add:", key=f"contract_new_{key}",
                      type="secondary" if contract and not (urgent and not after) else "primary"):
            forms.edit_contract(service, prop)
        if contract and row.button("Поправи", icon=":material/edit:", help="Оператор, начало, край, бележка",
                                   key=f"contract_fix_{key}"):
            forms.edit_contract(service, prop, contract)
        if row.button("Цена", icon=":material/euro:", help="Нова цена от избран месец", key=f"contract_price_{key}"):
            forms.change_price(service, prop)
        if ends:
            title = f"Изтича договорът: {contract_name(contract)}"
            row.download_button("В календара", contracts.calendar(contract, title), key=f"contract_ics_{key}",
                                file_name=f"{service}-{ends.isoformat()}.ics", mime="text/calendar", icon=":material/event:",
                                on_click="ignore", help="Събитие с напомняне 30 и 7 дни по-рано, за Outlook, Google "
                                                        "или телефона")


def _term_bar(c: dict, today: date, urgent: bool) -> str:
    """Колко от срока е минал: лента с двете дати под нея."""
    gone = min(max((today - c["signed"]).days / (c["expires"] - c["signed"]).days, 0), 1)
    return (f'<div class="b-term{" soon" if urgent else ""}"><div><u style="width:{gone:.1%}"></u></div>'
            f"<p><span>от {ui.day(c['signed'])}</span><span>до {ui.day(c['expires'])}</span></p></div>")


def contract_history(service: str, today: date) -> None:
    """Всички договори за услугата, когато за някой апартамент са повече от един."""
    everyone, names = ui.store().contracts(), ui.store().properties()
    mine = {p: contracts.history(everyone, service, p) for p in names}
    if max(map(len, mine.values())) < 2:
        return
    with st.card("Всички договори"), st.container(gap=None):
        for prop, listed in mine.items():
            now = contracts.current(everyone, service, prop, today)
            for c in reversed(listed):
                row = ui.line(f"contract_{c['id']}")
                state = "сегашният" if c == now else "предстои" if c["signed"] and c["signed"] > today else ""
                about = ", ".join(escape(x) for x in (names[prop] if prop != COMMON else "", c["note"]) if x)
                row.html(f"<b>{escape(c['operator'])}</b> <span class='b-muted'>{state}</span><br>"
                         f"<small class='b-muted'>{about}</small>", width="stretch")
                row.html(f"<div class='b-r'>{ui.day(c['signed']) if c['signed'] else '?'} – "
                         f"{ui.day(c['expires']) if c['expires'] else 'без срок'}</div>", width="content")
                if row.button("", key=f"contract_edit_{c['id']}", icon=":material/edit:", type="tertiary", help="Поправи"):
                    forms.edit_contract(service, prop, c)


def operators_card() -> None:
    """Списъкът, от който се избира в договорите. Един и същ е за телефона и за интернета."""
    used: dict[str, list[str]] = {}
    for c in ui.store().contracts():
        used.setdefault(c["operator"], []).append(ui.contract_subject(c))
    card = st.card("Оператори")
    card.caption("От тях се избира в договора. Натисни някой, за да го преименуваш или изтриеш.")
    if card.header_extras.button("Добави оператор", icon=":material/add:", key="operator_add"):
        forms.edit_operator()
    row = card.container(horizontal=True, gap="small")
    for i, name in enumerate(ui.store().operators()):
        about = ", ".join(dict.fromkeys(used.get(name, ()))) or "няма договор с него"
        if row.button(name, icon=":material/edit:", key=f"operator_{i}", help=about):
            forms.edit_operator(name)


def phone_line(today: date) -> None:
    """„Телефон за декември: Впиши“. Показва се, докато месецът не е въведен."""
    month = payments.awaited(ui.store().overrides(), today)
    usual = payments.usual(ui.store().recurring(), *payments.PHONE, month) if month else None
    if not usual:  # без цена за телефон редът само би пречел
        return
    row = ui.line("phone")
    row.html(f"Телефон за {mm.label(month, full=True)}<br>"
             f"<small class='b-muted'>още не е въведен, по договор е {eur(usual)}</small>", width="stretch")
    with row.popover("Платих", help="Впиши колко си платил"):
        amount = ui.parse_amount(st.text_input("Платено, €", value=num(usual), key=f"phone_amount_{month}"))
        pressed = st.button("Запази", type="primary", key=f"phone_save_{month}")
        if pressed and amount is None:
            st.error("Напиши сумата, например 12,50.")
        elif pressed:
            ui.store().set_overrides({(*payments.PHONE, month): amount})
            st.toast(f"Записано: телефон за {mm.label(month, full=True)}, {eur(amount)}")
            st.rerun()


# ---------- как е сметнато ----------

THE = {"electricity": "токът", "water": "водата", "heating": "парното"}
PLACES = {"electricity": 4, "water": 2, "heating": 2}  # знаци след запетаята в цената за единица
PART = {prices.DAY: " дневна", prices.NIGHT: " нощна", "": ""}


def absent_text(items: list[gaps.Gap], prop: str | None = None) -> str:
    """„токът и водата в Овча купел, около 10,00 €“"""
    names, flats, together = ui.store().properties(), {}, {}
    for g in items:
        flats.setdefault(THE[g.service], []).append(names[g.property])
    for service, where in flats.items():
        together.setdefault(tuple(where), []).append(service)
    text = ", ".join(ui.listed(services) + ("" if prop else f" в {ui.listed(list(where))}")
                     for where, services in together.items())
    known = [g.amount for g in items]
    return text if None in known else f"{text}, около {eur(sum(known))}"


def explain(book: Ledger, period: ui.Period, prop: str | None) -> None:
    """Прозорец с аритметиката зад сборовете: всяко число може да се провери с калкулатор."""
    ui.window("Как е сметнато", _explain, book, period, prop, width="medium")


def _explain(book: Ledger, period: ui.Period, prop: str | None) -> None:
    store, names, months = ui.store(), ui.store().properties(), period.whole
    total, average = sum(book.total(m, prop) for m in months), insights.average(book, months, prop)

    def fact(key: str, title: str, how: str, value: float) -> None:
        row = ui.line(f"explain_{key}")
        row.html(f"<b>{escape(title)}</b><br><small class='b-muted'>{how}</small>", width="stretch")
        row.html(f"<div class='b-r b-strong'>{eur(value)}</div>", width="content")

    def division(average: insights.Average) -> str:
        whole = sum(book.total(m, prop) for m in average.months)
        return f"{eur(whole)} : {ui.count(len(average.months), 'месец', 'месеца')}"

    with st.container(gap=None):
        fact("total", "Общо", f"Сборът на месеците от {mm.label(months[0], full=True)} до "
             f"{mm.label(months[-1], full=True)}. Всяка фактура е в месеца, за който е, а прогнозните са изравнени по "
             "реалния отчет след тях.", total)
        left_out = "" if len(average.months) == len(months) else ". Влизат само месеците с всички сметки"
        fact("average", "Средно на месец", division(average) + left_out, average.amount)
        if prop is None and (joined := insights.since_new_flat(book, months)):
            flats, together = joined
            fact("joined", f"Средно с {ui.listed([names[p] for p in flats])}",
                 f"{division(together)}, от {mm.label(together.months[0], full=True)} насам", together.amount)
    if period.choice != ui.LAST_12:
        return
    lines = insights.forecast(book, store.recurring(), store.taxes(), prop, store.overrides())
    st.markdown("**За година напред**")
    if lines is None:
        st.caption("Няма прогноза: за парното трябват сметките за 12 месеца.")
        return
    st.caption("Ток, вода и парно: колкото през последните 12 месеца, но по последната цена. Останалото е по въведените "
               "цени, договори и данъци. Еднократните разходи не се повтарят.")
    order = {s: i for i, s in enumerate(SERVICES)}
    body = [[f"{ui.key(theme.tokens(), x.service)}{escape(ui.pair_name(x.property, x.service, names, prop))}"
             f"{f', {names[COMMON].lower()}' if x.service == 'tax' and x.property == COMMON else ''}<br>"
             f"<small class='b-muted' style='white-space:normal'>{_how(x)}</small>", eur(x.amount)]
            for x in sorted(lines, key=lambda x: (order[x.service], list(names).index(x.property)))]
    ui.html(ui.table(["", "за 12 месеца"], [*body, ["Общо", eur(sum(x.amount for x in lines))]], total=True))


def _how(x: insights.Ahead) -> str:
    """„60 m³ по 2,00 €“, „1 × 10,00 € и 11 × 12,00 €“"""
    if x.monthly:
        runs = [(len(list(same)), amount) for amount, same in groupby(x.monthly, key=lambda a: round(a, 2))]
        if len(runs) == 1 and abs(12 * runs[0][1] - x.amount) >= 0.005:  # на месец не е точно в стотинки
            return f"годишната сума, по {eur(runs[0][1])} на месец"
        return ui.listed([f"{n} × {eur(amount)}" for n, amount in runs])
    parts = [f"{ui.measure(p.qty, UNITS[x.service])}{PART[p.name]} по {eur(p.price, PLACES[x.service])}" for p in x.parts]
    if abs(x.rest) >= 0.1:
        parts.append(f"{eur(x.rest)} {'дялово разпределение' if x.service == 'heating' else 'закръгления'}")
    text = ui.listed(parts)
    return text if x.known == 12 else f"{text} за {ui.count(x.known, 'месец', 'месеца')}, преизчислено за 12"


# ---------- един месец отблизо ----------

def month_details(month: str, prop: str | None = None) -> None:
    """Прозорец с всичко зад сумата за един месец: редовете, фактурите, какво липсва."""
    ui.window(mm.label(month, full=True).capitalize(), _month_details, month, prop, width="medium")


def _month_details(month: str, prop: str | None) -> None:
    book, names, t = ui.get_ledger(), ui.store().properties(), theme.tokens()
    docs = {d["id"]: d for d in ui.documents()}
    rows = book.select(prop, [month])
    if prop:
        st.caption(names[prop])
    ui.html(ui.meter(rows["amount"].sum()) + f'<p class="b-lead">{_compared(book, month, prop)}</p>')

    order = {s: i for i, s in enumerate(SERVICES)}
    groups = sorted(rows.groupby(["property", "service"]), key=lambda g: (list(names).index(g[0][0]), order[g[0][1]]))
    with st.container(gap=None):
        for (p, service), part in groups:
            mine = [docs[i] for i in dict.fromkeys(part["doc_id"].dropna().astype(int)) if i in docs]
            name = ui.recurring_label(service, p, month) + ("" if prop or p == COMMON else f", {names[p]}")
            line = ui.line(f"month_{p}_{service}")
            line.html(f"{ui.key(t, service)}{escape(name)}<br>"
                      f"<small class='b-muted'>{_origin(service, part, mine, month)}</small>", width="stretch")
            for d in mine:
                _pdf_button(line, d)
            line.html(f"<div class='b-r'>{eur(part['amount'].sum())}</div>", width=80)
    absent = ui.without_invoice(book, [month], prop)
    if missing := [g for g in absent if not g.awaited]:
        st.markdown("**Липсва фактура**")
        missing_rows(missing, "month")
    if waiting := [ui.pair_name(g.property, g.service, names, prop) for g in absent if g.awaited]:
        st.caption(f"Още се чака: {'; '.join(waiting)}.")


def _compared(book: Ledger, month: str, prop: str | None) -> str:
    """„12,30 € повече от юли 2024 и 5,10 € по-малко от август 2023.“"""
    if not book.is_complete(month, prop):
        return "Месецът е непълен, затова не го сравнявам с други."
    parts = []
    for other in (mm.add(month, -1), mm.add(month, -12)):
        if other in book.months and book.comparable(month, other, prop):
            diff = book.total(month, prop) - book.total(other, prop)
            parts.append(f"{eur(abs(diff))} {'повече' if diff >= 0 else 'по-малко'} от {mm.label(other, full=True)}")
    return f"{' и '.join(parts)}." if parts else ""


def _origin(service: str, part, docs: list[dict], month: str) -> str:
    """Откъде е сумата на реда: „изравнителна № 1 и такса от № 2“, „редовна цена“."""
    if not docs:
        if service == "tax":
            year = part["month"].iloc[0][:4]
            return "по най-близкия въведен данък, на 12" if "assumed" in set(part["source"]) else f"данък за {year}, на 12"
        return ", ".join(SOURCE[s] for s in dict.fromkeys(part["source"]))
    if service == "water" and len(part) > len({d["id"] for d in docs if _is_for(d, month)}):
        return _settled(docs, month)
    reconciled = any(d["doc_type"] == ANNUAL for d in docs)
    texts = []
    for d in sorted(docs, key=lambda d: d["doc_type"] != ANNUAL):
        kind = "такса от" if reconciled and d["doc_type"] == INVOICE else DOC_TYPES[d["doc_type"]].lower()
        share = d["doc_type"] == ANNUAL or len(mm.spread(d["period_start"], d["period_end"])) > 1
        texts.append(f"{'част от ' if share else ''}{kind} № {d['number']}")
    return ", ".join(texts)


def _is_for(d: dict, month: str) -> bool:
    return month in mm.pieces(d["period_start"], d["period_end"])


def _settled(docs: list[dict], month: str) -> str:
    """„фактура № 1 за 21,00 €, след изравняване по реалния отчет в № 2“"""
    texts = [f"{DOC_TYPES[d['doc_type']].lower()} № {d['number']} за {eur(d['total_eur'])}"
             for d in docs if _is_for(d, month)]
    closing = [d["number"] for d in docs if not _is_for(d, month)]
    by = f"по реалния отчет в № {closing[0]}" if closing else "с прогнозните фактури преди това"
    return ", ".join([*texts, f"след изравняване {by}"])


def _pdf_button(line, d: dict) -> None:
    if ui.has_pdf(d):
        line.download_button("", lambda: library.read(d), file_name=f"{PROVIDERS[d['provider']][1]} {d['number']}.pdf",
                             mime="application/pdf", icon=":material/picture_as_pdf:", type="tertiary", width=36,
                             help=f"Изтегли № {d['number']}", on_click="ignore", key=f"pdf_{d['id']}")
