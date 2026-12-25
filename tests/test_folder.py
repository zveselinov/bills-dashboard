"""Папката с фактурите: какво се прибира, какво се чете на място и как се пренася старият архив."""
import errno
import os
import shutil
import threading
import time
from datetime import date

import factory as f
import pytest

from bills import ingest, library
from bills.store import Store

D = date


def water(n, month, m3=6):
    return f.voda(f"010000000{n}", D(2026, month, 1), D(2026, month, 28), m3, issued=D(2026, month, 28), due=D(2026, 12, 30))


@pytest.fixture
def put(folder, as_text):
    """put(път, текст) пуска файл в папката, като копиран преди минута."""
    def _put(rel, text, age=60, root=folder):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        stamp = time.time() - age
        os.utime(path, (stamp, stamp))
        return path
    return _put


def tree(root):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def seen(results):
    return [(r.filename, r.status) for r in results]


def paths(store):
    return {d["number"][-1]: d["stored_path"] for d in store.documents()}


def test_new_file_is_filed_and_its_name_is_free_again(store, folder, put):
    put("invoice.pdf", water(1, 9))
    assert seen(ingest.scan(store, root=folder)) == [("invoice.pdf", "new")]
    put("invoice.pdf", water(2, 10))  # следващият месец сайтът дава същото име
    assert seen(ingest.scan(store, root=folder)) == [("invoice.pdf", "new")]
    assert tree(folder) == ["Вода/2026/2026-09-28_0100000001.pdf", "Вода/2026/2026-10-28_0100000002.pdf"]
    assert ingest.scan(store, root=folder) == [] and ingest.unread(store, library.pdfs(folder)) == ([], set())


def test_files_in_subfolders_stay_where_their_owner_put_them(store, folder, put):
    put("Моите/Вода септември.PDF", water(1, 9))
    ingest.scan(store, root=folder)
    assert tree(folder) == ["Моите/Вода септември.PDF"] and paths(store) == {"1": "Моите/Вода септември.PDF"}
    (folder / "Моите/Вода септември.PDF").rename(folder / "Моите/09.pdf")
    assert seen(ingest.scan(store, root=folder)) == [("09.pdf", "known")] and paths(store) == {"1": "Моите/09.pdf"}


def test_overwritten_file_is_read_again(store, folder, put):
    """Записан върху стария файл: новата фактура влиза, а сумата на старата не се губи."""
    put("Вода/invoice.pdf", water(1, 9))
    ingest.scan(store, root=folder)
    put("Вода/invoice.pdf", water(2, 10), age=30)
    assert seen(ingest.scan(store, root=folder)) == [("invoice.pdf", "new")]
    assert paths(store) == {"1": "", "2": "Вода/invoice.pdf"}
    old = store.find_document("sofiyska_voda", "0100000001")
    assert library.locate(old, folder) is None
    (back,) = ingest.ingest_many(store, [("1.pdf", water(1, 9).encode())], root=folder)  # и PDF-ът може да се върне
    assert back.status == "duplicate" and "върнат" in back.message
    assert library.locate(store.find_document("sofiyska_voda", "0100000001"), folder).is_file()


def test_repeated_unknown_and_still_copying(store, folder, put):
    put("a.pdf", water(1, 9))
    ingest.scan(store, root=folder)
    put("a (1).pdf", water(1, 9))
    put("подредени/a.pdf", water(1, 9))
    put("гаранция.pdf", "не е сметка " * 40)
    put("още се копира.pdf", water(2, 10), age=0)
    results = ingest.scan(store, root=folder)
    assert sorted(seen(results)) == [("a (1).pdf", "duplicate"), ("гаранция.pdf", "error"), ("подредени/a.pdf", "duplicate")]
    assert "2026-09-28_0100000001.pdf" in results[0].message
    # повторените отгоре отиват в _trash, непознатите и подредените не се пипат
    assert tree(folder) == ["_trash/a (1).pdf", "Вода/2026/2026-09-28_0100000001.pdf", "гаранция.pdf", "още се копира.pdf",
                            "подредени/a.pdf"]
    assert ingest.scan(store, root=folder) == []
    assert [rel for rel, row in store.files().items() if row["status"] == "error"] == ["гаранция.pdf"]


def test_name_in_an_old_encoding_does_not_stop_the_rest(store, folder, put):
    put("a.pdf", water(1, 9))
    with open(os.fsencode(folder) + b"/\xd2\xee\xea.pdf", "w") as file:  # „Ток“ в cp1251
        file.write(water(2, 10))
    assert seen(ingest.scan(store, root=folder)) == [("a.pdf", "new")]


def test_service_folders_are_not_read(store, folder, put):
    for name in ("_trash/a.pdf", ".Trash-1000/b.pdf", "@eaDir/c.pdf", "#recycle/d.pdf", "$RECYCLE.BIN/e.pdf"):
        put(name, water(1, 9))
    assert ingest.scan(store, root=folder) == [] and not store.documents()


def test_deleted_invoice_does_not_come_back(store, folder, put):
    put("a.pdf", water(1, 9))
    put("копие/a.pdf", water(1, 9))
    ingest.scan(store, root=folder)
    ingest.remove(store, store.documents()[0], folder)
    assert not store.documents() and all(p.startswith("_trash/") for p in tree(folder))
    assert ingest.scan(store, root=folder) == [] and not store.documents()
    assert ingest.ingest_many(store, [("a.pdf", water(1, 9).encode())], root=folder)[0].status == "new"  # може пак


def test_lost_database_is_rebuilt_from_the_folder(store, folder, put, tmp_path):
    put("a.pdf", water(1, 9))
    put("Моите/b.pdf", water(2, 10))
    ingest.scan(store, root=folder)
    fresh = Store(tmp_path / "нова.db")
    ingest.scan(fresh, root=folder)
    assert paths(fresh) == paths(store)


def test_reading_again_keeps_the_choices(store, folder, put):
    put("a.pdf", f.voda("0100000001", D(2026, 9, 1), D(2026, 9, 28), 6, issued=D(2026, 9, 28), due=D(2026, 12, 30),
                        address="1000,МЛАДОСТ,СОФИЯ,ж.к. Младост 1 Бл:1"))
    put("друго.pdf", "не е сметка " * 40)
    ingest.scan(store, root=folder)
    doc = store.documents()[0]
    store.assign_account("sofiyska_voda", doc["account"], "ovcha_kupel")
    store.set_paid(doc["id"], True)
    assert [r.status for r in ingest.read_again(store, root=folder)] == ["known"]
    doc = store.documents()[0]
    assert (doc["property"], doc["paid_on"]) == ("ovcha_kupel", date.today())
    assert seen(ingest.scan(store, root=folder)) == [("друго.pdf", "error")]  # непознатите получават втори шанс


# ---------- пренасяне от v3 ----------

@pytest.fixture
def before(store, tmp_path, put):
    """Както е било до v3: архивът, кошчето, копията и inbox са до базата."""
    old = tmp_path / "home/invoices"
    old.mkdir(parents=True)
    put("sofiyska_voda/2026/1.pdf", water(1, 9), root=old)
    put("sofiyska_voda/2026/2.pdf", water(2, 10), root=old)
    ingest.scan(store, root=old)
    put("inbox/нова.pdf", water(3, 11), root=old.parent)
    put("inbox/failed/x.pdf", "нещо", root=old.parent)
    put("trash/изтрита.pdf", water(4, 8), root=old.parent)
    put("backups/bills-2026-12-01.db", "копие", root=old.parent)
    return old


def moves(before):
    home = before.parent
    return {"old": before, "inbox": home / "inbox",
            "services": [(home / "trash", "_trash"), (home / "backups", "_backup")]}


def test_old_archive_moves_to_the_new_folder(store, folder, before):
    times = {p.name: p.stat().st_mtime_ns for p in before.rglob("*.pdf")}
    assert ingest.relocate(store, root=folder, **moves(before)) == 2
    assert tree(folder) == ["_backup/bills-2026-12-01.db", "_trash/изтрита.pdf", "Вода/2026/2026-09-28_0100000001.pdf",
                            "Вода/2026/2026-10-28_0100000002.pdf", "нова.pdf"]
    assert (folder / "Вода/2026/2026-09-28_0100000001.pdf").stat().st_mtime_ns == times["1.pdf"]
    assert tree(before.parent) == ["inbox/failed/x.pdf"] and not before.exists()
    assert seen(ingest.scan(store, root=folder)) == [("нова.pdf", "new")]  # чакалата в inbox не е забравена
    assert all(library.locate(d, folder) for d in store.documents()) and len(store.documents()) == 3
    assert ingest.leftovers(folder, before, before.parent / "inbox") == []


def test_interrupted_move_continues(store, folder, before, monkeypatch):
    real, calls = library.copy, []

    def disk_full(source, rel, root):
        calls.append(rel)
        if len(calls) == 2:
            raise OSError(28, "No space left on device")
        return real(source, rel, root)

    monkeypatch.setattr(library, "copy", disk_full)
    with pytest.raises(OSError):
        ingest.relocate(store, root=folder, **moves(before))
    everywhere = [p for root in (folder, before) for p in root.rglob("*.pdf")]
    assert len(everywhere) == 2  # нито една не е загубена и нито една не е на две места
    ingest.relocate(store, root=folder, **moves(before))
    assert all(library.locate(d, folder) for d in store.documents())


def test_owner_already_has_the_same_files_there(store, folder, before, put):
    """Подредено негово копие се ползва направо, вместо същият PDF да стои два пъти."""
    put("Моите/септември.pdf", water(1, 9))
    put("октомври.pdf", water(2, 10))
    ingest.relocate(store, root=folder, **moves(before))
    ingest.scan(store, root=folder)
    assert paths(store) == {"1": "Моите/септември.pdf", "2": "Вода/2026/2026-10-28_0100000002.pdf",
                            "3": "Вода/2026/2026-11-28_0100000003.pdf"}
    assert "_trash/октомври.pdf" in tree(folder) and "октомври.pdf" not in tree(folder)


# ---------- права и дискове ----------

def test_missing_folder_is_a_problem_and_is_not_created(tmp_path):
    assert library.problem(tmp_path) is None
    assert library.problem(tmp_path / "няма") == "No such file or directory" and not (tmp_path / "няма").exists()


def test_file_that_cannot_be_moved_is_read_in_place(store, folder, put, monkeypatch):
    def read_only(*_):
        raise PermissionError(13, "Permission denied")
    put("a.pdf", water(1, 9))
    with monkeypatch.context() as patch:
        patch.setattr(library, "copy", read_only)
        assert seen(ingest.scan(store, root=folder)) == [("a.pdf", "new")] and paths(store) == {"1": "a.pdf"}
        assert seen(ingest.scan(store, root=folder)) == [("a.pdf", "known")]
    ingest.scan(store, root=folder)  # правата са оправени
    assert paths(store) == {"1": "Вода/2026/2026-09-28_0100000001.pdf"} == {"1": tree(folder)[0]}


def test_silent_server_does_not_hang_the_app(tmp_path, monkeypatch):
    """Изключен NAS: въпросът виси, но само един, и чакането е веднъж. Щом отговори, папката пак е на линия."""
    server, asked = threading.Event(), []

    def statvfs(path):
        asked.append(path)
        server.wait(10)

    monkeypatch.setattr(os, "statvfs", statvfs)
    monkeypatch.setattr(library, "ANSWER_SECONDS", 0.05)
    started = time.monotonic()
    assert [library.answers(tmp_path) for _ in range(20)] == [False] * 20
    assert library.problem(tmp_path) == "не отговаря" and time.monotonic() - started < 1 and len(asked) == 1
    server.set()
    library._contacts[tmp_path].thread.join()
    assert library.answers(tmp_path) and library.problem(tmp_path) is None


@pytest.mark.parametrize("code, online", [(errno.EHOSTDOWN, False), (errno.EIO, False), (errno.ENOENT, True)])
def test_what_counts_as_an_answer(tmp_path, monkeypatch, code, online):
    def statvfs(path):
        raise OSError(code, os.strerror(code))
    monkeypatch.setattr(os, "statvfs", statvfs)
    assert library.answers(tmp_path) == online


def test_nothing_is_deleted_while_the_folder_is_silent(store, folder, put, monkeypatch):
    put("a.pdf", water(1, 9))
    ingest.scan(store, root=folder)
    monkeypatch.setattr(library, "answers", lambda *_: False)
    with pytest.raises(OSError, match="не отговаря"):
        ingest.remove(store, store.documents()[0], folder)
    assert len(store.documents()) == 1


def test_disk_comes_back(store, folder, put, tmp_path):
    """Дискът изчезва и се връща: сумите остават, файловете се намират пак."""
    put("a.pdf", water(1, 9))
    ingest.scan(store, root=folder)
    shutil.move(folder, tmp_path / "откачен")
    folder.mkdir()
    assert ingest.scan(store, root=folder) == [] and len(store.documents()) == 1
    folder.rmdir()
    shutil.move(tmp_path / "откачен", folder)
    assert seen(ingest.scan(store, root=folder)) == [("2026-09-28_0100000001.pdf", "known")]


def test_written_file_has_the_rights_of_the_folder(folder):
    folder.chmod(0o2775)
    place = folder / library.write(b"%PDF", "Ток/2026/a.pdf", folder)
    assert place.stat().st_mode & 0o777 == 0o664 and place.parent.stat().st_mode & 0o7777 == 0o2775
    assert library.write(b"%PDF", "Ток/2026/a.pdf", folder) == "Ток/2026/a-2.pdf"
    assert not list(folder.rglob("*.tmp"))
