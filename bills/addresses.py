"""Адресите от фактурите: едно и също жилище ли са и как да се казва новото."""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

# Думи, които има във всеки адрес и не говорят за кое жилище става дума
NOISE = {"СОФИЯ", "ГРАД", "УЛИЦА", "БУЛЕВАРД", "АПАРТАМЕНТ", "ВХОД", "ЕТАЖ", "БЛОК", "КВАРТАЛ", "ЖИЛИЩЕ", "ГАРАЖ"}
LOOKALIKES = str.maketrans("АВЕКМНОРСТХ", "ABEKMHOPCTX")  # „вх. А“ на кирилица и на латиница е един и същ вход

NUMBER = r"[.:\s]*№?\s*(\d+)"
FLAT = re.compile(rf"\bАП(?:АРТАМЕНТ)?{NUMBER}")
BLOCK = re.compile(rf"\bБЛ(?:ОК)?{NUMBER}")
STREET = re.compile(r"\b(?:УЛ(?:ИЦА)?|БУЛ(?:ЕВАРД)?)\b\.?\s*(.+?)(?=,|\s(?:БЛ|ВХ|ЕТ|АП)\b|$)")
ENTRANCE = re.compile(r"\bВХ(?:ОД)?[.:\s]+([А-ЯA-Z]|\d+)\b")
DISTRICT = re.compile(r"\b(?:Ж\.?\s?К\.?|КВ\.?)\s*([А-Я][А-Я \-]*[А-Я])(?=\s*(?:\d|,|$|\b(?:УЛ|БУЛ|БЛ|ВХ|ЕТ|АП)\b))", re.I)


@dataclass(frozen=True)
class Place:
    words: frozenset[str]  # кварталът и улицата
    building: str          # номерът на блока, а когато няма блок: на улицата
    entrance: str
    flat: str


def words(text: str) -> frozenset[str]:
    return frozenset(w for w in re.findall(r"[А-ЯA-Z]{4,}", text.upper()) if w not in NOISE)


def read(address: str) -> Place:
    """Всеки доставчик го пише по своему: „бл. 5, вх. А, ап. 9“, „Бл:5А Ет:3 Ап:9“, „БЛ 5-А ВХ. 1 Апартамент 9“."""
    text = address.upper()

    def first(pattern: re.Pattern) -> str:
        return match[1] if (match := pattern.search(text)) else ""

    number = re.findall(r"\d+", first(STREET))  # „ул. 20-ти април 5“: номерът е последното число
    return Place(words(text), first(BLOCK) or (number[-1] if number else ""), first(ENTRANCE).translate(LOOKALIKES),
                 first(FLAT))


def same(a: Place, b: Place) -> bool | None:
    """Едно и също жилище ли са. None: от написаното не личи."""
    pairs = [(a.flat, b.flat), (a.building, b.building)]
    if a.entrance.isdigit() == b.entrance.isdigit():  # „вх. А“ при единия доставчик е „вх. 1“ при другия
        pairs.append((a.entrance, b.entrance))
    if any(x and y and x != y for x, y in pairs):
        return False
    known = all(x and y for x, y in pairs[:2])
    return True if known and a.words & b.words else None


def guess(address: str, known: Mapping[str, Iterable[str]], names: Mapping[str, str]) -> str | None:
    """За кой апартамент е фактурата. None: не се знае и трябва да се попита.

    known: апартамент -> адресите, за които вече е избран. names: апартамент -> име.
    Същият квартал не стига: втори апартамент в него е друг апартамент, и ако мине за първия, никой не би разбрал.
    """
    place = read(address)
    seen = {p: [read(a) for a in known.get(p, ())] for p in names}
    verdicts = {p: {same(place, other) for other in places} for p, places in seen.items()}
    maybe = [p for p, v in verdicts.items() if False not in v]  # и един различен номер стига, за да е друго жилище
    if sure := [p for p in maybe if True in verdicts[p]]:
        return sure[0] if len(sure) == 1 else None
    if named := [p for p in maybe if words(names[p]) and words(names[p]) <= place.words]:
        return named[0] if len(named) == 1 else None
    # Кварталът не пише във всяка фактура. Тогава стига улицата, стига номерата да не са различни
    alike = sorted(((max((len(place.words & x.words) for x in seen[p]), default=0), p) for p in maybe), reverse=True)
    if alike and alike[0][0] >= 2 and (len(alike) == 1 or alike[0][0] > alike[1][0]):
        return alike[0][1]
    return None


def together[K](items: Iterable[tuple[K, str]]) -> list[list[K]]:
    """[(партида, адрес)] -> партидите на всяко жилище: за тока и водата на новия апартамент се пита веднъж."""
    groups: list[tuple[list[K], list[Place]]] = []
    for key, address in items:
        place = read(address)
        home = next((g for g in groups if {True} <= {same(place, other) for other in g[1]} <= {True, None}), None)
        if home is None:
            groups.append(home := ([], []))
        home[0].append(key)
        home[1].append(place)
    return [keys for keys, _ in groups]


def _sentence(text: str) -> str:
    """„СТУДЕНТСКИ ГРАД“ -> „Студентски град“. Смесеното „Овча купел“ остава, както е написано."""
    clean = " ".join(text.split())
    return clean.capitalize() if clean.isupper() else clean


def suggest(address: str, taken: Iterable[str]) -> str:
    """Предложение за име: кварталът, извън София градът, а втори там е и с номера на блока. Празно: не се знае."""
    fields = [re.sub(r"^(?:ГР|С)\.\s*", "", f.strip(), flags=re.I) for f in address.split(",")]
    match = DISTRICT.search(address)
    # При водата и парното след пощенския код е само кварталът, а при тока адресът започва с града
    plain = (f for f in (*fields[1:2], fields[0]) if words(f) and not re.search(r"\d|\.", f))
    place = match[1] if match else next(plain, "")
    if not words(place):
        return ""
    name, used = _sentence(place), {t.casefold() for t in taken}
    if name.casefold() not in used:
        return name
    building = read(address).building
    options = ([f"{name}, бл. {building}"] if building else []) + [f"{name} {n}" for n in range(2, 99)]
    return next(o for o in options if o.casefold() not in used)
