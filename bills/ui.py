"""Общи неща за страниците: форматиране, данни от кеша и малките HTML елементи."""
from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date
from html import escape

import pandas as pd
import streamlit as st

from . import gaps, ingest, insights, ledger, legacy_excel
from . import months as mm
from .config import COMMON, INBOX_DIR, SEED_FILE, SERVICES
from .store import Store
from .theme import Tokens, service_color

MINUS, NBSP = "\u2212", "\u00a0"


def is_phone() -> bool:
    """На тесен екран графиките показват по-малко месеци под оста."""
    return "Mobile" in (st.context.headers.get("User-Agent") or "")


def line(key: str, wrap: bool = False):
    """Ред с име, суми и бутони. Името се разтяга, останалото е с твърда ширина."""
    return st.container(horizontal=True, vertical_alignment="center", wrap=wrap, key=f"line_{key}",
                        gap="xxsmall" if is_phone() else "small")


# ---------- числа ----------

def num(value: float, digits: int = 2) -> str:
    """1234.5 -> '1 234,50' (десетична запетая, интервал за хилядите)"""
    text = f"{abs(value):,.{digits}f}".replace(",", NBSP).replace(".", ",")
    negative = value < 0 and text.strip("0," + NBSP)
    return (MINUS if negative else "") + text


def eur(value: float, digits: int = 2) -> str:
    return f"{num(value, digits)}{NBSP}€"


def signed(value: float, digits: int = 2, unit: str = "€") -> str:
    body = num(value, digits)
    plus = "" if body.startswith(MINUS) or not body.strip("0," + NBSP) else "+"
    return f"{plus}{body}{NBSP}{unit}"


def percent(now: float, before: float) -> str:
    return signed(100 * (now / before - 1), 0, "%").replace(NBSP, "") if before > 0 else ""


def parse_amount(text: str) -> float | None:
    """„12,50“, „12.50“, „1 234,50 €“ -> число. Полето за числа на Streamlit изяжда запетаята: 15,30 става 1530."""
    clean = re.sub(r"[\s\u00a0€]", "", text or "")
    if "," in clean and "." in clean:  # първият знак е за хилядите
        clean = clean.replace(min(",.", key=clean.rfind), "")
    clean = clean.replace(",", ".")
    return round(float(clean), 2) if re.fullmatch(r"\d+(\.\d*)?|\.\d+", clean) else None


def count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def day(d: date) -> str:
    return f"{d.day:02d}.{d.month:02d}.{d.year}"


# ---------- данни ----------

@st.cache_resource
def store() -> Store:
    return Store()


@st.cache_data(show_spinner=False)
def _documents(revision: int) -> list[dict]:
    return store().documents()


def documents() -> list[dict]:
    return _documents(store().revision())


@st.cache_data(show_spinner="Чета Excel архива…")
def _excel(key: tuple) -> tuple[pd.DataFrame, list[str]]:
    return legacy_excel.load()


def excel() -> tuple[pd.DataFrame, list[str]]:
    return _excel(legacy_excel.fingerprint())


def excel_enabled() -> bool:
    return store().get_meta("use_excel", "1") == "1"


@st.cache_data(show_spinner=False)
def _ledger(revision: int, excel_key: tuple, today: date) -> ledger.Ledger:
    s = store()
    return ledger.build(
        s.documents(), s.recurring(), s.overrides(), s.taxes(), s.expenses(),
        excel=excel()[0] if excel_key else None, today=today)


def _excel_key() -> tuple:
    return legacy_excel.fingerprint() if excel_enabled() else ()


def get_ledger() -> ledger.Ledger:
    return _ledger(store().revision(), _excel_key(), date.today())


@st.cache_data(show_spinner=False)
def _missing(revision: int, excel_key: tuple, today: date) -> dict[ledger.Pair, dict[str, gaps.Gap]]:
    return gaps.find(_ledger(revision, excel_key, today), _documents(revision))


def missing_invoices(book: ledger.Ledger, months: list[str], prop: str | None = None) -> list[gaps.Gap]:
    """Липсващите фактури за показания период, с очакваната сума."""
    found = _missing(store().revision(), _excel_key(), date.today())
    return [found[pair][m] for m in months for pair in book.missing_in(m, prop)]


def import_with_progress(action, waiting: int) -> list[ingest.Result]:
    """action(progress) внася файловете; лентата показва докъде е стигнало."""
    bar = st.progress(0.0, text=f"Чета {waiting} файла…")
    results = action(lambda i, n, name: bar.progress(i / n, text=f"{i} от {n}: {name}"))
    bar.empty()
    return results


def housekeeping() -> None:
    """При всяко отваряне: начални данни (веднъж), копие на базата (веднъж на ден), файлове от inbox/.

    След нова версия на апа: наново прочита фактурите, за които парсерът вече знае повече.
    """
    try:
        store().load_seed(SEED_FILE)
    except (ValueError, KeyError) as exc:  # сгрешен JSON; таблото пак трябва да се отвори
        st.warning(f"Началните данни в {SEED_FILE} не се четат: {exc}")
    try:
        store().backup()
        if old := ingest.outdated(store()):
            import_with_progress(lambda p: ingest.rescan_archive(store(), p, files=old), len(old))
        waiting = ingest.inbox_files(INBOX_DIR)
        results = import_with_progress(lambda p: ingest.ingest_inbox(store(), p), len(waiting)) if waiting else []
    except OSError as exc:  # права върху mount-а; таблото пак трябва да се отвори
        st.warning(f"Няма достъп до папката с данни: {exc}")
        return
    if results:
        st.session_state["last_import"] = results
        new = sum(r.status == ingest.NEW for r in results)
        skipped = f", {count(len(results) - new, 'пропусната', 'пропуснати')}" if new < len(results) else ""
        st.toast(f"От inbox: {count(new, 'нова фактура', 'нови фактури')}{skipped}", icon=":material/inbox:")


# ---------- HTML ----------

def html(body: str) -> None:
    st.html(body)


def meter(amount: float, unit: str = "") -> str:
    """Сумата като брояч. Екранните четци получават обикновен текст."""
    whole, cents = num(amount).split(",")
    drums = "".join(f"<i>{c}</i>" if c.isdigit() else f"<b>{c}</b>" for c in whole.replace(NBSP, ""))
    return (f'<div class="b-meter" role="img" aria-label="{eur(amount)} {unit}">{drums}<b>,</b>'
            + "".join(f'<i class="c">{c}</i>' for c in cents) + f"<span>€</span><small>{unit}</small></div>")


def bars(rows: list[tuple[str, float, str]]) -> str:
    """(име, сума, цвят): дължината е спрямо най-голямата сума."""
    top = max((v for _, v, _ in rows), default=0) or 1
    cells = "".join(
        f'<span>{escape(name)}</span><span><u style="width:{max(v, 0) / top * 100:.1f}%;background:{color}"></u></span>'
        f"<span>{eur(v)}</span>" for name, v, color in rows)
    return f'<div class="b-bars">{cells}</div>'


def stats(items: list[tuple[str, str, str]]) -> str:
    """(име, стойност, пояснение)"""
    return '<div class="b-stats">' + "".join(
        f"<div>{escape(label)}<b>{escape(value)}</b><small>{escape(note)}</small></div>"
        for label, value, note in items) + "</div>"


def table(header: list[str], rows: list[list[str]], total: bool = False, text: bool = False) -> str:
    """Клетките са готов HTML: подаващият екранира имената. text=True подравнява вляво всичко без последната колона."""
    head = "".join(f"<th>{escape(h)}</th>" for h in header)
    body = "".join(
        f'<tr{" class=sum" if total and i == len(rows) - 1 else ""}>' + "".join(f"<td>{c}</td>" for c in row) + "</tr>"
        for i, row in enumerate(rows))
    return (f'<div class="b-scroll"><table class="b-table{" text" if text else ""}">'
            f"<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>")


def key(t: Tokens, service: str) -> str:
    return f'<span class="b-key" style="background:{service_color(t, service)}"></span>'


def service_name(service: str) -> str:
    return SERVICES.get(service, service)


def chart_card(title: str, fig, data: pd.DataFrame, name: str, caption: str | None = None, alt: str = "",
               on_month: Callable[[str], None] | None = None, months: list[str] | None = None) -> None:
    """Всяка графика има и таблица със същите числа. on_month(месец) се вика при клик върху колоната му."""
    card = st.card(title, caption=caption)
    view = card.header_extras.segmented_control(
        "Изглед", ["Графика", "Таблица"], default="Графика", required=True,
        key=f"view_{name}", label_visibility="collapsed")
    with card:
        if view == "Таблица":
            st.dataframe(data, width="stretch", key=f"table_{name}",
                         column_config={c: st.column_config.NumberColumn(format="%.2f") for c in data.columns})
        else:
            _plot(fig, name, alt or title, on_month, months)


def _plot(fig, name: str, alt: str, on_month: Callable[[str], None] | None, months: list[str] | None) -> None:
    clicks = st.session_state.setdefault(f"clicks_{name}", 0)  # нов ключ след клик: иначе вторият само отмаркира
    key = f"chart_{name}_{clicks}"

    def picked() -> None:
        if points := st.session_state[key].selection.points:
            st.session_state[f"clicks_{name}"] += 1
            st.session_state[f"month_{name}"] = months[points[0]["point_index"]]

    with st.container(key=f"{'pick' if on_month else 'plot'}_{name}"):
        st.plotly_chart(fig, theme=None, key=key, alt=alt, on_select=picked if on_month else "ignore",
                        selection_mode="points", config={"displayModeBar": False, "scrollZoom": False})
    if month := st.session_state.pop(f"month_{name}", None):
        on_month(month)


# ---------- филтри и общи съобщения ----------

LAST_12, ALL_TIME = "12 месеца", "Всичко"


def filters(book: ledger.Ledger, *, apartments: bool = True,
            services: bool = False) -> tuple[str | None, list[str], ledger.Ledger]:
    """Един ред филтри над страницата: (апартамент, месеци, книга само с избраните разходи).

    Изборът е в адреса, така че се пази между страниците.
    """
    names = {name: k for k, name in store().properties().items()}
    years = sorted({m[:4] for m in book.months}, reverse=True)
    apartment = "Всички"
    with st.container(horizontal=True, vertical_alignment="center", gap="medium"):
        if apartments:
            apartment = st.segmented_control("Апартамент", ["Всички", *names], default="Всички", required=True, wrap=True,
                                             key="apartment", bind="query-params", label_visibility="collapsed")
        period = st.segmented_control("Период", [LAST_12, *years, ALL_TIME], default=LAST_12, required=True, wrap=True,
                                      key="period", bind="query-params", label_visibility="collapsed")
        if services:
            present = {SERVICES[s]: s for s in SERVICES if s in set(book.rows["service"])}
            chosen = st.multiselect("Разходи", list(present), placeholder="Всички разходи", key="services",
                                    bind="query-params", label_visibility="collapsed", width=220)
            book = book.only([present[name] for name in chosen]) if chosen else book
    if period == LAST_12:
        months = mm.span(mm.add(book.months[-1], -11), book.months[-1])
    elif period == ALL_TIME:
        months = book.months
    else:
        months = [m for m in mm.span(f"{period}-01", f"{period}-12") if m <= book.months[-1]]
    return names.get(apartment), months, book


def recurring_label(service: str, prop: str | None, month: str) -> str:
    """„Интернет 75 Mbps“ за един апартамент; само „Интернет“, когато са събрани няколко."""
    mine = [r for r in store().recurring() if r["service"] == service and r["property"] == prop]
    return insights.recurring_name(ledger.tariff_for(mine, month)[0]) if mine else service_name(service)


def pair_name(prop: str, service: str, names: dict[str, str], only: str | None = None) -> str:
    """„Вода, Люлин“; името на апартамента отпада, когато е избран само един."""
    return service_name(service) if only or prop == COMMON else f"{service_name(service)}, {names[prop]}"


def estimate(run: list[gaps.Gap]) -> str:
    """„8 m³ по водомер, около 12,00 €“; за няколко поредни месеца: общо."""
    if any(g.amount is None for g in run):
        return ""
    total, g = eur(sum(g.amount for g in run)), run[0]
    if not all(g.by_meter for g in run):
        return f"обикновено около {eur(g.amount)}" + (f" на месец, общо {total}" if len(run) > 1 else "")
    meter = {"water": "водомер", "electricity": "електромер"}[g.service]
    qty = round(sum(g.qty for g in run), 2)
    return f"{num(qty, 0 if g.unit == 'kWh' or qty.is_integer() else 1)} {g.unit} по {meter}, около {total}"


def missing_text(book: ledger.Ledger, months: list[str], prop: str | None = None) -> list[str]:
    """„Вода, Люлин за май 2024 (8 m³ по водомер, около 12,00 €)“"""
    names = store().properties()
    out = []
    for run in gaps.grouped(missing_invoices(book, months, prop)):
        note = estimate(run)
        out.append(f"{pair_name(run[0].property, run[0].service, names, prop)} за {mm.ranges([g.month for g in run])}"
                   + (f" ({note})" if note else ""))
    return out


def notices(book: ledger.Ledger, months: list[str], prop: str | None) -> None:
    """Това, което прави числата непълни. Мълчи, ако всичко е наред."""
    names = store().properties()
    if not get_ledger().covered:  # цялата книга: book може да е филтрирана само по телефон
        st.info("Още няма фактури, виждат се само постоянните разходи.", icon=":material/upload_file:")
        st.page_link("views/invoices.py", label="Качи фактури")
    if book.unassigned:
        st.warning(f"{len(book.unassigned)} фактури са за непознат адрес и не влизат в сметката. "
                   "Избери им апартамент в „Фактури“.", icon=":material/location_off:")
    late_pairs = sorted(book.late_services(months, prop).items(), key=lambda kv: kv[1])
    if missing := missing_text(book, months, prop):
        partial = any(not book.is_complete(m, prop) for m in months)
        st.caption(f":material/info: Липсва фактура: {'; '.join(missing)}."
                   + (" Непълните месеци не влизат в средното." if partial else ""))
    late = [f"{pair_name(*pair, names, prop)} от {mm.label(start, full=True)}"
            for pair, start in late_pairs]
    if late:
        st.caption(f":material/info: Фактурите започват по-късно: {'; '.join(late)}. "
                   "По-ранните месеци са без тази сметка и не влизат в средното.")
    rows = book.select(prop, months)
    assumed = rows[(rows["source"] == "assumed") & (rows["service"] != "tax")]
    if len(assumed):
        services = ", ".join(service_name(s) for s in SERVICES if s in set(assumed["service"]))
        st.caption(f":material/info: {services}: до {mm.label(assumed['month'].max(), full=True)} няма въведени суми "
                   "и е приета първата известна.")
    guessed = sorted({m[:4] for m in rows[(rows["service"] == "tax") & (rows["source"] == "assumed")]["month"]})
    if guessed:
        st.caption(f":material/info: Данъците за {', '.join(guessed)} още не са въведени, "
                   "ползвам последните известни. Въвеждат се в „Постоянни разходи“.")


def empty_state() -> None:
    st.title("Още няма фактури")
    st.write("Качи PDF фактури от Електрохолд, Софийска вода и Топлофикация. Доставчикът, "
             "апартаментът и месецът се разпознават сами.")
    st.page_link("views/invoices.py", label="Качи фактури", icon=":material/upload_file:")
