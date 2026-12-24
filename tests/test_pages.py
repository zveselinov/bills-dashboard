"""Всяка страница се отваря: с празна база, само с постоянни разходи и с фактури."""
import io
import json
import os
import shutil
import time
from datetime import date, timedelta
from pathlib import Path

import factory as f
import pytest
from streamlit.testing.v1 import AppTest

from bills import config, ingest, library, ui
from bills import months as mm
from bills.store import Store

APP = str(Path(__file__).resolve().parent.parent / "app.py")
PAGES = ("views/overview.py", "views/apartments.py", "views/usage.py", "views/invoices.py", "views/phone.py",
         "views/fixed.py")
SEED = {
    "recurring": [
        {"service": "phone", "amount": 10.0, "per": "month", "valid_from": "2026-01"},
        {"service": "internet", "property": "Люлин", "amount": 60.0, "per": "year", "speed_mbps": 100,
         "valid_from": "2026-01"},
        {"service": "internet", "property": "Овча купел", "amount": 60.0, "per": "year", "speed_mbps": 25,
         "valid_from": "2026-10"}],
    "taxes": [{"label": "Жилище", "property": "Люлин", "amounts": {"2026": 40.0}}],
}


pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture
def seeded(home):
    (home / "seed.json").write_text(json.dumps(SEED), encoding="utf-8")


@pytest.fixture
def with_invoices(seeded, as_text):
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


# ---------- папката с фактурите ----------

def drop(name: str, text: str, folder: Path = config.INVOICES_DIR) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text)
    os.utime(folder / name, (time.time() - 60,) * 2)


NEXT_WATER = f.voda("0100000099", date(2026, 12, 1), date(2026, 12, 31), 7, issued=date(2026, 12, 31), due=date(2027, 1, 20))


def test_file_dropped_in_the_folder_is_read_when_the_app_opens(with_invoices):
    drop("invoice.pdf", NEXT_WATER)
    drop("гаранция.pdf", "не е сметка " * 40)
    app = open_page("views/invoices.py")
    assert any("1 нова, 1 не се прочете" in m.value for m in app.markdown)
    assert Store().find_document("sofiyska_voda", "0100000099")["stored_path"] == "Вода/2026/2026-12-31_0100000099.pdf"
    assert any("гаранция.pdf" in h.proto.body for h in app.get("html"))
    assert list((config.INVOICES_DIR / config.BACKUP).glob("bills-*.db"))  # копието на базата е на другия диск


def test_invoices_from_the_previous_version_are_moved(with_invoices):
    home = config.OLD_ARCHIVE_DIR
    for doc in Store().documents():  # както ги е държала v3
        old = home / doc["provider"] / f"{doc['number']}.pdf"
        old.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(library.locate(doc), old)
        Store().move_document(doc["id"], old.relative_to(home).as_posix())
    drop("нова.pdf", NEXT_WATER, config.OLD_INBOX_DIR)
    open_page(PAGES[0])
    docs = Store().documents()
    assert not home.exists() and not config.OLD_INBOX_DIR.exists()
    assert all(d["stored_path"].split("/")[0] in ("Ток", "Вода", "Топлофикация") and library.locate(d) for d in docs)
    assert "0100000099" in [d["number"] for d in docs]


def test_app_works_when_the_folder_is_read_only(with_invoices, monkeypatch):
    drop("стара.pdf", NEXT_WATER, config.OLD_ARCHIVE_DIR / "electrohold")
    monkeypatch.setattr(library, "problem", lambda *_: "Permission denied")
    app = open_page(PAGES[0])
    assert any("не може да пише" in e.value and "Permission denied" in e.value for e in app.error)
    assert app.title[0].value == "Ноември 2026" and list(config.OLD_BACKUP_DIR.glob("bills-*.db"))


@pytest.fixture
def silent_share(monkeypatch):
    """Сървърът с папката е изключен: всяко докосване до нея би увиснало, затова тук е грешка."""
    def guarded(real):
        def call(path, *args, **kwargs):
            if isinstance(path, str | os.PathLike) and Path(path).is_relative_to(config.INVOICES_DIR):
                raise AssertionError(f"докосва дяла: {path}")
            return real(path, *args, **kwargs)
        return call

    monkeypatch.setattr(library, "answers", lambda root=config.INVOICES_DIR: root != config.INVOICES_DIR)
    for name in ("stat", "scandir", "listdir", "open", "mkdir", "statvfs", "chmod", "chown", "utime", "unlink", "replace"):
        monkeypatch.setattr(os, name, guarded(getattr(os, name)))
    monkeypatch.setattr(io, "open", guarded(io.open))


@pytest.mark.parametrize("page", PAGES)
def test_app_works_while_the_server_with_the_folder_is_off(with_invoices, silent_share, page):
    app = open_page(page)
    assert any("не отговаря" in e.value for e in app.error)
    if page == PAGES[0]:
        assert app.title[0].value == "Ноември 2026"


def test_details_and_upload_while_the_server_is_off(with_invoices, silent_share):
    """Прозорецът на месеца се отваря без PDF-ите, а качената фактура чака до базата."""
    app = AppTest.from_file(APP, default_timeout=30)
    app.session_state["month_monthly"] = "2026-11"
    app.run()
    assert not app.exception, app.exception[0].message
    ingest.ingest_many(Store(), [("нова.pdf", NEXT_WATER.encode())], root=ui.upload_folder())
    assert (config.OLD_ARCHIVE_DIR / "Вода/2026/2026-12-31_0100000099.pdf").is_file()


def test_disk_that_is_not_mounted_is_reported(with_invoices):
    shutil.rmtree(config.INVOICES_DIR)
    app = open_page(PAGES[0])
    assert any("не се чете" in e.value for e in app.error) and app.title[0].value == "Ноември 2026"
    config.INVOICES_DIR.mkdir()  # празна папка вместо диска
    app = open_page(PAGES[0])
    assert any("Закачен ли е дискът?" in e.value for e in app.error)


# ---------- телефон ----------

def test_phone_month_is_written_from_the_phone_page(with_invoices):
    app = open_page("views/phone.py")
    month = mm.of(date.today())
    app.text_input(key=f"phone_paid_{month}_0").set_value("15,30").run()
    app.button(key="phone_save").click().run()
    assert not app.exception and Store().overrides() == {("phone", "common", month): 15.3}
    app.selectbox(key="phone_month_1").set_value("2025-11").run()
    app.text_input(key="phone_paid_2025-11_1").set_value("22 лв").run()
    app.button(key="phone_save").click().run()
    assert Store().overrides()[("phone", "common", "2025-11")] == 11.25


def test_phone_month_is_written_from_the_dashboard(with_invoices):
    app = open_page(PAGES[0])
    month = mm.of(date.today())
    assert app.text_input(key=f"phone_amount_{month}").value == "10,00"
    app.button(key=f"phone_save_{month}").click().run()  # по договор: един клик
    assert not app.exception and Store().overrides() == {("phone", "common", month): 10.0}
    assert not [b for b in app.button if str(b.key).startswith("phone_save_")]


def test_contract_that_ends_soon_is_on_the_dashboard(with_invoices):
    today = date.today()
    Store().save_contract("phone", "common", "Yettel", today - timedelta(days=700), today + timedelta(days=20))
    Store().save_contract("internet", "lyulin", "Vivacom", None, today + timedelta(days=200))
    app = open_page(PAGES[0])
    (warning,) = [w.value for w in app.warning if "договорът" in w.value]
    assert "Телефон, Yettel" in warning and "още 20 дни" in warning
    tables = " ".join(h.proto.body for h in app.get("html"))
    assert "Интернет Люлин, Vivacom" in tables
    app = open_page("views/phone.py")
    assert any("Нов договор" in w.value for w in app.warning)


def test_new_contract_from_the_window(with_invoices):
    today = date.today()
    app = open_page("views/phone.py")
    next(b for b in app.button if b.label == "Въведи договора").click().run()
    app.selectbox(key="operator_phone_common_new").set_value("Yettel").run()
    app.date_input(key="signed_phone_common_new").set_value(today).run()
    app.button(key="term_24_phone_common_new").click().run()
    app.text_input(key="fee_phone_common_new").set_value("12,50").run()
    app.button(key="save_phone_common_new").click().run()
    assert not app.exception
    (contract,) = Store().contracts()
    assert (contract["operator"], contract["signed"], contract["expires"]) == ("Yettel", today, mm.later(today, 24))
    prices = [(r["amount"], r["valid_from"]) for r in Store().recurring() if r["service"] == "phone"]
    assert prices == [(10.0, "2026-01"), (12.5, mm.of(today))]
