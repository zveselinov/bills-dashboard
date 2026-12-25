"""Договори с оператори: с кого са, докога са и кога да напомнят."""
from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta

from . import months as mm

OPERATORS = ("A1", "Yettel", "Vivacom")  # с тях започва списъкът; нататък е в базата и се допълва от интерфейса
LOOKALIKES = str.maketrans("АВЕКМНОРСТХ", "ABEKMHOPCTX")  # „А1“ на кирилица е същият оператор
REMIND_DAYS = 60       # толкова преди края таблото започва да напомня
ALARM_DAYS = (30, 7)   # напомнянията във файла за календара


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


def is_next(contract: dict, signed: date) -> bool:
    """С това начало вече е следващият договор, а не поправка на този: започва около края му или по-късно."""
    began, ended = contract["signed"], contract["expires"]
    return ended is not None and signed > mm.later(ended, -1) and (began is None or signed >= mm.later(began, 1))


def beginnings(contracts: list[dict]) -> dict[tuple[str, str], str]:
    """(апартамент, услуга) -> януари на годината, в която започва първият договор."""
    out: dict[tuple[str, str], str] = {}
    for c in contracts:
        if c["signed"]:
            pair, year = (c["property"], c["service"]), f"{c['signed'].year}-01"
            out[pair] = min(out.get(pair, year), year)
    return out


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
