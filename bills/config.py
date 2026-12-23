"""Пътища и постоянни стойности. Лични данни (партиди, адреси, суми) НЕ стоят тук, а в базата."""
from __future__ import annotations

import os
from pathlib import Path

# /app/data е mount-ът (/mnt/emmc). Всичко на апа живее в подпапка, за да не пипа чужди файлове.
DATA_DIR = Path(os.environ.get("DATA_DIR", "data"))
HOME_DIR = Path(os.environ.get("BILLS_HOME", DATA_DIR / "bills"))
EXCEL_DIR = Path(os.environ.get("EXCEL_DIR", DATA_DIR))

DB_PATH = HOME_DIR / "bills.db"
ARCHIVE_DIR = HOME_DIR / "invoices"   # оригиналните PDF-и, подредени по доставчик и година
INBOX_DIR = HOME_DIR / "inbox"        # пусни PDF тук (scp/rsync) и апът го прибира сам
TRASH_DIR = HOME_DIR / "trash"        # изтритите фактури отиват тук, не се губят
BACKUP_DIR = HOME_DIR / "backups"
SEED_FILE = HOME_DIR / "seed.json"    # начални постоянни разходи, чете се веднъж

BGN_PER_EUR = 1.95583

# Услуги: ключ -> име. Редът е и редът в таблиците.
SERVICES = {
    "heating": "Топлофикация",
    "electricity": "Ток",
    "water": "Вода",
    "entrance": "Входна такса",
    "internet": "Интернет",
    "phone": "Телефон",
    "tax": "Данъци",
    "other": "Други",
}
METERED = ("electricity", "water", "heating")   # идват с фактура по отчет
FIXED = ("entrance", "internet", "phone", "tax", "other")
RECURRING = ("phone", "internet", "entrance", "other")

PROVIDERS = {
    "electrohold": ("electricity", "Електрохолд"),
    "sofiyska_voda": ("water", "Софийска вода"),
    "toplofikacia": ("heating", "Топлофикация София"),
}
DOC_TYPES = {
    "invoice": "Фактура",
    "credit_note": "Кредитно изв.",
    "debit_note": "Дебитно изв.",
    "annual": "Изравнителна",
}
UNITS = {"electricity": "kWh", "water": "m³", "heating": "MWh"}

COMMON = "common"  # разходи, които не са за конкретен апартамент

# Имената са и ключови думи: търсят се в адреса на обекта от фактурата
DEFAULT_PROPERTIES = (("lyulin", "Люлин"), ("ovcha_kupel", "Овча купел"), (COMMON, "Общи"))

MONTHS_SHORT = ("яну", "фев", "мар", "апр", "май", "юни", "юли", "авг", "сеп", "окт", "ное", "дек")
MONTHS_FULL = ("януари", "февруари", "март", "април", "май", "юни",
               "юли", "август", "септември", "октомври", "ноември", "декември")
