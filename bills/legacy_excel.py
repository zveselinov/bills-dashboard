"""Старите Excel файлове (2023-2026): ползват се само за месеци, за които няма PDF фактура.

Разчитането на листовете е запазено от първата версия на апа (data_loader.py), защото е напасвано
по реалните файлове. Променен е само изходът: ред = месец, апартамент, услуга, сума в евро.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from . import library
from .config import COMMON, EXCEL_DIRS
from .store import to_eur

FIRST_YEAR = 2020
COLUMNS = ["month", "property", "service", "amount", "qty", "file", "sheet"]


def valid_year(year: int | None) -> bool:
    return year is not None and FIRST_YEAR <= year <= date.today().year + 1


def excel_files(folders: Iterable[Path] = EXCEL_DIRS) -> list[Path]:
    return sorted((p for folder in folders if library.answers(folder) and folder.is_dir() for p in folder.iterdir()
                   if p.suffix.lower() in (".xlsx", ".xlsm") and not p.name.startswith("~$")), key=lambda p: p.name)


def fingerprint(folders: Iterable[Path] = EXCEL_DIRS) -> tuple:
    """Ключ за кеша: сменя се, когато някой файл се смени."""
    return tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in excel_files(folders))


def load(folders: Iterable[Path] = EXCEL_DIRS) -> tuple[pd.DataFrame, list[str]]:
    """Връща (редове, проблеми). Повреден файл не спира останалите."""
    from openpyxl import load_workbook  # чак когато има какво да се чете: стартът е с една десета по-бърз

    records, problems = [], []
    for path in excel_files(folders):
        year = _year_in(path.name)
        try:
            wb = load_workbook(path, data_only=True)
        except Exception as exc:
            problems.append(f"{path.name}: не се отваря ({type(exc).__name__})")
            continue
        for ws in wb.worksheets:
            try:
                found = _sheet_records(ws.title, _frame(ws), year)
            except Exception as exc:
                problems.append(f"{path.name} / {ws.title}: {type(exc).__name__}")
                continue
            records += [{**r, "file": path.name, "sheet": ws.title} for r in found]
        wb.close()
    if not records:
        return pd.DataFrame(columns=COLUMNS), problems

    df = pd.DataFrame(records)
    # Една и съща фактура често стои в два файла (2025 и 2026)
    key = [df["service"], df["property"], df["month"], df["raw"].round(2), df["invoice"].astype(str).str[:18]]
    df = df[~pd.concat(key, axis=1).duplicated()]
    return df[COLUMNS].reset_index(drop=True), problems


# ---------- разчитане на листовете ----------

def _year_in(text: str) -> int | None:
    m = re.search(r"(20\d{2})", str(text))
    return int(m.group(1)) if m else None


def _frame(ws) -> pd.DataFrame:
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return pd.DataFrame()
    if any(k in ws.title.lower() for k in ("данъци", "входна", "total")):  # листове без заглавен ред
        df = pd.DataFrame(rows, columns=[f"col_{i}" for i in range(max(len(r) for r in rows))])
    else:
        header = [str(h).strip() if h is not None else f"col_{i}" for i, h in enumerate(rows[0])]
        df = pd.DataFrame(rows[1:], columns=header)
    return df.dropna(how="all").dropna(axis=1, how="all")


def _number(val) -> float | None:
    if val is None or (not isinstance(val, str) and pd.isna(val)):
        return None
    if isinstance(val, (int, float, np.number)):
        return float(val)
    nums = re.findall(r"-?\d+(?:\.\d+)?", str(val).replace(",", "."))
    return float(nums[0]) if nums else None


def _date(val, file_year: int | None, first: bool = False) -> date | None:
    """first=True: клетката е период „дд.мм.гггг - дд.мм.гггг“ и ни трябва началото."""
    if val is None or (not isinstance(val, str) and pd.isna(val)):
        return None
    if hasattr(val, "year") and hasattr(val, "month"):
        return date(val.year, val.month, val.day) if valid_year(val.year) else None
    s = str(val).strip()
    try:
        if not first and (m := re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)) and valid_year(int(m[1])):
            return date(int(m[1]), int(m[2]), int(m[3]))
        if m := re.search(r"(\d{1,2})[./-](\d{1,2})[./-](\d{2,4}|\d)\b", s):
            y = int(m[3]) if len(m[3]) == 4 else 2000 + int(m[3]) if len(m[3]) == 2 else 0
            y = y if valid_year(y) else file_year  # печатна грешка в годината
            return date(y, int(m[2]), int(m[1])) if valid_year(y) else None
    except ValueError:  # 31.02 и подобни
        return None
    return None


def _is_summary(row) -> bool:
    text = " ".join(str(v).lower() for v in row.values if v is not None)
    return any(k in text for k in ("тотал", "total", "месечна база", "разделен", "1/2", "общо за",
                                   "средна цена", "едномесечно"))


def _column(df: pd.DataFrame, keywords, exclude=()) -> str | None:
    for kw in keywords:
        for col in df.columns:
            low = str(col).lower()
            if kw in low and not any(ex in low for ex in exclude):
                return col
    return None


def _classify(sheet: str) -> tuple[str, str] | None:
    """име на лист -> (услуга, апартамент)"""
    s = sheet.lower()
    if "total" in s:
        return None
    if "електро" in s or "electro" in s:
        return "electricity", "ovcha_kupel" if "овча купел" in s else "lyulin"
    if "вода" in s:
        return "water", "lyulin"
    if "топло" in s:
        return "heating", "lyulin"
    if "vivacom" in s or "bulsatcom" in s or "bulstatcom" in s:
        return "internet", "lyulin"
    if "yettel" in s or (("a1" in s or "а1" in s) and "данъц" not in s):
        return "phone", COMMON
    if "входна" in s:
        return "entrance", "lyulin"
    if "данъц" in s:
        return "tax", COMMON
    return None


def _sheet_records(sheet: str, df: pd.DataFrame, file_year: int | None) -> list[dict]:
    kind = _classify(sheet)
    if df.empty or kind is None:
        return []
    service, prop = kind
    low = sheet.lower()
    # До 2025 всичко е в левове; Yettel листът остава в левове и във файла за 2026
    currency = "BGN" if (file_year and file_year <= 2025) or "yettel" in low else "EUR"

    def record(month: str, raw: float, invoice: str, qty: float | None = None) -> dict:
        return {"month": month, "property": prop, "service": service, "amount": to_eur(raw, currency),
                "raw": raw, "qty": qty, "invoice": invoice}

    def yearly(total: float) -> list[dict]:
        if not file_year or total <= 0:
            return []
        return [record(f"{file_year}-{m:02d}", total / 12, "годишно/12") for m in range(1, 13)]

    if service == "entrance":  # първото разумно число в листа е месечната такса
        for _, row in df.iterrows():
            for v in row.values:
                n = _number(v)
                if n is not None and 0.5 < n < 100:
                    return yearly(n * 12)
        return []

    if service == "tax":
        total = 0.0
        for _, row in df.iterrows():
            name = str(row.iloc[0] or "").lower()
            if _is_summary(row) or any(w in name for w in ("приходи", "ваучери", "злати")):
                continue
            n = _number(row.iloc[1]) if len(row) > 1 else None
            total += n if n and n > 0 else 0.0
        return yearly(total)

    if service == "internet":  # годишни договори: сборът на вноските, разделен на 12
        col = _column(df, ["сума фактура", "сума"])
        values = [_number(row[col]) for _, row in df.iterrows() if not _is_summary(row)] if col else []
        return yearly(sum(v for v in values if v and v > 0))

    return _invoice_rows(df, service, file_year, record)


def _invoice_rows(df: pd.DataFrame, service: str, file_year: int | None, record) -> list[dict]:
    date_col = _column(df, ["отчетен период", "номер/дата", "дата фактура", "дата", "период"])
    amount_col = _column(df, ["сума фактура", "сума fibank", "сума", "стойност"],
                         exclude=["средна", "цена", "консумация", "квтч", "kwh", "м3", "м³", "дата", "номер"])
    alt_col = _column(df, ["сума toplo"], exclude=["fibank"]) if service == "heating" else None
    qty_col = _column(df, ["консумация", "квтч", "kwh", "м3", "м³"])
    heat_cols = [c for c in (_column(df, ["подгряване на вода"]), _column(df, ["отопление на имот"])) if c]
    invoice_col = _column(df, ["фактура", "номер"])

    dated, undated = [], []
    for idx, row in df.iterrows():
        if _is_summary(row):
            continue
        amount = _number(row[amount_col]) if amount_col else None
        if (amount is None or amount <= 0) and alt_col:
            alt = _number(row[alt_col])
            amount = alt if alt is not None and 0 < alt < 500 else None
        if amount is None or amount <= 0:
            continue

        raw_date = row[date_col] if date_col else None
        text = str(raw_date or "").lower()
        if "7377974756" in text:  # тази фактура на A1 е сторнирана
            continue
        if "а1" in text and "последна" in text:
            day = date(2025, 2, 1)
        else:
            day = _date(raw_date, file_year, first="период" in str(date_col).lower())
        if service == "water" and day and file_year and day.month == 1 and abs(day.year - file_year) == 1:
            day = day.replace(year=file_year, day=1)

        if service == "heating":
            parts = [n for c in heat_cols if (n := _number(row[c])) is not None]
            qty = sum(parts) if parts else None
        else:
            qty = _number(row[qty_col]) if qty_col else None
        qty = qty if qty and qty > 0 else None
        invoice = str(row[invoice_col] if invoice_col and row[invoice_col] is not None else raw_date or idx)

        if day:
            dated.append(record(f"{day.year}-{day.month:02d}", amount, invoice, qty))
        else:
            undated.append((amount, invoice, qty))

    if service == "heating" and file_year and undated:  # редове без дата: по ред, в свободните месеци
        used = {r["month"] for r in dated}
        order = range(1, 13) if not dated else (8, 9, 6, 7, 10, 5, 4, 3, 2, 1, 11, 12)
        free = [m for n in order if (m := f"{file_year}-{n:02d}") not in used]
        dated += [record(month, *item) for month, item in zip(free, undated, strict=False)]
    return dated
