"""
tests/test_formatters.py
Unit tests for formatting utilities.
Run with: pytest tests/ -v
"""

import pytest
from utils.formatters import format_money, parse_money, percent, format_date_short, set_currency
from datetime import date


# Use USD for all tests
set_currency("USD")


class TestFormatMoney:
    def test_basic(self):
        assert "1 500" in format_money(150000)

    def test_with_cents(self):
        assert "1 500.50" in format_money(150050)

    def test_zero(self):
        assert "0.00" in format_money(0)

    def test_negative(self):
        result = format_money(-50000)
        assert "-" in result
        assert "500" in result

    def test_usd_symbol(self):
        assert "$" in format_money(100)

    def test_show_sign_positive(self):
        assert "+" in format_money(100, show_sign=True)

    def test_show_sign_negative(self):
        assert "+" not in format_money(-100, show_sign=True)


class TestParseMoney:
    def test_integer(self):
        assert parse_money("1500") == 150000

    def test_decimal_dot(self):
        assert parse_money("1500.50") == 150050

    def test_decimal_comma(self):
        assert parse_money("1500,50") == 150050

    def test_with_spaces(self):
        assert parse_money("1 500") == 150000

    def test_invalid_raises(self):
        with pytest.raises(ValueError):
            parse_money("abc")

    def test_roundtrip(self):
        """Converting to string and back should not lose data."""
        original = 99999
        parsed = parse_money(str(original / 100))
        assert parsed == original

    @pytest.mark.parametrize("text, cents", [
        # thousands: groups of exactly three digits
        ("1,500",         150000),       # was saved as 1.50
        ("1.500",         150000),
        ("12,500",        1250000),
        ("1,500,000",     150000000),
        ("1.500.000",     150000000),
        ("1 500 000",     150000000),
        ("1\u00a0500,50", 150050),       # non-breaking space, as in copied text
        # thousands and cents: two different separators
        ("1,500.50",      150050),
        ("1.500,5",       150050),
        ("1.500.000,50",  150000050),
        ("-1,500 ₪",      -150000),
        # cents
        ("12,50",         1250),
        ("12.5",          1250),
        ("0,500",         50),           # thousands never start with a zero
        ("0.505",         51),           # half up, exact: float would be 50.4999…
        (".5",            50),
        ("5.",            500),          # while still typing
        ("45.5000",       4550),         # four decimals, as some banks export
    ])
    def test_separators(self, text, cents):
        assert parse_money(text) == cents

    @pytest.mark.parametrize("text", [
        "1,50,000",       # a group of two digits
        "1500,000",       # 1500 or 1 500 000? — ask again, don't guess
        "1,500.000",
        "1,500,00",
        "1.500.50,5",
        "1,,500",
        "1e3", "nan", "inf", ".", "-", "",
        "9" * 40,         # too long for Decimal's precision: an error, not a crash
    ])
    def test_unclear_amount_is_rejected(self, text):
        with pytest.raises(ValueError):
            parse_money(text)


class TestPercent:
    def test_half(self):
        assert percent(50, 100) == 50.0

    def test_zero_total(self):
        assert percent(100, 0) == 0.0

    def test_over_100(self):
        assert percent(150, 100) == 150.0


class TestFormatDateShort:
    def test_march(self):
        assert format_date_short(date(2025, 3, 19)) == "19 Mar"

    def test_january(self):
        assert format_date_short(date(2025, 1, 1)) == "1 Jan"
