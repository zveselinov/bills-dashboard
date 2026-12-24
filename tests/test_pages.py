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
         "views/internet.py", "views/taxes.py", "views/fixed.py")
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
                                meters=[("10000001", start, 6 * i, "реален", end, 6 * i + 6, "реален")]))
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


def html(app) -> str:
    return " ".join(h.proto.body for h in app.get("html")).replace(ui.NBSP, " ")


def cards(app: AppTest) -> dict[str, str]:
    """заглавие на карта -> какво пише в нея"""
    return {c.label: html(c) for c in app.get("card")}


# ---------- потребление ----------

def test_consumption_is_per_month_and_says_which_flat_it_is_for(with_invoices):
    """Мерките са от фактурите и на месец: „литри на ден“ не може да се сверят с нищо."""
    app = open_page("views/usage.py")
    shown = cards(app)
    assert "Средно на месец<b>6 m³</b>" in shown["Люлин, m³"] and "Ноември 2026<b>6 m³</b>" in shown["Люлин, m³"]
    assert "Общо за 2 месеца<b>2 m³</b>" in shown["Овча купел, m³"]
    assert "Топлофикация, Люлин" in html(app) and "на ден" not in html(app) and "литра" not in html(app)
    app = open_page("views/usage.py", apartment="Овча купел")
    assert "Вода, Овча купел" in html(app) and "Топлофикация" not in html(app)
    assert "Общо за 2 месеца<b>2 m³</b>" in cards(app)["По месеци, m³"]


def test_last_invoice_is_shown_next_to_the_chart(with_invoices):
    """Показанията от фактурата: с тях числото от графиката се сверява на място."""
    shown = cards(open_page("views/usage.py", apartment="Люлин", period="2026"))
    assert "№ 0100000027" in shown["По месеци, m³"] and "01.11 – 30.11.2026" in shown["По месеци, m³"]
    assert "<td>162</td><td>168</td><td>6</td>" in shown["По месеци, m³"]
    assert "<td>1 000</td><td>1 100</td><td>100</td>" in shown["По месеци, kWh"]
    assert "<td>Топла вода</td><td>0,100</td>" in shown["По месеци, MWh"]


def test_settled_invoice_says_what_counts_for_the_month(home, as_text):
    """Прогноза от 10 m³ и кредитно известие: на водомера са 9 m³ за двата месеца, общо 18,90 €."""
    def bill(n, month, m3, since, old, kind, new, new_kind):
        start, end = mm.bounds(month)
        return f.voda(f"010000000{n}", start, end, m3, issued=end, due=end, meters=[
            ("10000001", since or start, old, kind, end, new, new_kind)])
    texts = [bill(1, "2026-08", 10, None, 100, "реален", 110, "изчислен"),
             bill(2, "2026-09", -1, date(2026, 8, 1), 100, "реален", 109, "реален")]
    ingest.ingest_many(Store(), [(f"{i}.pdf", t.encode()) for i, t in enumerate(texts)])
    app = open_page("views/usage.py")
    assert "<td>Вече платени по прогноза</td><td></td><td></td><td>−10</td>" in cards(app)["По месеци, m³"]
    (note,) = [c.value.replace(ui.NBSP, " ") for c in app.caption if "След изравняването" in c.value]
    assert note == f"След изравняването за септември 2026 в сметките влизат {ui.num(18.9 * 30 / 61)} €."


def test_month_without_an_invoice_counts_with_what_the_meter_says(with_invoices):
    shown = cards(open_page("views/usage.py", apartment="Люлин", period="2026"))["По месеци, m³"]
    assert "Общо за 11 месеца<b>66 m³</b>" in shown and "без липсващата фактура" in shown
    assert "Средно на месец<b>6 m³</b><small>12,60 €" in shown  # средната сума е само от месеците, за които я има


# ---------- липсващи фактури ----------

def test_missing_invoice_is_marked_and_named(with_invoices):
    app = open_page("views/invoices.py")
    assert any("Липсва 1 фактура" in m.value for m in app.markdown)
    assert "февруари 2026: липсва Вода, Люлин" in cards(app)["Има ли липсваща фактура?"]
    app.text_input(key="amount_invoices_water_lyulin_2026-02").set_value("12,60").run()
    app.button(key="save_invoices_water_lyulin_2026-02").click().run()
    assert not app.exception and any("Няма липсващи фактури" in m.value for m in app.markdown)
    assert "липсва Вода" not in cards(app)["Има ли липсваща фактура?"]


def test_choice_of_flat_follows_to_the_next_page(with_invoices):
    """Отворена по адрес (или презаредена) страница, после друга от менюто."""
    app = AppTest.from_file(APP, default_timeout=30)
    app.query_params["apartment"], app.query_params["period"] = "Люлин", "2026"
    app.run().switch_page("views/usage.py").run()
    assert not app.exception and "Вода, Люлин" in html(app)
    assert {g.key: g.value for g in app.get("button_group") if g.key in ("apartment", "period")} == {
        "apartment": "Люлин", "period": "2026"}


def test_new_flat_is_not_mistaken_for_a_price_rise(with_invoices):
    shown = html(open_page(PAGES[0]))
    assert "от 12 пълни месеца, с Овча купел:" in shown and "с Овча купел за цялата година" in shown


def test_unusual_consumption_is_on_the_dashboard(with_invoices):
    ingest.ingest_many(Store(), [("теч.pdf", f.voda(
        "0100000099", date(2026, 12, 1), date(2026, 12, 31), 31, issued=date(2026, 12, 31), due=date(2027, 1, 20),
        meters=[("10000001", date(2026, 12, 1), 168, "реален", date(2026, 12, 31), 199, "реален")]).encode())])
    app = open_page(PAGES[0])
    (warning,) = [w.value.replace(ui.NBSP, " ") for w in app.warning if "обикновено" in w.value]
    assert "Вода, Люлин" in warning and "през декември 2026 са 31 m³, а обикновено са около 6,1 m³" in warning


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


def test_month_window_tells_that_the_forecast_was_settled(home, as_text):
    """Две прогнозни фактури по 10 m³ и кредитно известие: на водомера са 15 m³ за трите месеца."""
    def bill(n, month, m3, since, old, kind, new, new_kind):
        start, end = mm.bounds(month)
        return f.voda(f"010000000{n}", start, end, m3, issued=end, due=end, meters=[
            ("10000001", since or start, old, kind, end, new, new_kind)])
    texts = [bill(1, "2026-08", 10, None, 100, "реален", 110, "изчислен"),
             bill(2, "2026-09", 10, None, 110, "изчислен", 120, "изчислен"),
             bill(3, "2026-10", -5, date(2026, 8, 1), 100, "реален", 115, "реален")]
    ingest.ingest_many(Store(), [(f"{i}.pdf", t.encode()) for i, t in enumerate(texts)])
    for month, told in (("2026-08", "фактура № 0100000001 за 21,00"), ("2026-10", "фактура № 0100000003 за −10,50")):
        app = open_month(month)
        assert not app.exception and told in html(app) and "след изравняване" in html(app)
    assert "по реалния отчет в № 0100000003" in html(open_month("2026-09"))


def open_month(month: str) -> AppTest:
    app = AppTest.from_file(APP, default_timeout=30)
    app.session_state["month_monthly"] = month
    return app.run()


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


def test_phone_page_has_no_years_before_the_contract(with_invoices):
    """Нулите за старите години са въведени от човек, за да ги махне. Вече ги няма и без тях."""
    Store().set_overrides({("phone", "common", m): 0.0 for m in mm.span("2025-06", "2025-12")})
    Store().save_contract("phone", "common", "Yettel", date(2026, 4, 16), date(2028, 4, 15))
    app = open_page("views/phone.py")
    years = [e.value["Година"].tolist() for e in app.dataframe if "Година" in e.value]
    assert years == [[str(y) for y in range(date.today().year, 2025, -1)]]
    assert "за 24 месеца" in html(app)
    assert not any("2025" in c.value for c in app.caption)


def test_phone_total_is_for_all_the_years(with_invoices):
    """По договор 10 на месец от януари 2026, а за 2025 е въведен само юли. Предплатен бъдещ месец още не е „до момента“."""
    this_month = mm.of(date.today())
    Store().set_overrides({("phone", "common", "2026-03"): 25.0, ("phone", "common", "2025-07"): 7.5,
                           ("phone", "common", mm.add(this_month, 2)): 99.0})
    Store().save_contract("phone", "common", "Yettel", date(2026, 1, 10), date(2028, 1, 9))
    app = open_page("views/phone.py")
    total = 7.5 + 10.0 * len(mm.span("2026-01", this_month)) + 15
    assert f'aria-label="{ui.num(total)} € общо до момента"'.replace(ui.NBSP, " ") in html(app)
    assert f"Общо до момента {ui.num(total)} €".replace(ui.NBSP, " ") in html(app) and "За 2025<b>7,50 €</b>" in html(app)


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


# ---------- интернет ----------

def total_of(app: AppTest) -> str:
    """Числото на брояча горе."""
    return html(app).split('aria-label="')[1].split('"')[0]


def test_internet_fields_are_edited_in_place(with_invoices):
    app = open_page("views/internet.py")
    assert total_of(app) == "120,00 € на година" and app.text_input(key="price_internet_lyulin_0").value == "60,00"
    assert app.button(key="save_internet_lyulin_0").disabled  # още няма какво да се записва
    app.text_input(key="price_internet_lyulin_0").set_value("72").run()
    app.text_input(key="speed_internet_lyulin_0").set_value("300").run()
    assert any("Поправя цената, въведена от януари 2026" in c.value for c in app.caption)
    app.button(key="save_internet_lyulin_0").click().run()
    assert not app.exception and total_of(app) == "132,00 € на година"
    mine = [(r["amount"], r["speed_mbps"], r["valid_from"]) for r in Store().recurring()
            if (r["service"], r["property"]) == ("internet", "lyulin")]
    assert mine == [(72.0, 300.0, "2026-01")]


def test_new_internet_price_keeps_the_old_months(with_invoices):
    app = open_page("views/internet.py")
    app.text_input(key="price_internet_ovcha_kupel_0").set_value("84,00").run()
    app.selectbox(key="since_internet_ovcha_kupel_0").set_value("2026-12").run()
    app.selectbox(key="operator_internet_ovcha_kupel_0").set_value("Vivacom").run()
    app.date_input(key="expires_internet_ovcha_kupel_0").set_value(date(2027, 11, 30)).run()
    app.button(key="save_internet_ovcha_kupel_0").click().run()
    assert not app.exception
    assert [(r["amount"], r["valid_from"]) for r in Store().recurring() if r["property"] == "ovcha_kupel"] == [
        (60.0, "2026-10"), (84.0, "2026-12")]
    (contract,) = Store().contracts()
    assert (contract["service"], contract["operator"], contract["expires"]) == ("internet", "Vivacom", date(2027, 11, 30))


# ---------- данъци ----------

def field(item: int, year: int, version: int = 0) -> str:
    return f"tax_{Store().taxes()[item]['id']}_{year}_{version}"


def test_taxes_are_summed_while_typing_and_saved_with_the_button(with_invoices):
    Store().load_seed(config.SEED_FILE)
    Store().save_tax_item("Кола", "1234А1", "common")
    app, year = open_page("views/taxes.py"), date.today().year
    assert total_of(app) == f"40,00 € за {year}"
    app.text_input(key=field(1, year)).set_value("19,5").run()
    app.text_input(key=field(0, year)).set_value("41").run()
    assert "<span class='b-strong'>60,50</span>" in html(app)  # общото още преди „Запази“
    assert Store().taxes()[1]["amounts"] == {} and any("Незапазено: Жилище" in c.value for c in app.caption)
    app.button(key="taxes_save").click().run()
    assert not app.exception and total_of(app) == f"60,50 € за {year}"
    assert [i["amounts"] for i in Store().taxes()] == [{year: 41.0}, {year: 19.5}]
    app.text_input(key=field(1, year, 1)).set_value("").run()  # изтритата сума вече не се брои
    app.button(key="taxes_save").click().run()
    assert total_of(app) == f"41,00 € за {year}" and Store().taxes()[1]["amounts"] == {}


def test_wrong_tax_is_not_saved(with_invoices):
    app, year = open_page("views/taxes.py"), date.today().year
    app.text_input(key=field(0, year)).set_value("много").run()
    assert app.button(key="taxes_save").disabled and any("„много“ не е сума" in m.value for m in app.markdown)
    app.button(key="taxes_cancel").click().run()
    assert app.text_input(key=field(0, year, 1)).value == "40,00"


def test_taxed_object_is_added_changed_and_removed(with_invoices):
    app, year = open_page("views/taxes.py"), date.today().year
    next(b for b in app.button if b.label == "Добави обект").click().run()
    app.text_input(key="tax_label_new").set_value("Гараж").run()
    app.text_input(key="tax_amount_new").set_value("3,20").run()
    app.button(key="tax_save_new").click().run()
    assert not app.exception and [(i["label"], i["amounts"]) for i in Store().taxes()] == [
        ("Жилище", {2026: 40.0}), ("Гараж", {year: 3.2})]
    garage = Store().taxes()[1]["id"]
    app.button(key=f"tax_edit_{garage}").click().run()
    app.selectbox(key=f"tax_property_{garage}").set_value("ovcha_kupel").run()
    app.button(key=f"tax_save_{garage}").click().run()
    assert (Store().taxes()[1]["property"], Store().taxes()[1]["amounts"]) == ("ovcha_kupel", {year: 3.2})
    app.button(key=f"tax_edit_{garage}").click().run()
    app.button(key=f"tax_drop_{garage}").click().run()
    assert not app.exception and [i["label"] for i in Store().taxes()] == ["Жилище"]


def test_fixed_costs_lead_to_the_page_where_they_are_edited(with_invoices):
    app = open_page("views/fixed.py")
    shown = cards(app)["На месец и на година"]
    assert "Интернет 100 Mbps" in shown and "Данъци" in shown and "Жилище" not in shown
    app.button(key="open_lyulin_tax").click().run()
    assert not app.exception and app.title[0].value == "Данъци"
