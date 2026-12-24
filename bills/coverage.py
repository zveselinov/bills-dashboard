"""Проверката „има ли липсваща фактура“: решетка по месеци, в която липсващите са отбелязани и назовани."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from html import escape

from . import gaps, theme
from . import months as mm
from .config import METERED, SERVICES
from .ledger import Ledger, Pair

NAMED = 6  # толкова липси се назовават под решетката, най-новите; всички са в списъка под нея


@dataclass(frozen=True)
class Flag:
    """Липсваща фактура (или няколко поредни месеца от една партида)."""
    pair: Pair
    months: tuple[str, ...]
    late: bool  # следващата по ред: трябваше вече да е дошла

    def text(self, names: dict[str, str]) -> str:
        """„май 2024: липсва Вода, Люлин“"""
        prop, service = self.pair
        word = "закъснява" if self.late else "липсва" if len(self.months) == 1 else "липсват"
        return f"{mm.ranges(list(self.months))}: {word} {SERVICES[service]}, {names[prop]}"


def _by_hand(book: Ledger) -> set[tuple[Pair, str]]:
    """Месеците, за които има сума, но не и фактура."""
    rows = book.rows[book.rows["source"].isin(["excel", "manual"]) & book.rows["service"].isin(METERED)]
    return {((r.property, r.service), r.month) for r in rows.itertuples()}


def flags(missing: Iterable[gaps.Gap], coming: Iterable[gaps.Expected]) -> list[Flag]:
    """Всичко, което вече трябваше да е тук. Най-новото е първо."""
    out = [Flag((run[0].property, run[0].service), tuple(g.month for g in run), late=False)
           for run in gaps.grouped(list(missing))]
    known = {(f.pair, m) for f in out for m in f.months}
    out += [Flag((e.property, e.service), (e.month,), late=True) for e in coming
            if e.late and ((e.property, e.service), e.month) not in known]
    return sorted(out, key=lambda f: (f.months[-1], f.pair), reverse=True)


def verdict(found: list[Flag]) -> str:
    """„Липсват 2 фактури, 1 закъснява“: изводът над решетката."""
    late = sum(f.late for f in found)
    missing = sum(len(f.months) for f in found) - late
    parts = []
    if missing:
        parts.append("Липсва 1 фактура" if missing == 1 else f"Липсват {missing} фактури")
    if late:
        parts.append(f"{late} {'закъснява' if late == 1 else 'закъсняват'}" if missing else
                     "Закъснява 1 фактура" if late == 1 else f"Закъсняват {late} фактури")
    if not parts:
        return "Няма липсващи фактури"
    return f"{', '.join(parts)}. {'Отбелязана е' if missing + late == 1 else 'Отбелязани са'} в червено"


def grid(t: theme.Tokens, book: Ledger, found: list[Flag], coming: Iterable[gaps.Expected], names: dict[str, str],
         when: Callable[[gaps.Expected], str]) -> str:
    """Ред за всяка партида, колона за всеки месец, а под тях имената на липсващите. when: кога се чака фактурата."""
    awaited = {((e.property, e.service), e.month): e for e in coming if not e.late}
    absent = {(f.pair, m): f for f in found for m in f.months}
    by_hand = _by_hand(book)
    pairs = [(p, s) for p in names for s in METERED if book.covered.get((p, s))]
    first = min(min(book.covered[pair]) for pair in pairs)
    months = mm.span(first, max([book.months[-1], *(m for _, m in awaited), *(m for _, m in absent)]))
    column = {m: i + 2 for i, m in enumerate(months)}
    out: list[str] = []

    def put(tag: str, area: str, text: str = "", style: str = "", title: str = "", kind: str = "") -> None:
        """Мястото (ред/колона) е изрично: иначе рамката около месеца би разместила останалите клетки."""
        about = f' title="{escape(title)}"' if title else ""
        out.append(f'<{tag} class="{kind}"{about} style="grid-area:{area};{style}">{escape(text)}</{tag}>')

    labels = len(pairs) + 2
    for i, flag in enumerate(found):  # рамката стига до реда с името си, а без име само до последната партида
        put("b", f"1/{column[flag.months[0]]}/{labels + i if i < NAMED else labels}/{column[flag.months[-1]] + 1}")
    for i, m in enumerate(months):
        if i == 0 or m.endswith("-01"):  # януари в самия край: годината е наляво, иначе излиза извън решетката
            put("em", f"1/{column[m]}", m[:4], style="margin-left:-16px" if i == len(months) - 1 else "")
    for row, pair in enumerate(pairs, 2):
        name, last = f"{SERVICES[pair[1]]}, {names[pair[0]]}", max(book.covered[pair])
        active = any(p == pair for p, _ in [*awaited, *absent])
        put("span", f"{row}/1", name)
        for m in months:
            area, what = f"{row}/{column[m]}", f"{name}: {mm.label(m, full=True)}"
            if (pair, m) in absent:
                put("i", area, title=f"{what}, {'закъснява' if absent[pair, m].late else 'липсва'}", kind="gap")
            elif (pair, m) in awaited:
                put("i", area, title=f"{what}, очаква се {when(awaited[pair, m])}", kind="wait")
            elif m in book.covered[pair]:
                put("i", area, title=what, style=f"background:{theme.service_color(t, pair[1])}"
                                                 + (";opacity:.4" if (pair, m) in by_hand else ""))
            else:
                put("i", area, kind="wait" if active and m > last else "no")
    for row, flag in enumerate(found[:NAMED], labels):  # след рамките, за да са върху тях; към средата, за да се съберат
        start, end = column[flag.months[0]], column[flag.months[-1]] + 1
        left = start < len(months) / 2
        put("small", f"{row}/{start}/{row + 1}/-1" if left else f"{row}/2/{row + 1}/{end}", flag.text(names),
            kind="" if left else "end")
    return (f'<div class="b-scroll b-latest"><div class="b-cover" style="grid-template-columns:max-content '
            f'repeat({len(months)},minmax(13px,1fr))">{"".join(out)}</div></div>')


def legend(t: theme.Tokens, book: Ledger) -> str:
    """Какво значи всяка клетка."""
    marks = [("", "background:" + t.water, "има фактура")]
    if _by_hand(book):
        marks.append(("", f"background:{t.water};opacity:.4", "сумата е от Excel или вписана на ръка"))
    marks += [("gap", "", "липсва"), ("wait", "", "още се чака"), ("no", "", "преди първата фактура")]
    return '<div class="b-legend">' + "".join(
        f'<span><i class="{kind}" style="{style}"></i>{text}</span>' for kind, style, text in marks) + "</div>"
