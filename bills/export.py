"""Изтегляне на данните: Excel с книгата и фактурите, ZIP с оригиналните PDF-и."""
from __future__ import annotations

import io
import zipfile

import pandas as pd

from . import contracts, library, payments
from .config import DOC_TYPES, PROVIDERS, RECURRING, SERVICES
from .ledger import Ledger
from .store import Store

SOURCES = {"pdf": "фактура", "manual": "ръчно", "fixed": "постоянен разход", "excel": "Excel архив", "assumed": "прието"}


def ledger_frame(book: Ledger, names: dict[str, str]) -> pd.DataFrame:
    """Един ред за всяка сметка в месеца: в книгата токът е по тарифи, а водата и с изравняването."""
    df = book.rows.groupby(["month", "property", "service", "source"], sort=False, as_index=False).agg(
        amount=("amount", "sum"), qty=("qty", lambda q: q.sum(min_count=1)))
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


def paid_frame(store: Store, names: dict[str, str]) -> pd.DataFrame:
    """Всичко въведено по месеци за телефона, интернета и таксите, без нулите за годините, преди да ги има."""
    agreements, recurring, overrides = store.contracts(), store.recurring(), store.overrides()
    rows = []
    for service, prop in sorted({(s, p) for s, p, _ in overrides}, key=lambda x: (RECURRING.index(x[0]), x[1])):
        first = contracts.beginnings(agreements).get((prop, service), "")
        rows += [{
            "Услуга": SERVICES[service], "Апартамент": names[prop], "Месец": month, "Платено, €": amount,
            "По договор, €": payments.usual(recurring, service, prop, month),
            "Оператор": contracts.operator_in(agreements, service, prop, month),
        } for month, amount in payments.entered(overrides, service, prop).items() if amount or month >= first]
    return pd.DataFrame(rows, columns=["Услуга", "Апартамент", "Месец", "Платено, €", "По договор, €", "Оператор"])


def contracts_frame(store: Store, names: dict[str, str]) -> pd.DataFrame:
    return pd.DataFrame([{
        "Услуга": SERVICES[c["service"]], "Апартамент": names[c["property"]], "Оператор": c["operator"],
        "Начало": c["signed"], "Изтича": c["expires"], "Бележка": c["note"],
    } for c in store.contracts()], columns=["Услуга", "Апартамент", "Оператор", "Начало", "Изтича", "Бележка"])


def to_excel(book: Ledger, docs: list[dict], names: dict[str, str], store: Store) -> bytes:
    rows = ledger_frame(book, names)
    wide = rows.pivot_table(index="Месец", columns=["Апартамент", "Услуга"], values="Сума, €", aggfunc="sum")
    wide.columns = [f"{service}, {prop}" for prop, service in wide.columns]
    wide["Общо"] = wide.sum(axis=1).round(2)
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as xlsx:
        for sheet, frame, index in (("По месеци", wide, True), ("Всички редове", rows, False),
                                    ("Фактури", documents_frame(docs, names), False),
                                    ("Платено", paid_frame(store, names), False),
                                    ("Договори", contracts_frame(store, names), False)):
            frame.to_excel(xlsx, sheet_name=sheet, index=index)
            ws = xlsx.sheets[sheet]
            ws.freeze_panes = "B2"
            for column in ws.columns:
                ws.column_dimensions[column[0].column_letter].width = min(
                    32, 2 + max(len(str(c.value)) for c in column if c.value is not None))
    return buffer.getvalue()


def archive_zip(docs: list[dict]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as z:  # PDF-ите вече са компресирани
        for d in docs:
            if path := library.locate(d):
                z.write(path, d["stored_path"])
    return buffer.getvalue()
