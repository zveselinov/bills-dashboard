"""Електрохолд Продажби: фактура за ток."""
from __future__ import annotations

import re
from collections.abc import Iterator

from .common import CREDIT_NOTE, DEBIT_NOTE, INVOICE, Bill, bg_number, find, to_date, validate

PROVIDER = "electrohold"
VERSION = 2  # 2: и показанията на електромера
DATE = r"(\d{2}\.\d{2}\.\d{4})"


def matches(text: str) -> bool:
    return "Електрохолд Продажби" in text and "електрическа енергия" in text


def parse(text: str) -> Bill:
    head = find(rf"№\s*(\d{{8,12}})\s*/\s*{DATE}", text, "номер / дата на фактурата")
    title = text[:head.start()].upper()
    doc_type = CREDIT_NOTE if "КРЕДИТНО" in title else DEBIT_NOTE if "ДЕБИТНО" in title else INVOICE

    period = find(rf"Снабдяване/Разпределение с електрическа енергия\s+от\s+{DATE}\s+до\s+{DATE}", text) \
        or find(rf"Консумирана електрическа енергия\s+от\s+{DATE}\s+до\s+{DATE}", text, "отчетен период")

    # При смяна на цената вътре в периода има по два реда за дневна/нощна
    tariffs = []
    for label, kwh, rate, amount in re.findall(
            r"^Активна енергия\s+(\D*?)\s*(\d[\d ]*?)\s+(\d+,\d{4,6})\s+(-?[\d. ]+,\d{2})$", text, re.M):
        tariffs.append({"tariff": label.strip() or "Дневна", "kwh": bg_number(kwh),
                        "rate": bg_number(rate), "amount": bg_number(amount)})

    kwh = sum(t["kwh"] for t in tariffs)
    # Електромерът е независима проверка на тарифните редове
    metered = sum(bg_number(x) for x in re.findall(r"^Общо\s+(\d[\d ]*)$", text, re.M))

    total = bg_number(find(r"Обща стойност на сделката\s+(-?[\d. ]+,\d{2})", text, "обща стойност").group(1))
    net = bg_number(find(r"^Данъчна основа\s+(-?[\d. ]+,\d{2})", text, "данъчна основа").group(1))
    vat = bg_number(find(r"^ДДС\s+\d+\s*%\s+(-?[\d. ]+,\d{2})", text, "ДДС").group(1))
    energy = find(r"Обща стойност за снабдяване\s+(-?[\d. ]+,\d{2})", text)
    network = find(r"Обща стойност за разпределение\s+(-?[\d. ]+,\d{2})", text)
    refund = find(r"Възстановена сума от предходен период\s+\(-\)\s*([\d. ]+,\d{2})", text)
    due = find(rf"Срок за плащане на фактурата\s+от\s+{DATE}\s+до\s+{DATE}", text)

    bill = Bill(
        provider=PROVIDER, doc_type=doc_type,
        number=head.group(1), issue_date=to_date(head.group(2)),
        account=find(r"КЛИЕНТСКИ НОМЕР\s*(\d+)", text, "клиентски номер").group(1),
        address=find(r"За обект\s+(.+)", text, "обект").group(1).strip(),
        due_date=to_date(due.group(2)) if due else None,
        period_start=to_date(period.group(1)), period_end=to_date(period.group(2)),
        currency="BGN" if re.search(r"Сума \(лв", text) else "EUR",
        net=net, vat=vat, total=total,
        consumption=kwh, unit="kWh",
        details={
            "tariffs": tariffs,
            "day_kwh": sum(t["kwh"] for t in tariffs if t["tariff"].startswith("Днев")),
            "night_kwh": sum(t["kwh"] for t in tariffs if t["tariff"].startswith("Нощ")),
            "energy_net": bg_number(energy.group(1)) if energy else None,
            "network_net": bg_number(network.group(1)) if network else None,
            "readings": {"day": _readings("Дневна", text), "night": _readings("Нощна", text)},
        },
    )
    if metered and abs(metered - kwh) > 0.5:
        bill.warnings.append(f"по електромер {metered:.0f} kWh, по тарифи {kwh:.0f} kWh")
    if refund and bg_number(refund.group(1)):
        bill.details["refund"] = bg_number(refund.group(1))
        bill.warnings.append(f"приспадната сума от минал период: {refund.group(1)}")
    return validate(bill)


def _readings(tariff: str, text: str) -> list[int] | None:
    """[показание в началото, показание в края]. При смяна на цената има по два реда, те са последователни."""
    lines = [_meter_line(m) for m in re.findall(rf"^{tariff}\s+(-?\d[\d -]*)$", text, re.M)]
    return [lines[0][0], lines[-1][1]] if lines and None not in lines else None


def _meter_line(text: str) -> tuple[int, int] | None:
    """„12 345 12 456 111 0 111“ -> (12345, 12456).

    Редът е старо, ново, разлика, корекция, количество. Хилядите са с интервал, затова границата между числата
    се познава по това, че сметката трябва да излиза.
    """
    for old, new, used, fix, kwh in _split(text.split(), 5):
        if new - old == used and used + fix == kwh:
            return old, new
    return None


def _split(tokens: list[str], count: int) -> Iterator[list[int]]:
    """Всички начини групите цифри да се съберат в `count` числа с интервал за хилядите."""
    if count == 0:
        if not tokens:
            yield []
        return
    for size in range(1, len(tokens) - count + 2):
        if any(len(t) != 3 for t in tokens[1:size]):
            return
        for rest in _split(tokens[size:], count - 1):
            yield [int("".join(tokens[:size])), *rest]
