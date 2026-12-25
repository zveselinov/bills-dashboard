"""Графики (Plotly). Тънки колони, една ос, етикет само където носи информация."""
from __future__ import annotations

from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass

import pandas as pd
import plotly.graph_objects as go

from . import months as mm
from .config import SERVICES
from .payments import Payment
from .theme import Tokens
from .ui import NBSP, eur, is_phone, num

# Отдолу нагоре: спокойните услуги са основата, парното прави силуета най-отгоре.
# Червено и жълто са разделени от синьото.
STACK = (("fixed", "Постоянни"), ("electricity", "Ток"), ("water", "Вода"), ("heating", "Топлофикация"))


@dataclass(frozen=True)
class Ghost:
    """Липсваща фактура: мястото ѝ в колоната е щриховано, с очакваната сума."""
    month: str
    service: str
    amount: float | None
    name: str  # за подсказката
    awaited: bool = False  # още не ѝ е дошло времето


def stack_group(service: str) -> str:
    return service if service in ("electricity", "water", "heating") else "fixed"


def _names(months: list[str]) -> list[str]:
    """Стойностите по оста са „ноември 2026“: така излизат и в подсказката. Кратките имена са само надписи."""
    return [mm.label(m, full=True) for m in months]


def _ticks(months: list[str], narrow: bool) -> tuple[list[float], list[str]]:
    """Годината се пише под първия показан месец и под всеки януари.

    Местата са отместени с 0,01: ако съвпаднат точно с месеца, Plotly показва краткия надпис и в подсказката.
    """
    all_fit = len(months) <= (6 if narrow else 14)
    shown = [m for m in months if all_fit or int(m[5:]) % 3 == 1]  # иначе само яну, апр, юли, окт
    text = [mm.label(m).split()[0] + (f"<br>{m[:4]}" if i == 0 or m.endswith("-01") else "")
            for i, m in enumerate(shown)]
    if len(shown) > 1 and shown[1].endswith("-01") and narrow:
        text[0] = mm.label(shown[0]).split()[0]  # две години една до друга не се побират
    return [months.index(m) + 0.01 for m in shown], text


def _base(t: Tokens, months: list[str], height: int, *, legend: bool, suffix: str = "",
          narrow: bool = False) -> go.Figure:
    fig = go.Figure()
    vals, text = _ticks(months, narrow or is_phone())
    fig.update_layout(
        height=height, margin=dict(l=8, r=8, t=34 if legend else 12, b=8),
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="'Sofia Sans', system-ui, sans-serif", size=14, color=t.muted),
        separators=f",{NBSP}", barmode="relative", barcornerradius=4,
        hovermode="x unified", dragmode=False,
        hoverlabel=dict(bgcolor=t.surface, bordercolor=t.axis, font=dict(size=14, color=t.ink)),
        legend=dict(orientation="h", x=0, y=1.02, yanchor="bottom", traceorder="reversed",
                    font=dict(color=t.muted), itemclick=False, itemdoubleclick=False),
        xaxis=dict(type="category", categoryorder="array", categoryarray=_names(months), range=[-0.6, len(months) - 0.4],
                   tickmode="array", tickvals=vals, ticktext=text, tickangle=0, fixedrange=True,
                   showgrid=False, showline=False, showspikes=False, automargin=True),
        yaxis=dict(fixedrange=True, gridcolor=t.grid, gridwidth=1, zerolinecolor=t.axis, zerolinewidth=1,
                   ticksuffix=suffix, separatethousands=True, automargin=True, nticks=6),
    )
    return fig


def _bar_width(n: int) -> float:
    return 0.3 if n <= 12 else min(0.62, 0.3 + (n - 12) * 0.012)


def _hatched(color: str) -> dict:
    """Щрихи в цвета на услугата: сумата я няма, но мястото ѝ се вижда."""
    return dict(color="rgba(0,0,0,0)", line=dict(color=color, width=1.5),
                pattern=dict(shape="/", fgcolor=color, bgcolor="rgba(0,0,0,0)", size=6, solidity=0.25))


def _runs(months: list[str]) -> list[list[str]]:
    """Последователните месеци заедно, за да имат един общ надпис."""
    out: list[list[str]] = []
    for m in sorted(months):
        if out and m == mm.add(out[-1][-1], 1):
            out[-1].append(m)
        else:
            out.append([m])
    return out


def _gap(t: Tokens, months: list[str], values: list[float | None], top: float) -> dict:
    """Процеп в цвета на фона между частите на колоната. Тънките части са без процеп, иначе той ги закрива."""
    width = 2 if len(months) <= 24 else 1
    return dict(color=t.surface, width=[width if abs(v or 0) > 0.03 * top else 0 for v in values])


def _drawn(values: Iterable[float], top: float) -> list[float | None]:
    """Под един пиксел колоната е само петно върху оста, затова не се рисува. „Общо“ в подсказката я включва."""
    return [v if abs(v) > 0.004 * top else None for v in values]


def monthly_stack(t: Tokens, df: pd.DataFrame, months: list[str], *, height: int = 380, y_max: float | None = None,
                  y_min: float | None = None, ghosts: Collection[Ghost] = (), faded: Collection[str] = (),
                  marks: dict[str, str] | None = None, average: float | None = None,
                  narrow: bool = False) -> go.Figure:
    """Разход по месеци, натрупан по услуги.

    ghosts: липсващите фактури; faded: непълни месеци, за които и очаквана сума няма, рисуват се избледнели;
    marks: месец -> какво започва тогава.
    """
    marks = marks or {}
    missing: dict[str, list[Ghost]] = {}
    for g in ghosts:
        missing.setdefault(g.month, []).append(g)
    fig = _base(t, months, height, legend=True, suffix=f"{NBSP}€", narrow=narrow)
    pivot = (df.assign(group=df["service"].map(stack_group))
             .pivot_table(index="month", columns="group", values="amount", aggfunc="sum")
             .reindex(months).fillna(0.0))
    opacity = [0.4 if m in faded else 1.0 for m in months]
    highest = y_max or float(pivot.clip(lower=0).sum(axis=1).max()) or 1.0
    for key, name in STACK:
        if key not in pivot or not pivot[key].abs().sum():
            continue
        ys = _drawn(pivot[key], highest)
        fig.add_bar(
            name=name, x=_names(months), y=ys, width=_bar_width(len(months)),
            marker=dict(color=getattr(t, key), opacity=opacity, line=_gap(t, months, ys, highest)),
            customdata=[eur(v) for v in pivot[key]],
            hovertemplate="<b>%{customdata}</b>  " + name + "<extra></extra>",
        )
    totals = pivot.sum(axis=1)
    tops = pivot.clip(lower=0).sum(axis=1)
    for key, name in STACK:
        expected = {m: sum(g.amount or 0.0 for g in gs if stack_group(g.service) == key) for m, gs in missing.items()}
        if any(expected.values()):
            fig.add_bar(name=name, x=_names(months), y=[expected.get(m) or None for m in months], hoverinfo="skip",
                        width=_bar_width(len(months)), marker=_hatched(getattr(t, key)), showlegend=False)
            tops = tops.add(pd.Series(expected), fill_value=0.0).reindex(months)
    # Невидими точки: дават реда „Общо“ в подсказката
    fig.add_scatter(
        x=_names(months), y=tops, mode="markers", marker=dict(size=1, opacity=0), showlegend=False, name="Общо",
        customdata=[[eur(totals[m]), "".join(f"<br><b>{f'около {eur(g.amount)}' if g.amount else '?'}</b>  {g.name}, "
                                             f"{'чака се' if g.awaited else 'липсва'}" for g in missing.get(m, ()))]
                    for m in months],
        hovertemplate="<b>%{customdata[0]}</b>  Общо%{customdata[1]}<extra></extra>",
    )
    fig.update_traces(selected_marker_opacity=1, unselected_marker_opacity=1, selector=dict(type="bar"))
    labelled = {months[-1], totals.idxmax()}
    if is_phone() and totals.idxmax() == mm.add(months[-1], -1):
        labelled = {months[-1]}  # две числа над съседни колони не се побират
    for m in labelled:
        fig.add_annotation(x=mm.label(m, full=True), y=tops[m], text=f"<b>{num(totals[m], 0)}{NBSP}€</b>",
                           showarrow=False, yshift=12, font=dict(color=t.ink, size=14))
    absent = [g for g in ghosts if not g.awaited]
    apart = "<br>" if narrow or is_phone() else " "
    notes: dict[str, list[str]] = {}  # месец -> какво пише над него
    for service in dict.fromkeys(g.service for g in absent):
        for run in _runs([g.month for g in absent if g.service == service]):
            notes.setdefault(run[len(run) // 2], []).append(f"липсва{apart}{SERVICES[service].lower()}")
    for m, gs in missing.items():  # между първата и последната сметка за месеца минават две седмици
        if waiting := [g for g in gs if g.awaited]:
            notes.setdefault(m, []).append(f"чака се{apart}{SERVICES[waiting[0].service].lower()}" if len(waiting) == 1
                                           else f"чакат се{apart}{len(waiting)} фактури")
    level, last = 0, -99
    for middle, texts in sorted(notes.items()):
        at = months.index(middle)
        level = level + 1 if (at - last) / len(months) < 0.14 else 0  # съседните надписи са един над друг
        last = at
        fig.add_annotation(x=mm.label(middle, full=True), y=tops[middle], ax=0, ay=-34 - 20 * level, showarrow=True,
                           arrowhead=0, arrowwidth=1, arrowcolor=t.muted, standoff=3,
                           yshift=22 if middle in labelled else 0, font=dict(color=t.ink, size=13),
                           text="<br>".join(texts))
    for m, text in marks.items():
        if m in months[1:]:
            at = months.index(m) - 0.5
            left = at < len(months) / 2  # текстът сочи към средата, за да не се удря в крайните числа
            fig.add_vline(x=at, line=dict(color=t.axis, width=1))
            fig.add_annotation(x=at, y=1, yref="paper", text=text, showarrow=False, yanchor="top",
                               xanchor="left" if left else "right", xshift=6 if left else -6,
                               font=dict(color=t.muted, size=13))
    if average:
        _reference(fig, t, average, f"средно<br>{num(average, 0)}{NBSP}€")
    top = y_max if y_max is not None else float(tops.max() or 1) * 1.16
    low = y_min if y_min is not None else min(0.0, float(pivot.clip(upper=0).sum(axis=1).min()) * 1.3)
    fig.update_yaxes(range=[low, top])
    return fig


def _reference(fig: go.Figure, t: Tokens, value: float, text: str) -> None:
    """Пунктирана линия; името и числото стоят вдясно от графиката, за да не лягат върху колона."""
    fig.add_hline(y=value, line=dict(color=t.muted, width=1.5, dash="6px,4px"))
    fig.add_annotation(x=1, xref="paper", y=value, text=text, showarrow=False, xanchor="left", yanchor="middle",
                       xshift=6, align="left", font=dict(color=t.muted, size=13))
    fig.update_layout(margin_r=70)


def bars(t: Tokens, months: list[str], series: list[tuple[str, dict[str, float], str]], unit: str, digits: int = 0,
         *, height: int = 300, line: tuple[str, dict[str, float]] | None = None, label: Callable[[float], str] | None = None,
         ghosts: dict[str, float] | None = None, told: Callable[[str], str] | None = None,
         y_max: float | None = None, roomy: bool = False) -> go.Figure:
    """Количество по месеци: една или няколко части една върху друга, по желание с линия за сравнение.

    label: как се пише сборът над колоната; само когато надписите се побират.
    ghosts: месеци без фактура, за които количеството се знае от уреда.
    told(месец): още редове в подсказката, например сумата.
    y_max и roomy (място за легенда, дори да я няма): две графики една до друга са с еднаква скала.
    """
    fig = _base(t, months, height, legend=roomy or len(series) + bool(line) > 1)
    totals = {m: sum(v.get(m) or 0 for _, v, _ in series) for m in months}
    peak = y_max or max(totals.values(), default=0) or 1.0
    for name, values, color in series:
        ys = [values.get(m) or None for m in months]
        fig.add_bar(name=name, x=_names(months), y=ys, width=_bar_width(len(months)),
                    showlegend=len(series) + bool(line) > 1, marker=dict(color=color, line=_gap(t, months, ys, peak)),
                    customdata=[f"{num(v, digits)}{NBSP}{unit}" if v is not None else "няма данни" for v in ys],
                    hovertemplate="<b>%{customdata}</b>  " + name + "<extra></extra>")
    if line:
        name, values = line
        ys = [values.get(m) for m in months]
        fig.add_scatter(name=name, x=_names(months), y=ys, mode="lines", line=dict(color=t.ink, width=2, shape="hvh"),
                        customdata=[f"{num(v, digits)}{NBSP}{unit}" if v is not None else "няма данни" for v in ys],
                        hovertemplate="<b>%{customdata}</b>  " + name + "<extra></extra>")
    missing = {m: v for m, v in (ghosts or {}).items() if m in months}
    if missing:
        fig.add_bar(name="без фактура", x=_names(months), y=[missing.get(m) for m in months],
                    width=_bar_width(len(months)), marker=_hatched(series[0][2]), showlegend=False,
                    customdata=[f"{num(missing[m], digits)}{NBSP}{unit}" if m in missing else "" for m in months],
                    hovertemplate="<b>%{customdata}</b>  по уреда, фактурата липсва<extra></extra>")
    tops = {m: totals[m] + missing.get(m, 0.0) for m in months}
    for run in _runs(list(missing)):
        middle = run[len(run) // 2]
        fig.add_annotation(x=mm.label(middle, full=True), y=tops[middle], text="липсва<br>фактура", ax=0, ay=-34,
                           showarrow=True, arrowhead=0, arrowwidth=1, arrowcolor=t.muted, standoff=3,
                           font=dict(color=t.ink, size=13))
    known = [m for m in months if any(m in v for _, v, _ in series)]
    if told:  # невидими точки, само за подсказката
        fig.add_scatter(x=_names(months), y=[totals[m] if m in known else None for m in months], mode="markers",
                        marker=dict(size=1, opacity=0), showlegend=False, name="",
                        customdata=[told(m) if m in known else "" for m in months],
                        hovertemplate="%{customdata}<extra></extra>")
    if label and len(months) <= (12 if is_phone() else 14):
        for m in known:
            if m not in missing:
                fig.add_annotation(x=mm.label(m, full=True), y=max(totals[m], 0), text=f"<b>{label(totals[m])}</b>",
                                   showarrow=False, yshift=12, font=dict(color=t.ink, size=11 if is_phone() else 13))
    highest = y_max or max([*tops.values(), *(line[1].values() if line else [])], default=0) or 1
    fig.update_yaxes(range=[min(0, *totals.values()) * 1.2, highest * 1.18])
    return fig


def payments(t: Tokens, paid: dict[str, Payment], marks: dict[str, str], *, height: int = 300) -> go.Figure:
    """Телефонът по месеци: колко е по договор, колко е платено отгоре и кои месеци още не са въведени.

    marks: месец -> операторът, с когото започва нов договор.
    """
    months = mm.span(min(paid), max(paid))
    fig = _base(t, months, height, legend=True, suffix=f"{NBSP}€")
    known = {m: p for m, p in paid.items() if p.source in ("manual", "excel")}
    top = max(p.amount for p in paid.values()) or 1.0
    width = _bar_width(len(months))

    def bar(name: str, values: dict[str, float], marker: dict) -> None:
        if any(values.values()):
            fig.add_bar(name=name, x=_names(months), y=[values.get(m) or None for m in months], width=width,
                        marker=marker, hoverinfo="skip")

    base = {m: p.amount - p.extra for m, p in known.items()}
    bar("Платено", base, dict(color=t.fixed, line=_gap(t, months, [base.get(m) for m in months], top)))
    bar("Над договора", {m: p.extra for m, p in known.items()}, dict(color=t.ink))
    bar("Не е въведено", {m: p.amount for m, p in paid.items() if m not in known}, _hatched(t.fixed))

    def told(m: str) -> str:
        if m not in paid:
            return "няма данни"
        p = paid[m]
        what = {"manual": "платено", "excel": "от стария Excel"}.get(p.source, "по договор, още не е въведено")
        return f"<b>{eur(p.amount)}</b>  {what}" + (f"<br><b>{eur(p.extra)}</b>  над договора" if p.extra >= 0.01 else "")

    fig.add_scatter(x=_names(months), y=[paid[m].amount if m in paid else 0 for m in months], mode="markers",
                    marker=dict(size=1, opacity=0), showlegend=False, customdata=[told(m) for m in months],
                    hovertemplate="%{customdata}<extra></extra>")
    highest = max(paid, key=lambda m: (paid[m].amount, m))
    for m in {highest, max(paid)}:
        fig.add_annotation(x=mm.label(m, full=True), y=paid[m].amount, text=f"<b>{num(paid[m].amount)}</b>",
                           showarrow=False, yshift=12, font=dict(color=t.ink, size=14))
    for m, operator in marks.items():
        at = months.index(m) - 0.5
        left = at < len(months) * 0.7
        fig.add_vline(x=at, line=dict(color=t.axis, width=1))
        fig.add_annotation(x=at, y=1, yref="paper", text=operator, showarrow=False, yanchor="top", align="left",
                           xanchor="left" if left else "right", xshift=6 if left else -6, font=dict(color=t.muted, size=13))
    fig.update_yaxes(range=[0, top * 1.3])
    return fig


def lines(t: Tokens, months: list[str], series: list[tuple[str, dict[str, float], str]], unit: str, digits: int = 2, *,
          height: int = 300, steps: bool = False) -> go.Figure:
    """Цена по месеци. steps=True за тарифа, която се сменя наведнъж."""
    fig = _base(t, months, height, legend=len(series) > 1, narrow=True)
    everything = [v for _, values, _ in series for m, v in values.items() if m in months]
    for name, values, color in series:
        ys = [values.get(m) for m in months]
        known = [i for i, v in enumerate(ys) if v is not None]
        fig.add_scatter(
            name=name, x=_names(months), y=ys, mode="lines+markers", connectgaps=False, showlegend=len(series) > 1,
            line=dict(color=color, width=2, shape="hvh" if steps else "linear"),
            marker=dict(size=[9 if i in known[-1:] else 5 for i in range(len(months))], color=color,
                        line=dict(color=t.surface, width=[2 if i in known[-1:] else 0 for i in range(len(months))])),
            customdata=[f"{num(v, digits)}{NBSP}{unit}" if v is not None else "" for v in ys],
            hovertemplate="<b>%{customdata}</b>  " + name + "<extra></extra>")
        if known:
            last = known[-1]
            falling = len(known) > 1 and round(ys[known[-2]] - ys[last], digits) > 0  # под точката, ако линията идва отгоре
            fig.add_annotation(x=mm.label(months[last], full=True), y=ys[last], text=f"<b>{num(ys[last], digits)}</b>",
                               showarrow=False, xanchor="right", xshift=6, yshift=-18 if falling else 16,
                               font=dict(color=t.ink, size=14))
    if everything:
        lo, hi = min(everything), max(everything)
        pad = (hi - lo) * 0.25 or hi * 0.1 or 1
        fig.update_yaxes(range=[lo - pad * 1.4, hi + pad * 1.4], tickformat=f",.{digits}f", nticks=5)
    return fig


def years(t: Tokens, by_year: dict[str, dict[str, float]], *, marks: dict[str, str] | None = None,
          height: int = 300) -> go.Figure:
    """Януари-декември, по една линия за година. Текущата е акцентът, старите са фон.

    marks: месец от последната година -> какво започва тогава, за да не изглежда като поскъпване.
    """
    names = list(mm.MONTHS_FULL)
    fig = _base(t, [f"2000-{m:02d}" for m in range(1, 13)], height, legend=True, suffix=f"{NBSP}€")
    short = [n[:3] if not is_phone() or i % 3 == 0 else "" for i, n in enumerate(names)]
    fig.update_xaxes(categoryarray=names, ticktext=short, tickvals=[i + 0.01 for i in range(12)])
    styles = [(t.ink, 3, "solid"), (t.muted, 2, "solid"), (t.fixed, 2, "dash"), (t.fixed, 1.5, "dot")]
    for age, year in enumerate(sorted(by_year, reverse=True)[:len(styles)]):
        color, width, dash = styles[age]
        ys = [by_year[year].get(f"{m:02d}") for m in range(1, 13)]
        fig.add_scatter(name=year, x=names, y=ys, mode="lines+markers", connectgaps=False,
                        line=dict(color=color, width=width, dash=dash),
                        marker=dict(color=color, size=7 if age == 0 else 5),
                        customdata=[eur(v) if v is not None else "" for v in ys],
                        hovertemplate="<b>%{customdata}</b>  " + year + "<extra></extra>")
        last = max((i for i, v in enumerate(ys) if v is not None), default=None)
        if age == 0 and last is not None:
            fig.add_annotation(x=names[last], y=ys[last], text=f"<b>{num(ys[last], 0)}{NBSP}€</b>", showarrow=False,
                               yshift=16, font=dict(color=t.ink, size=14))
    for m, text in (marks or {}).items():
        at = int(m[5:]) - 1.5
        fig.add_vline(x=at, line=dict(color=t.axis, width=1))
        fig.add_annotation(x=at, y=1, yref="paper", text=text, showarrow=False, yanchor="top",
                           xanchor="left" if at < 6 else "right", xshift=6 if at < 6 else -6,
                           font=dict(color=t.muted, size=13))
    values = [v for months in by_year.values() for v in months.values()]
    fig.update_yaxes(range=[min(0.0, *values), max(values) * 1.15])
    fig.update_layout(legend_traceorder="normal")
    return fig
