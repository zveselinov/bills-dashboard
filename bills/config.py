"""Пътища и постоянни стойности. Лични данни (партиди, адреси, суми) НЕ стоят тук, а в базата."""
from __future__ import annotations

import os
from pathlib import Path

# /app/data е mount-ът (/mnt/emmc). Базата живее в подпапка, за да не пипа чужди файлове.
DATA_DIR = Path(os.environ.get("DATA_DIR", "data"))
HOME_DIR = Path(os.environ.get("BILLS_HOME", DATA_DIR / "bills"))
DB_PATH = HOME_DIR / "bills.db"
SEED_FILE = HOME_DIR / "seed.json"    # начални постоянни разходи, чете се веднъж

# Фактурите са отделно от базата. В docker-compose.yml пътят е един и същ отвън и вътре,
# затова съобщенията на апа показват истинското място на сървъра.
OLD_ARCHIVE_DIR = HOME_DIR / "invoices"  # до v3 PDF-ите бяха тук
OLD_INBOX_DIR = HOME_DIR / "inbox"       # и се пускаха тук; още се приемат
OLD_TRASH_DIR = HOME_DIR / "trash"
OLD_BACKUP_DIR = HOME_DIR / "backups"
INVOICES_DIR = Path(os.environ.get("INVOICES_DIR", OLD_ARCHIVE_DIR))
TRASH = "_trash"    # подпапка за PDF-ите на изтритите фактури
BACKUP = "_backup"  # подпапка за копията на базата: на друг диск от самата база

EXCEL_DIRS = tuple(dict.fromkeys((Path(os.environ.get("EXCEL_DIR", DATA_DIR)), INVOICES_DIR)))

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
WEEKDAYS = ("понеделник", "вторник", "сряда", "четвъртък", "петък", "събота", "неделя")
