"""Колко струва още една единица по дадена фактура, в евро с ДДС и с всички такси, които се плащат на единица."""
from __future__ import annotations

from dataclasses import dataclass

from .store import to_eur

DAY, NIGHT = "day", "night"  # тарифите на тока; водата и парното имат по една цена


@dataclass(frozen=True)
class Part:
    """Част от фактурата със своя цена."""
    name: str            # day, night или празно
    qty: float
    amount: float        # € с ДДС
    price: float | None  # за единица; None: не се знае


def gross(doc: dict, net: float) -> float:
    """Нетна сума от фактурата -> евро с ДДС."""
    vat = round(doc["vat"] / doc["net"], 2) if doc["net"] else 0.2
    return to_eur(net * (1 + vat), doc["currency"])


def _tariffs(doc: dict) -> dict[str, list[tuple[float, float]]]:
    """тарифа -> [(kWh, нетна цена с пренос и достъп)]. При смяна на цената в периода редовете са по два."""
    network = (doc["details"]["network_net"] or 0.0) / doc["consumption"] if doc["consumption"] else 0.0
    out: dict[str, list[tuple[float, float]]] = {}
    for t in doc["details"]["tariffs"]:
        out.setdefault(NIGHT if t["tariff"].startswith("Нощ") else DAY, []).append((t["kwh"], t["rate"] + network))
    return out


def of(doc: dict) -> dict[str, float]:
    """част -> цена. Ако цената се е сменила в периода, важи тази, по която е платено повече."""
    details = doc["details"]
    if doc["provider"] == "electrohold" and doc["consumption"]:
        return {name: gross(doc, max(rows)[1]) for name, rows in _tariffs(doc).items()}
    if details.get("price_mwh"):  # без таксата за дялово разпределение: тя не зависи от количеството
        return {"": gross(doc, details["price_mwh"])}
    if details.get("prices"):
        return {"": gross(doc, sum(details["prices"].values()))}
    return {"": to_eur(doc["total"], doc["currency"]) / doc["consumption"]} if doc["consumption"] else {}


def parts(doc: dict) -> list[Part]:
    """Фактурата по части. Сборът им е точно сумата по нея."""
    prices, total = of(doc), to_eur(doc["total"], doc["currency"])
    if doc["provider"] == "electrohold" and doc["consumption"]:
        tariffs = _tariffs(doc)
        cost = {name: sum(kwh * rate for kwh, rate in rows) for name, rows in tariffs.items()}
        if whole := sum(cost.values()):
            return [Part(name, sum(kwh for kwh, _ in rows), total * cost[name] / whole, prices[name])
                    for name, rows in tariffs.items()]
    return [Part("", doc["consumption"] or 0.0, total, prices.get("") if doc["consumption"] else None)]
