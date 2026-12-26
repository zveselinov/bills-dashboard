"""SQLite. Всяка операция отваря собствена връзка, защото Streamlit работи с нишки."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tempfile
from collections import defaultdict
from collections.abc import Iterable
from contextlib import contextmanager
from datetime import date, datetime
from itertools import count
from pathlib import Path

from . import addresses, periods
from .config import BGN_PER_EUR, COMMON, DB_PATH, DEFAULT_PROPERTIES
from .contracts import OPERATORS, first_bill, same_operator
from .pdf import Bill

Revision = tuple[int, int]

SCHEMA = """
CREATE TABLE IF NOT EXISTS properties (
    key TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    sort INTEGER NOT NULL
);
-- партида при доставчика -> апартамент; попълва се сама при първа фактура
CREATE TABLE IF NOT EXISTS accounts (
    provider TEXT NOT NULL,
    account TEXT NOT NULL,
    property TEXT REFERENCES properties(key),
    address TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (provider, account)
);
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY,
    provider TEXT NOT NULL,
    account TEXT NOT NULL,
    doc_type TEXT NOT NULL,
    number TEXT NOT NULL,
    issue_date TEXT NOT NULL,
    due_date TEXT,
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    currency TEXT NOT NULL,
    net REAL NOT NULL,
    vat REAL NOT NULL,
    total REAL NOT NULL,
    consumption REAL,
    unit TEXT,
    details TEXT NOT NULL DEFAULT '{}',
    warnings TEXT NOT NULL DEFAULT '[]',
    paid INTEGER NOT NULL DEFAULT 0,  -- до v9; вече не се ползва
    filename TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    imported_at TEXT NOT NULL,
    UNIQUE (provider, number),
    FOREIGN KEY (provider, account) REFERENCES accounts(provider, account)
);
-- месечни разходи без фактура; нова цена = нов ред с нова начална дата
CREATE TABLE IF NOT EXISTS recurring (
    id INTEGER PRIMARY KEY,
    service TEXT NOT NULL,
    property TEXT NOT NULL REFERENCES properties(key),
    amount REAL NOT NULL,
    per TEXT NOT NULL CHECK (per IN ('month', 'year')),
    speed_mbps REAL,
    valid_from TEXT NOT NULL,
    backfill INTEGER NOT NULL DEFAULT 1  -- същата цена и за месеците преди началото, ако за тях няма друга сума
);
-- ръчно въведена сума за един конкретен месец (например по-висока сметка за телефон)
CREATE TABLE IF NOT EXISTS overrides (
    service TEXT NOT NULL,
    property TEXT NOT NULL REFERENCES properties(key),
    month TEXT NOT NULL,
    amount REAL NOT NULL,
    PRIMARY KEY (service, property, month)
);
CREATE TABLE IF NOT EXISTS tax_items (
    id INTEGER PRIMARY KEY,
    label TEXT NOT NULL,
    reference TEXT NOT NULL DEFAULT '',
    property TEXT NOT NULL REFERENCES properties(key)
);
CREATE TABLE IF NOT EXISTS taxes (
    item_id INTEGER NOT NULL REFERENCES tax_items(id) ON DELETE CASCADE,
    year INTEGER NOT NULL,
    amount REAL NOT NULL,
    PRIMARY KEY (item_id, year)
);
CREATE TABLE IF NOT EXISTS expenses (
    id INTEGER PRIMARY KEY,
    month TEXT NOT NULL,
    service TEXT NOT NULL,
    property TEXT NOT NULL REFERENCES properties(key),
    label TEXT NOT NULL DEFAULT '',
    amount REAL NOT NULL
);
-- с кого е договорът и докога; новият договор е нов ред, старите остават за история
CREATE TABLE IF NOT EXISTS contracts (
    id INTEGER PRIMARY KEY,
    service TEXT NOT NULL,
    property TEXT NOT NULL REFERENCES properties(key),
    operator TEXT NOT NULL,
    signed TEXT,   -- NULL: не е въведено
    expires TEXT,  -- NULL: без крайна дата
    note TEXT NOT NULL DEFAULT ''
);
-- операторите, от които се избира в договора
CREATE TABLE IF NOT EXISTS operators (name TEXT PRIMARY KEY);
-- какво вече е прочетено от папката с фактурите; друг отпечатък (stamp) значи нов прочит
CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY,
    stamp TEXT NOT NULL,
    status TEXT NOT NULL,             -- known, duplicate, error
    doc TEXT NOT NULL DEFAULT '',     -- доставчик/номер на фактурата в него
    message TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

DATE_FIELDS = ("issue_date", "due_date", "period_start", "period_end")


def to_eur(amount: float, currency: str) -> float:
    return amount / BGN_PER_EUR if currency == "BGN" else amount


def _decoded(row: dict) -> dict:
    row["details"], row["warnings"] = json.loads(row["details"]), json.loads(row["warnings"])
    for f in DATE_FIELDS:
        row[f] = date.fromisoformat(row[f]) if row[f] else None
    row["total_eur"] = to_eur(row["total"], row["currency"])
    return row


class Store:
    def __init__(self, path: Path = DB_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._writes, self._turn = 0, count(1)
        self._answers: tuple[Revision | None, dict] = None, {}
        with self._db() as db:
            fresh = not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'operators'").fetchone()
            db.executescript(SCHEMA)
            if fresh:  # само първия път: изтрит от списъка оператор не се връща
                db.executemany("INSERT INTO operators VALUES (?)", [(o,) for o in OPERATORS])
            db.execute("INSERT OR IGNORE INTO operators SELECT operator FROM contracts")
            if "backfill" not in {r["name"] for r in db.execute("PRAGMA table_info(recurring)")}:  # база от v2
                db.execute("ALTER TABLE recurring ADD COLUMN backfill INTEGER NOT NULL DEFAULT 1")
            self._prices_follow_contracts(db)
            if not db.execute("SELECT 1 FROM properties").fetchone():
                db.executemany("INSERT INTO properties VALUES (?, ?, ?)",
                               [(k, n, i) for i, (k, n) in enumerate(DEFAULT_PROPERTIES)])

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            with db:  # commit при успех, rollback при грешка
                yield db
        finally:
            if db.total_changes:
                self._writes = next(self._turn)
            db.close()

    def _all(self, sql: str, args: tuple = ()) -> list[dict]:
        """Докато базата не се промени, същият въпрос се отговаря от паметта: една страница пита едно и също до 40 пъти."""
        now, known = self.revision(), self._answers
        if known[0] != now:
            known = self._answers = now, {}
        answers = known[1]
        if (sql, args) not in answers:
            with self._db() as db:
                answers[sql, args] = db.execute(sql, args).fetchall()
        return [dict(r) for r in answers[sql, args]]

    def revision(self) -> Revision:
        """Сменя се при всеки запис; ключ за кеша.

        Часът на файла хваща записите от други процеси. Броячът е за два записа в една и съща милисекунда: часът им е един.
        """
        return self.path.stat().st_mtime_ns, self._writes

    # ---------- апартаменти ----------

    def properties(self) -> dict[str, str]:
        """ключ -> име; „Общи“ е винаги последно."""
        return {r["key"]: r["name"] for r in self._all(
            "SELECT key, name FROM properties ORDER BY key = ?, sort", (COMMON,))}

    def named(self, name: str) -> str | None:
        """Ключът на апартамента с това име: „младост“ е „Младост“."""
        return next((key for key, known in self.properties().items() if known.casefold() == name.strip().casefold()), None)

    def add_property(self, name: str) -> str:
        """Новият апартамент; ако вече има с това име, е той."""
        if known := self.named(name):
            return known
        with self._db() as db:
            n = db.execute("SELECT MAX(sort) + 1 FROM properties").fetchone()[0]
            db.execute("INSERT INTO properties VALUES (?, ?, ?)", (f"p{n}", name.strip(), n))
        return f"p{n}"

    def rename_property(self, key: str, name: str) -> None:
        with self._db() as db:
            db.execute("UPDATE properties SET name = ? WHERE key = ?", (name.strip(), key))

    def delete_property(self, key: str) -> bool:
        """Само ако за него няма нищо: нито партида, нито договор, цена, данък или друг разход."""
        try:
            with self._db() as db:
                return db.execute("DELETE FROM properties WHERE key = ? AND key != ?", (key, COMMON)).rowcount > 0
        except sqlite3.IntegrityError:  # всички те сочат към апартамента си
            return False

    def is_used(self, key: str) -> bool:
        """Има ли нещо за апартамента, т.е. може ли да се изтрие."""
        return any(self._all(f"SELECT 1 FROM {table} WHERE property = ? LIMIT 1", (key,)) for table in
                   ("accounts", "recurring", "overrides", "contracts", "tax_items", "expenses"))

    # ---------- партиди ----------

    def accounts(self) -> list[dict]:
        return self._all("SELECT * FROM accounts ORDER BY provider, account")

    def assign_account(self, provider: str, account: str, prop: str | None) -> None:
        with self._db() as db:
            db.execute("UPDATE accounts SET property = ? WHERE provider = ? AND account = ?",
                       (prop, provider, account))

    def _guess_property(self, address: str) -> str | None:
        known: dict[str, list[str]] = defaultdict(list)
        for row in self.accounts():
            if row["property"]:
                known[row["property"]].append(row["address"])
        return addresses.guess(address, known, {k: name for k, name in self.properties().items() if k != COMMON})

    def resolve_accounts(self) -> None:
        """Втори опит за непознатите: друга фактура може вече да е дала адреса."""
        for row in self.accounts():
            if row["property"] is None and (prop := self._guess_property(row["address"])):
                self.assign_account(row["provider"], row["account"], prop)

    # ---------- документи ----------

    def find_document(self, provider: str, number: str) -> dict | None:
        rows = self._all("SELECT * FROM documents WHERE provider = ? AND number = ?", (provider, number))
        return _decoded(rows[0]) if rows else None

    def find_hash(self, sha256: str) -> dict | None:
        rows = self._all("SELECT * FROM documents WHERE sha256 = ?", (sha256,))
        return _decoded(rows[0]) if rows else None

    def save_document(self, bill: Bill, filename: str, stored_path: str, sha256: str) -> int:
        guess = self._guess_property(bill.address)
        fields = {
            "provider": bill.provider, "account": bill.account, "doc_type": bill.doc_type, "number": bill.number,
            **{f: d.isoformat() if (d := getattr(bill, f)) else None for f in DATE_FIELDS},
            "currency": bill.currency, "net": bill.net, "vat": bill.vat, "total": bill.total,
            "consumption": bill.consumption, "unit": bill.unit,
            "details": json.dumps(bill.details, ensure_ascii=False),
            "warnings": json.dumps(bill.warnings, ensure_ascii=False),
            "filename": filename, "stored_path": stored_path, "sha256": sha256,
            "imported_at": datetime.now().isoformat(timespec="seconds"),
        }
        update = ", ".join(f"{k} = excluded.{k}" for k in fields if k not in ("provider", "number"))
        with self._db() as db:
            db.execute("INSERT INTO accounts VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                       (bill.provider, bill.account, guess, bill.address))
            db.execute(
                f"INSERT INTO documents ({', '.join(fields)}) VALUES ({', '.join('?' * len(fields))}) "
                f"ON CONFLICT (provider, number) DO UPDATE SET {update}", tuple(fields.values()))
            return db.execute("SELECT id FROM documents WHERE provider = ? AND number = ?",
                              (bill.provider, bill.number)).fetchone()[0]

    def documents(self) -> list[dict]:
        rows = self._all(
            "SELECT d.*, a.property, a.address FROM documents d JOIN accounts a USING (provider, account) "
            "ORDER BY d.period_end DESC, d.issue_date DESC, d.id DESC")
        return periods.assign([_decoded(r) for r in rows])

    def move_document(self, doc_id: int, stored_path: str) -> None:
        """PDF-ът вече е на друго място в папката. Празно: файлът го няма, данните от него остават."""
        with self._db() as db:
            db.execute("UPDATE documents SET stored_path = ? WHERE id = ?", (stored_path, doc_id))

    def delete_document(self, doc_id: int) -> None:
        with self._db() as db:
            db.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
            db.execute("DELETE FROM accounts WHERE NOT EXISTS (SELECT 1 FROM documents d "
                       "WHERE d.provider = accounts.provider AND d.account = accounts.account)")

    # ---------- файлове в папката с фактурите ----------

    def files(self) -> dict[str, dict]:
        """път -> {stamp, status, doc, message}"""
        return {r["path"]: r for r in self._all("SELECT * FROM files ORDER BY path")}

    def set_files(self, rows: list[tuple[str, str, str, str, str]], gone: Iterable[str] = ()) -> None:
        """rows: (път, отпечатък, статус, доставчик/номер, съобщение); gone: файлове, които вече ги няма."""
        with self._db() as db:
            db.executemany("DELETE FROM files WHERE path = ?", [(p,) for p in gone])
            db.executemany("INSERT OR REPLACE INTO files VALUES (?, ?, ?, ?, ?)", rows)

    # ---------- договори ----------

    def contracts(self) -> list[dict]:
        rows = self._all("SELECT * FROM contracts ORDER BY service, property, signed IS NOT NULL, signed, id")
        for r in rows:
            for f in ("signed", "expires"):
                r[f] = date.fromisoformat(r[f]) if r[f] else None
        return rows

    @staticmethod
    def _prices_follow_contracts(db: sqlite3.Connection) -> None:
        """Цена, отбелязана като „плащах толкова и преди това“, важи от първата сметка по договора, по който е.

        Иначе месеците между подписването и въвеждането ѝ минават за предположение и платеното над договора не се вижда.
        """
        firsts = db.execute("SELECT * FROM recurring r WHERE backfill = 1 AND NOT EXISTS (SELECT 1 FROM recurring e WHERE "
                            "e.service = r.service AND e.property = r.property AND e.valid_from < r.valid_from)").fetchall()
        for r in firsts:
            signed = [first_bill(date.fromisoformat(c["signed"])) for c in db.execute(
                "SELECT signed FROM contracts WHERE service = ? AND property = ? AND signed IS NOT NULL",
                (r["service"], r["property"]))]
            if (start := max((m for m in signed if m <= r["valid_from"]), default=r["valid_from"])) < r["valid_from"]:
                db.execute("UPDATE recurring SET valid_from = ? WHERE id = ?", (start, r["id"]))

    def save_contract(self, service: str, prop: str, operator: str, signed: date | None = None,
                      expires: date | None = None, note: str = "", contract_id: int | None = None) -> None:
        """Без contract_id добавя нов договор, иначе поправя съществуващия.

        Поправеното начало мести и цената, въведена с договора: иначе тя остава от грешния месец.
        """
        operator = same_operator(operator, self.operators())
        values = (service, prop, operator, signed and signed.isoformat(), expires and expires.isoformat(), note.strip())
        with self._db() as db:
            db.execute("INSERT OR IGNORE INTO operators VALUES (?)", (operator,))
            if contract_id is None:
                db.execute("INSERT INTO contracts (service, property, operator, signed, expires, note) "
                           "VALUES (?, ?, ?, ?, ?, ?)", values)
            else:
                was = db.execute("SELECT signed FROM contracts WHERE id = ?", (contract_id,)).fetchone()["signed"]
                db.execute("UPDATE contracts SET service = ?, property = ?, operator = ?, signed = ?, expires = ?, "
                           "note = ? WHERE id = ?", (*values, contract_id))
                if was and signed:
                    old, new = first_bill(date.fromisoformat(was)), first_bill(signed)
                    taken = db.execute("SELECT 1 FROM recurring WHERE service = ? AND property = ? AND valid_from = ?",
                                       (service, prop, new)).fetchone()
                    if not taken:
                        db.execute("UPDATE recurring SET valid_from = ? WHERE service = ? AND property = ? "
                                   "AND valid_from = ?", (new, service, prop, old))
            self._prices_follow_contracts(db)

    def delete_contract(self, contract_id: int, tariff_id: int | None = None) -> None:
        """tariff_id: цената, въведена заедно с него. Без договора тя би останала да важи."""
        with self._db() as db:
            db.execute("DELETE FROM contracts WHERE id = ?", (contract_id,))
            if tariff_id is not None:
                db.execute("DELETE FROM recurring WHERE id = ?", (tariff_id,))

    def operators(self) -> list[str]:
        return [r["name"] for r in self._all("SELECT name FROM operators ORDER BY name")]

    def save_operator(self, name: str, was: str | None = None) -> str:
        """Нов оператор, или ново име на досегашния (was) и в договорите му. Връща името, с което е записан."""
        name = same_operator(name, [o for o in self.operators() if o != was])
        with self._db() as db:
            if was is not None:
                db.execute("UPDATE contracts SET operator = ? WHERE operator = ?", (name, was))
                db.execute("DELETE FROM operators WHERE name = ?", (was,))
            db.execute("INSERT OR IGNORE INTO operators VALUES (?)", (name,))
        return name

    def delete_operator(self, name: str) -> bool:
        """Само ако няма договор с него."""
        with self._db() as db:
            return db.execute("DELETE FROM operators WHERE name = ? AND name NOT IN (SELECT operator FROM contracts)",
                              (name,)).rowcount > 0

    # ---------- постоянни разходи ----------

    def recurring(self) -> list[dict]:
        return self._all("SELECT * FROM recurring ORDER BY service, property, valid_from")

    def set_tariff(self, service: str, prop: str, amount: float, per: str, valid_from: str,
                   speed_mbps: float | None = None, backfill: bool = False) -> None:
        """Нова цена от даден месец. Ако от същия месец вече има цена, само я поправя."""
        key = (service, prop, valid_from)
        with self._db() as db:
            fixed = db.execute("UPDATE recurring SET amount = ?, per = ?, speed_mbps = ? "
                               "WHERE service = ? AND property = ? AND valid_from = ?", (amount, per, speed_mbps, *key))
            if not fixed.rowcount:
                db.execute("INSERT INTO recurring (service, property, valid_from, amount, per, speed_mbps, backfill) "
                           "VALUES (?, ?, ?, ?, ?, ?, ?)", (*key, amount, per, speed_mbps, int(backfill)))
                self._prices_follow_contracts(db)

    def delete_tariff(self, tariff_id: int) -> None:
        with self._db() as db:
            db.execute("DELETE FROM recurring WHERE id = ?", (tariff_id,))

    def overrides(self) -> dict[tuple[str, str, str], float]:
        return {(r["service"], r["property"], r["month"]): r["amount"] for r in self._all("SELECT * FROM overrides")}

    def set_overrides(self, changes: dict[tuple[str, str, str], float | None]) -> None:
        """(услуга, апартамент, месец) -> сума; None маха ръчната сума и връща редовната."""
        with self._db() as db:
            for key, amount in changes.items():
                db.execute("DELETE FROM overrides WHERE service = ? AND property = ? AND month = ?", key)
                if amount is not None:
                    db.execute("INSERT INTO overrides VALUES (?, ?, ?, ?)", (*key, amount))

    def taxes(self) -> list[dict]:
        """[{id, label, reference, property, amounts: {година: сума}}]"""
        items = {r["id"]: {**r, "amounts": {}} for r in self._all("SELECT * FROM tax_items ORDER BY id")}
        for r in self._all("SELECT * FROM taxes"):
            items[r["item_id"]]["amounts"][r["year"]] = r["amount"]
        return list(items.values())

    def save_tax_item(self, label: str, reference: str, prop: str, item_id: int | None = None) -> int:
        """Обект, за който се плаща данък. Без item_id добавя нов. Връща номера му."""
        values = (label.strip(), reference.strip(), prop)
        with self._db() as db:
            if item_id is None:
                return db.execute("INSERT INTO tax_items (label, reference, property) VALUES (?, ?, ?)", values).lastrowid
            db.execute("UPDATE tax_items SET label = ?, reference = ?, property = ? WHERE id = ?", (*values, item_id))
            return item_id

    def delete_tax_item(self, item_id: int) -> None:
        with self._db() as db:
            db.execute("DELETE FROM tax_items WHERE id = ?", (item_id,))  # сумите му си отиват с него

    def set_taxes(self, changes: dict[tuple[int, int], float | None]) -> None:
        """(обект, година) -> сума; None маха въведената."""
        with self._db() as db:
            for (item_id, year), amount in changes.items():
                db.execute("DELETE FROM taxes WHERE item_id = ? AND year = ?", (item_id, year))
                if amount is not None:
                    db.execute("INSERT INTO taxes VALUES (?, ?, ?)", (item_id, year, amount))

    def replace_taxes(self, items: list[dict]) -> None:
        with self._db() as db:
            db.execute("DELETE FROM tax_items")
            for it in items:
                cur = db.execute("INSERT INTO tax_items (label, reference, property) VALUES (?, ?, ?)",
                                 (it["label"], it.get("reference", ""), it["property"]))
                db.executemany("INSERT INTO taxes VALUES (?, ?, ?)",
                               [(cur.lastrowid, int(y), a) for y, a in it["amounts"].items() if a is not None])

    def expenses(self) -> list[dict]:
        return self._all("SELECT * FROM expenses ORDER BY month DESC, id")

    def add_expense(self, month: str, service: str, prop: str, label: str, amount: float) -> None:
        with self._db() as db:
            db.execute("INSERT INTO expenses (month, service, property, label, amount) VALUES (?, ?, ?, ?, ?)",
                       (month, service, prop, label, amount))

    def replace_expenses(self, rows: list[dict]) -> None:
        with self._db() as db:
            db.execute("DELETE FROM expenses")
            db.executemany("INSERT INTO expenses (month, service, property, label, amount) "
                           "VALUES (:month, :service, :property, :label, :amount)", rows)

    # ---------- настройки, начални данни, архив ----------

    def get_meta(self, key: str, default: str = "") -> str:
        rows = self._all("SELECT value FROM meta WHERE key = ?", (key,))
        return rows[0]["value"] if rows else default

    def set_meta(self, key: str, value: str) -> None:
        with self._db() as db:
            db.execute("INSERT INTO meta VALUES (?, ?) ON CONFLICT DO UPDATE SET value = excluded.value", (key, value))

    def load_seed(self, path: Path) -> bool:
        """Зарежда seed.json веднъж. После всичко се редактира от апа и файлът не се чете повече."""
        if self.get_meta("seeded") or not path.is_file():
            return False
        seed = json.loads(path.read_text(encoding="utf-8"))
        by_name = {name: key for key, name in self.properties().items()}

        def prop(row: dict) -> dict:
            name = row.get("property", "Общи")
            return {**row, "property": by_name.get(name) or self.add_property(name)}

        if not self.recurring():
            for r in map(prop, seed.get("recurring", [])):
                self.set_tariff(r["service"], r["property"], r["amount"], r["per"], r["valid_from"], r.get("speed_mbps"),
                                backfill=r.get("backfill", True))
        if not self.taxes():
            self.replace_taxes([prop(r) for r in seed.get("taxes", [])])
        self.set_meta("seeded", datetime.now().isoformat(timespec="seconds"))
        return True

    def backup(self, directory: Path, keep: int = 14) -> Path | None:
        """Едно копие на ден. Пазят се последните `keep` и първото за всеки месец: ръчно въведеното няма друг източник."""
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"bills-{date.today().isoformat()}.db"
        if target.exists():
            return None
        with tempfile.TemporaryDirectory(dir=self.path.parent) as local:  # SQLite не обича мрежови дискове
            copy = sqlite3.connect(Path(local) / "copy.db")
            try:
                with self._db() as db:
                    db.backup(copy)
            finally:
                copy.close()
            shutil.copyfile(Path(local) / "copy.db", target.with_suffix(".tmp"))
        os.replace(target.with_suffix(".tmp"), target)
        copies = sorted(directory.glob("bills-????-??-??.db"))
        first = {p.stem[:13]: p for p in reversed(copies)}  # „bills-2026-12“ -> най-старото копие от месеца
        for old in copies[:-keep]:
            if old != first[old.stem[:13]]:
                old.unlink()
        return target
