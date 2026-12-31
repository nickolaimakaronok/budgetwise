"""
tests/test_uncategorized.py
Expenses without a category (typical after a CSV import) are part of the
spending breakdown. Before, they were counted in the total but left out of the
list: the table didn't add up to 100% and the pie chart hid them completely.
Run with: python -m pytest tests/test_uncategorized.py -v
"""

from datetime import date

import pytest
from peewee import SqliteDatabase

from models.models import ALL_MODELS, Category, User
from services.analytics_service import get_month_summary, get_spending_by_category
from services.transaction_service import add_transaction

test_db = SqliteDatabase(":memory:")
MARCH = (date(2025, 3, 1), date(2025, 3, 31))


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
    return User.create(name="Nick", currency="USD")


@pytest.fixture
def groceries(user):
    return Category.create(user=user, name="Groceries", icon="🛒", color="#16A34A", type="expense")


def test_uncategorized_is_a_row_of_the_breakdown(user, groceries):
    add_transaction(user, "expense", 60000, category=groceries, tx_date=date(2025, 3, 1))
    add_transaction(user, "expense", 30000, tx_date=date(2025, 3, 2))
    add_transaction(user, "expense", 10000, tx_date=date(2025, 3, 3))
    add_transaction(user, "income", 500000, tx_date=date(2025, 3, 4))      # income is not spending

    rows = get_spending_by_category(user, *MARCH)

    assert [(r["category"], r["spent_cents"], r["percent"]) for r in rows] \
        == [(groceries, 60000, 60.0), (None, 40000, 40.0)]
    assert rows[1]["icon"] and rows[1]["color"].startswith("#")
    assert sum(r["spent_cents"] for r in rows) == get_month_summary(user, 2025, 3)["expense_cents"]


def test_only_uncategorized_is_not_an_empty_month(user):
    add_transaction(user, "expense", 10000, tx_date=date(2025, 3, 2))
    assert [(r["category"], r["percent"]) for r in get_spending_by_category(user, *MARCH)] == [(None, 100.0)]


def test_pdf_report_lists_uncategorized(user, groceries, tmp_path, monkeypatch):
    from services import pdf_service
    add_transaction(user, "expense", 60000, category=groceries, tx_date=date(2025, 3, 1))
    add_transaction(user, "expense", 40000, tx_date=date(2025, 3, 2))
    tables, real_table = [], pdf_service.Table
    monkeypatch.setattr(pdf_service, "Table", lambda data, **kw: tables.append(data) or real_table(data, **kw))

    path = tmp_path / "report.pdf"
    pdf_service.generate_monthly_report(user, 2025, 3, str(path))

    [breakdown] = [data for data in tables if data[0][0] == "Category"]
    assert [(row[0].split("  ")[1], row[2]) for row in breakdown[1:]] \
        == [("Groceries", "60.0%"), ("Uncategorized", "40.0%")]
    assert path.stat().st_size > 1000
