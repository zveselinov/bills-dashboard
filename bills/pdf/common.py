"""Общи неща за всички PDF парсери: модел на фактура, числа, дати, проверки."""
from __future__ import annotations

import io
import logging
import re
from dataclasses import dataclass, field
from datetime import date

logging.getLogger("pdfminer").setLevel(logging.ERROR)
logging.getLogger("pdfplumber").setLevel(logging.ERROR)

# Типове документи
INVOICE = "invoice"          # обикновена месечна фактура
CREDIT_NOTE = "credit_note"  # кредитно известие (намалява разхода)
DEBIT_NOTE = "debit_note"    # дебитно известие (доначисление за минал период)
ANNUAL = "annual"            # годишна изравнителна фактура на Топлофикация


class ParseError(ValueError):
    """PDF-ът не е разпознат или липсва задължително поле."""


@dataclass
class Bill:
    provider: str
    doc_type: str = INVOICE
    number: str = ""
    account: str = ""            # партида: по нея се познава апартаментът
    address: str = ""            # адрес на ОБЕКТА (не адресът за кореспонденция)
    issue_date: date | None = None
    due_date: date | None = None
    period_start: date | None = None
    period_end: date | None = None
    currency: str = "EUR"
    net: float = 0.0
    vat: float = 0.0
    total: float = 0.0           # реалният разход с ДДС, без стари салда
    consumption: float | None = None
    unit: str | None = None
    details: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


MAX_PAGES = 12  # фактурите са до 3 страници; ръководство от 300 страници няма защо да се чете


def extract_text(data: bytes) -> str:
    import pdfplumber

    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            if len(pdf.pages) > MAX_PAGES:
                raise ParseError("твърде дълъг за фактура")
            return "\n".join(page.extract_text() or "" for page in pdf.pages)
    except ParseError:
        raise
    except Exception as exc:  # повреден или защитен файл
        raise ParseError(f"PDF-ът не може да се отвори ({type(exc).__name__})") from exc


def bg_number(text: str) -> float:
    """'1.012,63' -> 1012.63, '12 345' -> 12345, '-0,17514' -> -0.17514"""
    s = re.sub(r"[\s\u00a0\u202f]", "", text)
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    return float(s)


def dot_number(text: str) -> float:
    """Софийска вода ползва десетична точка: '7009.000', '-0.262'."""
    return float(re.sub(r"[\s\u00a0\u202f,]", "", text))


def to_date(text: str) -> date:
    d, m, y = re.split(r"[./]", text.strip())
    return date(int(y), int(m), int(d))


def find(pattern: str, text: str, what: str | None = None, flags: int = re.M) -> re.Match | None:
    """re.search; ако е подадено `what`, липсата е грешка, а не None."""
    m = re.search(pattern, text, flags)
    if m is None and what:
        raise ParseError(f"не намирам „{what}“")
    return m


def validate(bill: Bill, tolerance: float = 0.02) -> Bill:
    """Сметката трябва да се връзва сама със себе си. Разминаванията се показват в UI."""
    for name, label in (("number", "номер"), ("account", "партида"),
                        ("issue_date", "дата на издаване"),
                        ("period_start", "начало на периода"), ("period_end", "край на периода")):
        if not getattr(bill, name):
            raise ParseError(f"липсва {label}")
    if bill.period_end < bill.period_start:
        raise ParseError("периодът е обърнат")
    if abs(round(bill.net + bill.vat - bill.total, 2)) > tolerance:
        bill.warnings.append(
            f"данъчна основа {bill.net:.2f} + ДДС {bill.vat:.2f} ≠ общо {bill.total:.2f}")
    return bill
