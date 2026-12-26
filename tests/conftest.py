import os
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import pytest
import streamlit as st
import time_machine

# Измислените фактури свършват през ноември 2026. С истинския часовник след месец те вече щяха да липсват и тестовете да
# падат от само себе си. Друга дата: TEST_NOW=2027-02-28T12:00:00+00:00 pytest tests/test_payments.py
time_machine.travel(datetime.fromisoformat(os.environ.get("TEST_NOW", "2026-12-24T12:00:00+00:00")), tick=True).start()

# Преди първия import: страниците работят с временни папки, никога с истинските данни
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="bills-test-")
os.environ["INVOICES_DIR"] = tempfile.mkdtemp(prefix="bills-test-invoices-")
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from bills import charts, config, ingest  # noqa: E402
from bills.pdf import parse_text  # noqa: E402
from bills.store import Store  # noqa: E402

charts.CHECKED = True


@pytest.fixture
def home():
    """Чисти папки и празен кеш, както при нова инсталация."""
    for path in (config.HOME_DIR, config.INVOICES_DIR):
        shutil.rmtree(path, ignore_errors=True)
        path.mkdir(parents=True)
    st.cache_data.clear()
    st.cache_resource.clear()
    return config.HOME_DIR


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "bills.db")


@pytest.fixture
def folder(tmp_path):
    """Папката с фактурите."""
    path = tmp_path / "invoices"
    path.mkdir()
    return path


@pytest.fixture
def as_text(monkeypatch):
    """„PDF-ите“ в тестовете са направо текстът, който pdfplumber би извадил."""
    monkeypatch.setattr(ingest, "parse_pdf", lambda data: parse_text(data.decode()))


@pytest.fixture
def load(store, folder, as_text):
    """load(текст, ...) внася измислени фактури по истинския път, само без самия PDF файл."""
    counter = iter(range(10_000))

    def _load(*texts):
        files = [(f"{next(counter)}.pdf", text.encode()) for text in texts]
        return ingest.ingest_many(store, files, root=folder)

    return _load
