"""Същият адрес, написан от трима доставчици, и нов адрес, който не бива да мине за познат."""
import pytest

from bills import addresses
from bills.addresses import Place, guess, read, same

POWER = "СОФИЯ, ж.к. ЛЮЛИН 1, бл. 20, вх. В, ап. 9"
WATER = "1000,ЛЮЛИН,СОФИЯ,ж.к. Люлин 1 Бл:20В Ет:3 Ап:9"
HEAT = "ГР. София 1000, ЛЮЛИН, БЛ 20-В ВХ. 1 Апартамент 9"
STREET_POWER = "СОФИЯ, ул. ПРИМЕРНА ГОРСКА 12, ет. 2, ап. 4"  # на тока не пише кварталът
STREET_WATER = "1000,ОВЧА КУПЕЛ,СОФИЯ,кв. Овча купел Ул.Примерна Горска 12 Ет:2 Ап:4"
NAMES = {"lyulin": "Люлин", "ovcha_kupel": "Овча купел"}
KNOWN = {"lyulin": [POWER, WATER, HEAT], "ovcha_kupel": [STREET_POWER, STREET_WATER]}


@pytest.mark.parametrize("address, place", [
    (POWER, Place(frozenset({"ЛЮЛИН"}), "20", "B", "9")), (WATER, Place(frozenset({"ЛЮЛИН"}), "20", "", "9")),
    (HEAT, Place(frozenset({"ЛЮЛИН"}), "20", "1", "9")),
    (STREET_POWER, Place(frozenset({"ПРИМЕРНА", "ГОРСКА"}), "12", "", "4")),
    ("ул. 20-ти април №7А, ап. 3", Place(frozenset({"АПРИЛ"}), "7", "", "3")), ("", Place(frozenset(), "", "", ""))])
def test_every_provider_writes_it_its_own_way(address, place):
    assert read(address) == place


@pytest.mark.parametrize("prop", KNOWN)
def test_each_address_is_recognised_by_the_others(prop):
    for address in KNOWN[prop]:
        others = {p: [a for a in known if a != address] for p, known in KNOWN.items()}
        assert guess(address, others, NAMES) == prop


@pytest.mark.parametrize("address", [
    "СОФИЯ, ж.к. МЛАДОСТ 1, бл. 20, вх. В, ап. 9",       # същите номера, друг квартал
    "1000,ЛЮЛИН,СОФИЯ,ж.к. Люлин 5 Бл:500 Ет:3 Ап:9",    # втори апартамент в същия квартал, пак № 9
    "1000,ЛЮЛИН,СОФИЯ,ж.к. Люлин 1 Бл:20В Ет:5 Ап:18",   # втори апартамент в същия блок
    "СОФИЯ, ж.к. ЛЮЛИН 1, бл. 20, вх. А, ап. 9",         # същият номер в другия вход
    "СОФИЯ, ул. ПРИМЕРНА ГОРСКА 12, ет. 5, ап. 17", "СОФИЯ, ул. ДРУГА 12, ап. 4", "БАНСКО, ул. ПРИМЕРНА 3, ап. 1"])
def test_another_home_is_asked_about(address):
    """Ако мине за познат, сметките на два апартамента се смесват, без никой да разбере."""
    assert guess(address, KNOWN, NAMES) is None


def test_first_invoice_is_recognised_by_the_district():
    assert [guess(a, {}, NAMES) for a in (POWER, WATER, HEAT, STREET_WATER, STREET_POWER)] == [
        "lyulin", "lyulin", "lyulin", "ovcha_kupel", None]
    assert guess(STREET_POWER, {"ovcha_kupel": [STREET_WATER]}, NAMES) == "ovcha_kupel"
    # Без номера двете не могат да се различат, тогава стига улицата
    assert guess("СОФИЯ, ул. ПРИМЕРНА ГОРСКА", KNOWN, NAMES) == "ovcha_kupel"


@pytest.mark.parametrize("names", [{"p1": "А"}, {"p1": "Ап"}, {"p1": "София"}, {"p1": "Люлин", "p2": "Люлин 5"}])
def test_name_must_say_which_home_it_is(names):
    """„А“ го има във всеки адрес, а две имена от същия квартал не казват за кой от тях е."""
    assert guess("СОФИЯ, ж.к. ЛЮЛИН 5, бл. 500, ап. 10", {}, names) is None


def test_unclear_match_is_asked_about():
    twice = {"p1": [POWER], "p2": [WATER]}  # един и същ адрес, записан за два апартамента
    assert guess(HEAT, twice, {"p1": "Единият", "p2": "Другият"}) is None


def test_one_question_for_all_the_bills_of_a_home():
    new = {"ток": "СОФИЯ, ж.к. МЛАДОСТ 1, бл. 100, вх. А, ап. 12", "друг": "СОФИЯ, ж.к. МЛАДОСТ 1, бл. 100, ап. 13",
           "вода": "1000,МЛАДОСТ,СОФИЯ,ж.к. Младост 1 Бл:100 Ет:3 Ап:12",
           "парно": "ГР. София 1000, МЛАДОСТ, БЛ 100 ВХ. 1 Апартамент 12"}
    assert addresses.together(new.items()) == [["ток", "вода", "парно"], ["друг"]]
    assert same(read(new["ток"]), read(new["парно"])) is True and same(read(new["ток"]), read(new["друг"])) is False


@pytest.mark.parametrize("address, name", [
    ("СОФИЯ, ж.к. МЛАДОСТ 1, бл. 100, вх. А, ап. 12", "Младост"), ("ГР. София 1000, ИЗТОК, БЛ 7 Апартамент 2", "Изток"),
    ("1000,КРАСНО СЕЛО,СОФИЯ,ж.к. Красно село Бл:1 Ап:2", "Красно село"),
    ("СОФИЯ, ж.к. ЛЮЛИН 5, бл. 500, вх. А, ап. 10", "Люлин, бл. 500"), ("ГР. София 1000, ЛЮЛИН, Апартамент 9", "Люлин 2"),
    ("БАНСКО, ул. ПРИМЕРНА 3, ап. 1", "Банско"), ("гр. Варна, ул. Примерна 3", "Варна"), (STREET_POWER, ""), ("", "")])
def test_name_is_suggested_from_the_address(address, name):
    assert addresses.suggest(address, NAMES.values()) == name
