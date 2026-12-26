"""Договори с оператори: с кого са, докога са и кога да напомнят."""
from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta

from . import months as mm

OPERATORS = ("A1", "Yettel", "Vivacom")  # с тях започва списъкът; нататък е в базата и се допълва от интерфейса
LOOKALIKES = str.maketrans("АВЕКМНОРСТХ", "ABEKMHOPCTX")  # „А1“ на кирилица е същият оператор
REMIND_DAYS = 60       # толкова преди края таблото започва да напомня
ALARM_DAYS = (30, 7)   # напомнянията във файла за календара
SETTLING_IN = 3        # до толкова месеца след първата сметка договорът е първият в новото жилище


def plain(operator: str) -> str:
    """Името без разликите, които не го правят друг оператор: главни букви, интервали, еднакви букви от двете азбуки."""
    return "".join(operator.split()).upper().translate(LOOKALIKES)


def same_operator(name: str, known: Iterable[str]) -> str:
    """Както вече е записан: „vivacom“ и „А1“ на кирилица не са нови оператори. Непознатият остава, както е написан."""
    return next((o for o in known if plain(o) == plain(name)), " ".join(name.split()))


def begins(contract: dict) -> date:
    """Кога започва, за да се подредят. Без въведено начало: година преди края си, а безсрочният е от винаги."""
    return contract["signed"] or (start_before(contract["expires"], 12) if contract["expires"] else date.min)


def history(contracts: list[dict], service: str, prop: str) -> list[dict]:
    """Договорите за една услуга, най-старият е първи."""
    mine = [c for c in contracts if (c["service"], c["property"]) == (service, prop)]
    return sorted(mine, key=lambda c: (begins(c), c["id"]))


def current(contracts: list[dict], service: str, prop: str, today: date) -> dict | None:
    """Последният, който вече е започнал. Изтекъл договор остава текущ, докато не се въведе нов."""
    mine = history(contracts, service, prop)
    started = [c for c in mine if begins(c) <= today]
    return started[-1] if started else (mine[0] if mine else None)


def running(contracts: list[dict], service: str, prop: str, month: str) -> dict | None:
    """Договорът, който действа през месеца. Ако се сменя в средата му, е досегашният."""
    first, last = mm.bounds(month)
    return next((c for c in history(contracts, service, prop)
                 if begins(c) <= last and (c["expires"] is None or c["expires"] >= first)), None)


def following(contracts: list[dict], contract: dict) -> dict | None:
    """Вече въведеният следващ договор за същата услуга: подновен предварително, няма за какво да се напомня."""
    mine = history(contracts, contract["service"], contract["property"])
    return next(iter(mine[mine.index(contract) + 1:]), None)


def runs_until(contracts: list[dict], service: str, prop: str) -> date | None:
    """Краят на последния договор, и ако той още не е започнал. None: безсрочен е или няма въведен."""
    mine = history(contracts, service, prop)
    return mine[-1]["expires"] if mine else None


def first_bill(signed: date) -> str:
    """Месецът на първата сметка по договора. Правилото е като за всяка фактура, виж months.pieces().

    Договор от 16.04 започва със сметката 16.04 – 15.05, тоест май. Април е последният месец на предишния.
    """
    return mm.of(mm.later(signed, 1) - timedelta(days=11))


def last_bill(expires: date) -> str:
    """Месецът на последната сметка. С first_bill() договор за 24 месеца има точно 24 сметки."""
    return mm.of(expires - timedelta(days=10))


def end_after(signed: date, months: int) -> date:
    """Последният ден на договор за толкова месеца: 16.04.2025 + 24 = 15.04.2027."""
    return mm.later(signed, months) - timedelta(days=1)


def start_before(expires: date, months: int) -> date:
    """Първият ден на договор за толкова месеца, който свършва тогава: 15.04.2027 - 24 = 16.04.2025."""
    return mm.later(expires + timedelta(days=1), -months)


def renewed_from(contract: dict, signed: date | None, expires: date | None) -> date | None:
    """Откога е следващият договор, ако с тези дати е въведен вече той. None: само поправка на този.

    Преместен напред край при същото начало е подновяване от деня след стария край. Ново начало е следващ договор, ако е
    около този край или по-късно.
    """
    began, ended = contract["signed"], contract["expires"]
    if ended is None or (expires is not None and expires < mm.later(ended, 1)):
        return None
    if signed == began:
        return None if expires is None else ended + timedelta(days=1)
    return signed if signed and signed > mm.later(ended, -1) and (began is None or signed >= mm.later(began, 1)) else None


def _first(contracts: list[dict], service: str, prop: str) -> date | None:
    """Началото на първия договор, ако е въведено."""
    return min((c["signed"] for c in history(contracts, service, prop) if c["signed"]), default=None)


def first_year(contracts: list[dict], service: str, prop: str) -> str:
    """Януари на годината, в която започва първият договор. Празно: не се знае."""
    signed = _first(contracts, service, prop)
    return f"{signed.year}-01" if signed else ""


def service_start(contracts: list[dict], service: str, prop: str, flat: str) -> str:
    """От кой месец услугата я има в апартамента. flat: първият месец със сметки за него.

    Договор, започнал скоро след това, е първият в новото жилище и преди него няма какво да се приема. По-късен договор
    не значи, че дотогава услугата я е нямало.
    """
    signed = _first(contracts, service, prop)
    month = first_bill(signed) if signed else ""
    return month if flat < month <= mm.add(flat, SETTLING_IN) else flat


def operator_in(contracts: list[dict], service: str, prop: str, month: str) -> str:
    """По чий договор е сметката за месеца. Без дата на подписване за минали месеци не се знае."""
    signed = [c for c in history(contracts, service, prop) if c["signed"] and first_bill(c["signed"]) <= month]
    return signed[-1]["operator"] if signed else ""


def ending(contracts: list[dict], today: date) -> list[dict]:
    """Действащите договори с крайна дата, първо този, който изтича най-скоро."""
    pairs = dict.fromkeys((c["service"], c["property"]) for c in contracts)
    now = [current(contracts, *pair, today) for pair in pairs]
    return sorted((c for c in now if c["expires"]), key=lambda c: c["expires"])


def is_urgent(contracts: list[dict], contract: dict, today: date) -> bool:
    """Изтича скоро или вече е изтекъл, а нов няма."""
    return (contract["expires"] is not None and (contract["expires"] - today).days <= REMIND_DAYS
            and following(contracts, contract) is None)


def whole_months(start: date, end: date) -> int:
    """29.02 + 12 месеца е 28.02: и там месецът е цял."""
    months = (end.year - start.year) * 12 + end.month - start.month
    return months - (mm.later(start, months) > end)


def term(signed: date, expires: date) -> int:
    """За колко месеца е договорът. Последният ден влиза: 16.04.2025 – 15.04.2027 са 24 месеца, а не 23."""
    return whole_months(signed, expires + timedelta(days=1))


def length(signed: date, expires: date) -> str:
    """„24 месеца“, „6 месеца и 10 дни“"""
    months = term(signed, expires)
    days = (expires - mm.later(signed, months)).days + 1
    parts = [f"{n} {one if n == 1 else many}" for n, one, many in ((months, "месец", "месеца"), (days, "ден", "дни")) if n]
    return " и ".join(parts)


def left(expires: date, today: date) -> str:
    """„още 80 дни“, „още 14 месеца“, „изтече преди 5 дни“"""
    days = (expires - today).days
    if days < 0:
        return "изтече вчера" if days == -1 else f"изтече преди {-days} дни"
    if days <= 1:
        return ("изтича днес", "изтича утре")[days]
    return f"още {days} дни" if days <= 90 else f"още {whole_months(today, expires)} месеца"


# ---------- файл за календара ----------

def calendar(contract: dict, title: str) -> bytes:
    """iCalendar: целодневно събитие в деня на изтичането, с напомняния месец и седмица по-рано."""
    day: date = contract["expires"]
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//bills-dashboard//BG", "METHOD:PUBLISH", "BEGIN:VEVENT",
             f"UID:{contract['service']}-{contract['property']}-{day:%Y%m%d}@bills-dashboard",
             f"DTSTAMP:{date.today():%Y%m%d}T000000Z", f"DTSTART;VALUE=DATE:{day:%Y%m%d}",
             f"DTEND;VALUE=DATE:{day + timedelta(days=1):%Y%m%d}", f"SUMMARY:{_escaped(title)}", "TRANSP:TRANSPARENT"]
    for days in ALARM_DAYS:
        lines += ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_escaped(title)}", f"TRIGGER:-P{days}D", "END:VALARM"]
    lines += ["END:VEVENT", "END:VCALENDAR", ""]
    return "\r\n".join(_folded(line) for line in lines).encode()


def _escaped(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", " ")


def _folded(line: str) -> str:
    """Редовете са до 75 байта (RFC 5545), а кирилицата е по два байта на буква."""
    out, size = "", 0
    for char in line:
        width = len(char.encode())
        if size + width > 74:
            out, size = out + "\r\n ", 1
        out, size = out + char, size + width
    return out
