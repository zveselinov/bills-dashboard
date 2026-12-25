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

from bills import config, contracts, forms, ingest, library, ui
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
        {"service": "internet", "property": "Овча купел", "amount": 60.0, "per": "year", "speed_mbps": 50,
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


def test_new_invoice_does_not_close_an_open_window(with_invoices):
    """Прочетената фактура презарежда страницата, а с нея си отива и прозорецът. Затова се чете чак след него."""
    app = open_page("views/phone.py")
    drop("invoice.pdf", NEXT_WATER)
    app.session_state["folder_checked"] = float("-inf")  # време е за проверка
    app.button(key="contract_new_phone_common").click().run()
    assert not app.exception and [b for b in app.button if b.key == "save_phone_common_new"]
    assert Store().find_document("sofiyska_voda", "0100000099") is None
    app.session_state["folder_checked"] = float("-inf")
    app.switch_page(PAGES[3]).run()
    assert Store().find_document("sofiyska_voda", "0100000099")


def test_folder_is_checked_when_the_page_has_nothing_to_show(with_invoices):
    drop("invoice.pdf", NEXT_WATER)
    app = AppTest.from_file(APP, default_timeout=30)
    app.query_params["apartment"], app.query_params["services"] = "Общи", "Вода"
    app.run()
    assert not app.exception and any("няма разходи" in i.value for i in app.info)
    assert Store().find_document("sofiyska_voda", "0100000099")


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


def guard_the_folder(monkeypatch) -> None:
    """Всяко докосване до папката с фактурите е грешка."""
    def guarded(real):
        def call(path, *args, **kwargs):
            if isinstance(path, str | os.PathLike) and Path(path).is_relative_to(config.INVOICES_DIR):
                raise AssertionError(f"докосва дяла: {path}")
            return real(path, *args, **kwargs)
        return call

    for name in ("stat", "scandir", "listdir", "open", "mkdir", "statvfs", "chmod", "chown", "utime", "unlink", "replace"):
        monkeypatch.setattr(os, name, guarded(getattr(os, name)))
    monkeypatch.setattr(io, "open", guarded(io.open))


@pytest.fixture
def silent_share(monkeypatch):
    """Сървърът с папката е изключен: всяко докосване до нея би увиснало."""
    monkeypatch.setattr(library, "answers", lambda root=config.INVOICES_DIR: root != config.INVOICES_DIR)
    guard_the_folder(monkeypatch)


@pytest.mark.parametrize("page", PAGES)
def test_app_works_while_the_server_with_the_folder_is_off(with_invoices, silent_share, page):
    app = open_page(page)
    assert any("не отговаря" in e.value for e in app.error)
    if page == PAGES[0]:
        assert app.title[0].value == "Ноември 2026"


@pytest.mark.parametrize("page", PAGES)
def test_pages_do_not_wait_for_the_folder(with_invoices, monkeypatch, page):
    """Папката може да е на заспал NAS. Проверява се след страницата, а самата тя стои на видяното предния път."""
    app = open_page(page)
    monkeypatch.setattr(ui, "SCAN_EVERY", 10 ** 6)  # проверката вече е била
    guard_the_folder(monkeypatch)
    app.run()
    assert not app.exception, app.exception[0].message
    if page == PAGES[2]:
        assert app.get("download_button")  # PDF-ът се чете чак при клик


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


# ---------- колко платих: телефон, интернет, такси ----------

THIS_MONTH = mm.of(date.today())
PHONE = ("phone", "common")
LYULIN, OVCHA = ("internet", "lyulin"), ("internet", "ovcha_kupel")


def field(where: tuple[str, str], month: str, version: int = 0) -> str:
    """Ключът на полето за месеца."""
    return forms.month_key(*where, month, version, entered=(*where, month) in Store().overrides())


def months_shown(app: AppTest, where: tuple[str, str]) -> list[str]:
    """Месеците, за които има поле."""
    middle = f"_{where[0]}_{where[1]}_"
    keys = [str(t.key) for t in app.text_input]
    return sorted(k.split(middle)[1][:7] for k in keys if k.startswith("pay_") and middle in k)


def prices(where: tuple[str, str]) -> list[tuple]:
    return [(r["amount"], r["per"], r["speed_mbps"], r["valid_from"]) for r in Store().recurring()
            if (r["service"], r["property"]) == where]


def total_of(app: AppTest) -> str:
    """Числото на брояча горе."""
    return html(app).split('aria-label="')[1].split('"')[0]


def test_phone_month_is_written_in_its_own_field(with_invoices):
    app = open_page("views/phone.py")
    assert app.text_input(key=field(PHONE, THIS_MONTH)).placeholder == "10,00"  # по договор, още не е въведен
    app.text_input(key=field(PHONE, THIS_MONTH)).set_value("15,30").run()
    assert Store().overrides() == {} and any("празно → 15,30" in c.value for c in app.caption)
    app.button(key="phone_save").click().run()
    assert not app.exception and Store().overrides() == {(*PHONE, THIS_MONTH): 15.3}
    assert app.text_input(key=field(PHONE, THIS_MONTH, 1)).value == "15,30"
    app.text_input(key=field(PHONE, THIS_MONTH, 1)).set_value("").run()
    app.button(key="phone_save").click().run()
    assert Store().overrides() == {}  # изтритата сума пак е тази по договора


def test_older_year_is_added_and_takes_leva(with_invoices):
    app = open_page("views/phone.py")
    assert min(months_shown(app, PHONE)) == "2026-01"
    app.button(key="phone_add_year").click().run()
    app.text_input(key=field(PHONE, "2025-11")).set_value("22 лв").run()
    app.button(key="phone_save").click().run()
    assert not app.exception and Store().overrides() == {(*PHONE, "2025-11"): 11.25}


def test_wrong_amount_is_not_saved(with_invoices):
    app = open_page("views/phone.py")
    app.text_input(key=field(PHONE, "2026-05")).set_value("12").run()  # и вярната сума чака, докато грешната не се оправи
    app.text_input(key=field(PHONE, THIS_MONTH)).set_value("около 10").run()
    app.button(key="phone_save").click().run()
    assert Store().overrides() == {} and any("„около 10“ не е сума" in m.value for m in app.markdown)
    app.button(key="phone_cancel").click().run()
    assert app.text_input(key=field(PHONE, THIS_MONTH, 1)).value == ""


def test_paid_as_agreed_is_one_click(with_invoices):
    app = open_page("views/phone.py")
    next_month = mm.add(THIS_MONTH, 1)
    app.text_input(key=field(PHONE, next_month)).set_value("12").run()  # написаното в другите полета не се губи
    app.button(key="phone_confirm").click().run()
    assert not app.exception and Store().overrides() == {(*PHONE, THIS_MONTH): 10.0, (*PHONE, next_month): 12.0}
    assert not [b for b in app.button if b.key == "phone_confirm"]


def test_months_are_there_until_the_contract_ends(with_invoices):
    """Договорът свършва след два месеца: полетата са до края му, и за идната година."""
    end = mm.bounds(mm.add(THIS_MONTH, 2))[1]
    Store().save_contract(*PHONE, "Yettel", mm.later(end, -24) + timedelta(days=1), end)
    app = open_page("views/phone.py")
    shown = months_shown(app, PHONE)
    assert shown == mm.span(f"{end.year - 2}-01", mm.of(end))
    assert app.text_input(key=field(PHONE, mm.of(end))).placeholder == "10,00"
    assert f"до {end:%d.%m}" in html(app) and "още 20,00 € до края на договора" in html(app)
    app.text_input(key=field(PHONE, mm.of(end))).set_value("12,75").run()
    app.button(key="phone_save").click().run()
    assert Store().overrides() == {(*PHONE, mm.of(end)): 12.75} and "още 10,00 € до края на договора" in html(app)


def test_new_contract_adds_rows(with_invoices):
    """„Като въведа нов договор, трябва да се добавят нови редове“: с датите и срока от стария е едно „Запази“."""
    end = mm.bounds(mm.add(THIS_MONTH, 1))[1]
    signed = end - timedelta(days=700)
    Store().save_contract(*PHONE, "Yettel", signed, end)
    app = open_page("views/phone.py")
    before = months_shown(app, PHONE)
    app.button(key="contract_new_phone_common").click().run()
    app.text_input(key="price_phone_common_new").set_value("14").run()
    app.button(key="save_phone_common_new").click().run()
    assert not app.exception
    starts, ends = end + timedelta(days=1), contracts.end_after(end + timedelta(days=1), 24)
    assert [(c["operator"], c["signed"], c["expires"]) for c in Store().contracts()][1:] == [("Yettel", starts, ends)]
    assert max(before) == mm.of(end) and months_shown(app, PHONE) == mm.span(min(before), mm.of(ends))
    since = min("2026-01", contracts.first_bill(signed))  # „плащах толкова и преди това“: от първата сметка по договора
    assert prices(PHONE) == [(10.0, "month", None, since), (14.0, "month", None, mm.of(starts))]
    assert app.text_input(key=field(PHONE, mm.of(ends))).placeholder == "14,00"
    assert "След него: **Yettel**" in " ".join(m.value for m in app.markdown)


def markdown(app: AppTest) -> str:
    return " ".join(m.value for m in app.markdown).replace(ui.NBSP, " ")


def test_first_contract_from_the_window(with_invoices):
    """Пише се краят, както е в договора. Началото следва от срока и само се показва."""
    app = open_page("views/phone.py")
    app.button(key="contract_new_phone_common").click().run()
    key = "phone_common_new"
    app.button(key=f"save_{key}").click().run()
    assert [e.value for e in app.error] == ["Избери оператора или напиши новия."]
    app.selectbox(key=f"operator_{key}").set_value("A1").run()
    app.button(key=f"save_{key}").click().run()
    assert [e.value for e in app.error] == ["Напиши края на договора или избери „без срок“."]
    assert not [d for d in app.date_input if d.key == f"signed_{key}"]
    app.date_input(key=f"expires_{key}").set_value(date(2028, 3, 31)).run()
    assert "От 01.04.2026 до **31 март 2028, петък**" in markdown(app)
    app.button_group(key=f"term_{key}").set_value("12").run()
    assert "От 01.04.2027 до **31 март 2028, петък**" in markdown(app)
    app.button_group(key=f"term_{key}").set_value("other").run()
    app.date_input(key=f"signed_{key}").set_value(date(2028, 5, 1)).run()
    app.button(key=f"save_{key}").click().run()
    assert "преди да е започнал" in app.error[0].value and Store().contracts() == []
    app.button_group(key=f"term_{key}").set_value("24").run()
    app.text_input(key=f"price_{key}").set_value("десет").run()
    app.button(key=f"save_{key}").click().run()
    assert "„десет“ не е сума" in app.error[0].value and Store().contracts() == []
    app.text_input(key=f"price_{key}").set_value("10,00").run()
    app.button(key=f"save_{key}").click().run()
    (mine,) = Store().contracts()
    assert (mine["operator"], mine["signed"], mine["expires"]) == ("A1", date(2026, 4, 1), date(2028, 3, 31))
    assert prices(PHONE) == [(10.0, "month", None, "2026-01")]  # цената не е сменяна


def test_term_and_end_follow_each_other(with_invoices):
    """Краят, който апът предлага, върви със срока. Написаният от човек не се пипа, а „без срок“ го изтрива."""
    end = mm.bounds(mm.add(THIS_MONTH, 1))[1]
    Store().save_contract(*PHONE, "Yettel", contracts.start_before(end, 24), end)
    app = open_page("views/phone.py")
    app.button(key="contract_new_phone_common").click().run()
    ends, term = (lambda: app.date_input(key="expires_phone_common_new")), "term_phone_common_new"
    for months in (24, 12, 24):
        app.button_group(key=term).set_value(str(months)).run()
        assert ends().value == contracts.end_after(end + timedelta(days=1), months)
    ends().set_value(date(2030, 6, 15)).run()
    app.button_group(key=term).set_value("12").run()
    assert ends().value == date(2030, 6, 15) and "От 16.06.2029 до" in markdown(app)
    app.button_group(key=term).set_value("open").run()
    assert ends().value is None
    ends().set_value(date(2030, 6, 15)).run()  # написан край значи, че има срок
    assert app.button_group(key=term).value == "24" and not app.exception


def test_end_is_added_to_a_contract_without_one(with_invoices):
    """„Без срок“, защото краят не се е знаел: пише се направо, а началото и месеците идват сами."""
    Store().save_contract(*OVCHA, "Vivacom")
    app = open_page("views/internet.py")
    app.button(key="contract_fix_internet_ovcha_kupel").click().run()
    key = f"internet_ovcha_kupel_{Store().contracts()[0]['id']}"
    assert app.button_group(key=f"term_{key}").value == "open"
    app.date_input(key=f"expires_{key}").set_value(date(2027, 9, 30)).run()
    assert app.button_group(key=f"term_{key}").value == "12"
    app.button(key=f"save_{key}").click().run()
    (mine,) = Store().contracts()
    assert not app.exception and (mine["signed"], mine["expires"]) == (date(2026, 10, 1), date(2027, 9, 30))
    assert max(months_shown(app, OVCHA)) == max("2027-09", THIS_MONTH)


def test_new_operator_is_written_in_the_contract(with_invoices):
    """Операторът го няма в списъка: избира се „Друг оператор…“ и се пише. Следващия път вече е там."""
    app = open_page("views/internet.py")
    app.button(key="contract_new_internet_lyulin").click().run()
    key = "internet_lyulin_new"
    assert app.selectbox(key=f"operator_{key}").options[-1] == forms.OTHER
    app.selectbox(key=f"operator_{key}").set_value(forms.OTHER).run()
    app.date_input(key=f"expires_{key}").set_value(date(2027, 6, 30)).run()
    app.button(key=f"save_{key}").click().run()
    assert [e.value for e in app.error] == ["Избери оператора или напиши новия."]
    app.text_input(key=f"operator_{key}_name").set_value(" vivacom").run()
    assert any("Вече е в списъка: Vivacom" in c.value for c in app.caption)
    app.text_input(key=f"operator_{key}_name").set_value("Булсатком").run()
    app.button(key=f"save_{key}").click().run()
    assert not app.exception and Store().contracts()[0]["operator"] == "Булсатком"
    assert "Булсатком" in Store().operators() and "Булсатком" in cards(app)["Люлин"]
    app.button(key="contract_new_internet_ovcha_kupel").click().run()
    assert "Булсатком" in app.selectbox(key="operator_internet_ovcha_kupel_new").options


def test_operators_are_managed_from_their_card(with_invoices):
    Store().save_contract(*LYULIN, "Булстком", None, date(2027, 6, 30))
    app = open_page("views/internet.py")

    def open_window(name: str) -> None:
        app.button(key=f"operator_{Store().operators().index(name)}").click().run()

    app.button(key="operator_add").click().run()
    app.button(key="operator_save_new").click().run()
    assert [e.value for e in app.error] == ["Напиши името на оператора."]
    app.text_input(key="operator_name_new").set_value("Нет 1").run()
    app.button(key="operator_save_new").click().run()
    assert not app.exception and "Нет 1" in Store().operators()
    open_window("Булстком")
    assert app.button(key="operator_drop_Булстком").disabled  # има договор с него
    app.text_input(key="operator_name_Булстком").set_value("Булсатком").run()
    app.button(key="operator_save_Булстком").click().run()
    assert Store().contracts()[0]["operator"] == "Булсатком" and "Булсатком" in cards(app)["Люлин"]
    open_window("Нет 1")
    app.button(key="operator_drop_Нет 1").click().run()
    assert not app.exception and Store().operators() == ["A1", "Vivacom", "Yettel", "Булсатком"]


@pytest.mark.parametrize("keep", [True, False])
def test_end_moved_by_a_whole_term_is_the_next_contract(with_invoices, keep):
    """Подновен договор, въведен с „Поправи“: досегашният не бива да изчезне заедно с годините си."""
    Store().save_contract(*PHONE, "Yettel", date(2025, 4, 16), date(2027, 4, 15))
    app = open_page("views/phone.py")
    was = months_shown(app, PHONE)
    app.button(key="contract_fix_phone_common").click().run()
    key = f"phone_common_{Store().contracts()[0]['id']}"
    assert not [c for c in app.checkbox if c.key == f"keep_{key}"]
    app.date_input(key=f"expires_{key}").set_value(date(2029, 4, 15)).run()
    if not keep:
        app.checkbox(key=f"keep_{key}").uncheck().run()
    app.button(key=f"save_{key}").click().run()
    both = [(date(2025, 4, 16), date(2027, 4, 15)), (date(2027, 4, 16), date(2029, 4, 15))]
    assert not app.exception and [(c["signed"], c["expires"]) for c in Store().contracts()] == both[0 if keep else 1:]
    assert max(months_shown(app, PHONE)) == "2029-04" and (not keep or min(months_shown(app, PHONE)) == min(was))


def test_contract_is_corrected_and_deleted_with_its_price(with_invoices):
    end = mm.bounds(mm.add(THIS_MONTH, 1))[1]
    store, starts = Store(), end + timedelta(days=1)
    store.load_seed(config.SEED_FILE)
    store.save_contract(*PHONE, "Yettel", end - timedelta(days=20), end)
    store.save_contract(*PHONE, "A1", starts, contracts.end_after(starts, 12))
    store.set_tariff(*PHONE, 14.0, "month", contracts.first_bill(starts))
    old, new = store.contracts()
    app = open_page("views/phone.py")
    app.button(key="contract_fix_phone_common").click().run()  # сегашният не е за 12 или 24 месеца: има и начало
    key = f"phone_common_{old['id']}"
    assert (app.date_input(key=f"signed_{key}").value, app.date_input(key=f"expires_{key}").value) == (old["signed"], end)
    app.button(key=f"save_{key}").click().run()
    assert store.contracts() == [old, new]  # отворен и записан без промяна си остава същият
    app.button(key="contract_fix_phone_common").click().run()
    app.button_group(key=f"term_{key}").set_value("open").run()
    app.button(key=f"save_{key}").click().run()
    assert not app.exception and store.contracts()[0] == {**old, "expires": None}
    app.button(key=f"contract_edit_{new['id']}").click().run()  # следващият е в „Всички договори“
    key = f"phone_common_{new['id']}"
    assert app.checkbox(key=f"drop_price_{key}").value
    app.button(key=f"drop_{key}").click().run()
    assert not app.exception and [c["operator"] for c in store.contracts()] == ["Yettel"]
    assert prices(PHONE) == [(10.0, "month", None, "2026-01")]


def test_phone_page_has_no_years_before_the_contract(with_invoices):
    """Нулите за старите години са въведени от човек, за да ги махне. Вече ги няма и без тях."""
    Store().set_overrides({(*PHONE, m): 0.0 for m in mm.span("2025-06", "2025-12")})
    Store().save_contract(*PHONE, "Yettel", date(2026, 4, 16), date(2028, 4, 15))
    app = open_page("views/phone.py")
    assert min(months_shown(app, PHONE)) == "2026-01" and max(months_shown(app, PHONE)) == max("2028-04", THIS_MONTH)
    assert "за 24 месеца" in html(app)


def test_phone_total_is_for_all_the_years(with_invoices):
    """По договор 10 на месец от януари 2026, а за 2025 е въведен само юли. Платеното предварително също е платено."""
    Store().set_overrides({(*PHONE, "2026-03"): 25.0, (*PHONE, "2025-07"): 7.5, (*PHONE, mm.add(THIS_MONTH, 2)): 99.0})
    Store().save_contract(*PHONE, "Yettel", date(2026, 1, 10), date(2028, 1, 9))
    app = open_page("views/phone.py")
    total = 7.5 + 10.0 * len(mm.span("2026-01", THIS_MONTH)) + 15 + 99
    shown = f"{ui.num(total)} €".replace(ui.NBSP, " ")
    assert total_of(app) == f"{shown} общо до момента" and f"Общо до момента {shown}" in html(app)
    assert "За 2025<b>7,50 €</b>" in html(app)


def test_phone_month_is_written_from_the_dashboard(with_invoices):
    app = open_page(PAGES[0])
    assert app.text_input(key=f"phone_amount_{THIS_MONTH}").value == "10,00"
    app.button(key=f"phone_save_{THIS_MONTH}").click().run()  # по договор: един клик
    assert not app.exception and Store().overrides() == {(*PHONE, THIS_MONTH): 10.0}
    assert not [b for b in app.button if str(b.key).startswith("phone_save_")]


def test_contract_that_ends_soon_is_on_the_dashboard(with_invoices):
    today = date.today()
    Store().save_contract(*PHONE, "Yettel", today - timedelta(days=700), today + timedelta(days=20))
    Store().save_contract(*LYULIN, "Vivacom", None, today + timedelta(days=200))
    app = open_page(PAGES[0])
    (warning,) = [w.value for w in app.warning if "договорът" in w.value]
    assert "Телефон, Yettel" in warning and "още 20 дни" in warning
    assert "Интернет Люлин, Vivacom" in html(app)
    app = open_page("views/phone.py")
    assert any("Нов договор" in w.value for w in app.warning)


def test_internet_has_the_same_months_for_every_flat(with_invoices):
    """Договорът в Люлин е до март, в Овча купел още няма: там месеците са до края на идната година."""
    end = mm.bounds(mm.add(THIS_MONTH, 3))[1]
    Store().save_contract(*LYULIN, "Vivacom", mm.later(end, -12) + timedelta(days=1), end)
    app = open_page("views/internet.py")
    assert total_of(app) == "120,00 € на година"
    assert max(months_shown(app, LYULIN)) == mm.of(end)
    assert max(months_shown(app, OVCHA)) == f"{date.today().year + 1}-12"
    assert "100 Mbps" in cards(app)["Люлин"] and "Vivacom" in cards(app)["Люлин"] and "50 Mbps" in cards(app)["Овча купел"]
    app.text_input(key=field(LYULIN, mm.of(end))).set_value("6,20").run()
    app.text_input(key=field(OVCHA, THIS_MONTH)).set_value("7").run()
    app.button(key="internet_save").click().run()
    assert not app.exception and Store().overrides() == {(*LYULIN, mm.of(end)): 6.2, (*OVCHA, THIS_MONTH): 7.0}


def test_payment_at_once_is_split_by_month(with_invoices):
    """Интернетът се плаща наведнъж. 66 € в един месец при 5 € на месец иначе биха се броили до другите единайсет."""
    app = open_page("views/internet.py")
    month = mm.add(THIS_MONTH, 1)
    app.text_input(key=field(LYULIN, month)).set_value("66").run()
    app.button(key="internet_save").click().run()
    assert Store().overrides() == {}  # клик направо от полето: първо пита за колко месеца е
    assert any("За колко месеца си платил наведнъж?" in m.value for m in app.markdown)
    app.button(key="internet_split_go").click().run()
    months = mm.span(month, mm.add(month, 11))
    assert not app.exception and Store().overrides() == {(*LYULIN, m): 5.5 for m in months}
    assert set(months) <= set(months_shown(app, LYULIN))


def test_large_amount_can_be_for_one_month_only(with_invoices, monkeypatch):
    app = open_page("views/internet.py")
    app.text_input(key=field(LYULIN, THIS_MONTH)).set_value("40").run()
    monkeypatch.setattr(forms, "UNSEEN", 0)  # въпросът вече е прочетен
    app.button(key="internet_save").click().run()
    assert not app.exception and Store().overrides() == {(*LYULIN, THIS_MONTH): 40.0}


def test_internet_contract_keeps_the_previous_one(with_invoices):
    """Подновен с друга скорост и цена: старият остава в историята, а месеците преди него са по старата цена."""
    app = open_page("views/internet.py")
    app.button(key="contract_new_internet_ovcha_kupel").click().run()
    key = "internet_ovcha_kupel_new"
    app.selectbox(key=f"operator_{key}").set_value("Vivacom").run()
    app.date_input(key=f"expires_{key}").set_value(date(2027, 9, 30)).run()
    app.button(key=f"save_{key}").click().run()
    assert [(c["signed"], c["expires"]) for c in Store().contracts()] == [(date(2026, 10, 1), date(2027, 9, 30))]
    assert prices(OVCHA) == [(60.0, "year", 50.0, "2026-10")]
    app.button(key="contract_new_internet_ovcha_kupel").click().run()
    app.date_input(key=f"expires_{key}").set_value(date(2028, 9, 30)).run()
    app.text_input(key=f"price_{key}").set_value("84").run()
    app.text_input(key=f"speed_{key}").set_value("300").run()
    app.button(key=f"save_{key}").click().run()
    assert not app.exception and [c["expires"] for c in Store().contracts()] == [date(2027, 9, 30), date(2028, 9, 30)]
    assert prices(OVCHA) == [(60.0, "year", 50.0, "2026-10"), (84.0, "year", 300.0, "2027-10")]
    assert "Всички договори" in cards(app) and max(months_shown(app, OVCHA)) == max("2028-09", THIS_MONTH)


def test_internet_price_and_speed_from_the_window(with_invoices):
    app = open_page("views/internet.py")
    app.button(key="contract_price_internet_lyulin").click().run()
    app.text_input(key="price_internet_lyulin").set_value("72").run()
    app.text_input(key="speed_internet_lyulin").set_value("300").run()
    app.selectbox(key="since_internet_lyulin").set_value("2026-01").run()
    assert any("Поправя цената, въведена от януари 2026" in c.value for c in app.caption)
    app.button(key="set_internet_lyulin").click().run()
    assert not app.exception and prices(LYULIN) == [(72.0, "year", 300.0, "2026-01")]
    assert total_of(app) == "132,00 € на година"


def test_entrance_fee_months(with_invoices):
    Store().load_seed(config.SEED_FILE)
    Store().set_tariff("entrance", "lyulin", 3.0, "month", "2026-01")
    app = open_page("views/fixed.py")
    assert "Входна такса по месеци" in cards(app)
    app.text_input(key=field(("entrance", "lyulin"), "2026-05")).set_value("4,50").run()
    app.button(key="fixed_save").click().run()
    assert not app.exception and Store().overrides() == {("entrance", "lyulin", "2026-05"): 4.5}
    assert prices(("entrance", "lyulin")) == [(3.0, "month", None, "2026-01")]


# ---------- данъци ----------

def tax_field(item: int, year: int, version: int = 0) -> str:
    return f"tax_{Store().taxes()[item]['id']}_{year}_{version}"


def test_taxes_are_summed_while_typing_and_saved_with_the_button(with_invoices):
    Store().load_seed(config.SEED_FILE)
    Store().save_tax_item("Кола", "1234А1", "common")
    app, year = open_page("views/taxes.py"), date.today().year
    assert total_of(app) == f"40,00 € за {year}"
    app.text_input(key=tax_field(1, year)).set_value("19,5").run()
    app.text_input(key=tax_field(0, year)).set_value("41").run()
    assert "<span class='b-strong'>60,50</span>" in html(app)  # общото още преди „Запази“
    assert Store().taxes()[1]["amounts"] == {} and any("Незапазено: Жилище" in c.value for c in app.caption)
    app.button(key="taxes_save").click().run()
    assert not app.exception and total_of(app) == f"60,50 € за {year}"
    assert [i["amounts"] for i in Store().taxes()] == [{year: 41.0}, {year: 19.5}]
    app.text_input(key=tax_field(1, year, 1)).set_value("").run()  # изтритата сума вече не се брои
    app.button(key="taxes_save").click().run()
    assert total_of(app) == f"41,00 € за {year}" and Store().taxes()[1]["amounts"] == {}


def tax_years_shown(app: AppTest) -> list[int]:
    return sorted({int(str(t.key).split("_")[2]) for t in app.text_input if str(t.key).startswith("tax_")})


def test_next_year_comes_with_the_last_amount(with_invoices):
    """„Когато попълня сумите за сегашната година, автоматично да добавя следващата“: още преди „Запази“."""
    Store().load_seed(config.SEED_FILE)
    car, year = Store().save_tax_item("Кола", "", "common"), date.today().year
    Store().set_taxes({(1, year): 40.0, (car, year): 19.0, (1, year + 1): None})
    app = open_page("views/taxes.py")
    first = min(2026, year)
    assert tax_years_shown(app) == list(range(first, year + 2))
    app.text_input(key=tax_field(0, year + 1)).set_value("41").run()
    assert tax_years_shown(app)[-1] == year + 1  # колата още липсва
    app.text_input(key=tax_field(1, year + 1)).set_value("20,50").run()
    assert tax_years_shown(app)[-1] == year + 2 and f"<div class='b-r b-muted'>{year + 2}</div>" in html(app)
    assert app.text_input(key=tax_field(1, year + 2)).placeholder == "20,50"  # сивата сума вече е по новата
    assert Store().taxes()[1]["amounts"] == {year: 19.0}  # нищо не е записано още
    app.button(key="taxes_save").click().run()
    assert not app.exception and tax_years_shown(app)[-1] == year + 2
    assert [i["amounts"][year + 1] for i in Store().taxes()] == [41.0, 20.5]
    app.text_input(key=tax_field(0, year + 2, 1)).set_value("42").run()
    app.text_input(key=tax_field(1, year + 2, 1)).set_value("0").run()  # и така всяка година
    assert tax_years_shown(app)[-1] == year + 3


def test_older_tax_year_is_added_with_the_button(with_invoices):
    app = open_page("views/taxes.py")
    years = tax_years_shown(app)
    app.button(key="taxes_year_old").click().run()
    app.text_input(key=tax_field(0, years[0] - 1)).set_value("38").run()
    app.button(key="taxes_year_old").click().run()
    assert tax_years_shown(app) == [years[0] - 1, *years]  # написаното не е записано: полетата не мърдат
    app.button(key="taxes_save").click().run()
    assert not app.exception and Store().taxes()[0]["amounts"] == {years[0] - 1: 38.0, 2026: 40.0}
    for _ in range(4):
        app.button(key="taxes_year_old").click().run()
    assert len(tax_years_shown(app)) == 5 and tax_years_shown(app)[-1] < years[-1]  # най-новата се е скрила
    app.button(key="taxes_year_new").click().run()
    assert len(tax_years_shown(app)) == 5
    while [b for b in app.button if b.key == "taxes_year_new"]:
        app.button(key="taxes_year_new").click().run()
    assert tax_years_shown(app)[-1] == years[-1]


def test_wrong_tax_is_not_saved(with_invoices):
    app, year = open_page("views/taxes.py"), date.today().year
    app.text_input(key=tax_field(0, year)).set_value("много").run()
    app.button(key="taxes_save").click().run()
    assert Store().taxes()[0]["amounts"] == {2026: 40.0} and any("„много“ не е сума" in m.value for m in app.markdown)
    app.button(key="taxes_cancel").click().run()
    assert app.text_input(key=tax_field(0, year, 1)).value == "40,00"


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
