"""Разчитане на фактурите."""
from datetime import date

import factory as f
import pytest

from bills.pdf import ANNUAL, CREDIT_NOTE, DEBIT_NOTE, INVOICE, ParseError, parse_text

D = date


def test_electricity_in_euro():
    b = parse_text(f.electrohold("0400000001", D(2026, 11, 4), D(2026, 12, 3), issued=D(2026, 12, 10), due=D(2026, 12, 29)))
    assert (b.provider, b.doc_type, b.number, b.currency) == ("electrohold", INVOICE, "0400000001", "EUR")
    assert (b.period_start, b.period_end, b.due_date) == (D(2026, 11, 4), D(2026, 12, 3), D(2026, 12, 29))
    assert b.consumption == 150 and b.details["day_kwh"] == 100 and b.details["night_kwh"] == 50
    assert b.total == pytest.approx(20.40)  # (100*0,10 + 50*0,05 + 150*0,03) * 1,2
    assert not b.warnings


def test_electricity_in_leva_with_price_change_inside_the_period():
    b = parse_text(f.electrohold("0400000002", D(2025, 6, 4), D(2025, 7, 2), issued=D(2025, 7, 9), due=D(2025, 7, 23),
                                 day=((157, 0.18), (12, 0.19)), night=((62, 0.08), (5, 0.09)), currency="лв."))
    assert b.currency == "BGN" and b.consumption == 236
    assert b.details["day_kwh"] == 169 and len(b.details["tariffs"]) == 4


def test_electricity_uses_the_address_of_the_flat_not_the_mailing_address():
    b = parse_text(f.electrohold("0400000003", D(2026, 11, 7), D(2026, 12, 7), issued=D(2026, 12, 15), due=D(2026, 12, 29),
                                 client="300000000002", address=f.NAMELESS))
    assert b.address == f.NAMELESS and "ЛЮЛИН" not in b.address


def test_water_cost_excludes_the_old_balance():
    b = parse_text(f.voda("0100000001", D(2025, 12, 16), D(2026, 1, 16), 8, issued=D(2026, 1, 28), due=D(2026, 2, 27),
                          old_balance=-8.67))
    assert b.total == pytest.approx(16.80)                  # 8 * 1,75 * 1,2
    assert b.details["to_pay"] == pytest.approx(8.13)
    assert b.account == "2000000001"                        # договорната сметка, не общият клиентски номер


def test_water_credit_note_is_negative():
    b = parse_text(f.voda("0100000002", D(2025, 11, 21), D(2025, 12, 15), -4.6, issued=D(2025, 12, 23),
                          due=D(2025, 12, 23), kind="КРЕДИТНО ИЗВЕСТИЕ", currency="лв"))
    assert b.doc_type == CREDIT_NOTE and b.total < 0 and b.consumption == -4.6 and b.currency == "BGN"


def test_heating_month():
    b = parse_text(f.toplo("1600000001", D(2026, 11, 1), D(2026, 11, 30), hot=0.2, building=0.1, heating=0.7, fee=3.9,
                           due=D(2027, 1, 14), degree_days=351.7, temp=-0.2))
    assert b.total == pytest.approx((100 + 3.9) * 1.2)
    assert b.consumption == pytest.approx(1.0) and b.account == "2000000009"
    assert b.details["report"] == "real" and b.details["degree_days"] == 351.7 and b.details["temp_c"] == -0.2


@pytest.mark.parametrize("period, start, end", [
    ("01.2026г.", D(2026, 1, 1), D(2026, 1, 31)),
    ("07.2025г. - 10.2025г.", D(2025, 7, 1), D(2025, 10, 31)),
])
def test_heating_correction_belongs_to_the_corrected_period(period, start, end):
    b = parse_text(f.toplo_note("1600000002", "1500000001", D(2025, 10, 31), period, hot=0.133, issued=D(2025, 11, 30)))
    assert (b.doc_type, b.period_start, b.period_end) == (DEBIT_NOTE, start, end)
    assert b.total == pytest.approx(15.96)


@pytest.mark.parametrize("rates", [(20, 20), (9, 20)])
def test_annual_reconciliation(rates):
    lines = [(D(2023, 5, 1), D(2023, 6, 30), 0.0, 0.2, 100.0, rates[0]),
             (D(2023, 7, 1), D(2024, 4, 30), 3.0, 1.0, 100.0, rates[1])]
    credited = [(f"{(m - 1) % 12 + 1:02d}.{2023 + (m > 12)}", f"17000000{m:02d}", 100.0) for m in range(5, 17)]
    b = parse_text(f.toplo_annual("1030000001", D(2023, 5, 1), D(2024, 4, 30), lines, credited, issued=D(2024, 6, 30)))
    assert b.doc_type == ANNUAL and len(b.details["credited"]) == 12 and b.details["credited_total"] == 1200
    assert [ln["gross"] for ln in b.details["lines"]] == pytest.approx([20 * (1 + rates[0] / 100), 480])
    assert b.total == pytest.approx(sum(ln["gross"] for ln in b.details["lines"]))


def test_inconsistent_invoice_gets_a_warning():
    text = f.electrohold("0400000004", D(2026, 1, 4), D(2026, 2, 3), issued=D(2026, 2, 10), due=D(2026, 2, 24))
    assert parse_text(text.replace("ДДС 20% 3,40", "ДДС 20% 9,99")).warnings


@pytest.mark.parametrize("text, message", [("", "текстов слой"), ("фактура от друг доставчик " * 20, "непознат")])
def test_unreadable_documents(text, message):
    with pytest.raises(ParseError, match=message):
        parse_text(text)
