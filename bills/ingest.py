"""Приемане на фактури: качени през браузъра, пуснати в inbox/ или от ZIP архив."""
from __future__ import annotations

import hashlib
import io
import os
import shutil
import threading
import time
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from .config import ARCHIVE_DIR, INBOX_DIR, TRASH_DIR
from .pdf import VERSIONS, Bill, ParseError, parse_pdf
from .store import Store

NEW, DUPLICATE, ERROR = "new", "duplicate", "error"

MAX_ZIP_FILES = 2000
MAX_ZIP_BYTES = 500 * 1024 * 1024
SETTLE_SECONDS = 3  # файл, променян преди по-малко от толкова, може още да се копира

_lock = threading.Lock()  # две отворени вкладки да не внасят едновременно
Progress = Callable[[int, int, str], None]


@dataclass
class Result:
    filename: str
    status: str
    message: str = ""
    bill: Bill | None = None


def archive_path(bill: Bill) -> Path:
    return Path(bill.provider) / str(bill.period_end.year) / f"{bill.period_end.isoformat()}_{bill.number}.pdf"


def ingest(store: Store, filename: str, data: bytes, archive: Path = ARCHIVE_DIR) -> Result:
    sha = hashlib.sha256(data).hexdigest()
    if same := store.find_hash(sha):
        return Result(filename, DUPLICATE, f"същият файл е качен като № {same['number']}")
    try:
        bill = parse_pdf(data)
    except ParseError as exc:
        return Result(filename, ERROR, str(exc))
    if store.find_document(bill.provider, bill.number):
        return Result(filename, DUPLICATE, f"фактура № {bill.number} вече е качена", bill)

    rel = archive_path(bill)
    target = archive / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, target)  # наполовина записан PDF не може да остане в архива
    store.save_document(bill, filename, rel.as_posix(), sha)
    return Result(filename, NEW, "", bill)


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


def ingest_many(store: Store, uploads: Iterable[tuple[str, bytes]], progress: Progress | None = None,
                archive: Path = ARCHIVE_DIR) -> list[Result]:
    files = unpack(uploads)
    results = []
    with _lock:
        for i, (name, data) in enumerate(files, 1):
            if progress:
                progress(i, len(files), name)
            results.append(ingest(store, name, data, archive))
        store.resolve_accounts()
    return results


def inbox_files(inbox: Path = INBOX_DIR) -> list[Path]:
    """PDF-и, които чакат. Подпапките failed/ и duplicates/ са за вече обработените."""
    if not inbox.is_dir():
        inbox.mkdir(parents=True, exist_ok=True)
        return []
    now = time.time()
    return sorted(
        p for p in inbox.rglob("*")
        if p.is_file() and p.suffix.lower() == ".pdf"
        and p.relative_to(inbox).parts[0] not in ("failed", "duplicates")
        and now - p.stat().st_mtime > SETTLE_SECONDS
    )


def ingest_inbox(store: Store, progress: Progress | None = None, inbox: Path = INBOX_DIR,
                 archive: Path = ARCHIVE_DIR) -> list[Result]:
    results = []
    with _lock:
        files = inbox_files(inbox)
        for i, path in enumerate(files, 1):
            if progress:
                progress(i, len(files), path.name)
            result = ingest(store, path.name, path.read_bytes(), archive)
            if result.status == NEW:
                path.unlink()  # копието вече е в архива
            else:
                folder = inbox / ("duplicates" if result.status == DUPLICATE else "failed")
                folder.mkdir(exist_ok=True)
                shutil.move(path, _free_name(folder / path.name))
            results.append(result)
        store.resolve_accounts()
        for folder in sorted((p for p in inbox.rglob("*") if p.is_dir()), reverse=True):
            if folder.name not in ("failed", "duplicates") and not any(folder.iterdir()):
                folder.rmdir()
    return results


def remove(store: Store, doc: dict, archive: Path = ARCHIVE_DIR, trash: Path = TRASH_DIR) -> None:
    """Маха фактурата от сметката. PDF-ът се мести в trash/, за да може да се върне."""
    store.delete_document(doc["id"])
    path = archive / doc["stored_path"]
    if path.is_file():
        trash.mkdir(parents=True, exist_ok=True)
        shutil.move(path, _free_name(trash / path.name))


def _free_name(path: Path) -> Path:
    n, candidate = 1, path
    while candidate.exists():
        n += 1
        candidate = path.with_stem(f"{path.stem}-{n}")
    return candidate


def outdated(store: Store, archive: Path = ARCHIVE_DIR) -> list[Path]:
    """PDF-ите, прочетени от по-стара версия на парсера. Проверява се веднъж след всяка нова версия."""
    if store.get_meta("parsers") == str(VERSIONS):
        return []
    paths = [archive / d["stored_path"] for d in store.documents()
             if d["details"].get("version", 1) < VERSIONS.get(d["provider"], 1)]
    return [p for p in paths if p.is_file()]


def rescan_archive(store: Store, progress: Progress | None = None, archive: Path = ARCHIVE_DIR,
                   files: list[Path] | None = None) -> list[Result]:
    """Чете наново архивираните PDF-и: след подобрен парсер или при изгубена база."""
    results = []
    with _lock:
        files = sorted(archive.rglob("*.pdf")) if files is None else files
        for i, path in enumerate(files, 1):
            if progress:
                progress(i, len(files), path.name)
            data = path.read_bytes()
            try:
                bill = parse_pdf(data)
            except ParseError as exc:
                results.append(Result(path.name, ERROR, str(exc)))
                continue
            known = store.find_document(bill.provider, bill.number)
            store.save_document(bill, known["filename"] if known else path.name,
                                path.relative_to(archive).as_posix(), hashlib.sha256(data).hexdigest())
            results.append(Result(path.name, NEW, "", bill))
        store.resolve_accounts()
        store.set_meta("parsers", str(VERSIONS))
    return results
