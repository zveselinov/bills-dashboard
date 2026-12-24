"""Работа с месеци като текст 'ГГГГ-ММ' (сортират се правилно и се четат в базата)."""
from __future__ import annotations

import calendar
from datetime import date, timedelta

from .config import MONTHS_FULL, MONTHS_SHORT

# Фактура за повече дни от това се разделя по месеци (водата понякога е за 2-3 месеца)
MAX_SINGLE_MONTH_DAYS = 45
# Дълга фактура е и за крайните си месеци, ако обхваща поне такава част от дните им
COVERED_SHARE = 0.45


def of(d: date) -> str:
    return f"{d.year}-{d.month:02d}"


def add(month: str, n: int) -> str:
    y, m = map(int, month.split("-"))
    i = y * 12 + m - 1 + n
    return f"{i // 12}-{i % 12 + 1:02d}"


def later(day: date, months: int) -> date:
    """Същата дата след толкова месеца; 31.01 + 1 = 28.02."""
    month = add(of(day), months)
    return bounds(month)[0].replace(day=min(day.day, days_in(month)))


def span(first: str, last: str) -> list[str]:
    out, m = [], first
    while m <= last:
        out.append(m)
        m = add(m, 1)
    return out


def ranges(months: list[str]) -> str:
    """['2024-08', '2025-01', '2025-02'] -> 'август 2024, януари – февруари 2025'"""
    def text(start: str, end: str) -> str:
        first, last = label(start, full=True), label(end, full=True)
        return last if start == end else f"{first.split()[0] if start[:4] == end[:4] else first} – {last}"

    out, start, prev = [], None, None
    for m in [*sorted(months), None]:
        if start is None:
            start = m
        elif m is None or m != add(prev, 1):
            out.append(text(start, prev))
            start = m
        prev = m
    return ", ".join(out)


def bounds(month: str) -> tuple[date, date]:
    y, m = map(int, month.split("-"))
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def days_in(month: str) -> int:
    return bounds(month)[1].day


def label(month: str, full: bool = False) -> str:
    y, m = map(int, month.split("-"))
    return f"{MONTHS_FULL[m - 1]} {y}" if full else f"{MONTHS_SHORT[m - 1]} {str(y)[2:]}"


def days(start: date, end: date) -> int:
    """Колко дни са от start до end, включително и двата."""
    return (end - start).days + 1


def pieces(start: date, end: date) -> dict[str, tuple[date, date]]:
    """Кой месец носи разхода и за кои дни от периода.

    Отчетните периоди не са календарни: ток 04.11-03.12, вода 16.10-15.11, парно 01.11-30.11.
    „10 дни преди края“ дава ноември и за трите, т.е. точно една фактура на месец за всеки
    доставчик, а сумата в графиката съвпада със сумата по фактурата.
    Дълъг период (например два месеца вода) се разделя по дни.
    """
    if days(start, end) <= MAX_SINGLE_MONTH_DAYS:
        return {of(max(start, end - timedelta(days=10))): (start, end)}
    out = {}
    for month in span(of(start), of(end)):
        lo, hi = bounds(month)
        out[month] = (max(start, lo), min(end, hi))
    return out


def spread(start: date, end: date) -> dict[str, float]:
    """Каква част от фактурата носи всеки месец, виж pieces()."""
    return {month: days(*piece) / days(start, end) for month, piece in pieces(start, end).items()}
