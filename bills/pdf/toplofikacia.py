"""Топлофикация София: месечна фактура, дебитно/кредитно известие, годишна изравнителна."""
from __future__ import annotations

import calendar
import re
from datetime import date, timedelta

from .common import ANNUAL, CREDIT_NOTE, DEBIT_NOTE, INVOICE, Bill, ParseError, bg_number, find, to_date, validate

PROVIDER = "toplofikacia"
VERSION = 2  # 2: и срокът за отстъпката
DATE = r"(\d{2}\.\d{2}\.\d{4})"
AMT = r"(-?[\d.]+,\d{2})"
QTY = r"(-?[\d.]+,\d{6})"

# ред във фактурата -> ключ в details
LINES = {
    "Топлинна енергия за подгряване на вода": "hot_water",
    "Топлинна енергия за отопление от сградна инсталация": "building",
    "Топлинна енергия за отопление на общи части": "common",
    "Топлинна енергия за отопление на имот": "heating",
}


def matches(text: str) -> bool:
    return "ТОПЛОФИКАЦИЯ СОФИЯ" in text.upper() and "топлинна енергия" in text.lower()


def parse(text: str) -> Bill:
    if re.search(r"^(ДЕБИТНО|КРЕДИТНО) ИЗВЕСТИЕ$", text, re.M):
        return _parse_note(text)
    if re.search(r"^(ОБЩА ФАКТУРА|ОБЩО ПОТРЕБЛЕНИЕ)", text, re.M):
        return _parse_annual(text)
    return _parse_monthly(text)


def _account(text: str) -> str:
    m = find(r"(?:ДОГОВОРНА СМЕТКА|КОД ПЛАТЕЦ)\s*[№:]?\s*0*(\d+)", text, "договорна сметка")
    return m.group(1)


def _address(text: str) -> str:
    """Адресът стои в блока ПОЛУЧАТЕЛ, преди ДОСТАВЧИК."""
    block = re.split(r"ДОСТАВЧИК:", text.split("ПОЛУЧАТЕЛ:")[-1])
    lines = [ln.strip() for ln in block[0].splitlines() if ln.strip()][1:]
    if len(block) > 1:  # част от адреса е на реда на ДОСТАВЧИК
        tail = block[1].splitlines()[0].strip()
        if re.search(r"\b(БЛ|ВХ|АП)", tail):
            lines.append(tail)
    return ", ".join(lines)


def _currency(text: str) -> str:
    return "EUR" if re.search(r"Евро/МВтч|Ед\.цена Евро", text) else "BGN"


def _parse_monthly(text: str) -> Bill:
    head = find(r"^ФАКТУРА № (\d{8,12})", text, "номер на фактурата")
    period = find(rf"Отчетен период:\s*{DATE}\s*[–-]\s*{DATE}", text, "отчетен период")
    tax = find(rf"^{AMT} \d+% {AMT}$", text, "данъчна основа и ДДС")
    due = find(rf"Срок за плащане на фактура № \d+ - {DATE}", text)
    report = find(r"^(Реален|Прогнозен) отчет", text)

    details: dict = {"report": "forecast" if report and report.group(1) == "Прогнозен" else "real"}
    mwh = 0.0
    for label, key in LINES.items():
        m = find(rf"^{label} МВтч {QTY} {AMT} {AMT}$", text)
        if m:
            details[f"{key}_mwh"] = bg_number(m.group(1))
            details[f"{key}_net"] = bg_number(m.group(3))
            details["price_mwh"] = bg_number(m.group(2))
            mwh += bg_number(m.group(1))
    fee = find(rf"^Дялово разпределение на топлинна енергия .*?бр \d+ {AMT} {AMT}$", text)
    details["fee_net"] = bg_number(fee.group(2)) if fee else 0.0

    # Външна температура и денградуси: обясняват дали е било студено, или се топли повече
    temp = find(r"^8\. средна външна температура.*?(-?\d+,\d{2})\s*°С", text)
    days = find(r"^7\. денградуси.*?(\d[\d.]*,\d{2})$", text)
    water = find(r"количество топла вода за имота .*?(\d+,\d{3}) м3", text)
    details["temp_c"] = bg_number(temp.group(1)) if temp else None
    details["degree_days"] = bg_number(days.group(1)) if days else None
    details["hot_water_m3"] = bg_number(water.group(1)) if water else None

    # „получавате 3% отстъпка …, в случай, че заплатите до 30 дни от датата на издаване“: по-рано от срока за плащане
    issued = _issue_date(text)
    offer = find(r"(\d+) ?% отстъпка[^*]*?до (\d+) дни\s+от\s+датата\s+на\s+издаване", text)
    if offer:
        details["discount"] = {"percent": int(offer.group(1)),
                               "until": (issued + timedelta(days=int(offer.group(2)))).isoformat()}

    bill = Bill(
        provider=PROVIDER, doc_type=INVOICE, number=head.group(1),
        account=_account(text), address=_address(text),
        issue_date=issued, due_date=to_date(due.group(1)) if due else None,
        period_start=to_date(period.group(1)), period_end=to_date(period.group(2)),
        currency=_currency(text), net=bg_number(tax.group(1)), vat=bg_number(tax.group(2)),
        total=bg_number(find(rf"ВСИЧКО по фактура:\s+{AMT}", text, "всичко по фактура").group(1)),
        consumption=round(mwh, 6), unit="MWh", details=details,
    )
    lines_net = round(sum(v for k, v in details.items() if k.endswith("_net")), 2)
    if abs(lines_net - bill.net) > 0.02:
        bill.warnings.append(f"сборът на редовете {lines_net:.2f} ≠ данъчна основа {bill.net:.2f}")
    return validate(bill)


def _parse_note(text: str) -> Bill:
    """Корекция за минал период, например „за период 07.2025г. - 10.2025г.“"""
    head = find(r"^(ДЕБИТНО|КРЕДИТНО) ИЗВЕСТИЕ\s+№ (\d{8,12})", text, "номер на известието")
    sign = -1 if head.group(1) == "КРЕДИТНО" else 1
    ref = find(rf"към фактура № (\d+)/{DATE}", text)
    tax = find(rf"^{AMT} \d+% {AMT}$", text, "данъчна основа и ДДС")
    total = find(rf"СУМА\s*:\s*{AMT}", text, "дължима сума")
    due = find(rf"СРОК ЗА ПЛАЩАНЕ – {DATE}", text)

    # Диапазонът е счупен на два реда в таблицата, затова събираме всички ММ.ГГГГг. след КОД
    table = text[text.find("Наименование на стоката"):]
    months = sorted((int(y), int(m)) for m, y in re.findall(r"\b(0[1-9]|1[0-2])\.(20\d{2})г\.", table))
    if months:
        start = date(*months[0], 1)
        end = date(*months[-1], calendar.monthrange(*months[-1])[1])
    elif ref:
        end = to_date(ref.group(2))
        start = end.replace(day=1)
    else:
        raise ParseError("не намирам коригирания период")

    details = {"ref_number": ref.group(1) if ref else None}
    mwh = 0.0
    for key, word in (("heating", "отопление"), ("hot_water", "подгряване на вода")):
        m = re.search(rf"Корекция – топлинна енергия за МВтч {QTY} {AMT} {AMT}\n.*?{word}", table)
        if m:
            details[f"{key}_mwh"] = sign * abs(bg_number(m.group(1)))
            details[f"{key}_net"] = sign * abs(bg_number(m.group(3)))
            details["price_mwh"] = bg_number(m.group(2))
            mwh += details[f"{key}_mwh"]

    return validate(Bill(
        provider=PROVIDER, doc_type=DEBIT_NOTE if sign > 0 else CREDIT_NOTE, number=head.group(2),
        account=_account(text), address=_address(text),
        issue_date=_issue_date(text), due_date=to_date(due.group(1)) if due else None,
        period_start=start, period_end=end, currency=_currency(text),
        net=sign * abs(bg_number(tax.group(1))), vat=sign * abs(bg_number(tax.group(2))),
        total=sign * abs(bg_number(total.group(1))),
        consumption=round(mwh, 6), unit="MWh", details=details,
    ))


def _parse_annual(text: str) -> Bill:
    """Годишната фактура СТОРНИРА 12-те прогнозни. Пазим таблицата, за да няма двойно броене."""
    head = find(r"^(?:ОБЩА ФАКТУРА|ОБЩО ПОТРЕБЛЕНИЕ \(ФАКТУРА\)) № (\d{8,12})", text, "номер на фактурата")
    period = find(rf"Отчетен период:\s*{DATE}г\.\s*-\s*{DATE}г\.", text, "отчетен период")

    total = find(rf"Всичко по фактура:\s+{AMT}", text)
    if total:
        net = bg_number(find(rf"^Данъчна основа:\s+{AMT}$", text, "данъчна основа").group(1))
        vat = bg_number(find(rf"^ДДС \(\d+%\):\s+{AMT}$", text, "ДДС").group(1))
        total_amt = bg_number(total.group(1))
    else:  # формат 2024 г. с две ставки ДДС: последната колона е „Общо“
        net = bg_number(find(rf"^Данъчна основа(?: {AMT})+$", text, "данъчна основа").group(1))
        vat = bg_number(find(rf"^Стойност ДДС(?: {AMT})+$", text, "ДДС").group(1))
        total_amt = bg_number(find(rf"Обща стойност(?: {AMT})+$", text, "обща стойност").group(1))

    summary = text.split("Обобщена информация")[0]  # втората таблица повтаря същите редове
    lines = []
    for m in re.finditer(
            rf"^Топлинна енергия за период: {DATE}г\. - {DATE}г\. M\S+ {QTY} {AMT} {AMT}\n"
            rf"- за отопление M\S+ {QTY} {AMT} {AMT}\n"
            rf"- за подгряване на вода M\S+ {QTY} {AMT} {AMT}", summary, re.M):
        g = m.groups()
        lines.append({"from": to_date(g[0]).isoformat(), "to": to_date(g[1]).isoformat(),
                      "mwh": bg_number(g[2]), "price_mwh": bg_number(g[3]), "net": bg_number(g[4]),
                      "heating_mwh": bg_number(g[5]), "hot_water_mwh": bg_number(g[8])})

    # Сума с ДДС за всеки подпериод. При две ставки ДДС колоните отговарят на подпериодите.
    columns = find(rf"Обща стойност((?: {AMT})+)$", text) if not total else None
    gross = [bg_number(x) for x in columns.group(1).split()][:-1] if columns else []
    if len(gross) != len(lines):
        gross = [total_amt * ln["net"] / net if net else 0.0 for ln in lines]
    for line, value in zip(lines, gross, strict=True):
        line["gross"] = round(value, 2)

    credited = [{"month": f"{y}-{mo}", "number": no, "amount": bg_number(amt)}
                for mo, y, no, amt in re.findall(rf"^(\d{{2}})\.(\d{{4}}) (\d+) {AMT} \d+ -", text, re.M)]
    if not credited:
        raise ParseError("не намирам таблицата със сторнираните прогнозни фактури")

    bill = Bill(
        provider=PROVIDER, doc_type=ANNUAL, number=head.group(1),
        account=_account(text), address=_address(text), issue_date=_issue_date(text),
        period_start=to_date(period.group(1)), period_end=to_date(period.group(2)),
        currency="EUR" if re.search(r"евро", text, re.I) and "лв./МВтч" not in text else "BGN",
        net=net, vat=vat, total=total_amt,
        consumption=round(sum(ln["mwh"] for ln in lines), 6), unit="MWh",
        details={"lines": lines, "credited": credited,
                 "credited_total": round(sum(c["amount"] for c in credited), 2)},
    )
    printed = find(rf"^Обща сума {AMT} -", text)
    if printed and abs(bg_number(printed.group(1)) - bill.details["credited_total"]) > 0.02:
        bill.warnings.append("таблицата със сторнираните фактури не е прочетена цялата")
    return validate(bill)


def _issue_date(text: str) -> date:
    return to_date(find(rf"Дата на издаване(?:/Дата на данъчно събитие -)?\s*{DATE}", text, "дата на издаване").group(1))
