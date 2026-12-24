"""Панели за повече от една страница: липсващи фактури, договори, телефонът за месеца, един месец отблизо."""
from __future__ import annotations

from datetime import date
from html import escape

import streamlit as st

from . import contracts, gaps, insights, library, phone, theme, ui, usage
from . import months as mm
from .config import COMMON, DOC_TYPES, PROVIDERS, SERVICES
from .ledger import Ledger
from .pdf import ANNUAL, INVOICE
from .ui import eur, num

SOURCE = {"fixed": "редовна цена", "manual": "въведено на ръка", "excel": "от стария Excel",
          "assumed": "по първата известна цена"}


def missing_rows(items: list[gaps.Gap], where: str, limit: int = 6) -> None:
    """Липсващите фактури с очакваната сума. Сумата може да се впише направо от реда."""
    names = ui.store().properties()
    t = theme.tokens()
    runs = gaps.grouped(items)
    for run in runs[:limit]:
        g = run[0]
        key = f"{where}_{g.service}_{g.property}_{g.month}"
        period = mm.ranges([x.month for x in run])
        row = ui.line(key)
        row.html(f"{ui.key(t, g.service)}{escape(ui.pair_name(g.property, g.service, names))}, {period}<br>"
                 f"<small class='b-muted'>{ui.estimate(run) or 'сумата не е ясна'}</small>", width="stretch")
        with row.popover("Впиши", help="Впиши сумата, ако фактурата я няма"):
            known = None not in [x.amount for x in run]
            text = st.text_input("Сума с ДДС, €" if len(run) == 1 else f"Общо за {len(run)} месеца, с ДДС, €",
                                 value=num(sum(x.amount for x in run)) if known else "", key=f"amount_{key}")
            amount = ui.parse_amount(text)
            if st.button("Запази", type="primary", disabled=not amount, key=f"save_{key}"):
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


def expected_table(items: list[gaps.Expected], today: date) -> None:
    """Кога идва следващата фактура от всеки доставчик."""
    names = ui.store().properties()
    t = theme.tokens()
    rows = []
    for e in items:
        text = when(e)
        if e.late:
            text = f'<b style="color:{t.heating}">закъснява</b>, чакахме я {text}'
        elif e.about <= today and not e.later:
            text = "би трябвало вече да е излязла"
        rows.append([f"{ui.key(t, e.service)}{escape(ui.pair_name(e.property, e.service, names))}", text])
    ui.html(ui.table(["Следваща фактура", ""], rows))


SPIKES = {"electricity": ("Ток", "kWh", 1, 1, "Виж кой уред е работил повече."),
          "water": ("Вода", "литра", 1000, 0, "Виж за теч."),
          "hot_water": ("Топла вода", "kWh", 1, 1, "Виж за теч или сгрешен отчет.")}


def spike_warnings(docs: list[dict], months: list[str], prop: str | None = None) -> None:
    """„Вода, Люлин: през ноември 2026 по 300 литра на ден, а обичайно 200“. Мълчи, когато всичко е както обикновено."""
    names = ui.store().properties()
    found = [spike for p in names if prop in (None, p) for spike in insights.spikes(docs, p)]
    for x in found:
        if x.month in months[-2:]:  # спряна партида не напомня вечно
            name, unit, times, digits, hint = SPIKES[x.what]
            st.warning(f"**{name}, {names[x.property]}**: през {mm.label(x.month, full=True)} по "
                       f"{num(times * x.now, digits)} {unit} на ден, а обичайно {num(times * x.usual, digits)}. {hint}",
                       icon=":material/trending_up:")


def readings(uses: dict[str, usage.Use], unit: str) -> None:
    """Показанията в началото и в края: потреблението може да се провери с фактурите и с уреда вкъщи."""
    names, short = ui.store().properties(), "%d.%m.%y" if ui.is_phone() else "%d.%m.%Y"

    def number(value: float) -> str:
        return num(value, 0 if float(value).is_integer() else 1)

    rows = []
    for p, use in uses.items():
        rows.append([f"<b>{escape(names[p])}</b>", f"{use.start:{short}}", f"{use.end:{short}}",
                     f"<b>{number(use.qty)}</b>"])
        for d in use.dials:
            since = "" if d.start == use.start else f" от {d.start:%d.%m.%y}"
            until = "" if d.end == use.end else f" до {d.end:%d.%m.%y}"
            rows.append([f"<span class='b-muted'>{escape(d.name)}{since}{until}</span>", number(d.first), number(d.last),
                         number(d.qty)])
        if not use.dials:
            rows.append(["<span class='b-muted'>по фактурите, още няма реален отчет</span>", "", "", ""])
    ui.html(ui.table(["", "От", "До", unit], rows))


# ---------- договори и телефон ----------

def contract_name(c: dict, names: dict[str, str]) -> str:
    """„Телефон, A1“, „Интернет Люлин, Vivacom“"""
    where = "" if c["property"] == COMMON else f" {names[c['property']]}"
    return f"{SERVICES[c['service']]}{where}, {c['operator']}"


def contract_warnings(today: date) -> None:
    """Напомня два месеца по-рано; изтеклият договор остава на екрана, докато не се въведе нов."""
    names, everyone = ui.store().properties(), ui.store().contracts()
    for c in contracts.ending(everyone, today):
        if contracts.is_urgent(everyone, c, today):
            tense = "изтече" if c["expires"] < today else "изтича"
            page = "Телефон" if c["service"] == "phone" else "Постоянни разходи"
            st.warning(f"**{contract_name(c, names)}**: договорът {tense} на {ui.long_day(c['expires'])} "
                       f"({contracts.left(c['expires'], today)}). Новият се въвежда в „{page}“.",
                       icon=":material/event_busy:")


def contract_lines(today: date, prop: str | None = None) -> None:
    """Кога изтича всеки договор, най-близкият е първи."""
    names, everyone = ui.store().properties(), ui.store().contracts()
    rows = []
    for c in contracts.ending(everyone, today):
        if prop in (None, c["property"]):
            after = contracts.following(everyone, c)
            then = f"<br><small class='b-muted'>после {escape(after['operator'])}</small>" if after else ""
            rows.append([escape(contract_name(c, names)) + then,
                         f"{ui.day(c['expires'])}<br><small class='b-muted'>{contracts.left(c['expires'], today)}</small>"])
    if rows:
        ui.html(ui.table(["Договор", "Изтича"], rows))


def phone_line(today: date) -> None:
    """„Телефон за декември: Впиши“. Показва се, докато месецът не е въведен."""
    month = phone.awaited(ui.store().overrides(), today)
    usual = phone.usual(ui.store().recurring(), month) if month else None
    if month is None or usual is None:  # без цена за телефон редът само би пречел
        return
    row = ui.line("phone")
    row.html(f"Телефон за {mm.label(month, full=True)}<br>"
             f"<small class='b-muted'>още не е въведен, по договор е {eur(usual)}</small>", width="stretch")
    with row.popover("Впиши", help="Впиши колко си платил"):
        amount = ui.parse_amount(st.text_input("Платено, €", value=num(usual), key=f"phone_amount_{month}"))
        if st.button("Запази", type="primary", disabled=amount is None, key=f"phone_save_{month}"):
            ui.store().set_overrides({(*phone.PHONE, month): amount})
            st.toast(f"Записано: телефон за {mm.label(month, full=True)}, {eur(amount)}")
            st.rerun()


# ---------- един месец отблизо ----------

def month_details(month: str, prop: str | None = None) -> None:
    """Прозорец с всичко зад сумата за един месец: редовете, фактурите, какво липсва."""
    st.dialog(mm.label(month, full=True).capitalize(), width="medium")(_month_details)(month, prop)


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
    if missing := ui.missing_invoices(book, [month], prop):
        st.markdown("**Липсва фактура**")
        missing_rows(missing, "month")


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
    if path := library.locate(d):
        line.download_button("", path.read_bytes(), file_name=f"{PROVIDERS[d['provider']][1]} {d['number']}.pdf",
                             mime="application/pdf", icon=":material/picture_as_pdf:", type="tertiary", width=36,
                             help=f"Изтегли № {d['number']}", on_click="ignore", key=f"pdf_{d['id']}")
