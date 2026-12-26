"""Всяка страница се отваря: с празна база, само с постоянни разходи и с фактури."""
import copy
import io
import json
import os
import re
import shutil
import time
from datetime import date, timedelta
from pathlib import Path

import factory as f
import pytest
import time_machine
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


def test_every_service_has_its_own_twelve_months(with_invoices):
    """Водата за декември идва преди тока. И двете са за 12 месеца, всяка до последната си фактура."""
    ingest.ingest_many(Store(), [("вода.pdf", NEXT_WATER.encode())])
    shown = cards(open_page("views/usage.py", apartment="Люлин"))
    water, power = shown["По месеци, m³"], shown["По месеци, kWh"]
    assert "Декември 2026<b>7 m³</b>" in water and "Общо за 12 месеца<b>73 m³</b>" in water
    assert "Ноември 2026<b>150 kWh</b>" in power and "Общо за 12 месеца<b>1 800 kWh</b>" in power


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


def specs(app: AppTest) -> list[dict]:
    return [json.loads(c.proto.spec) for c in app.get("plotly_chart")]


def test_months_card_has_only_the_months(with_invoices):
    """Без „Общо“, „Средно на месец“, „Средно с …“ и „За година напред“: четири сбора един до друг само объркват."""
    app = open_page(PAGES[0])
    card = cards(app)["Разход по месеци"]
    assert "b-stats" not in card and "Средно" not in card and "напред" not in card and "Общо" not in card
    assert "средно" not in captions(app).lower() and "сборове" not in captions(app)
    assert not [b for b in app.button if "сметнато" in b.label]
    chart = specs(app)[0]
    assert "средно" not in json.dumps(chart, ensure_ascii=False) and not any(
        s.get("yref") == "y" for s in chart["layout"].get("shapes", ()))  # и без хоризонтална линия
    book = ui.get_ledger()
    shown = {n["x"]: n["text"] for n in chart["layout"]["annotations"] if n["text"].startswith("<b>")}
    assert shown == {mm.label(m, full=True): f"<b>{ui.num(book.total(m), 0)}</b>"
                     for m in book.last_year() if m != "2026-02"}  # там липсва фактура


def test_on_a_phone_a_touch_only_tells(with_invoices, monkeypatch):
    """С пръст Plotly подава предишния докоснат месец. Прозорецът на чужд месец е по-лош от никакъв."""
    def clickable(app: AppTest) -> list[bool]:
        return [bool(c.proto.selection_mode) for c in app.get("plotly_chart")]

    assert clickable(open_page(PAGES[0])) == [True, False] and clickable(open_page("views/apartments.py")) == [True, True]
    monkeypatch.setattr(ui, "is_phone", lambda: True)
    app = open_page(PAGES[0])
    assert not any(clickable(app) + clickable(open_page("views/apartments.py")))
    assert "Докосни месец" in {c.label: c.caption_text for c in app.get("card")}["Разход по месеци"]


def test_table_ends_with_the_total():
    table = ui.by_service({"2026-10": {"water": 10.0, "phone": 5.0}, "2026-11": {"electricity": 20.0, "phone": 5.0}})
    assert list(table) == ["Ток", "Вода", "Телефон", "Общо"] and list(table.index) == ["окт 26", "ное 26", "Общо"]
    assert table.loc["Общо"].tolist() == [20.0, 10.0, 10.0, 40.0] and table.isna().sum().sum() == 2
    assert list(ui.by_service({"2026-10": {"water": 10.0}}).index) == ["окт 26"]  # един месец няма какво да се събира


def test_new_flat_is_not_mistaken_for_a_price_rise(with_invoices):
    app = open_page(PAGES[0])
    assert "+ Овча купел" in json.dumps(specs(app)[0], ensure_ascii=False)
    app.button(key="month_back").click().run()  # октомври: месецът, в който идва
    assert app.title[0].value == "Октомври 2026" and "повече от септември. От този месец е и Овча купел:" in html(app)


def test_unusual_consumption_is_on_the_dashboard(with_invoices):
    ingest.ingest_many(Store(), [("теч.pdf", f.voda(
        "0100000099", date(2026, 12, 1), date(2026, 12, 31), 31, issued=date(2026, 12, 31), due=date(2027, 1, 20),
        meters=[("10000001", date(2026, 12, 1), 168, "реален", date(2026, 12, 31), 199, "реален")]).encode())])
    app = open_page(PAGES[0])
    (warning,) = [m.value.replace(ui.NBSP, " ") for m in app.markdown if "обикновено" in m.value]
    assert "Вода, Люлин" in warning and "през декември 2026 са 31 m³, а обикновено са около 6,1 m³" in warning


def test_overview_tells_what_is_missing(with_invoices):
    app = open_page(PAGES[0], period="2026")
    assert app.title[0].value == "Ноември 2026"
    assert any("Липсва фактура: Вода, Люлин за февруари 2026" in c.value for c in app.caption)
    assert "1 фактура е за нов адрес и още не влиза в сметките" in markdown(app)


def captions(app: AppTest) -> str:
    return " ".join(c.value for c in app.caption).replace(ui.NBSP, " ")


def test_months_are_browsed_with_the_arrows(with_invoices):
    """Горе е последният месец с всички сметки. Стрелките го сменят, а графиката остава."""
    app = open_page(PAGES[0])
    assert app.title[0].value == "Ноември 2026" and "Последният месец с всички сметки." in captions(app)
    assert app.button(key="month_next").disabled and not [b for b in app.button if b.key == "month_newest"]
    november = total_of(app)
    for _ in range(9):
        app.button(key="month_back").click().run()
    assert app.title[0].value == "Февруари 2026" and "Липсва водата в Люлин, около 12,60 €." in captions(app)
    assert total_of(app) != november
    app.button(key="month_newest").click().run()
    assert app.title[0].value == "Ноември 2026" and total_of(app) == november
    while not app.button(key="month_back").disabled:
        app.button(key="month_back").click().run()
    assert app.title[0].value == "Юни 2025" and not app.exception
    app.get("button_group")[0].set_value("Овча купел").run()  # там юни 2025 го няма
    assert app.title[0].value == "Ноември 2026"


def test_month_that_is_still_filling_up(with_invoices):
    """Дошла е само водата за декември: горе остава ноември, а с „›“ се вижда какво има дотук."""
    ingest.ingest_many(Store(), [("вода.pdf", NEXT_WATER.encode())])
    app = open_page(PAGES[0])
    assert app.title[0].value == "Ноември 2026"
    assert "За декември още се чакат" in captions(app)
    (note,) = [n for n in specs(app)[0]["layout"]["annotations"] if "чакат се" in n["text"]]
    assert (note["x"], note["text"]) == ("декември 2026", "чакат се 3 фактури")
    app.button(key="month_next").click().run()
    assert app.title[0].value == "Декември 2026" and "Още се чакат" in captions(app)
    assert "повече от" not in html(app) and "по-малко от" not in html(app)  # няма с какво да се сравни


def test_newest_month_says_when_the_next_bill_comes(with_invoices):
    """А когато датата вече е минала, „се чака…“ не е вярно: още няма нито една."""
    for today, text in (("2026-12-05T12:00:00+00:00", "За декември първата се чака след 25.12."),
                        ("2027-01-20T12:00:00+00:00", "За декември още няма нито една.")):
        with time_machine.travel(today):
            assert f"Последният месец с всички сметки. {text}" in captions(open_page(PAGES[0]))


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


def test_missing_invoice_says_for_which_days_it_is(with_invoices):
    """По дните се намира в сайта на доставчика."""
    shown = cards(open_page(PAGES[0]))["Иска внимание"]
    assert "липсва фактура за 01.02 – 28.02.2026, 6 m³ по водомер, около 12,60 €" in shown


def test_missing_amount_is_written_from_its_row(with_invoices):
    app = open_page(PAGES[0])
    key = "overview_water_lyulin_2026-02"
    assert app.text_input(key=f"amount_{key}").value == "12,60"  # 6 m³ по водомера
    app.text_input(key=f"amount_{key}").set_value("13,05").run()
    app.button(key=f"save_{key}").click().run()
    assert not app.exception
    assert [(e["month"], e["amount"]) for e in Store().expenses()] == [("2026-02", 13.05)]
    assert not any("Липсва фактура" in c.value for c in app.caption)


# ---------- нов апартамент ----------

UNKNOWN = "electrohold_300000000009"  # от with_invoices: ул. НЕПОЗНАТА 9
YOUNG = "СОФИЯ, ж.к. МЛАДОСТ 1, бл. 100, вх. А, ап. 12"
SECOND = "СОФИЯ, ж.к. ЛЮЛИН 5, бл. 500, вх. А, ап. 10"


def power(account: str, address: str, month: str = "2026-11") -> tuple[str, bytes, str]:
    start, end = mm.bounds(month)
    text = f.electrohold(f"05{account}{month[5:]}", start, end, issued=end, due=end, address=address,
                         client=f"30000000{account}")
    return f"ток {account}.pdf", text.encode(), "application/pdf"


def tap(account: str, address: str, month: str = "2026-11") -> tuple[str, bytes, str]:
    start, end = mm.bounds(month)
    text = f.voda(f"02{account}{month[5:]}", start, end, 3, issued=end, due=end, account=f"200000{account}", address=address)
    return f"вода {account}.pdf", text.encode(), "application/pdf"


def owner_of(provider: str, account: str) -> str | None:
    names = Store().properties()
    return next(names.get(a["property"]) for a in Store().accounts() if (a["provider"], a["account"]) == (provider, account))


def test_invoice_with_a_new_address_asks_for_the_name_of_the_flat(with_invoices):
    """Токът и водата на третия апартамент се качват заедно: пита се веднъж, а сметките влизат навсякъде."""
    app, key = open_page("views/invoices.py"), "electrohold_300000000010"
    water = tap("0010", "1000,МЛАДОСТ,СОФИЯ,ж.к. Младост 1 Бл:100 Ет:3 Ап:12")
    app.file_uploader[0].set_value([power("0010", YOUNG), water]).run()
    assert not app.exception and app.button_group(key=f"flat_for_{key}").value == forms.NEW_FLAT  # отваря се сам
    assert "бл. 100, вх. А, ап. 12" in html(app) and "Бл:100 Ет:3 Ап:12" in html(app)
    assert app.text_input(key=f"flat_name_{key}").value == "Младост"
    app.text_input(key=f"flat_name_{key}").set_value("  Младост,   майка ").run()
    app.button(key=f"flat_save_{key}").click().run()
    assert not app.exception and list(Store().properties().values()) == ["Люлин", "Овча купел", "Младост, майка", "Общи"]
    assert owner_of("electrohold", "300000000010") == owner_of("sofiyska_voda", "2000000010") == "Младост, майка"
    # Следва въпросът и за другия непознат адрес, а затворен без избор, не се връща сам
    assert app.button_group(key=f"flat_for_{UNKNOWN}").value == forms.NEW_FLAT
    app = open_page("views/invoices.py")
    assert not [g for g in app.get("button_group") if str(g.key).startswith("flat_for_")]
    assert app.button(key=f"assign_{UNKNOWN}")
    for page in PAGES:
        assert not open_page(page).exception
    app = open_page(PAGES[0], apartment="Младост, майка")
    assert app.title[0].value == "Ноември 2026" and total_of(app).startswith("26,70 €")  # 20,40 ток и 6,30 вода


def test_invoice_of_a_known_address_asks_nothing(with_invoices):
    app = open_page("views/invoices.py")
    app.file_uploader[0].set_value([(".pdf", NEXT_WATER.encode(), "application/pdf")]).run()
    app.button(key=f"flat_save_{UNKNOWN}")  # пита се само за адреса, който и преди това чакаше
    assert {a["property"] for a in Store().accounts()} == {"lyulin", "ovcha_kupel", None}


def test_address_goes_to_a_known_flat(with_invoices):
    app = open_page("views/invoices.py")
    app.button(key=f"assign_{UNKNOWN}").click().run()
    app.button_group(key=f"flat_for_{UNKNOWN}").set_value("Овча купел").run()
    assert not [x for x in app.text_input if str(x.key).startswith("flat_name_")]  # познатият вече си има име
    app.button(key=f"flat_save_{UNKNOWN}").click().run()
    assert not app.exception and {a["property"] for a in Store().accounts()} == {"lyulin", "ovcha_kupel"}
    assert "нов адрес" not in markdown(open_page(PAGES[0]))


@pytest.mark.parametrize("typed, told", [
    ("", "Напиши името"), ("   ", "Напиши името"), ("люлин", "е заето"), ("ОБЩИ", "е заето"), ("Всички", "е заето"),
    ("нов апартамент", "е заето"), ("<b>Младост</b>", "Името е без < >"), ("Младост [1]", "Името е без [ ]")])
def test_name_of_the_new_flat_is_checked(with_invoices, typed, told):
    app = open_page("views/invoices.py")
    app.button(key=f"assign_{UNKNOWN}").click().run()
    assert app.text_input(key=f"flat_name_{UNKNOWN}").value == ""  # от улицата не личи как да се казва
    app.text_input(key=f"flat_name_{UNKNOWN}").set_value(typed).run()
    app.button(key=f"flat_save_{UNKNOWN}").click().run()
    assert told in app.error[0].value and owner_of(*UNKNOWN.split("_")) is None and len(Store().properties()) == 3


def test_second_flat_in_the_same_district_is_another_flat(with_invoices):
    """Преди минаваше за първия, защото и двата са в Люлин, и сметките им се смесваха."""
    app, key = open_page("views/invoices.py"), "electrohold_300000000020"
    app.file_uploader[0].set_value([power("0020", SECOND)]).run()
    assert owner_of("electrohold", "300000000020") is None
    assert app.text_input(key=f"flat_name_{key}").value == "Люлин, бл. 500"
    app.button(key=f"flat_save_{key}").click().run()
    assert not app.exception and owner_of("electrohold", "300000000020") == "Люлин, бл. 500"
    app, water = open_page("views/invoices.py"), tap("0020", "1000,ЛЮЛИН,СОФИЯ,ж.к. Люлин 5 Бл:500 Ап:10")
    app.file_uploader[0].set_value([power("0020", SECOND, "2026-12"), water]).run()
    assert owner_of("sofiyska_voda", "2000000020") == "Люлин, бл. 500"  # познат е по блока и апартамента
    assert owner_of("sofiyska_voda", "2000000001") == "Люлин"


def test_new_address_from_the_folder_is_named_from_the_dashboard(with_invoices):
    """Файлът е копиран на сървъра, а не е качен: за адреса се пита от „Иска внимание“."""
    ingest.ingest_many(Store(), [power("0010", YOUNG)[:2]])
    app, key = open_page(PAGES[0]), "electrohold_300000000010"
    assert "2 фактури са за нов адрес и още не влизат в сметките" in markdown(app)
    app.button(key="choose_flat").click().run()
    assert app.text_input(key=f"flat_name_{key}").value == "Младост"  # последно дошлата е първа
    app.button(key=f"flat_save_{key}").click().run()
    assert not app.exception and owner_of("electrohold", "300000000010") == "Младост"
    assert "1 фактура е за нов адрес и още не влиза в сметките" in markdown(app)
    app.button(key=f"flat_save_{UNKNOWN}")  # и тук следва въпросът за другия адрес
    app.button_group(key=f"flat_for_{UNKNOWN}").set_value("Люлин").run()
    app.button(key=f"flat_save_{UNKNOWN}").click().run()
    assert not app.exception and "нов адрес" not in markdown(app) and not app.session_state["ask_flat"]


def test_flat_is_added_renamed_and_deleted(with_invoices):
    app = open_page("views/apartments.py")
    app.button(key="flat_add").click().run()
    app.text_input(key="flat_rename_new").set_value("Младост").run()
    app.button(key="flat_rename_save_new").click().run()
    (key,) = set(Store().properties()) - {"lyulin", "ovcha_kupel", "common"}
    assert not app.exception and "още няма фактури" in html(app)
    for page in PAGES:
        assert not open_page(page).exception
    app = open_page("views/apartments.py")
    app.button(key=f"flat_edit_{key}").click().run()
    app.text_input(key=f"flat_rename_{key}").set_value("Овча  КУПЕЛ").run()
    app.button(key=f"flat_rename_save_{key}").click().run()
    assert "е заето" in app.error[0].value
    app.text_input(key=f"flat_rename_{key}").set_value("Младост 1").run()
    app.button(key=f"flat_rename_save_{key}").click().run()
    assert not app.exception and Store().properties()[key] == "Младост 1"
    app.button(key=f"flat_edit_{key}").click().run()
    assert not app.button(key=f"flat_drop_{key}").disabled
    app.button(key=f"flat_drop_{key}").click().run()
    assert not app.exception and key not in Store().properties()
    app.button(key="flat_edit_lyulin").click().run()  # за него има фактури
    assert app.button(key="flat_drop_lyulin").disabled


def test_wrong_flat_is_corrected(with_invoices):
    app = open_page("views/apartments.py")
    app.button(key="move_sofiyska_voda_2000000001").click().run()
    assert app.button_group(key="flat_for_sofiyska_voda_2000000001").value == "Люлин"
    app.button_group(key="flat_for_sofiyska_voda_2000000001").set_value("Овча купел").run()
    app.button(key="flat_save_sofiyska_voda_2000000001").click().run()
    assert not app.exception and owner_of("sofiyska_voda", "2000000001") == "Овча купел"
    assert owner_of("electrohold", "300000000001") == "Люлин"  # само тази партида


def test_nothing_asks_for_a_payment_any_more(with_invoices):
    """„Тези бутони „Платих“ не трябват и няма нужда от полето „За плащане“.“"""
    for page in PAGES:
        app = open_page(page)
        assert "За плащане" not in cards(app) and not [b for b in app.button if "Платих" in b.label], page
        assert not re.search("Платена|просрочена", " ".join([html(app), markdown(app), captions(app)]), re.I), page


@pytest.mark.parametrize("day, told", [
    ("2027-01-08", None), ("2027-01-12", None),  # датата е приблизителна: два дни след нея още не е повод за тревога
    ("2027-01-13", "вече трябва да е излязла, около 10.01"), ("2027-01-20", "закъснява, чакахме я")])
def test_invoice_that_should_be_out_is_asked_for(home, as_text, day, told):
    """Фактурите не идват сами: таблото казва коя вече е излязла и води до качването."""
    texts = [f.electrohold(f"04000000{i}", *mm.bounds(m), issued=mm.bounds(m)[1] + timedelta(days=10), due=date(2027, 2, 1))
             for i, m in enumerate(mm.span("2026-08", "2026-11"), 10)]
    texts += [f.voda(f"01000000{i}", *mm.bounds(m), 6, issued=mm.bounds(m)[1], due=date(2027, 2, 1))
              for i, m in enumerate(mm.span("2026-08", "2026-12"), 10)]  # водата за декември вече е тук
    ingest.ingest_many(Store(), [(f"{i}.pdf", t.encode()) for i, t in enumerate(texts)])
    with time_machine.travel(f"{day}T12:00:00+00:00", tick=True):
        app = open_page(PAGES[0])
    rows = [m.value for m in app.markdown if "фактурата за декември 2026" in m.value]
    assert ("Иска внимание" in cards(app)) == bool(told) == bool(rows)
    assert ("всеки момент" in cards(app)["Следващи фактури"]) == (day == "2027-01-12")
    assert not told or ("**Ток, Люлин**" in rows[0] and told in rows[0] and len(rows) == 1)
    assert "липсва фактура" not in cards(app).get("Иска внимание", "")  # за същата фактура стига един ред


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
    """Пише се краят, както е в договора. Началото се смята от срока, вижда се и може да се поправи."""
    app = open_page("views/phone.py")
    app.button(key="contract_new_phone_common").click().run()
    key = "phone_common_new"
    app.button(key=f"save_{key}").click().run()
    assert [e.value for e in app.error] == ["Избери оператора или напиши новия."]
    app.selectbox(key=f"operator_{key}").set_value("A1").run()
    app.button(key=f"save_{key}").click().run()
    assert [e.value for e in app.error] == ["Напиши края на договора или избери „без срок“."]
    app.date_input(key=f"expires_{key}").set_value(date(2028, 3, 31)).run()
    assert app.date_input(key=f"signed_{key}").value == date(2026, 4, 1) and "Началото е сметнато" in captions(app)
    assert "24 месеца, до **31 март 2028, петък**" in markdown(app)
    app.button_group(key=f"term_{key}").set_value(12).run()
    assert app.date_input(key=f"signed_{key}").value == date(2027, 4, 1)
    assert "12 месеца, до **31 март 2028, петък**" in markdown(app) and "април 2027 – март 2028" in captions(app)
    app.date_input(key=f"signed_{key}").set_value(date(2028, 5, 1)).run()
    app.button(key=f"save_{key}").click().run()
    assert "Краят е преди началото" in app.error[0].value and Store().contracts() == []
    app.date_input(key=f"signed_{key}").set_value(date(2026, 4, 1)).run()
    assert app.button_group(key=f"term_{key}").value == 24 and "Началото е сметнато" not in captions(app)
    app.text_input(key=f"price_{key}").set_value("десет").run()
    app.button(key=f"save_{key}").click().run()
    assert "„десет“ не е сума" in app.error[0].value and Store().contracts() == []
    app.text_input(key=f"price_{key}").set_value("10,00").run()
    app.button(key=f"save_{key}").click().run()
    (mine,) = Store().contracts()
    assert (mine["operator"], mine["signed"], mine["expires"]) == ("A1", date(2026, 4, 1), date(2028, 3, 31))
    assert prices(PHONE) == [(10.0, "month", None, "2026-01")]  # цената не е сменяна


def contract_window(app: AppTest, key: str):
    """(начало, край, срок) в отворения прозорец; None: още не е избрано."""
    return (app.date_input(key=f"signed_{key}").value, app.date_input(key=f"expires_{key}").value,
            app.button_group(key=f"term_{key}").value)


def test_both_dates_are_edited(with_invoices):
    """„Не мога да поправям договора от кога до кога“: пишат се и двете, а написаната не мърда заради другата."""
    Store().save_contract(*OVCHA, "Vivacom", date(2026, 5, 14), date(2027, 5, 13))
    Store().set_tariff(*OVCHA, 60.0, "year", "2026-06", 50)
    app = open_page("views/internet.py")
    app.button(key="contract_fix_internet_ovcha_kupel").click().run()
    key = f"internet_ovcha_kupel_{Store().contracts()[0]['id']}"
    assert contract_window(app, key) == (date(2026, 5, 14), date(2027, 5, 13), 12)
    assert "юни 2026 – май 2027. Първата фактура за апартамента е чак за октомври 2026" in captions(app)
    app.date_input(key=f"signed_{key}").set_value(date(2026, 10, 15)).run()
    assert contract_window(app, key) == (date(2026, 10, 15), date(2027, 5, 13), None)
    assert "6 месеца и 29 дни, до **13 май 2027, четвъртък**" in markdown(app)
    app.button(key=f"save_{key}").click().run()
    (mine,) = Store().contracts()
    assert not app.exception and (mine["signed"], mine["expires"]) == (date(2026, 10, 15), date(2027, 5, 13))
    assert "за 6 месеца и 29 дни" in cards(app)["Овча купел"] and "от 15.10.2026" in cards(app)["Овча купел"]
    app.button(key="contract_fix_internet_ovcha_kupel").click().run()
    app.date_input(key=f"expires_{key}").set_value(date(2027, 10, 14)).run()
    assert contract_window(app, key) == (date(2026, 10, 15), date(2027, 10, 14), 12)
    app.date_input(key=f"signed_{key}").set_value(None).run()
    assert contract_window(app, key) == (None, date(2027, 10, 14), None)
    assert "Месеците по него са до октомври 2027." in captions(app)
    app.button_group(key=f"term_{key}").set_value(24).run()  # само краят се знае: бутонът смята началото
    assert contract_window(app, key) == (date(2025, 10, 15), date(2027, 10, 14), 24)


def test_dates_of_a_new_contract_follow_each_other(with_invoices):
    """Новият започва в деня след стария, за същия срок. Предложената дата върви с другата, а написаната остава."""
    end = mm.bounds(mm.add(THIS_MONTH, 1))[1]
    starts, key = end + timedelta(days=1), "phone_common_new"
    Store().save_contract(*PHONE, "Yettel", contracts.start_before(end, 24), end)
    app = open_page("views/phone.py")
    app.button(key="contract_new_phone_common").click().run()
    for months in (24, 12, 24):
        app.button_group(key=f"term_{key}").set_value(months).run()
        assert contract_window(app, key) == (starts, contracts.end_after(starts, months), months)
    later = starts + timedelta(days=9)
    app.date_input(key=f"signed_{key}").set_value(later).run()
    assert contract_window(app, key) == (later, contracts.end_after(later, 24), 24)  # краят само е предложен
    app.date_input(key=f"expires_{key}").set_value(date(2030, 6, 15)).run()
    app.date_input(key=f"signed_{key}").set_value(starts).run()
    assert contract_window(app, key) == (starts, date(2030, 6, 15), None)  # написаният край не мърда
    app.button_group(key=f"term_{key}").set_value(0).run()
    assert contract_window(app, key) == (starts, None, 0)
    assert f"Месеците по него са от {mm.label(contracts.first_bill(starts), full=True)} нататък." in captions(app)
    app.date_input(key=f"signed_{key}").set_value(later).run()
    assert contract_window(app, key) == (later, None, 0)  # „без срок“ остава без срок
    app.date_input(key=f"expires_{key}").set_value(contracts.end_after(later, 12)).run()
    assert contract_window(app, key)[2] == 12 and not app.exception


def test_empty_dates_are_filled_from_the_term(with_invoices):
    """Първи договор: коя да е от двете дати стига, а изтритата взима със себе си сметнатата от нея."""
    app, key = open_page("views/internet.py"), "internet_lyulin_new"
    app.button(key="contract_new_internet_lyulin").click().run()
    assert contract_window(app, key) == (None, None, 12)
    app.date_input(key=f"signed_{key}").set_value(date(2026, 3, 9)).run()
    assert contract_window(app, key) == (date(2026, 3, 9), date(2027, 3, 8), 12)
    app.date_input(key=f"signed_{key}").set_value(None).run()
    assert contract_window(app, key) == (None, None, None)
    app.date_input(key=f"expires_{key}").set_value(date(2027, 3, 8)).run()
    assert contract_window(app, key) == (date(2026, 3, 9), date(2027, 3, 8), 12) and "Началото е сметнато" in captions(app)
    app.button_group(key=f"term_{key}").set_value(0).run()
    assert contract_window(app, key) == (None, None, 0)  # началото беше сметнато от края, който вече го няма


def test_end_is_added_to_a_contract_without_one(with_invoices):
    """„Без срок“, защото краят не се е знаел: пише се направо, а началото се смята, но личи, че е сметнато."""
    Store().save_contract(*OVCHA, "Vivacom")
    app = open_page("views/internet.py")
    app.button(key="contract_fix_internet_ovcha_kupel").click().run()
    key = f"internet_ovcha_kupel_{Store().contracts()[0]['id']}"
    assert contract_window(app, key) == (None, None, 0)
    app.date_input(key=f"expires_{key}").set_value(date(2027, 9, 30)).run()
    assert contract_window(app, key) == (date(2026, 10, 1), date(2027, 9, 30), 12) and "Началото е сметнато" in captions(app)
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


@pytest.mark.parametrize("left, renewed", [(40, True), (400, False)])
@pytest.mark.parametrize("agree", [True, False])
def test_end_moved_ahead_can_be_a_renewal(with_invoices, left, renewed, agree):
    """Подновен договор, въведен с „Поправи“: досегашният може да остане. Малко преди края му това е по-вероятното."""
    end = date.today() + timedelta(days=left)
    began, longer = contracts.start_before(end, 24), contracts.end_after(end + timedelta(days=1), 12)
    Store().save_contract(*PHONE, "Yettel", began, end)
    app = open_page("views/phone.py")
    was = months_shown(app, PHONE)
    app.button(key="contract_fix_phone_common").click().run()
    key = f"phone_common_{Store().contracts()[0]['id']}"
    assert not [c for c in app.checkbox if c.key == f"keep_{key}"]
    app.date_input(key=f"expires_{key}").set_value(longer).run()
    assert app.checkbox(key=f"keep_{key}").value == renewed
    if not agree:
        app.checkbox(key=f"keep_{key}").set_value(not renewed).run()
    app.button(key=f"save_{key}").click().run()
    both = [(began, end), (end + timedelta(days=1), longer)] if renewed == agree else [(began, longer)]
    assert not app.exception and [(c["signed"], c["expires"]) for c in Store().contracts()] == both
    assert max(months_shown(app, PHONE)) == contracts.last_bill(longer) and min(months_shown(app, PHONE)) == min(was)


def test_contract_is_corrected_and_deleted_with_its_price(with_invoices):
    end = mm.bounds(mm.add(THIS_MONTH, 1))[1]
    store, starts = Store(), end + timedelta(days=1)
    store.load_seed(config.SEED_FILE)
    store.save_contract(*PHONE, "Yettel", end - timedelta(days=20), end)
    store.save_contract(*PHONE, "A1", starts, contracts.end_after(starts, 12))
    store.set_tariff(*PHONE, 14.0, "month", contracts.first_bill(starts))
    old, new = store.contracts()
    app = open_page("views/phone.py")
    app.button(key="contract_fix_phone_common").click().run()  # сегашният не е за 12 или 24 месеца
    key = f"phone_common_{old['id']}"
    assert contract_window(app, key) == (old["signed"], end, None)
    app.button(key=f"save_{key}").click().run()
    assert store.contracts() == [old, new]  # отворен и записан без промяна си остава същият
    app.button(key="contract_fix_phone_common").click().run()
    app.button_group(key=f"term_{key}").set_value(0).run()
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


def test_contract_that_ends_soon_is_on_the_dashboard(with_invoices):
    today = date.today()
    Store().save_contract(*PHONE, "Yettel", today - timedelta(days=700), today + timedelta(days=20))
    Store().save_contract(*LYULIN, "Vivacom", None, today + timedelta(days=200))
    app = open_page(PAGES[0])
    (warning,) = [m.value for m in app.markdown if "договорът" in m.value]
    assert "Телефон, Yettel" in warning and "още 20 дни" in warning
    assert "Интернет Люлин, Vivacom" in cards(app)["Договори"]
    app.button(key=f"renew_{Store().contracts()[-1]['id']}").click().run()  # новият се въвежда направо оттук
    app.button(key="save_phone_common_new").click().run()
    assert not app.exception and [c["signed"] for c in Store().contracts() if c["service"] == "phone"] == [
        today - timedelta(days=700), today + timedelta(days=21)]
    assert not [m for m in app.markdown if "договорът" in m.value]
    Store().delete_contract(max(c["id"] for c in Store().contracts()))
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


def without_price(where: tuple[str, str]) -> Store:
    open_page(PAGES[0])  # началните данни се зареждат с първата страница
    store = Store()
    store.delete_tariff(next(r["id"] for r in store.recurring() if (r["service"], r["property"]) == where))
    return store


@pytest.fixture
def priced_from_the_next_contract(with_invoices):
    """В Овча купел цената е въведена чак от следващия договор, а дотогава е писано само платеното."""
    store, end = without_price(OVCHA), mm.bounds(THIS_MONTH)[1]
    store.save_contract(*OVCHA, "Мрежа", mm.bounds(mm.add(THIS_MONTH, -2))[0], end)
    store.save_contract(*OVCHA, "Мрежа", end + timedelta(days=1), mm.bounds(mm.add(THIS_MONTH, 4))[1])
    store.set_tariff(*OVCHA, 5.0, "month", mm.add(THIS_MONTH, 1), 50)
    store.set_overrides({(*OVCHA, m): 5.0 for m in mm.span(mm.add(THIS_MONTH, -2), THIS_MONTH)})


def test_every_flat_with_internet_is_in_the_total(priced_from_the_next_contract):
    """„Излиза само Люлин, а трябва да излиза и Овча купел“: там се плаща, макар и цената да започва от другия месец."""
    app = open_page("views/internet.py")
    assert total_of(app) == "120,00 € на година" and "10,00 € на месец за 2 апартамента" in html(app)
    (bars,) = [h.proto.body for h in app.get("html") if '<div class="b-bars">' in h.proto.body]  # в стиловете също го има
    assert "Люлин" in bars and "Овча купел" in bars
    card = cards(app)["Овча купел"]
    assert "Цена<b>5,00 €</b><small>на месец</small>" in card and "Скорост<b>50 Mbps</b>" in card and "Мрежа" in card
    costs = cards(open_page("views/fixed.py"))["На месец и на година"]
    assert "Интернет 50 Mbps" in costs and "още не е започнал" not in costs


def test_contract_without_a_price_is_told(with_invoices):
    store, app = without_price(OVCHA), open_page("views/internet.py")
    assert total_of(app) == "60,00 € на година" and "няма въведена цена" not in html(app)
    store.save_contract(*OVCHA, "Мрежа", None, date.today() + timedelta(days=100))
    app = open_page("views/internet.py")
    assert "за 1 апартамент, по сегашните цени. За Овча купел още няма въведена цена." in html(app)


@pytest.mark.parametrize("page, there", [("views/internet.py", False), ("views/fixed.py", False), ("views/phone.py", True)])
def test_paid_so_far_is_summed_only_for_the_phone(with_invoices, page, there):
    """За телефона е поискано. За интернета: „няма нужда от това „Общо до момента“, излишно е“."""
    assert ("Общо до момента" in html(open_page(page))) == there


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


def test_saved_taxes_are_summed_by_year(with_invoices):
    """„Да ги виждам в таблица долу, обобщено“: само записаното, най-новата година е първа."""
    Store().load_seed(config.SEED_FILE)
    car, year = Store().save_tax_item("Кола", "", "common"), 2026
    app = open_page("views/taxes.py")
    assert f"<b>{year}</b><br><small class='b-muted'>1 от 2 обекта</small>" in cards(app)["По години"]
    Store().set_taxes({(car, year): 20.0, (1, year + 1): 44.0, (car, year + 1): 19.0, (1, year + 2): 46.0})
    shown = cards(open_page("views/taxes.py"))["По години"]
    rows = [re.sub(r"<[^>]+>", " ", r).split() for r in shown.split("<tbody>")[1].split("</tr>")[:-1]]
    assert rows == [
        ["2028", "1", "от", "2", "обекта", "46,00", "46,00", "3,83", "+2,00"],
        ["2027", "44,00", "19,00", "63,00", "5,25", "+3,00"], ["2026", "40,00", "20,00", "60,00", "5,00"],
        ["Общо", "130,00", "39,00", "169,00"]]
    app = open_page("views/taxes.py")
    app.text_input(key=tax_field(1, 2028)).set_value("21").run()
    assert "67,00" not in cards(app)["По години"]  # още не е записано
    app.button(key="taxes_save").click().run()
    assert "67,00" in cards(app)["По години"]


@pytest.mark.parametrize("day, years", [("2027-12-31", [2026, 2027]), ("2028-01-01", [2026, 2027, 2028])])
def test_new_year_brings_its_own_tax_column(with_invoices, day, years):
    """„Като свърши 2027, ще добави 2028, нали?“: да, и ако 2027 не е попълнена."""
    with time_machine.travel(f"{day}T12:00:00+00:00", tick=True):
        assert tax_years_shown(open_page("views/taxes.py")) == years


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


# ---------- апартаменти ----------

def test_year_is_told_only_from_twelve_months(with_invoices):
    """Два месеца по дванайсет не са година: през тях може да е било студено."""
    told = {c.label: c.caption_text.replace(ui.NBSP, " ") for c in open_page("views/apartments.py").get("card")}
    assert re.fullmatch(r"Средно [\d ]+ € на месец, [\d ]+ € на година", told["Люлин"])
    assert re.fullmatch(r"Средно [\d ]+ € на месец \(по 2 месеца\)", told["Овча купел"])


# ---------- общите данни ----------

def test_pages_only_read_the_shared_data(with_invoices):
    """Книгата и фактурите са едни и същи обекти за всички отворени страници. Никоя не бива да ги променя."""
    def state() -> tuple:
        book = ui.get_ledger()
        sums = {m: (book.total(m), book.bills(m), book.by_service(m, "lyulin")) for m in book.months}
        return copy.deepcopy((ui.documents(), book.rows.to_dict("list"), book.months, book.covered, book.missing,
                              book.starts, book.typical, sums, book.assumed, ui._measured(Store().revision())))

    for page in PAGES:  # с помощта на първото минаване се попълва и запомненото за потреблението
        open_page(page, period="Всичко")
    before = state()
    for page in PAGES:
        for apartment in ("Всички", "Люлин", "Овча купел"):
            open_page(page, apartment=apartment, period="Всичко")
        open_page(page, period="2026")
    for month in ("2026-02", "2026-11"):
        open_month(month)
    after = state()
    assert all(after[-1][key] == value for key, value in before[-1].items())
    assert repr(after[:-1]) == repr(before[:-1])


def test_new_invoice_changes_what_is_remembered(with_invoices):
    app = open_page("views/usage.py", apartment="Люлин")
    assert "Ноември 2026<b>6 m³</b>" in cards(app)["По месеци, m³"]
    ingest.ingest_many(Store(), [("вода.pdf", NEXT_WATER.encode())])
    assert "Декември 2026<b>7 m³</b>" in cards(open_page("views/usage.py", apartment="Люлин"))["По месеци, m³"]
