"""
services/period_service.py
What "a month" is for the budget, the analytics, the PDF report and the
notifications: it starts on the day picked in Settings (user.month_start, 1–28).

A month is named after the calendar month it starts in. With day 10, "March"
is 10 March – 9 April, so 5 April still belongs to "March".
"""

from datetime import date, timedelta

from models.models import User
from utils.formatters import format_date


def month_range(user: User, year: int, month: int) -> tuple[date, date]:
    """First and last day of the month, both included."""
    next_year, next_month = (year + 1, 1) if month == 12 else (year, month + 1)
    if next_year > date.max.year:                  # there is no January 10000
        return date(year, month, user.month_start), date.max
    # month_start is at most 28, so the day exists in every month
    return (date(year, month, user.month_start),
            date(next_year, next_month, user.month_start) - timedelta(days=1))


def month_of(user: User, day: date) -> tuple[int, int]:
    """(year, month) this day belongs to."""
    if day.day >= user.month_start:
        return day.year, day.month
    return (day.year - 1, 12) if day.month == 1 else (day.year, day.month - 1)


def month_range_text(user: User, year: int, month: int) -> str:
    """"10.03.2026 – 09.04.2026", or "" for an ordinary month: its name says it all."""
    if user.month_start == 1:
        return ""
    first, last = month_range(user, year, month)
    return f"{format_date(first)} – {format_date(last)}"
