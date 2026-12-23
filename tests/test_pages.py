"""Всяка страница се отваря: с празна база, само с постоянни разходи и с фактури."""
import json
import shutil
from datetime import date
from pathlib import Path

import factory as f
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from bills import config, ingest
from bills import months as mm
from bills.pdf import parse_text
from bills.store import Store

APP = str(Path(__file__).resolve().parent.parent / "app.py")
PAGES = ("views/overview.py", "views/apartments.py", "views/usage.py", "views/invoices.py", "views/fixed.py")
SEED = {
    "recurring": [
        {"service": "phone", "amount": 10.0, "per": "month", "valid_from": "2026-01"},
        {"service": "internet", "property": "Люлин", "amount": 60.0, "per": "year", "speed_mbps": 100,
         "valid_from": "2026-01"},
        {"service": "internet", "property": "Овча купел", "amount": 60.0, "per": "year", "speed_mbps": 25,
         "valid_from": "2026-10"}],
    "taxes": [{"label": "Жилище", "property": "Люлин", "amounts": {"2026": 40.0}}],
}


@pytest.fixture(autouse=True)
def home():
    """Чиста папка с данни и празен кеш за всеки тест."""
    shutil.rmtree(config.HOME_DIR, ignore_errors=True)
    config.HOME_DIR.mkdir(parents=True)
    st.cache_data.clear()
    st.cache_resource.clear()
    return config.HOME_DIR


@pytest.fixture
def seeded(home):
    (home / "seed.json").write_text(json.dumps(SEED), encoding="utf-8")


@pytest.fixture
def with_invoices(seeded, monkeypatch):
    monkeypatch.setattr(ingest, "parse_pdf", lambda data: parse_text(data.decode()))
    texts = []
    for i, m in enumerate(mm.span("2025-06", "2026-11"), 10):
        start, end = mm.bounds(m)
        cold = m[5:] in ("11", "12", "01", "02", "03")
        texts += [
            f.electrohold(f"04000000{i}", start, end, issued=end, due=date(2027, 1, 14)),
            f.toplo(f"16000000{i}", start, end, heating=0.5 * cold, building=0.1 * cold, due=end, degree_days=300.0 * cold),
        ]
        if m != "2026-02":  # една липсваща фактура
            texts.append(f.voda(f"01000000{i}", start, end, 6, issued=end, due=end,
                                meters=[("10000001", start, 10, "реален", end, 16, "реален")]))
    start, end = date(2026, 10, 5), date(2026, 11, 25)
    texts.append(f.voda("0200000001", start, end, 2, issued=end, due=end, account="2000000002", address=f.OVCHA))
    texts.append(f.electrohold("0500000001", date(2026, 11, 1), date(2026, 11, 30), issued=end, due=end,
                               client="300000000009", address="СОФИЯ, ул. НЕПОЗНАТА 9"))
    ingest.ingest_many(Store(), [(f"{i}.pdf", t.encode()) for i, t in enumerate(texts)])


def open_page(page: str, **filters) -> AppTest:
    app = AppTest.from_file(APP, default_timeout=30).run()
    if page != PAGES[0]:
        app.switch_page(page).run()
    for key, value in filters.items():
        for control in [g for g in app.get("button_group") if g.key == key]:  # не всяка страница има филтри
            control.set_value(value).run()
            assert value in [g.value for g in app.get("button_group") if g.key == key]
    assert not app.exception, app.exception[0].message
    return app


@pytest.mark.parametrize("page", PAGES)
def test_empty_install(page):
    open_page(page)


@pytest.mark.parametrize("page", PAGES)
def test_only_fixed_costs(seeded, page):
    open_page(page)


@pytest.mark.parametrize("apartment", ["Всички", "Люлин", "Овча купел", "Общи"])
@pytest.mark.parametrize("period", ["12 месеца", "2025", "2026", "Всичко"])
@pytest.mark.parametrize("page", PAGES)
def test_with_invoices(with_invoices, page, apartment, period):
    open_page(page, apartment=apartment, period=period)


def test_overview_tells_what_is_missing(with_invoices):
    app = open_page(PAGES[0], period="2026")
    assert app.title[0].value == "Ноември 2026"
    assert any("Вода, Люлин за февруари 2026" in c.value for c in app.caption)
    assert any("непознат адрес" in w.value for w in app.warning)


@pytest.mark.parametrize("apartment", [None, "lyulin", "ovcha_kupel"])
@pytest.mark.parametrize("month", ["2025-06", "2026-02", "2026-11"])
def test_month_window(with_invoices, month, apartment):
    """Клик върху колона отваря месеца: редовете с фактурите и какво липсва."""
    app = AppTest.from_file(APP, default_timeout=30)
    if apartment:
        app = app.run().switch_page("views/apartments.py")
    app.session_state[f"month_apartment_{apartment}" if apartment else "month_monthly"] = month
    app.run()
    assert not app.exception, app.exception[0].message
    window = " ".join(m.value for m in app.markdown)
    if apartment != "ovcha_kupel":
        assert ("Липсва фактура" in window) == (month == "2026-02")


def test_missing_amount_is_written_from_its_row(with_invoices):
    app = open_page(PAGES[0])
    key = "overview_water_lyulin_2026-02"
    assert app.text_input(key=f"amount_{key}").value == "12,60"  # 6 m³ по водомера
    app.text_input(key=f"amount_{key}").set_value("13,05").run()
    app.button(key=f"save_{key}").click().run()
    assert not app.exception
    assert [(e["month"], e["amount"]) for e in Store().expenses()] == [("2026-02", 13.05)]
    assert not any("Липсва фактура" in c.value for c in app.caption)


def test_new_flat_from_unknown_address(with_invoices):
    app = open_page("views/invoices.py")
    account = "electrohold_300000000009"
    app.selectbox(key=f"assign_{account}").set_value("Овча купел").run()
    app.button(key=f"save_{account}").click().run()
    assert not app.exception
    assert {a["property"] for a in Store().accounts()} == {"lyulin", "ovcha_kupel"}


def test_paid_invoice_leaves_the_list(with_invoices):
    app = open_page(PAGES[0])
    paid = [b for b in app.button if str(b.key).startswith("paid_")]
    paid[0].click().run()
    assert not app.exception
    assert len([b for b in app.button if str(b.key).startswith("paid_")]) == len(paid) - 1
