"""Софийска вода: фактура и кредитно/дебитно известие."""
from __future__ import annotations

import re

from .common import CREDIT_NOTE, DEBIT_NOTE, INVOICE, Bill, dot_number, find, to_date, validate

PROVIDER = "sofiyska_voda"
DATE = r"(\d{2}/\d{2}/\d{4})"
NUM = r"(-?[\d,]+\.\d+)"
CUR = r"(лв|евро)"


def matches(text: str) -> bool:
    return "Софийска вода" in text and "АДРЕС НА КОНСУМАЦИЯ" in text


def parse(text: str) -> Bill:
    head = find(r"(ФАКТУРА|КРЕДИТНО ИЗВЕСТИЕ|ДЕБИТНО ИЗВЕСТИЕ)\s+\S*\s*№\s*(\d{6,12})", text, "номер на фактурата")
    doc_type = {"КРЕДИТНО ИЗВЕСТИЕ": CREDIT_NOTE, "ДЕБИТНО ИЗВЕСТИЕ": DEBIT_NOTE}.get(head.group(1), INVOICE)
    period = find(rf"Период на фактуриране от\s+{DATE}\s+до\s+{DATE}", text, "период на фактуриране")

    # „Сума по фактура“ е разходът. „ОБЩА ДЪЛЖИМА СУМА“ включва старо салдо и лихва.
    total = find(rf"Сума по фактура:\s+{NUM}\s*{CUR}", text, "сума по фактура")
    net = find(rf"(?:Сума по сделката|Данъчна основа):\s+{NUM}\s*{CUR}", text, "данъчна основа")
    vat = find(rf"ДДС \d+% от {NUM}\s*{CUR}:\s+{NUM}\s*{CUR}", text, "ДДС")
    to_pay = find(rf"ОБЩА ДЪЛЖИМА СУМА\s+{NUM}\s*{CUR}", text)
    balance = find(rf"Старо салдо\s+{NUM}\s*{CUR}", text)
    due = find(rf"Краен срок за плащане\s+{DATE}", text)

    # Клиентският номер е ОБЩ за двата апартамента, разликата е договорната сметка
    addresses = re.findall(r"АДРЕС НА КОНСУМАЦИЯ:\s*(.+)", text)
    accounts = re.findall(r"договорна сметка:\s*(\d+)", text)
    m3 = sum(dot_number(x) for x in re.findall(rf"ОБЩО ЗА АДРЕС НА КОНСУМАЦИЯ\s+{NUM}\s*m3", text))

    # номер | старо | дата тип | ново | дата тип | разлика
    meters = [
        {"meter": no, "from": to_date(d1).isoformat(), "from_value": dot_number(v1), "from_kind": _kind(k1),
         "to": to_date(d2).isoformat(), "to_value": dot_number(v2), "to_kind": _kind(k2), "m3": dot_number(used)}
        for no, v1, d1, k1, v2, d2, k2, used in re.findall(
            rf"^(\d{{6,10}})\s+{NUM}\s+{DATE}\s+(\S+) отчет\s+{NUM}\s+{DATE}\s+(\S+) отчет\s+{NUM}\s*m3$", text, re.M)
    ]
    share = find(rf"Вашият индивидуален дял от общото потребление\s+{NUM}\s*m3", text)
    prices = {}
    for key, label in (("supply", "Доставяне на питейна вода"), ("sewer", "Отвеждане на отпадъчни води"),
                       ("treatment", "Пречистване на отпадъчни води")):
        found = re.findall(rf"^{label}\s+{NUM}\s+{NUM}\s+{NUM}\s*{CUR}$", text, re.M)
        if found:
            prices[key] = dot_number(found[-1][0])  # последният ред е новата цена

    bill = Bill(
        provider=PROVIDER, doc_type=doc_type, number=head.group(2),
        account=accounts[0] if accounts else "",
        address=addresses[0].strip() if addresses else "",
        issue_date=to_date(find(rf"Дата на издаване\s+{DATE}", text, "дата на издаване").group(1)),
        due_date=to_date(due.group(1)) if due else None,
        period_start=to_date(period.group(1)), period_end=to_date(period.group(2)),
        currency="EUR" if total.group(2) == "евро" else "BGN",
        net=dot_number(net.group(1)), vat=dot_number(vat.group(3)), total=dot_number(total.group(1)),
        consumption=round(m3, 3), unit="m³",
        details={
            "prices": prices,
            "share_m3": dot_number(share.group(1)) if share else 0.0,
            "meters": meters,
            "to_pay": dot_number(to_pay.group(1)) if to_pay else None,
            "old_balance": dot_number(balance.group(1)) if balance else 0.0,
        },
    )
    if len(set(accounts)) > 1:
        bill.warnings.append(f"фактурата е за {len(set(accounts))} адреса, записана е към първия")
    return validate(bill)


def _kind(word: str) -> str:
    """„изчислен“ е прогноза; „реален“ и „дистанционен“ са истински отчет."""
    return "estimated" if word.lower().startswith("изчисл") else "real"
