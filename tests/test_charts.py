"""Графиките: числата в тях и надписите, които не бива да лягат един върху друг."""
import json

import pytest

from bills import charts, theme
from bills import months as mm

MONTHS = mm.span("2026-01", "2026-12")


def beginnings(marks: dict[str, str]) -> dict[str, tuple[int, bool]]:
    """надпис -> (на кой ред е, има ли фон, който скрива чужда линия зад него)"""
    figure = charts.monthly_stack(theme.LIGHT, {m: {"electricity": 50.0} for m in MONTHS}, marks=marks)
    return {n.text: (round(-(n.yshift or 0) / 17), n.bgcolor is not None) for n in figure.layout.annotations
            if n.text in marks.values()}


@pytest.mark.parametrize("marks, rows", [
    ({"2026-03": "+ Първи"}, {"+ Първи": (0, False)}),
    ({"2026-03": "+ Първи", "2026-10": "+ Втори"}, {"+ Първи": (0, False), "+ Втори": (0, False)}),
    # Късите се побират един до друг, а дългите през един
    ({"2026-10": "+ Първи", "2026-11": "+ Втори"}, {"+ Първи": (0, False), "+ Втори": (0, False)}),
    ({"2026-10": "+ Младост, бл. 1", "2026-11": "+ Младост, бл. 2", "2026-12": "+ Младост, бл. 3"},
     {"+ Младост, бл. 1": (0, False), "+ Младост, бл. 2": (1, True), "+ Младост, бл. 3": (0, True)}),
    ({"2026-03": "+ Младост, бл. 1", "2026-04": "+ Втори"}, {"+ Младост, бл. 1": (0, True), "+ Втори": (1, False)}),
    ({"2025-06": "+ Извън периода", "2026-01": "+ В началото"}, {})])  # преди първия месец няма какво да се отдели
def test_new_flats_close_to_each_other_are_all_named(marks, rows):
    assert beginnings(marks) == rows


def test_every_flat_has_its_own_color_and_keeps_it():
    for t in (theme.LIGHT, theme.DARK):
        order = [f"p{n}" for n in range(7)]
        colors = [theme.property_color(t, p, order) for p in order]
        assert len(set(colors[:5])) == 5 and colors[5:] == [t.common] * 2  # за повече няма проверени цветове
        assert [theme.property_color(t, p, order[:3]) for p in order[:3]] == colors[:3]


def totals(amounts: dict[str, dict[str, float]], **kw) -> dict[str, str]:
    """месец -> числото над колоната му"""
    figure = charts.monthly_stack(theme.LIGHT, amounts, **kw)
    return {n.x: n.text for n in figure.layout.annotations if n.text.startswith("<b>")}


def test_every_column_has_its_total(monkeypatch):
    """Сборът на месеца се чете направо от колоната, без да се минава с мишката."""
    amounts = {m: {"electricity": 20.4, "water": 10.0, "phone": 5.0 + i} for i, m in enumerate(MONTHS)}
    shown = totals(amounts)
    assert shown == {mm.label(m, full=True): f"<b>{35 + i}</b>" for i, m in enumerate(MONTHS)}
    monkeypatch.setattr(charts, "is_phone", lambda: True)
    assert totals(amounts) == shown
    monkeypatch.setattr(charts, "is_phone", lambda: False)
    years = {m: amounts["2026-01"] for m in mm.span("2023-01", "2026-12")}  # 48 числа са вече шум
    assert totals(years, chosen="2025-07").keys() == {"юли 2025", "януари 2023"}
    dear = {m: {"other": 12345.0} for m in MONTHS}  # а на телефон и дванайсет, ако са дълги
    assert len(totals(dear)) == 12
    monkeypatch.setattr(charts, "is_phone", lambda: True)
    assert totals(dear, chosen="2026-07").keys() == {"юли 2026", "януари 2026"}


def test_total_is_not_written_over_a_missing_invoice():
    """Колоната стига до очакваната сума, а числото би било без нея."""
    amounts = {m: {"electricity": 20.0, "water": 10.0} for m in MONTHS} | {"2026-05": {"electricity": 20.0}}
    ghost = charts.Ghost("2026-05", "water", 10.0, "Вода")
    assert "май 2026" not in totals(amounts, ghosts=[ghost]) and len(totals(amounts, ghosts=[ghost])) == 11


def test_credit_note_is_below_the_axis():
    """Кредитно известие за вода: колоната е от −12 до 30, а сборът ѝ е 18."""
    amounts = {m: {"electricity": 20.0, "phone": 4.0, "internet": 6.0, "water": -12.0} for m in MONTHS}
    assert charts.extent(amounts["2026-01"]) == (-12.0, 30.0) and set(totals(amounts).values()) == {"<b>18</b>"}
    low, high = charts.monthly_stack(theme.LIGHT, amounts).layout.yaxis.range
    assert low < -12 and high > 30


def test_charts_are_the_same_without_the_check(monkeypatch):
    """В апа Plotly не ги проверява: по-бързо е, а до браузъра стига същото."""
    amounts = {m: {"electricity": 20.0, "water": 10.0} for m in MONTHS}
    checked = json.loads(charts.monthly_stack(theme.LIGHT, amounts, chosen="2026-12").to_json())
    monkeypatch.setattr(charts, "CHECKED", False)
    assert json.loads(charts.monthly_stack(theme.LIGHT, amounts, chosen="2026-12").to_json()) == checked


@pytest.mark.parametrize("top, left", [(40.0, 38), (250.0, 47), (2500.0, 58)])
def test_numbers_by_the_axis_have_their_room_from_the_start(top, left):
    """„250 €“ е широко 36 px и иска 45. Дадени наведнъж, графиката се чертае веднъж вместо два пъти."""
    margin = charts.monthly_stack(theme.LIGHT, {m: {"electricity": top} for m in MONTHS}).layout.margin
    assert (margin.l, margin.t, margin.b) == (left, 46, 45)


def pending(*ghosts: tuple[str, str, bool]) -> tuple[dict[str, str], float]:
    """(месец -> какво пише над него, полето вдясно от графиката). ghosts: месец, услуга, чака ли се още"""
    amounts = {m: {"electricity": 20.0, "phone": 5.0} for m in MONTHS}
    figure = charts.monthly_stack(theme.LIGHT, amounts, ghosts=[
        charts.Ghost(m, service, 10.0, service, awaited) for m, service, awaited in ghosts])
    return {n.x: n.text for n in figure.layout.annotations if n.showarrow}, figure.layout.margin.r


def test_missing_and_awaited_invoices_are_named_briefly():
    """Една се назовава, повечето само се броят: имената им са в подсказката и в реда под месеца."""
    assert pending(("2026-05", "water", False)) == ({"май 2026": "липсва вода"}, 8)
    # Три поредни месеца без вода са с един надпис, по средата
    assert pending(*((m, "water", False) for m in ("2026-04", "2026-05", "2026-06")))[0] == {"май 2026": "липсва вода"}
    late, waiting = [("2026-12", s, False) for s in ("electricity", "heating")], [("2026-12", "water", True)] * 2
    assert pending(*late, *waiting)[0] == {"декември 2026": "липсват 2 фактури<br>чакат се 2 фактури"}


def test_note_over_the_last_column_is_not_cut():
    """„чакат се 4 фактури“ е по-широко от последната колона: краят му излизаше извън графиката."""
    assert pending(("2026-12", "water", True), ("2026-12", "heating", True))[1] > 16
    assert pending(("2026-06", "water", True), ("2026-06", "heating", True))[1] == 8
