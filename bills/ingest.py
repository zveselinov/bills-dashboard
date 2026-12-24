"""Приемане на фактури: качени през браузъра или пуснати в папката."""
from __future__ import annotations

import fcntl
import io
import threading
import zipfile
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import library
from .config import BACKUP, INVOICES_DIR, OLD_ARCHIVE_DIR, OLD_BACKUP_DIR, OLD_INBOX_DIR, OLD_TRASH_DIR, TRASH
from .pdf import VERSIONS, Bill, ParseError, parse_pdf
from .store import Store

NEW, KNOWN, DUPLICATE, ERROR = "new", "known", "duplicate", "error"

MAX_ZIP_FILES = 2000
MAX_ZIP_BYTES = 500 * 1024 * 1024

_threads = threading.Lock()
Progress = Callable[[int, int, str], None]


@dataclass
class Result:
    filename: str
    status: str
    message: str = ""
    bill: Bill | None = None


@contextmanager
def _alone(store: Store):
    """Две отворени вкладки, или апът и команда от терминала, да не местят едни и същи файлове."""
    with _threads, store.path.with_suffix(".lock").open("w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


# ---------- качване ----------

def unpack(uploads: Iterable[tuple[str, bytes]]) -> list[tuple[str, bytes]]:
    """ZIP файловете се заменят с PDF-ите в тях; останалото минава непроменено."""
    out: list[tuple[str, bytes]] = []
    for name, data in uploads:
        if not name.lower().endswith(".zip"):
            out.append((name, data))
            continue
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                infos = [i for i in z.infolist() if not i.is_dir() and i.filename.lower().endswith(".pdf")]
                if len(infos) > MAX_ZIP_FILES or sum(i.file_size for i in infos) > MAX_ZIP_BYTES:
                    out.append((name, b""))
                    continue
                out += [(i.filename.rsplit("/", 1)[-1], z.read(i)) for i in infos]
        except (zipfile.BadZipFile, RuntimeError):  # RuntimeError: архивът е с парола
            out.append((name, b""))
    return out


def ingest(store: Store, filename: str, data: bytes, root: Path = INVOICES_DIR) -> Result:
    """Качен файл отива в папката, ако фактурата е нова или ако PDF-ът ѝ го няма там."""
    sha = library.digest(data)
    if (same := store.find_hash(sha)) and library.locate(same, root):
        return Result(filename, DUPLICATE, f"същият файл е качен като № {same['number']}")
    try:
        bill = parse_pdf(data)
    except ParseError as exc:
        return Result(filename, ERROR, str(exc))
    known = store.find_document(bill.provider, bill.number)
    if known and library.locate(known, root):
        return Result(filename, DUPLICATE, f"фактура № {bill.number} вече е качена", bill)
    place = library.write(data, library.filed(bill.provider, bill.period_end, bill.number), root)
    store.save_document(bill, filename, place, sha)
    store.set_files([_row(root, place, KNOWN, bill)])
    if known:
        return Result(filename, DUPLICATE, f"№ {bill.number} я имаше, но без PDF; сега е върнат", bill)
    return Result(filename, NEW, "", bill)


def ingest_many(store: Store, uploads: Iterable[tuple[str, bytes]], progress: Progress | None = None,
                root: Path = INVOICES_DIR) -> list[Result]:
    files = unpack(uploads)
    results = []
    with _alone(store):
        for i, (name, data) in enumerate(files, 1):
            if progress:
                progress(i, len(files), name)
            results.append(ingest(store, name, data, root))
        store.resolve_accounts()
    return results


# ---------- папката ----------

def _key(bill: Bill | dict) -> str:
    provider, number = (bill["provider"], bill["number"]) if isinstance(bill, dict) else (bill.provider, bill.number)
    return f"{provider}/{number}"


def _row(root: Path, rel: str, status: str, bill: Bill | dict | None = None, message: str = "") -> tuple:
    info = (root / rel).stat()
    return rel, f"{info.st_size}:{info.st_mtime_ns}", status, _key(bill) if bill else "", message


def unread(store: Store, root: Path = INVOICES_DIR) -> tuple[list[str], set[str]]:
    """(нови или сменени файлове, вече изчезнали). Не отваря нито един PDF, затова е евтино."""
    found, known = library.pdfs(root), store.files()
    fresh = [rel for rel, stamp in found.items() if stamp and known.get(rel, {}).get("stamp") != stamp]
    return fresh, known.keys() - found.keys()


def scan(store: Store, progress: Progress | None = None, root: Path = INVOICES_DIR) -> list[Result]:
    """Прочита новото в папката: нови фактури, преместени и презаписани файлове."""
    results = []
    with _alone(store):
        fresh, gone = unread(store, root)
        owners = {d["stored_path"]: d for d in store.documents()}
        rows = []
        for i, rel in enumerate(fresh, 1):
            if progress:
                progress(i, len(fresh), rel)
            try:
                place, result = _take(store, root, rel, owners.get(rel))
                status = KNOWN if result.status == NEW else result.status
                # Фактура, която не можа да се прибере, остава непрочетена: следващият път пак се опитва
                if place and ("/" in place or status != KNOWN):
                    rows.append(_row(root, place, status, result.bill, result.message))
            except FileNotFoundError:  # изтрит, докато четем
                continue
            results.append(result)
        if rows or gone:
            store.set_files(rows, gone)
            store.resolve_accounts()
    return results


def _take(store: Store, root: Path, rel: str, owner: dict | None) -> tuple[str, Result]:
    """Един файл от папката -> къде е сега (празно: в _trash) и какво е.

    owner: фактурата, която досега беше в този файл.
    """
    path, on_top = root / rel, "/" not in rel
    data = path.read_bytes()
    sha = library.digest(data)
    doc, bill, error = store.find_hash(sha), None, ""
    if doc is None:
        try:
            bill = parse_pdf(data)
        except ParseError as exc:
            error = str(exc)
        else:
            doc = store.find_document(bill.provider, bill.number)
    if owner and owner["sha256"] != sha and (doc is None or doc["id"] != owner["id"]):
        store.move_document(owner["id"], "")  # файлът е презаписан с друго; данните от старата фактура остават
    if error:
        return rel, Result(rel, ERROR, error)
    what = bill or doc
    if doc and doc["stored_path"] != rel and library.locate(doc, root):
        place = _put_away(path, f"{TRASH}/{path.name}", root) if on_top else rel
        return rel if place == rel else "", Result(rel, DUPLICATE, f"вече я има: {doc['stored_path']}", what)

    place = rel
    if on_top:
        provider, end, number = (bill.provider, bill.period_end, bill.number) if bill else (
            doc["provider"], doc["period_end"], doc["number"])
        place = _put_away(path, library.filed(provider, end, number), root)
    if bill:
        store.save_document(bill, path.name, place, sha)
    else:
        store.move_document(doc["id"], place)
    return place, Result(path.name, KNOWN if doc else NEW, "", what)


def _put_away(path: Path, name: str, root: Path) -> str:
    """Прибира файл от горе. Ако в папката не може да се пише, той си остава на място и се чете оттам."""
    try:
        place = library.copy(path, name, root)
    except FileNotFoundError:
        raise
    except OSError:
        return path.name
    try:
        path.unlink()
    except OSError:  # чужд файл, който не може да се трие
        (root / place).unlink()
        return path.name
    return place


def without_pdf(store: Store, root: Path = INVOICES_DIR) -> list[dict]:
    """Фактурите, чийто файл го няма. С един списък на папката, а не с въпрос за всеки файл: дялът може да е мрежов."""
    there = library.pdfs(root).keys()
    return [d for d in store.documents() if d["stored_path"] not in there and library.locate(d, root) is None]


def remove(store: Store, doc: dict, root: Path = INVOICES_DIR) -> None:
    """Маха фактурата от сметката. Всички нейни копия отиват в _trash, иначе следващият прочит би я върнал."""
    if reason := library.problem(root):
        raise OSError(reason)
    with _alone(store):
        copies = [rel for rel, row in store.files().items() if row["doc"] == _key(doc)]
        paths = {root / rel for rel in copies} | {library.locate(doc, root)}
        for path in paths:
            if path and path.is_file():
                library.copy(path, f"{TRASH}/{path.name}", root)
                path.unlink()
        store.delete_document(doc["id"])
        store.set_files([], copies)


def outdated(store: Store, root: Path = INVOICES_DIR) -> list[dict]:
    """Фактурите, прочетени от по-стара версия на парсера. Проверява се веднъж след всяка нова версия."""
    if store.get_meta("parsers") == str(VERSIONS):
        return []
    return [d for d in store.documents()
            if d["details"].get("version", 1) < VERSIONS.get(d["provider"], 1) and library.locate(d, root)]


def read_again(store: Store, progress: Progress | None = None, docs: list[dict] | None = None,
               root: Path = INVOICES_DIR) -> list[Result]:
    """Чете наново познатите фактури. Изборът на апартамент, платените и ръчните суми не се пипат."""
    results = []
    with _alone(store):
        docs = store.documents() if docs is None else docs
        for i, d in enumerate(docs, 1):
            if progress:
                progress(i, len(docs), d["filename"])
            path = library.locate(d, root)
            try:
                if path is None:
                    raise ParseError("PDF-ът го няма в папката")
                data = path.read_bytes()
                bill = parse_pdf(data)
                if _key(bill) != _key(d):
                    raise ParseError(f"в PDF-а вече е друга фактура, № {bill.number}")
            except ParseError as exc:
                results.append(Result(d["filename"], ERROR, f"№ {d['number']}: {exc}"))
                continue
            store.save_document(bill, d["filename"], d["stored_path"], library.digest(data))
            results.append(Result(d["filename"], KNOWN, "", bill))
        store.resolve_accounts()
        store.set_meta("parsers", str(VERSIONS))
        # Непознатите файлове получават втори шанс: новият парсер може вече да ги разбира
        store.set_files([], [rel for rel, row in store.files().items() if row["status"] == ERROR])
    return results


# ---------- пренасяне от старото място ----------

def leftovers(root: Path = INVOICES_DIR, old: Path = OLD_ARCHIVE_DIR, inbox: Path = OLD_INBOX_DIR) -> list[Path]:
    """PDF-ите, които още са на старите места: в архива до базата и пуснатите в inbox."""
    archived = [old / rel for rel in library.pdfs(old)] if old != root and old.is_dir() else []
    waiting = library.pdfs(inbox).items() if inbox.is_dir() else ()
    return archived + [inbox / rel for rel, stamp in waiting
                       if stamp and rel.split("/")[0] not in ("failed", "duplicates")]


def relocate(store: Store, progress: Progress | None = None, root: Path = INVOICES_DIR, old: Path = OLD_ARCHIVE_DIR,
             inbox: Path = OLD_INBOX_DIR, services: Iterable[tuple[Path, str]] = (
                 (OLD_TRASH_DIR, TRASH), (OLD_BACKUP_DIR, BACKUP))) -> int:
    """Пренася фактурите в новата папка и връща колко са. Прекъсне ли, следващият път продължава оттам.

    Старият файл се трие последен: след като копието е прочетено обратно и базата сочи към него. Ако същият
    PDF вече е в новата папка, се ползва той.
    """
    done = 0
    with _alone(store):
        waiting = leftovers(root, old, inbox)
        docs = {d["stored_path"]: d for d in store.documents()}
        # Само подредените: файл направо в папката може да бъде презаписан от следващия invoice.pdf
        have = {library.digest((root / rel).read_bytes()): rel
                for rel in library.pdfs(root) if "/" in rel} if waiting else {}
        for i, path in enumerate(waiting, 1):
            if progress:
                progress(i, len(waiting), path.name)
            if not path.is_relative_to(old):  # пуснат в стария inbox: нататък е като всеки нов файл
                library.copy(path, path.name, root)
                path.unlink()
                continue
            rel = path.relative_to(old).as_posix()
            doc, sha = docs.get(rel), library.digest(path.read_bytes())
            place = have.get(sha) or library.copy(
                path, library.filed(doc["provider"], doc["period_end"], doc["number"]) if doc else rel, root)
            have[sha] = place
            if doc:
                store.move_document(doc["id"], place)
                store.set_files([_row(root, place, KNOWN, doc)])
            path.unlink()
            done += 1
        for folder, name in services:
            for path in sorted(p for p in folder.rglob("*") if p.is_file()) if folder.is_dir() else ():
                library.copy(path, f"{name}/{path.name}", root)
                path.unlink()
            library.prune(folder)
        if old != root:
            library.prune(old)
            library.prune(inbox)
    return done
