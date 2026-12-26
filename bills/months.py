"""Работа с месеци като текст 'ГГГГ-ММ' (сортират се правилно и се четат в базата)."""
from __future__ import annotations

import calendar
from datetime import date

from .config import MONTHS_FULL, MONTHS_SHORT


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
