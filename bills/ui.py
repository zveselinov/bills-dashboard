"""Общи неща за страниците: форматиране, данни от кеша и малките HTML елементи."""
from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from html import escape
from itertools import zip_longest
from pathlib import Path

import pandas as pd
import streamlit as st

from . import addresses, contracts, gaps, ingest, insights, ledger, legacy_excel, library, payments
from . import months as mm
from .config import (
    BACKUP,
    BGN_PER_EUR,
    COMMON,
    INVOICES_DIR,
    MONTHS_FULL,
    OLD_ARCHIVE_DIR,
    OLD_BACKUP_DIR,
    SEED_FILE,
    SERVICES,
    WEEKDAYS,
)
from .store import Revision, Store
from .theme import Tokens, service_color

MINUS, NBSP = "\u2212", "\u00a0"
SCAN_EVERY = 15  # секунди: иначе всеки клик обикаля папката с фактурите
KEPT = 3         # толкова версии на данните стоят в паметта: всеки запис и всеки нов ден правят нова


def is_phone() -> bool:
    """На тесен екран графиките показват по-малко месеци под оста. Пита се десетки пъти на страница, затова се помни."""
    if "on_phone" not in st.session_state:
        st.session_state["on_phone"] = "Mobile" in (st.context.headers.get("User-Agent") or "")
    return st.session_state["on_phone"]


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


PLACES = {"kWh": 0, "m³": 1, "MWh": 3}


def measure(value: float, unit: str, digits: int | None = None) -> str:
    """Количество в мярката от фактурата: „150 kWh“, „4 m³“, „4,5 m³“, „0,850 MWh“"""
    places = PLACES[unit] if digits is None else digits
    if unit == "m³" and abs(value - round(value)) < 0.05:  # водомерът показва цели кубици
        places = 0
    return f"{num(value, places)}{NBSP}{unit}"


def percent(now: float, before: float, digits: int = 0) -> str:
    return signed(100 * (now / before - 1), digits, "%").replace(NBSP, "") if before > 0 else ""


def parse_amount(text: str) -> float | None:
    """„12,50“, „12.50“, „1 234,50 €“ -> число; „22 лв“ се обръща в евро, за суми отпреди 2026.

    Полето за числа на Streamlit изяжда запетаята: 15,30 става 1530.
    """
    if leva := re.fullmatch(r"(.*\d)\s*(?:лв|лева|bgn)\.?\s*", text or "", re.I):
        amount = parse_amount(leva[1])
        return None if amount is None else round(amount / BGN_PER_EUR, 2)
    clean = re.sub(r"[\s\u00a0€]", "", text or "")
    if "," in clean and "." in clean:  # първият знак е за хилядите
        clean = clean.replace(min(",.", key=clean.rfind), "")
    clean = clean.replace(",", ".")
    return round(float(clean), 2) if re.fullmatch(r"\d+(\.\d*)?|\.\d+", clean) else None


def count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def day(d: date) -> str:
    return f"{d.day:02d}.{d.month:02d}.{d.year}"


def period(start: date, end: date) -> str:
    """„10.03 – 09.04.2026“, а през Нова година „20.12.2025 – 19.01.2026“"""
    return f"{f'{start:%d.%m}' if start.year == end.year else day(start)} – {day(end)}"


def long_day(d: date) -> str:
    """„14 март 2027, неделя“"""
    return f"{d.day} {MONTHS_FULL[d.month - 1]} {d.year}, {WEEKDAYS[d.weekday()]}"


# ---------- данни ----------

@st.cache_resource
def store() -> Store:
    return Store()


@dataclass
class Folder:
    """Какво е видяно в папките при последната проверка. Страниците гледат тук и никога не чакат мрежата."""
    excel: tuple                                   # старите .xlsx, виж legacy_excel.fingerprint()
    online: bool = True                            # фактурите се четат
    problem: str | None = None                     # какво пречи, ако има нещо
    lost: list[str] = field(default_factory=list)  # номерата на фактурите, чийто PDF го няма


@st.cache_resource(show_spinner=False)
def folder() -> Folder:
    return Folder(legacy_excel.fingerprint())


def has_pdf(doc: dict) -> bool:
    return folder().online and bool(doc["stored_path"]) and doc["number"] not in folder().lost


# Книгата и фактурите са едни и същи обекти за всички отворени страници, а не копия: само се четат

@st.cache_resource(show_spinner=False, max_entries=KEPT)
def _documents(revision: Revision) -> list[dict]:
    return store().documents()


def documents() -> list[dict]:
    return _documents(store().revision())


@st.cache_resource(show_spinner=False, max_entries=KEPT)
def _measured(revision: Revision) -> dict:
    return {}


def measured(count: Callable, *args):
    """count(фактурите, ...) от usage и insights. До следващата фактура отговорът е същият и не се смята пак."""
    known, asked = _measured(store().revision()), (count.__name__, *args)
    if asked not in known:
        known[asked] = count(documents(), *args)
    return known[asked]


@st.cache_resource(show_spinner="Чета Excel архива…", max_entries=KEPT)
def _excel(key: tuple) -> tuple[pd.DataFrame, list[str]]:
    return legacy_excel.load()


def excel() -> tuple[pd.DataFrame, list[str]]:
    return _excel(folder().excel)


def excel_enabled() -> bool:
    return store().get_meta("use_excel", "1") == "1"


@st.cache_resource(show_spinner=False, max_entries=KEPT)
def _ledger(revision: Revision, excel_key: tuple, today: date) -> ledger.Ledger:
    s = store()
    return ledger.build(
        _documents(revision), s.recurring(), s.overrides(), s.taxes(), s.expenses(),
        excel=excel()[0] if excel_key else None, today=today, agreements=s.contracts())


def _excel_key() -> tuple:
    return folder().excel if excel_enabled() else ()


def get_ledger() -> ledger.Ledger:
    return _ledger(store().revision(), _excel_key(), date.today())


def payments_of(service: str, prop: str, overrides: payments.Overrides | None = None) -> dict[str, payments.Payment]:
    """месец -> платено или очаквано до края на договора. overrides: вместо записаните ръчни суми, виж payments.history()."""
    s = store()
    return payments.history(
        service, prop, s.recurring(), s.overrides() if overrides is None else overrides,
        excel()[0] if excel_enabled() else None, s.contracts(), get_ledger().starts.get(prop, ""), date.today())


@st.cache_resource(show_spinner=False, max_entries=KEPT)
def _missing(revision: Revision, excel_key: tuple, today: date) -> dict[ledger.Pair, dict[str, gaps.Gap]]:
    return gaps.find(_ledger(revision, excel_key, today), _documents(revision), today)


@st.cache_resource(show_spinner=False, max_entries=KEPT)
def _spikes(revision: Revision) -> list[insights.Spike]:
    return [spike for prop in store().properties() for spike in insights.spikes(_documents(revision), prop)]


def spikes(prop: str | None = None) -> list[insights.Spike]:
    """Необичайното потребление през последния месец на всяка услуга."""
    return [x for x in _spikes(store().revision()) if prop in (None, x.property)]


def without_invoice(book: ledger.Ledger, months: list[str], prop: str | None = None) -> list[gaps.Gap]:
    """Месеците без фактура за показания период, с очакваната сума: и липсващите, и тези, които още се чакат."""
    found = _missing(store().revision(), _excel_key(), date.today())
    return [found[pair][m] for m in months for pair in book.missing_in(m, prop)]


def missing_invoices(book: ledger.Ledger, months: list[str], prop: str | None = None) -> list[gaps.Gap]:
    """Само липсващите: тези, които вече трябваше да са дошли."""
    return [g for g in without_invoice(book, months, prop) if not g.awaited]


def unknown_addresses() -> list[list[dict]]:
    """Партидите без апартамент, събрани по жилище: за тока и водата на новия се пита веднъж. Последно качените са първи."""
    waiting = {(a["provider"], a["account"]): a for a in store().accounts() if a["property"] is None}
    last = {key: max((d["id"] for d in documents() if (d["provider"], d["account"]) == key), default=0) for key in waiting}
    homes = addresses.together((key, waiting[key]["address"]) for key in sorted(waiting, key=last.get, reverse=True))
    return [[waiting[key] for key in sorted(home)] for home in homes]


def import_with_progress(action, waiting: int, doing: str = "Чета", place=st) -> list[ingest.Result]:
    """action(progress) обработва файловете; лентата показва докъде е стигнало."""
    bar = place.progress(0.0, text=f"{doing}: {count(waiting, 'файл', 'файла')}")
    results = action(lambda i, n, name: bar.progress(i / n, text=f"{doing} {i} от {n}: {name}"))
    bar.empty()
    return results


def prepare() -> None:
    """Преди страницата: началните данни (веднъж) и мястото за съобщенията за папката."""
    try:
        store().load_seed(SEED_FILE)
    except (ValueError, KeyError) as exc:  # сгрешен JSON; таблото пак трябва да се отвори
        st.warning(f"Началните данни в {SEED_FILE} не се четат: {exc}")
    st.session_state["notice"] = st.empty()
    _tell(folder().problem)
    if not documents():  # първо отваряне: няма какво да се покаже, преди да се прочете папката
        housekeeping()


def _tell(problem: str | None) -> None:
    if problem:
        st.session_state["notice"].error(problem, icon=":material/folder_off:")
    else:
        st.session_state["notice"].empty()


def housekeeping() -> None:
    """Копие на базата (веднъж на ден) и новото в папката с фактурите.

    Чак след страницата: папката може да е на заспал NAS, който отговаря след секунди, а сумите са в базата.
    """
    state = st.session_state
    if time.monotonic() - state.get("folder_checked", -SCAN_EVERY) < SCAN_EVERY:
        return
    seen, before = folder(), (store().revision(), folder().excel)
    seen.problem = _tidy_folder(seen, state["notice"])
    seen.excel = legacy_excel.fingerprint()
    _tell(seen.problem)
    state["folder_checked"] = time.monotonic()
    if (store().revision(), seen.excel) != before:
        st.rerun()


def window(title: str, content: Callable, *args, width: str = "small") -> None:
    """Прозорец. Затворен без „Запази“ забравя написаното: иначе недописаното би чакало там следващия път.

    Папката се проверява чак после, защото презареждането заради нова фактура би го затворило.
    """
    st.session_state["folder_checked"] = time.monotonic()
    st.dialog(title, width=width, on_dismiss="rerun")(content)(*args)


def stop() -> None:
    """Край на страница, която няма какво повече да покаже. Вместо st.stop(), за да се погледне и тогава в папката."""
    housekeeping()
    st.stop()


def _tidy_folder(seen: Folder, place) -> str | None:
    """Връща какво пречи на папката с фактурите, ако има нещо. Таблото трябва да се отвори и без нея.

    place: къде се показва докъде е стигнало четенето.
    """
    s, seen.online, seen.lost = store(), library.answers(), []
    reason = library.problem()
    try:
        copy = s.backup(OLD_BACKUP_DIR if reason else INVOICES_DIR / BACKUP)
        if copy and reason is None:
            library.adopt(copy.parent)
            library.adopt(copy)
        if not seen.online:
            return (f"Папката `{INVOICES_DIR}` не отговаря, може би сървърът ѝ е изключен. Сумите са от базата и са "
                    "наред, само PDF-ите ги няма. Качените сега фактури ще отидат там, щом се върне.")
        if reason is None and (waiting := ingest.leftovers()) and (
                moved := import_with_progress(lambda p: ingest.relocate(s, p), len(waiting), "Премествам", place)):
            st.toast(f"{count(moved, 'PDF е преместен', 'PDF-а са преместени')} в {INVOICES_DIR}",
                     icon=":material/drive_file_move:", duration="long")
        if old := ingest.outdated(s):  # нова версия на апа знае повече за старите фактури
            import_with_progress(lambda p: ingest.read_again(s, p, old), len(old), "Прочитам наново", place)
        there = library.pdfs()
        fresh, gone = ingest.unread(s, there)
        results = import_with_progress(lambda p: ingest.scan(s, p), len(fresh), place=place) if fresh or gone else []
        lost = ingest.without_pdf(s, library.pdfs() if results else there)
    except OSError as exc:
        seen.online = False
        return f"Папката `{INVOICES_DIR}` не се чете: {exc.strerror or exc}"
    if results := [r for r in results if r.status != ingest.KNOWN]:
        st.session_state["last_import"] = results
        new = sum(r.status == ingest.NEW for r in results)
        skipped = f", {count(len(results) - new, 'пропусната', 'пропуснати')}" if new < len(results) else ""
        st.toast(f"От папката: {count(new, 'нова фактура', 'нови фактури')}{skipped}", icon=":material/folder_open:")
    if reason:
        stay = "" if INVOICES_DIR == OLD_ARCHIVE_DIR else f" Дотогава фактурите са в `{OLD_ARCHIVE_DIR}`."
        return f"Апът не може да пише в `{INVOICES_DIR}`: {reason}.{stay}"
    seen.lost = [d["number"] for d in lost]
    if lost and len(lost) == len(documents()):
        return f"В `{INVOICES_DIR}` няма нито един от {len(lost)} PDF-а. Закачен ли е дискът?"
    return None


def upload_folder() -> Path:
    """Където отиват качените файлове: старото място, докато в новото не може да се пише."""
    if library.problem() is None:
        return INVOICES_DIR
    OLD_ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    return OLD_ARCHIVE_DIR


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


def stats(items: list[tuple[str, str, str]], colors: list[str] | None = None, even: bool = False) -> str:
    """(име, стойност, пояснение); colors: цветът, с който всяко от имената е на графиката до него; even: по две на ред."""
    marks = [f'<span class="b-key" style="background:{c}"></span>' for c in colors or ()]
    return f'<div class="b-stats{" even" if even else ""}">' + "".join(
        f"<div>{mark}{escape(label)}<b>{escape(value)}</b><small>{escape(note)}</small></div>"
        for mark, (label, value, note) in zip_longest(marks, items, fillvalue="")) + "</div>"


def table(header: list[str], rows: list[list[str]], total: bool = False, text: bool = False, tight: bool = False) -> str:
    """Клетките са готов HTML: подаващият екранира имената.

    text: всичко без последната колона е вляво. tight: първата колона е тясна и на телефон.
    """
    head = "".join(f"<th>{escape(h)}</th>" for h in header)
    body = "".join(
        f'<tr{" class=sum" if total and i == len(rows) - 1 else ""}>' + "".join(f"<td>{c}</td>" for c in row) + "</tr>"
        for i, row in enumerate(rows))
    kind = "b-table" + (" text" if text else "") + (" tight" if tight else "")
    return (f'<div class="b-scroll"><table class="{kind}">'
            f"<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>")


def key(t: Tokens, service: str) -> str:
    return f'<span class="b-key" style="background:{service_color(t, service)}"></span>'


def service_name(service: str) -> str:
    return SERVICES.get(service, service)


def chart_card(title: str, fig: Callable, data: Callable[[], pd.DataFrame], name: str, caption: str | None = None,
               alt: str = "", on_month: Callable[[str], None] | None = None, months: list[str] | None = None,
               digits: int | dict[str, int] = 2, lead: str = "", aside: Callable[[], None] | None = None,
               wide: bool = False, card=None) -> None:
    """Всяка графика има и таблица със същите числа. От fig() и data() се вика само това, което се гледа.

    on_month(месец) се вика при клик върху колоната му.

    lead: HTML над графиката. aside(): нещо към нея, вдясно в широка карта (wide) и отдолу в тясна.
    card: вече отворена карта, ако над графиката има и друго.
    """
    card = card or st.card(title, caption=caption)
    view = card.header_extras.segmented_control(
        "Изглед", ["Графика", "Таблица"], default="Графика", required=True,
        key=f"view_{name}", label_visibility="collapsed")

    def draw() -> None:
        if view == "Таблица":
            _table(data(), name, digits)
        else:
            _plot(fig(), name, alt or title, on_month, months)

    with card:
        if lead:
            html(lead)
        if aside and wide and view != "Таблица":  # таблицата иска цялата ширина
            left, right = st.columns([1.6, 1], gap="large")
            with left:
                draw()
            with right:
                aside()
        else:
            draw()
            if aside:
                aside()


def _table(data: pd.DataFrame, name: str, digits: int | dict[str, int]) -> None:
    """Числата са като навсякъде другаде: с десетична запетая и празно, където няма данни."""
    def text_of(column: str) -> list[str]:
        places = digits.get(column, 2) if isinstance(digits, dict) else digits
        return ["" if pd.isna(v) else num(v, places) for v in data[column]]

    text = pd.DataFrame({c: text_of(c) for c in data}, index=data.index)
    longest = max((len(str(label)) for label in text.index), default=0)
    height = 38 + 35 * len(text) if len(text) <= 16 else 38 + 35 * 16 + 17  # половин ред подсказва, че има още
    st.dataframe(text, width="stretch", height=height, key=f"table_{name}",
                 column_config={"_index": st.column_config.TextColumn(width=24 + 8 * longest),
                                **{c: st.column_config.TextColumn(alignment="right") for c in text}})


def _plot(fig, name: str, alt: str, on_month: Callable[[str], None] | None, months: list[str] | None) -> None:
    clicks = st.session_state.setdefault(f"clicks_{name}", 0)  # нов ключ след клик: иначе вторият само отмаркира
    key = f"chart_{name}_{clicks}"

    def picked() -> None:
        if points := st.session_state[key].selection.points:
            st.session_state[f"clicks_{name}"] += 1
            st.session_state[f"month_{name}"] = months[points[0]["point_index"]]

    if is_phone():  # с пръст Plotly избира предишния докоснат месец, а не този: там остава само подсказката
        on_month = None
    with st.container(key=f"{'pick' if on_month else 'plot'}_{name}"):
        st.plotly_chart(fig, theme=None, key=key, alt=alt, on_select=picked if on_month else "ignore",
                        selection_mode="points", config={"displayModeBar": False, "scrollZoom": False})
    if month := st.session_state.pop(f"month_{name}", None):
        on_month(month)


def by_service(amounts: dict[str, dict[str, float]]) -> pd.DataFrame:
    """Таблицата към графиката по месеци, със сбор за периода най-отдолу. amounts: месец -> услуга -> €."""
    present = [s for s in SERVICES if any(s in services for services in amounts.values())]
    data = pd.DataFrame([[services.get(s) for s in present] for services in amounts.values()], dtype=float,
                        columns=[SERVICES[s] for s in present], index=pd.Index(map(mm.label, amounts), name="Месец"))
    data["Общо"] = data.sum(axis=1)
    if len(data) > 1:
        data.loc["Общо"] = data.sum()
    return data


# ---------- филтри и общи съобщения ----------

LAST_12, ALL_TIME, EVERYONE = "12 месеца", "Всичко", "Всички"


def _choice(label: str, key: str, options: list[str]) -> str:
    """Бутони за избор над страницата.

    Изборът идва от предишната страница. Streamlit го пренася сам, но само ако е с клик: след презареждане или отваряне
    по адрес „Люлин“ в таблото ставаше „Всички“ в „Потребление“. Влиза и в адреса, за да остане след ново презареждане.
    """
    state = st.session_state
    if state.get(f"visit_{key}") != state.get("visit"):  # страницата току-що е отворена
        state[f"visit_{key}"] = state.get("visit")
        if (kept := state.get(f"kept_{key}")) in options and key not in st.query_params:
            state[key] = kept
            if kept != options[0]:
                st.query_params[key] = kept
    value = st.segmented_control(label, options, default=options[0], required=True, wrap=True, key=key, bind="query-params",
                                 label_visibility="collapsed")
    state[f"kept_{key}"] = value
    return value


def choose_apartment() -> str | None:
    """Ключът на избрания апартамент; None са всички."""
    names = {name: k for k, name in store().properties().items()}
    return names.get(_choice("Апартамент", "apartment", [EVERYONE, *names]))


def choose_services(book: ledger.Ledger) -> ledger.Ledger:
    """Книгата само с избраните разходи."""
    found = set(book.rows["service"])
    present = {SERVICES[s]: s for s in SERVICES if s in found}
    chosen = st.multiselect("Разходи", list(present), placeholder="Всички разходи", key="services", bind="query-params",
                            label_visibility="collapsed", width=220)
    return book.only([present[name] for name in chosen]) if chosen else book


@dataclass(frozen=True)
class Period:
    """Избраният период."""
    choice: str
    months: list[str]  # на графиката, заедно с последния месец, дори да е само започнат
    whole: list[str]   # без него: „12 месеца“ са последните, за които са дошли сметките

    def ending(self, last: str) -> list[str]:
        """„12 месеца“ до избран месец: всяка услуга си има последна фактура."""
        return mm.span(mm.add(last, -11), last) if self.choice == LAST_12 else self.months


def choose_period(book: ledger.Ledger, prop: str | None = None) -> Period:
    years = sorted({m[:4] for m in book.months}, reverse=True)
    choice = _choice("Период", "period", [LAST_12, *years, ALL_TIME])
    if choice == LAST_12:
        whole = book.last_year(prop)
        return Period(choice, mm.span(whole[0], book.months[-1]), whole)
    months = book.months if choice == ALL_TIME else [
        m for m in mm.span(f"{choice}-01", f"{choice}-12") if m <= book.months[-1]]
    return Period(choice, months, months)


def filters(book: ledger.Ledger) -> tuple[str | None, Period]:
    """Апартамент и период на един ред над страницата."""
    with st.container(horizontal=True, vertical_alignment="center", gap="medium"):
        prop = choose_apartment()
        return prop, choose_period(book, prop)


def recurring_label(service: str, prop: str | None, month: str) -> str:
    """„Интернет 75 Mbps“ и „Телефон A1“; само „Интернет“, когато са събрани няколко апартамента."""
    mine = [r for r in store().recurring() if r["service"] == service and prop in (None, r["property"])]
    if len(owners := {r["property"] for r in mine}) != 1:
        return service_name(service)
    operator = contracts.operator_in(store().contracts(), service, *owners, month)
    return insights.recurring_name(ledger.tariff_for(mine, month)[0], operator)


def pair_name(prop: str, service: str, names: dict[str, str], only: str | None = None) -> str:
    """„Вода, Люлин“; името на апартамента отпада, когато е избран само един."""
    return service_name(service) if only or prop == COMMON else f"{service_name(service)}, {names[prop]}"


def contract_subject(contract: dict) -> str:
    """За какво е договорът: „Телефон“, „Интернет Люлин“."""
    where = "" if contract["property"] == COMMON else f" {store().properties()[contract['property']]}"
    return SERVICES[contract["service"]] + where


def estimate(run: list[gaps.Gap]) -> str:
    """„8 m³ по водомер, около 12,00 €“; за няколко поредни месеца: общо."""
    if any(g.amount is None for g in run):
        return ""
    total, g = eur(sum(g.amount for g in run)), run[0]
    if not all(g.by_meter for g in run):
        return f"обикновено около {eur(g.amount)}" + (f" на месец, общо {total}" if len(run) > 1 else "")
    meter = {"water": "водомер", "electricity": "електромер"}[g.service]
    return f"{measure(sum(g.qty for g in run), g.unit)} по {meter}, около {total}"


def missing_text(items: list[gaps.Gap], prop: str | None = None) -> list[str]:
    """„Вода, Люлин за май 2024 (8 m³ по водомер, около 12,00 €)“"""
    names = store().properties()
    out = []
    for run in gaps.grouped(items):
        note = estimate(run)
        out.append(f"{pair_name(run[0].property, run[0].service, names, prop)} за {mm.ranges([g.month for g in run])}"
                   + (f" ({note})" if note else ""))
    return out


def notices(book: ledger.Ledger, months: list[str], prop: str | None) -> None:
    """Под графиката: коя фактура липсва и кои суми са приети, а не въведени. Мълчи, ако всичко е наред."""
    names, starts, told = store().properties(), get_ledger().starts, []
    if absent := missing_invoices(book, months, prop):
        told.append(f"Липсва фактура: {'; '.join(missing_text(absent, prop))}.")
    if late := sorted(book.late_services(months, prop).items(), key=lambda kv: kv[1]):
        since = "; ".join(f"{pair_name(*pair, names, prop)} от {mm.label(start, full=True)}" for pair, start in late)
        told.append(f"Фактурите започват по-късно: {since}.")

    early = [(s, m) for p, s, m in book.assumed if m in months and s != "tax" and prop in (None, p)]
    accepted, until = {s for s, _ in early}, [m for _, m in early]
    years = {int(m[:4]) for m in months} if "tax" in book.services else ()
    taxed = {(y, known) for y in years for item in store().taxes() if prop in (None, item["property"])
             and (known := ledger.tax_year(item, y, starts.get(item["property"], ""))) not in (None, y)}
    if before := [y for y, known in taxed if known > y]:
        accepted.add("tax")
        until.append(min(f"{max(before)}-12", months[-1]))
    if accepted:
        mine = [service_name(s).lower() for s in SERVICES if s in accepted]
        told.append(f"До {mm.label(max(until), full=True)} няма въведена сума за {listed(mine)}: приета е първата след "
                    "това.")
    if after := sorted((y, known) for y, known in taxed if known < y):
        years = listed(list(dict.fromkeys(str(y) for y, _ in after)))
        told.append(f"Данъците за {years} още не са въведени и са колкото за {after[0][1]}.")
    if told:
        st.caption(f":material/info: {' '.join(told)}")


def listed(words: list[str]) -> str:
    """„ток, вода и парно“"""
    return " и ".join([", ".join(words[:-1]), words[-1]] if len(words) > 1 else words)


def empty_state() -> None:
    st.title("Още няма фактури")
    st.write("Качи PDF фактури от Електрохолд, Софийска вода и Топлофикация. Доставчикът, "
             "апартаментът и месецът се разпознават сами.")
    st.page_link("views/invoices.py", label="Качи фактури", icon=":material/upload_file:")
