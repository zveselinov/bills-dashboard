"""Месечната книга: един ред = колко е струвала една услуга в един апартамент за един месец.

Откъде идва сумата (source), от най-силно към най-слабо:
  pdf      фактура
  manual   сума, въведена на ръка за конкретния месец
  fixed    постоянен разход или данък, който е в сила за месеца
  excel    старите Excel файлове, само където няма нищо от горните
  assumed  постоянен разход преди началната му дата (ако е отбелязан така), или данък за невъведена година

Сумата е за потреблението през месеца, а не за датата на фактурата. Прогнозните фактури се изравняват по следващия
реален отчет: парното от годишната изравнителна, водата от фактурата с реалните показания, виж water.settled().
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from functools import cached_property

import pandas as pd

from . import contracts, periods, prices, water
from . import months as mm
from .config import COMMON, METERED, PROVIDERS, SERVICES
from .pdf import ANNUAL, INVOICE
from .store import to_eur

# part: дневна или нощна при тока, иначе празно; количеството и цената са за нея
COLUMNS = ["month", "property", "service", "part", "amount", "qty", "price", "source", "doc_id"]
ACTIVE_MONTHS = 3   # услуга без фактура по-дълго от това се смята за спряна, а не за закъсняла
NEGLIGIBLE = 0.1    # липсваща сметка под 10% от месеца не го прави непълен
TYPICAL_MONTHS = 6  # от колко последни месеца се смята обичайната сума на една сметка

Pair = tuple[str, str]  # (апартамент, услуга)
Sums = dict[tuple[str | None, str], float]  # (апартамент или None за всички, месец) -> €


@dataclass
class Ledger:
    rows: pd.DataFrame
    months: list[str] = field(default_factory=list)
    covered: dict[Pair, set[str]] = field(default_factory=dict)   # месеци с фактура за всяка услуга
    missing: dict[str, list[Pair]] = field(default_factory=dict)  # месец -> фактури, които липсват
    starts: dict[str, str] = field(default_factory=dict)          # апартамент -> първи месец с данни
    typical: dict[Pair, float] = field(default_factory=dict)      # обичайна месечна сума на всяка сметка
    services: frozenset[str] = frozenset(SERVICES)                # видовете разходи в нея, виж only()
    unassigned: list[dict] = field(default_factory=list)          # документи без избран апартамент
    replaced: list[dict] = field(default_factory=list)            # ръчни суми, за които вече има фактура

    def only(self, services: Collection[str]) -> Ledger:
        """Същата книга, но само с избраните видове разходи."""
        return replace(
            self, services=frozenset(services), rows=self.rows[self.rows["service"].isin(services)],
            covered={pair: ms for pair, ms in self.covered.items() if pair[1] in services},
            missing={m: left for m, pairs in self.missing.items() if (left := [p for p in pairs if p[1] in services])})

    def select(self, prop: str | None = None, months: list[str] | None = None) -> pd.DataFrame:
        df = self.rows
        if prop:
            df = df[df["property"] == prop]
        if months is not None:
            df = df[df["month"].isin(months)]
        return df

    def missing_in(self, month: str, prop: str | None = None) -> list[Pair]:
        return [p for p in self.missing.get(month, []) if prop in (None, p[0])]

    def gaps(self, prop: str | None = None, months: list[str] | None = None) -> dict[Pair, list[str]]:
        """Услуга -> месеците, за които фактурата липсва."""
        out: dict[Pair, list[str]] = defaultdict(list)
        for month in self.months if months is None else months:
            for pair in self.missing_in(month, prop):
                out[pair].append(month)
        return dict(out)

    def is_complete(self, month: str, prop: str | None = None) -> bool:
        """Дошли са всички сметки, които имат значение за сумата.

        Водата понякога идва веднъж на 2-3 месеца. Два липсващи евро не бива да скриват целия месец. Мери се спрямо
        редовните разходи: до ремонт за хиляди и липсващото парно изглежда дребно.
        """
        missing = self.missing_in(month, prop)
        absent = sum(abs(self.typical.get(pair, 0.0)) for pair in missing)
        return not missing or absent <= NEGLIGIBLE * (self._sums[1].get((prop, month), 0.0) + absent)

    def comparable(self, month: str, other: str, prop: str | None = None) -> bool:
        """Двата месеца са пълни и имат едни и същи сметки. Иначе разликата е от нова сметка, не от поскъпване."""
        def bills(m: str) -> set[Pair]:
            return {pair for pair, ms in self.covered.items() if m in ms and prop in (None, pair[0])}
        return bills(month) == bills(other) and self.is_complete(month, prop) and self.is_complete(other, prop)

    def last_complete(self, prop: str | None = None, months: list[str] | None = None) -> str | None:
        known = self.known(prop)
        for month in reversed(self.months if months is None else months):
            if month in known and self.is_complete(month, prop):
                return month
        return None

    def last_year(self, prop: str | None = None) -> list[str]:
        """Последните 12 месеца, за които са дошли сметките.

        Започнатият месец не е сред тях: с първата фактура за него сборът би паднал, вместо да се вдигне.
        """
        last = self.last_complete(prop) or self.months[-1]
        return mm.span(mm.add(last, -11), last)

    def full_since(self, months: list[str], prop: str | None = None) -> str:
        """От кой месец нататък сумите са сравними: апартаментът вече е в данните, с всичките си сметки."""
        late = [start for start in self.late_services(months, prop).values() if start <= months[-1]]
        return max([months[0], *late, *([self.starts[prop]] if prop in self.starts else [])])

    def late_services(self, months: list[str], prop: str | None = None) -> dict[Pair, str]:
        """Услуги, чиито фактури започват по-късно от данните за самия апартамент.

        По-ранните месеци не са евтини, а непълни: общата им сума не бива да влиза в средното.
        """
        return {pair: min(ms) for pair, ms in self.covered.items()
                if ms and prop in (None, pair[0]) and min(ms) > max(self.starts[pair[0]], months[0])
                and self.starts[pair[0]] <= months[-1]}

    def known(self, prop: str | None = None) -> set[str]:
        """Месеците, за които има поне една сума."""
        return {m for p, m in self._sums[0] if p == prop}

    def total(self, month: str, prop: str | None = None) -> float:
        return self._sums[0].get((prop, month), 0.0)

    def bills(self, month: str, prop: str | None = None) -> dict[Pair, float]:
        """Колко е всяка сметка за месеца."""
        return {pair: amount for pair, amount in self._by_bill.get(month, {}).items() if prop in (None, pair[0])}

    def by_service(self, month: str, prop: str | None = None) -> dict[str, float]:
        """услуга -> € за месеца, по реда на SERVICES."""
        out: dict[str, float] = {}
        for (_, service), amount in self.bills(month, prop).items():
            out[service] = out.get(service, 0.0) + amount
        return {s: out[s] for s in SERVICES if s in out}

    # Търсенето в таблицата отнема по половин милисекунда, а една страница пита десетки пъти. Затова сборовете се правят
    # веднъж и остават в самата книга

    @cached_property
    def assumed(self) -> set[tuple[str, str, str]]:
        """(апартамент, услуга, месец) на приетите суми: не са въведени за месеца."""
        rows = self.rows[self.rows["source"] == "assumed"]
        return set(zip(rows["property"], rows["service"], rows["month"]))

    @cached_property
    def _by_bill(self) -> dict[str, dict[Pair, float]]:
        out: dict[str, dict[Pair, float]] = defaultdict(lambda: defaultdict(float))
        for prop, month, service, amount in zip(*(self.rows[c] for c in ("property", "month", "service", "amount"))):
            out[month][prop, service] += amount
        return out

    @cached_property
    def _sums(self) -> tuple[Sums, Sums]:
        """Всичко и само редовното, без еднократните. Едно минаване вместо отделно търсене за всеки месец."""
        whole, regular = defaultdict(float), defaultdict(float)
        for prop, month, service, source, amount in zip(
                *(self.rows[c] for c in ("property", "month", "service", "source", "amount"))):
            for out in (whole,) if (service, source) == ("other", "manual") else (whole, regular):
                out[prop, month] += amount
                out[None, month] += amount
        return dict(whole), dict(regular)


def build(docs: list[dict], recurring: list[dict] = (), overrides: dict | None = None,
          taxes: list[dict] = (), expenses: list[dict] = (), excel: pd.DataFrame | None = None,
          today: date | None = None, agreements: Sequence[dict] = ()) -> Ledger:
    now = mm.of(today or date.today())
    expenses = [e for e in expenses if e["month"] <= now]  # за бъдещ месец: брои се, когато той дойде
    rows, covered = _metered(docs)
    excel_rows = [] if excel is None or excel.empty else excel.to_dict("records")

    metered = {r["month"] for r in rows} | {r["month"] for r in excel_rows if r["service"] in METERED}
    fixed_from = [*(r["valid_from"] for r in recurring), *(month for *_, month in overrides or {})]
    one_off = {e["month"] for e in expenses}
    last = max({max(metered, default=now)} | one_off)
    first = min(metered | one_off | {r["month"] for r in excel_rows}, default=min([last, *fixed_from]))
    horizon = mm.span(first, last)

    starts = {}
    for r in rows + [x for x in (*excel_rows, *expenses) if x["service"] in METERED]:
        starts[r["property"]] = min(starts.get(r["property"], r["month"]), r["month"])
    starts[COMMON] = first
    for r in sorted(recurring, key=lambda r: r["valid_from"]):  # апартамент без фактури: от първия му разход
        starts.setdefault(r["property"], r["valid_from"])
    for item in taxes:  # апартамент само с данък: по-старите години не се приемат по първата въведена
        if item["amounts"]:
            starts.setdefault(item["property"], f"{min(int(now[:4]), *item['amounts'])}-01")

    rows += _recurring(recurring, overrides or {}, horizon, starts, agreements)
    rows += _taxes(taxes, horizon, starts)
    # Ръчно въведена сметка за ток, вода или парно запушва липсващата фактура, докато самата фактура не дойде
    replaced = [e for e in expenses if e["month"] in covered.get((e["property"], e["service"]), ())]
    counted = [e for e in expenses if e not in replaced]
    rows += [{"month": e["month"], "property": e["property"], "service": e["service"], "amount": e["amount"],
              "source": "manual"} for e in counted]
    for e in counted:
        if e["service"] in METERED:
            covered.setdefault((e["property"], e["service"]), set()).add(e["month"])
    rows = _fill_from_excel(rows, excel_rows, covered)

    df = pd.DataFrame(rows, columns=COLUMNS)
    df["amount"] = df["amount"].astype(float)
    df["part"] = df["part"].astype(object).where(df["part"].notna(), "")
    df["qty"], df["price"] = pd.to_numeric(df["qty"]), pd.to_numeric(df["price"])
    df = df[df["month"].between(first, last)]
    monthly = df[df["service"].isin(METERED)].groupby(["property", "service", "month"])["amount"].sum()
    typical = {pair: float(g.tail(TYPICAL_MONTHS).mean()) for pair, g in monthly.groupby(level=[0, 1])}
    return Ledger(
        rows=df.sort_values(["month", "property", "service"]).reset_index(drop=True),
        months=horizon, covered=covered, missing=_missing(covered, horizon), starts=starts,
        typical=typical, unassigned=[d for d in docs if not d["property"]], replaced=replaced,
    )


def _covered(docs: list[dict]) -> set[str]:
    """Месеците, за които има фактура: всички от първата до последната без дупките между тях."""
    own = set().union(*map(periods.invoiced, docs))
    empty = {m for *_, between in periods.holes(docs) for m in between}
    return set(mm.span(min(own), max(own))) - (empty - own)


def _metered(docs: list[dict]) -> tuple[list[dict], dict[Pair, set[str]]]:
    rows: list[dict] = []
    invoices: dict[Pair, list[dict]] = defaultdict(list)

    # Изравнителната сторнира прогнозните фактури. От тях остава само таксата за дялово
    # разпределение, а енергията идва от изравнителната. Иначе годината се брои два пъти.
    reversed_by_annual = {c["number"]: c["amount"] for d in docs if d["doc_type"] == ANNUAL
                          for c in d["details"]["credited"]}
    by_number = {d["number"]: d for d in docs if d["provider"] == "toplofikacia"}
    settled = {}
    for prop in {d["property"] for d in docs if d["property"]}:
        settled |= water.settled(d for d in docs if (d["provider"], d["property"]) == ("sofiyska_voda", prop))

    for d in docs:
        if not d["property"]:
            continue
        pair = (d["property"], PROVIDERS[d["provider"]][0])
        if pair[1] != "heating" or d["doc_type"] in (INVOICE, ANNUAL):  # известие за парно без самата фактура не стига
            invoices[pair].append(d)

        if d["doc_type"] == ANNUAL:
            for part in annual_by_month(d, by_number):
                amount = to_eur(part.amount, d["currency"])
                rows.append(_pdf_row(d["id"], pair, part.month,
                                     prices.Part("", part.mwh, amount, amount / part.mwh if part.mwh else None)))
            continue

        parts = prices.parts(d)
        if (reversed_amount := reversed_by_annual.get(d["number"])) is not None:
            parts = [prices.Part("", 0.0, to_eur(d["total"] - reversed_amount, d["currency"]), None)]
        for month in d["months"]:
            share = periods.share(d, month)
            rows += [_pdf_row(d["id"], pair, month, part, share) for part in parts]
            if fair := settled.get(d["id"]):  # разликата до изравнената сума идва от документа с реалния отчет
                change = prices.Part("", fair.m3 - parts[0].qty, fair.amount - parts[0].amount, prices.of(d).get(""))
                rows.append(_pdf_row(fair.closing["id"], pair, month, change, share))
    return rows, {pair: _covered(mine) for pair, mine in invoices.items()}


def _pdf_row(doc_id: int, pair: Pair, month: str, part: prices.Part, share: float = 1.0) -> dict:
    return {"month": month, "property": pair[0], "service": pair[1], "part": part.name, "amount": part.amount * share,
            "qty": part.qty * share, "price": part.price, "source": "pdf", "doc_id": doc_id}


@dataclass
class AnnualPart:
    month: str
    amount: float
    mwh: float
    hot_water_mwh: float | None  # None: липсват прогнозни фактури и делът не може да се отдели


def annual_by_month(doc: dict, by_number: dict[str, dict]) -> list[AnnualPart]:
    """Реалната годишна сума, върната по месеците с формата на прогнозните фактури.

    Изравнителната има отделен ред за всеки ценови период и дава реалната енергия за отопление и за
    топла вода. Разпределяме ги поотделно, за да не се появи отопление през юли. Ако за периода липсва
    някоя прогнозна фактура, остава само нейната сума от таблицата и тя служи за тежест.
    """
    out = []
    for line in doc["details"]["lines"]:
        chunk = [c for c in doc["details"]["credited"] if line["from"][:7] <= c["month"] <= line["to"][:7]]
        forecasts = [by_number.get(c["number"], {}).get("details", {}) for c in chunk]
        hot = [f.get("hot_water_mwh") for f in forecasts]
        heating = [f.get("heating_mwh") for f in forecasts]
        known = (None not in hot and None not in heating
                 and (sum(hot) > 0 or not line["hot_water_mwh"]) and (sum(heating) > 0 or not line["heating_mwh"]))
        weight = sum(c["amount"] for c in chunk)
        for i, c in enumerate(chunk):
            if known:
                w = line["hot_water_mwh"] * hot[i] / (sum(hot) or 1)
                mwh = w + line["heating_mwh"] * heating[i] / (sum(heating) or 1)
                amount = line["gross"] * mwh / line["mwh"] if line["mwh"] else line["gross"] / len(chunk)
            else:
                share = c["amount"] / weight if weight else 1 / len(chunk)
                w, mwh, amount = None, line["mwh"] * share, line["gross"] * share
            out.append(AnnualPart(c["month"], amount, mwh, w))
    return out


def tariff_for(rows: list[dict], month: str) -> tuple[dict, bool]:
    """Тарифата в сила за месеца. True, ако месецът е преди първата начална дата."""
    rows = sorted(rows, key=lambda r: r["valid_from"])
    valid = [r for r in rows if r["valid_from"] <= month]
    return (valid[-1], False) if valid else (rows[0], True)


def monthly_amount(tariff: dict) -> float:
    return tariff["amount"] / 12 if tariff["per"] == "year" else tariff["amount"]


def group_recurring(recurring: list[dict]) -> dict[Pair, list[dict]]:
    groups: dict[Pair, list[dict]] = defaultdict(list)
    for r in recurring:
        groups[(r["property"], r["service"])].append(r)
    return dict(groups)


def _recurring(recurring: list[dict], overrides: dict, horizon: list[str], starts: dict[str, str],
               agreements: Sequence[dict]) -> list[dict]:
    rows = []
    groups = group_recurring(recurring)
    for service, prop, _ in overrides:  # платено, без да има въведена цена
        groups.setdefault((prop, service), [])
    for (prop, service), tariffs in groups.items():
        since = first = min((t["valid_from"] for t in tariffs), default=None)
        if tariffs and next(t for t in tariffs if t["valid_from"] == first).get("backfill", True):
            # Апартаментът си има начало. Телефонът няма, затова за него е годината на първия договор
            since = min(first, max(starts[prop], contracts.first_year(agreements, service, prop)) if prop == COMMON
                        else contracts.service_start(agreements, service, prop, starts[prop]))
        for month in horizon:
            if (service, prop, month) in overrides:
                amount, source = overrides[(service, prop, month)], "manual"
            elif since and month >= since:
                tariff, assumed = tariff_for(tariffs, month)
                amount, source = monthly_amount(tariff), "assumed" if assumed else "fixed"
            else:
                continue
            if amount:  # цена 0 спира разхода
                rows.append({"month": month, "property": prop, "service": service, "amount": amount,
                             "source": source})
    return rows


def tax_year(item: dict, year: int, since: str | None = None) -> int | None:
    """По сумата за коя година се смята данъкът: за същата, ако е въведена, иначе за последната преди нея.

    since: първият месец на апартамента. За години преди първата въведена се приема нейната сума, както при другите
    постоянни разходи, иначе старите месеци изглеждат по-евтини. Апартамент, който още го е нямало, няма и данък.
    """
    if earlier := [y for y in item["amounts"] if y <= year]:
        return max(earlier)
    return min(item["amounts"], default=None) if since is not None and since <= f"{year}-12" else None


def tax_amount(item: dict, year: int, since: str | None = None) -> tuple[float | None, bool]:
    """Данъкът за годината. True, ако не е въведен и е приета сумата от друга година, виж tax_year()."""
    source = tax_year(item, year, since)
    return (None, False) if source is None else (item["amounts"][source], source != year)


def tax_years(items: list[dict], this_year: int) -> list[int]:
    """Годините за въвеждане: от първата въведена до тази. Щом някоя се попълни, идва и следващата.

    Попълнена е, когато всеки обект има сума за нея. Обект с 0 е без данък и нататък не се чака.
    """
    def filled(item: dict, year: int) -> bool:
        amount, assumed = tax_amount(item, year)
        return amount == 0 or (amount is not None and not assumed)

    entered = {y for item in items for y in item["amounts"]}
    full = [y for y in entered if all(filled(item, y) for item in items)]
    return list(range(min([this_year, *entered]), max([this_year, *entered, *(y + 1 for y in full)]) + 1))


def _taxes(items: list[dict], horizon: list[str], starts: dict[str, str]) -> list[dict]:
    """Годишната сума на 12: данъкът е за цялата година, дори сметките за апартамента да започват по-късно."""
    rows = []
    for month in horizon:
        for item in items:
            amount, assumed = tax_amount(item, int(month[:4]), starts.get(item["property"], ""))
            if amount:
                rows.append({"month": month, "property": item["property"], "service": "tax", "amount": amount / 12,
                             "source": "assumed" if assumed else "fixed"})
    return rows


def _fill_from_excel(rows: list[dict], excel_rows: list[dict], covered: dict[Pair, set[str]]) -> list[dict]:
    if not excel_rows:
        return rows
    by_pdf = {pair: set(ms) for pair, ms in covered.items()}
    strong = {(r["property"], r["service"], r["month"]) for r in rows if r["source"] != "assumed"}
    strong_tax_years = {r["month"][:4] for r in rows if r["service"] == "tax" and r["source"] != "assumed"}

    used = []
    for r in excel_rows:
        pair = (r["property"], r["service"])
        if r["service"] == "tax":
            if r["month"][:4] in strong_tax_years:  # в Excel данъците са обща сума, не по апартамент
                continue
        elif (*pair, r["month"]) in strong or r["month"] in by_pdf.get(pair, ()):
            continue
        used.append({**r, "source": "excel", "price": r["amount"] / r["qty"] if r.get("qty") else None})
        if r["service"] in METERED:
            covered.setdefault(pair, set()).add(r["month"])

    replaced = {(r["property"], r["service"], r["month"]) for r in used}
    tax_years = {r["month"][:4] for r in used if r["service"] == "tax"}
    kept = [r for r in rows if not (r["source"] == "assumed" and (
        (r["property"], r["service"], r["month"]) in replaced
        or (r["service"] == "tax" and r["month"][:4] in tax_years)))]
    return kept + used


def _missing(covered: dict[Pair, set[str]], horizon: list[str]) -> dict[str, list[Pair]]:
    """Месец -> партидите без фактура за него.

    Еднократен разход може да добави и месец, за който още няма нито една фактура: и там липсват всички.
    """
    out: dict[str, list[Pair]] = defaultdict(list)
    if not covered:
        return {}
    newest = max(max(ms) for ms in covered.values() if ms)
    for pair, ms in covered.items():
        if not ms:
            continue
        first, last = min(ms), max(ms)
        expected_until = horizon[-1] if last >= mm.add(newest, -ACTIVE_MONTHS) else last
        for month in horizon:
            if first <= month <= expected_until and month not in ms:
                out[month].append(pair)
    return dict(out)
