"""Изтегляне на данните: Excel с книгата и фактурите, ZIP с оригиналните PDF-и."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pandas as pd

from .config import ARCHIVE_DIR, DOC_TYPES, PROVIDERS, SERVICES
from .ledger import Ledger

SOURCES = {"pdf": "фактура", "manual": "ръчно", "fixed": "постоянен разход", "excel": "Excel архив", "assumed": "прието"}


def ledger_frame(book: Ledger, names: dict[str, str]) -> pd.DataFrame:
    df = book.rows
    return pd.DataFrame({
        "Месец": df["month"], "Апартамент": df["property"].map(names), "Услуга": df["service"].map(SERVICES),
        "Сума, €": df["amount"].round(2), "Количество": df["qty"].round(3), "Източник": df["source"].map(SOURCES),
    })


def documents_frame(docs: list[dict], names: dict[str, str]) -> pd.DataFrame:
    return pd.DataFrame([{
        "Доставчик": PROVIDERS[d["provider"]][1], "Апартамент": names.get(d["property"], "неизбран"),
        "Вид": DOC_TYPES[d["doc_type"]], "Номер": d["number"], "Издадена": d["issue_date"], "Срок": d["due_date"],
        "От": d["period_start"], "До": d["period_end"], "Количество": d["consumption"], "Мярка": d["unit"],
        "Сума": d["total"], "Валута": d["currency"], "Сума, €": round(d["total_eur"], 2),
    } for d in docs])


def to_excel(book: Ledger, docs: list[dict], names: dict[str, str]) -> bytes:
    rows = ledger_frame(book, names)
    wide = rows.pivot_table(index="Месец", columns=["Апартамент", "Услуга"], values="Сума, €", aggfunc="sum")
    wide.columns = [f"{service}, {prop}" for prop, service in wide.columns]
    wide["Общо"] = wide.sum(axis=1).round(2)
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as xlsx:
        for sheet, frame, index in (("По месеци", wide, True), ("Всички редове", rows, False),
                                    ("Фактури", documents_frame(docs, names), False)):
            frame.to_excel(xlsx, sheet_name=sheet, index=index)
            ws = xlsx.sheets[sheet]
            ws.freeze_panes = "B2"
            for column in ws.columns:
                ws.column_dimensions[column[0].column_letter].width = min(
                    32, 2 + max(len(str(c.value)) for c in column if c.value is not None))
    return buffer.getvalue()


def archive_zip(archive: Path = ARCHIVE_DIR) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as z:  # PDF-ите вече са компресирани
        for path in sorted(archive.rglob("*.pdf")):
            z.write(path, path.relative_to(archive).as_posix())
    return buffer.getvalue()
