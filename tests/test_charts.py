"""Надписите в графиките не бива да лягат един върху друг."""
import pandas as pd
import pytest

from bills import charts, theme
from bills import months as mm

MONTHS = mm.span("2026-01", "2026-12")


def beginnings(marks: dict[str, str]) -> dict[str, tuple[int, bool]]:
    """надпис -> (на кой ред е, има ли фон, който скрива чужда линия зад него)"""
    rows = pd.DataFrame([{"month": m, "property": "lyulin", "service": "electricity", "amount": 50.0} for m in MONTHS])
    figure = charts.monthly_stack(theme.LIGHT, rows, MONTHS, marks=marks)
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
