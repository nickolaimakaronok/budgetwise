"""
utils/formatters.py
Formatting helpers for money, dates, and other display values.
"""

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from utils.currencies import CURRENCIES

# "ILS" → "₪" — built from the one list in utils/currencies.py
CURRENCY_SYMBOLS = {code: symbol for code, (symbol, _name) in CURRENCIES.items()}

_current_currency = "USD"


def set_currency(currency: str):
    global _current_currency
    _current_currency = currency


def format_money(amount_cents: int, show_sign: bool = False, currency: str | None = None) -> str:
    """
    Formats cents into a human-readable string — in the main currency,
    or in `currency` (the original amount of a purchase in another currency).
    format_money(150050)                 →  "1 500.50 $"
    format_money(-50000)                 →  "-500.00 $"
    format_money(2000, currency="EUR")   →  "20.00 €"
    """
    code = currency or _current_currency
    symbol = CURRENCY_SYMBOLS.get(code, code)
    amount = amount_cents / 100
    sign = "+" if show_sign and amount > 0 else ""
    formatted = f"{amount:,.2f}".replace(",", " ")
    return f"{sign}{formatted} {symbol}"

def format_money_short(amount_cents: int) -> str:
    """Short format for the dashboard: 1 500 $ (no decimals if amount is whole)."""
    symbol = CURRENCY_SYMBOLS.get(_current_currency, _current_currency)
    amount = amount_cents / 100
    if amount == int(amount):
        formatted = f"{int(amount):,}".replace(",", " ")
        return f"{formatted} {symbol}"
    return format_money(amount_cents)


# Cents: one or two digits. Four or more are fine if the rest are zeros ("45.5000",
# as some banks export); exactly three would look like thousands.
_CENTS = r"(?:\d{1,2}|\d{2}0{2,})"

# "1,500", "1.500.000", "1,500.50": groups of exactly three digits with the same
# separator, not starting with a zero; the cents come after the OTHER separator
_WITH_THOUSANDS = re.compile(
    rf"[+-]?[1-9]\d{{0,2}}(?P<sep>[.,])\d{{3}}(?:(?P=sep)\d{{3}})*(?:(?!(?P=sep))[.,]{_CENTS})?"
)
# "1500", "12,50", "5." (still typing), and "0,500" / ".5" — below one, any length
_PLAIN = re.compile(rf"[+-]?(?:\d+(?:[.,]{_CENTS}?)?|0*[.,]\d+)")


# A trillion. More is a typo or a card number, and at some point SQLite can't save it
MAX_CENTS = 10 ** 14


def parse_money(text: str) -> int:
    """
    Parses an amount — typed by the user or from a bank CSV — into cents.
    "1500.50"  → 150050
    "12,50"    → 1250
    "1,500"    → 150000      three digits after a separator are thousands
    "1.500,50" → 150050
    Raises ValueError if the amount is unclear ("1500,000", "1,50,000"):
    asking again is better than silently saving a wrong amount.
    Not for exchange rates — 3.950 is a normal rate, see currency_service.parse_rate.
    """
    cleaned = "".join(text.split())      # all spaces, non-breaking ones too
    # Strip currency symbols
    for sym in CURRENCY_SYMBOLS.values():
        cleaned = cleaned.replace(sym, "")

    grouped = _WITH_THOUSANDS.fullmatch(cleaned)
    if grouped:
        cleaned = cleaned.replace(grouped["sep"], "")
    elif not _PLAIN.fullmatch(cleaned):
        raise ValueError(f"Invalid amount format: '{text}'")

    try:
        cents = Decimal(cleaned.replace(",", ".")) * 100
        cents = int(cents.quantize(Decimal(1), rounding=ROUND_HALF_UP))
    except InvalidOperation:             # more digits than Decimal can keep exactly
        raise ValueError(f"Invalid amount format: '{text}'")
    if abs(cents) > MAX_CENTS:
        raise ValueError(f"The amount is too big: '{text}'")
    return cents


def format_date(d: date, fmt: str = "%d.%m.%Y") -> str:
    """date → "19.03.2025" """
    return d.strftime(fmt)


def format_date_short(d: date) -> str:
    """date → "19 Mar" """
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
              "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    return f"{d.day} {months[d.month - 1]}"


def parse_date(text: str) -> date:
    """Parses a date string in DD.MM.YYYY format."""
    return datetime.strptime(text.strip(), "%d.%m.%Y").date()


def month_name(month: int, year: int) -> str:
    """1, 2025 → "January 2025" """
    names = ["January", "February", "March", "April", "May", "June",
             "July", "August", "September", "October", "November", "December"]
    return f"{names[month - 1]} {year}"


def percent(part: int, total: int) -> float:
    """Returns percentage, safely handles division by zero."""
    if total == 0:
        return 0.0
    return round((part / total) * 100, 1)
