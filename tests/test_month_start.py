"""
tests/test_month_start.py
"Budget month starts on day" from Settings. Before, it was saved but nothing
used it: every month began on the 1st.
A month is named after the calendar month it starts in: with day 10, "March"
is 10 March – 9 April.
Run with: python -m pytest tests/test_month_start.py -v
"""

from datetime import date, timedelta

import pytest
from peewee import SqliteDatabase

from models.models import ALL_MODELS, Category, User
from services import analytics_service, budget_service
from services.period_service import month_of, month_range, month_range_text
from services.transaction_service import add_transaction

test_db = SqliteDatabase(":memory:")


@pytest.fixture(autouse=True)
def setup_db():
    test_db.bind(ALL_MODELS, bind_refs=False, bind_backrefs=False)
    test_db.connect()
    test_db.create_tables(ALL_MODELS)
    yield
    test_db.drop_tables(ALL_MODELS)
    test_db.close()


@pytest.fixture
def user():
    return User.create(name="Nick", currency="USD", month_start=10)


@pytest.fixture
def food(user):
    return Category.create(user=user, name="Food", type="expense")


def _spend(user, cat, *days, cents=100):
    for day in days:
        add_transaction(user, "expense", cents, cat, day, str(day))


# ── The rule itself ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("start, year, month, first, last", [
    (1, 2026, 3, date(2026, 3, 1), date(2026, 3, 31)),
    (1, 2024, 2, date(2024, 2, 1), date(2024, 2, 29)),
    (10, 2026, 3, date(2026, 3, 10), date(2026, 4, 9)),
    (10, 2026, 12, date(2026, 12, 10), date(2027, 1, 9)),
    (28, 2026, 2, date(2026, 2, 28), date(2026, 3, 27)),
])
def test_month_range(start, year, month, first, last):
    assert month_range(User(month_start=start), year, month) == (first, last)


@pytest.mark.parametrize("start", [1, 2, 10, 28])
def test_every_day_belongs_to_exactly_one_month(start):
    """Two years, day by day: no gaps, no overlaps, and month_of agrees with month_range."""
    user, day = User(month_start=start), date(2027, 6, 1)
    while day < date(2029, 6, 1):                                  # 2028 is a leap year
        first, last = month_range(user, *month_of(user, day))
        assert first <= day <= last
        assert month_of(user, first - timedelta(days=1)) != month_of(user, day)
        assert month_of(user, last + timedelta(days=1)) != month_of(user, day)
        day += timedelta(days=1)


def test_range_text_only_if_the_month_is_shifted():
    assert month_range_text(User(month_start=1), 2026, 3) == ""
    assert month_range_text(User(month_start=10), 2026, 12) == "10.12.2026 – 09.01.2027"


# ── Everything that counts by month ───────────────────────────────────────────

BORDER = (date(2026, 3, 9), date(2026, 3, 10), date(2026, 4, 9), date(2026, 4, 10))      # only two are "March"


def test_budget(user, food):
    _spend(user, food, *BORDER)
    budget_service.set_budget(user, food, 1000, 2026, 3)
    [row] = budget_service.get_budget_status(user, 2026, 3)
    assert row["spent_cents"] == 200


def test_month_summary(user, food):
    _spend(user, food, *BORDER)
    summary = analytics_service.get_month_summary(user, 2026, 3)
    assert summary["expense_cents"] == 200
    assert summary["top_categories"][0]["spent_cents"] == 200


def test_days_left_and_daily_average(user, food, monkeypatch):
    class Today(date):
        @classmethod
        def today(cls):
            return cls(2026, 4, 5)
    monkeypatch.setattr(analytics_service, "date", Today)
    _spend(user, food, date(2026, 3, 10), cents=2700)
    summary = analytics_service.get_month_summary(user, 2026, 3)
    assert (summary["days_left"], summary["daily_avg_cents"]) == (4, 100)      # 27 days so far


def test_year_overview_agrees_with_the_months(user, food):
    _spend(user, food, *BORDER, date(2026, 1, 9), date(2027, 1, 9), date(2027, 1, 10))
    totals = {m["month"]: m["expense_cents"] for m in analytics_service.get_monthly_totals(user, 2026)}
    assert {month: cents for month, cents in totals.items() if cents} == {2: 100, 3: 200, 4: 100, 12: 100}
    for month, cents in totals.items():
        assert analytics_service.get_month_summary(user, 2026, month)["expense_cents"] == cents


def test_years_to_choose_from(user, food):
    """5 January 2023 is still "December 2022"."""
    _spend(user, food, date(2023, 1, 5))
    assert 2022 in analytics_service.get_years_with_data(user)


def test_pdf_report(user, food, tmp_path, monkeypatch):
    from services import pdf_service
    _spend(user, food, *BORDER)
    tables, texts = [], []
    real_table, real_paragraph = pdf_service.Table, pdf_service.Paragraph
    monkeypatch.setattr(pdf_service, "Table", lambda data, **kw: tables.append(data) or real_table(data, **kw))
    monkeypatch.setattr(pdf_service, "Paragraph",
                        lambda text, *a, **kw: texts.append(text) or real_paragraph(text, *a, **kw))
    pdf_service.generate_monthly_report(user, 2026, 3, str(tmp_path / "r.pdf"))

    [rows] = [data for data in tables if data[0][0] == "Date"]
    assert [row[0] for row in rows[1:]] == ["09.04.2026", "10.03.2026"]
    assert any("10.03.2026 – 09.04.2026" in text for text in texts)


def test_notifications(user, food, monkeypatch):
    """On 5 April "March" is still going on: its limit counts, and it isn't announced twice."""
    from utils import notifications
    sent = []
    monkeypatch.setattr(notifications, "_send_notification", lambda name, *rest: sent.append(name) or True)
    monkeypatch.setattr(notifications, "_notified", {})
    monkeypatch.setattr(notifications, "_notified_month", None)
    _spend(user, food, date(2026, 3, 20))
    budget_service.set_budget(user, food, 100, 2026, 3)

    notifications._check_and_notify(user, today=date(2026, 3, 31))
    notifications._check_and_notify(user, today=date(2026, 4, 5))
    assert sent == ["Food"]
    notifications._check_and_notify(user, today=date(2026, 4, 10))             # "April": no limit
    assert sent == ["Food"]


def test_first_of_the_month_works_as_before(food):
    user = User.create(name="Usual", currency="USD")
    _spend(user, food, date(2026, 2, 28), date(2026, 3, 1), date(2026, 3, 31), date(2026, 4, 1))
    assert analytics_service.get_month_summary(user, 2026, 3)["expense_cents"] == 200
    assert budget_service.get_spending_by_category(user, 2026, 3) == {food.id: 200}
