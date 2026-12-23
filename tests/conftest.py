import os
import sys
import tempfile
from pathlib import Path

import pytest

# Преди първия import: страниците работят с временна папка, никога с истинските данни
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="bills-test-")
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from bills import ingest  # noqa: E402
from bills.pdf import parse_text  # noqa: E402
from bills.store import Store  # noqa: E402


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "bills.db")


@pytest.fixture
def load(store, tmp_path, monkeypatch):
    """load(текст, ...) внася измислени фактури по истинския път, само без самия PDF файл."""
    monkeypatch.setattr(ingest, "parse_pdf", lambda data: parse_text(data.decode()))
    counter = iter(range(10_000))

    def _load(*texts):
        files = [(f"{next(counter)}.pdf", text.encode()) for text in texts]
        return ingest.ingest_many(store, files, archive=tmp_path / "invoices")

    return _load
