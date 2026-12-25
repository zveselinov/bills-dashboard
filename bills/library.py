"""Папката с фактурите: кой файл къде стои. Тук не се чете какво пише в PDF-ите, това е работа на ingest.

Правилата са две. Файл в подпапка е подреден от собственика си и не се мести. Файл направо в папката е нов
и се прибира като „Вода/2026/2026-11-15_0123456789.pdf“, за да е свободно името му за следващия invoice.pdf.
"""
from __future__ import annotations

import contextlib
import errno
import hashlib
import os
import stat
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .config import INVOICES_DIR, OLD_ARCHIVE_DIR, PROVIDERS, SERVICES

SERVICE_PREFIXES = ("_", ".", "@", "#", "$")  # _trash, _backup и служебните папки на NAS и Windows
SETTLE_SECONDS = 3  # файл, променян преди по-малко от толкова, може още да се копира

ANSWER_SECONDS = 6   # толкова чакаме папката да отговори: заспал NAS върти дисковете няколко секунди
TRUST_SECONDS = 5    # отговорила е скоро, не я питаме пак
RETRY_SECONDS = 60   # сървърът ѝ го няма, чак след толкова пробваме отново
DOWN = {errno.EHOSTDOWN, errno.EHOSTUNREACH, errno.ENETUNREACH, errno.ETIMEDOUT, errno.ENOTCONN, errno.ECONNREFUSED,
        errno.ECONNRESET, errno.ECONNABORTED, errno.EIO, errno.EAGAIN}


@dataclass
class _Contact:
    ok: bool = True
    at: float = float("-inf")
    thread: threading.Thread | None = None


_contacts: dict[Path, _Contact] = {}
_asking = threading.Lock()


def answers(root: Path = INVOICES_DIR) -> bool:
    """Отговаря ли папката.

    Мрежов дял, чийто сървър е изключен, не дава грешка, а увисва с минути, и страницата с него. Затова първият
    допир е от отделна нишка, която може и да не се върне.
    """
    with _asking:
        contact = _contacts.setdefault(root, _Contact())
        if contact.thread and contact.thread.is_alive():  # предишният въпрос още виси
            return False
        if time.monotonic() - contact.at > (TRUST_SECONDS if contact.ok else RETRY_SECONDS):
            contact.thread = threading.Thread(target=_ask, args=[root, contact], daemon=True)
            contact.thread.start()
            contact.thread.join(ANSWER_SECONDS)
        return contact.ok and not (contact.thread and contact.thread.is_alive())


def _ask(root: Path, contact: _Contact) -> None:
    """statvfs винаги стига до сървъра, а списъкът с файлове може да дойде от кеша. И „няма такава папка“ е отговор."""
    ok = True
    try:
        os.statvfs(root)
    except OSError as exc:
        ok = exc.errno not in DOWN
    contact.ok, contact.at = ok, time.monotonic()


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def filed(provider: str, period_end: date, number: str) -> str:
    """Мястото на фактурата в папката: „Ток/2026/2026-12-03_0123456789.pdf“."""
    return f"{SERVICES[PROVIDERS[provider][0]]}/{period_end.year}/{period_end.isoformat()}_{number}.pdf"


def _walk(root: Path) -> Iterator[tuple[str, os.stat_result]]:
    stack = [root]
    while stack:
        folder = stack.pop()
        try:
            entries = list(os.scandir(folder))
        except PermissionError:
            if folder == root:
                raise
            continue  # чужда подпапка не бива да спира останалите
        for e in entries:
            if e.name.startswith(SERVICE_PREFIXES) or not _is_utf8(e.name):
                continue
            if e.is_dir(follow_symlinks=False):
                stack.append(Path(e.path))
            elif e.name.lower().endswith(".pdf"):
                with contextlib.suppress(FileNotFoundError):  # изтрит в същия миг или счупен symlink
                    yield Path(e.path).relative_to(root).as_posix(), e.stat()


def _is_utf8(name: str) -> bool:
    """Име на кирилица от стар Windows архив не може да се запише в базата."""
    try:
        name.encode()
    except UnicodeEncodeError:
        return False
    return True


def pdfs(root: Path = INVOICES_DIR) -> dict[str, str]:
    """Всички PDF-и: път спрямо папката -> отпечатък (размер и час на промяна).

    Отпечатъкът е празен, докато файлът е съвсем пресен: може още да се копира.
    """
    now = time.time()
    return {rel: "" if 0 <= now - info.st_mtime < SETTLE_SECONDS else f"{info.st_size}:{info.st_mtime_ns}"
            for rel, info in sorted(_walk(root))}


def locate(doc: dict, root: Path = INVOICES_DIR) -> Path | None:
    """PDF-ът на фактурата. Докато пренасянето не е минало, още е на старото място."""
    for place in dict.fromkeys((root, INVOICES_DIR, OLD_ARCHIVE_DIR)):
        if doc["stored_path"] and answers(place) and (path := place / doc["stored_path"]).is_file():
            return path
    return None


def read(doc: dict) -> bytes:
    """Самият PDF, в мига, в който го поискат."""
    if path := locate(doc):
        return path.read_bytes()
    raise FileNotFoundError(f"PDF-ът на № {doc['number']} го няма в папката")


def problem(root: Path = INVOICES_DIR) -> str | None:
    """Защо в папката не може да се пише, или None. Проверява се с истински файл: правата лъжат в LXC, NFS и SMB.

    Липсваща папка не се създава: без mount тя би се оказала в самия контейнер и би изчезнала с него.
    """
    if not answers(root):
        return "не отговаря"
    try:
        if root == OLD_ARCHIVE_DIR:
            root.mkdir(parents=True, exist_ok=True)
        probe = root / f".проба-{os.getpid()}-{threading.get_ident()}"  # имената на кирилица също трябва да минават
        probe.write_bytes(b"ok")
        probe.unlink()
        return None
    except OSError as exc:
        return exc.strerror or str(exc)


def free_name(path: Path) -> Path:
    n, candidate = 1, path
    while candidate.exists():
        n += 1
        candidate = path.with_stem(f"{path.stem}-{n}")
    return candidate


def write(data: bytes, rel: str, root: Path = INVOICES_DIR) -> str:
    """Записва файла и го прочита обратно. Наполовина записан PDF не остава. Връща къде е отишъл."""
    target = free_name(root / rel)
    for folder in reversed([p for p in target.parents if p != root and root in p.parents and not p.exists()]):
        folder.mkdir()
        adopt(folder, root)
    tmp = target.with_suffix(".tmp")
    try:
        with tmp.open("wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        with tmp.open("rb") as f:
            os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)  # от диска или сървъра, а не от паметта
            if digest(f.read()) != digest(data):
                raise OSError(f"{target.name} не се записа вярно")
        adopt(tmp, root)
        os.replace(tmp, target)
        with contextlib.suppress(OSError):  # не всеки мрежов дял го умее
            fd = os.open(target.parent, os.O_RDONLY)
            os.fsync(fd)
            os.close(fd)
    finally:
        tmp.unlink(missing_ok=True)
    return target.relative_to(root).as_posix()


def adopt(path: Path, root: Path = INVOICES_DIR) -> None:
    """Същият собственик и права като папката: файлът трябва да може да се мести и трие и отвън, например по SMB."""
    info = root.stat()
    try:
        os.chown(path, info.st_uid, info.st_gid)
        path.chmod(stat.S_IMODE(info.st_mode) & (0o7777 if path.is_dir() else 0o666))
    except OSError:  # дялът не го позволява; файлът си е записан
        pass


def copy(source: Path, rel: str, root: Path = INVOICES_DIR) -> str:
    """Копие в папката, със същата дата на файла. Оригинала го трие извикващият, когато е сигурен."""
    info = source.stat()
    place = write(source.read_bytes(), rel, root)
    with contextlib.suppress(OSError):
        os.utime(root / place, ns=(info.st_atime_ns, info.st_mtime_ns))
    return place


def prune(root: Path) -> None:
    """Маха празните папки, които остават след преместване, заедно със самата root, ако и тя е празна."""
    if root.is_dir():
        for folder in sorted((p for p in root.rglob("*") if p.is_dir()), reverse=True):
            if not any(folder.iterdir()):
                folder.rmdir()
        if not any(root.iterdir()):
            root.rmdir()
