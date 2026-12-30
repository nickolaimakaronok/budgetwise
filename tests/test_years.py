"""
tests/test_years.py
The years offered on the Analytics and Budget pages and for the PDF report.
Before, the year was always today's: on 1 January last year's data could not
be opened any more.
Run with: python -m pytest tests/test_years.py -v
"""

from datetime import date

import pytest
from peewee import SqliteDatabase

from models.models import ALL_MODELS, Category, User
from services.analytics_service import get_years_with_data
from services.budget_service import set_budget
from services.transaction_service import add_transaction

test_db = SqliteDatabase(":memory:")
THIS_YEAR = date.today().year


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


def test_no_data_offers_the_current_year(user):
    assert get_years_with_data(user) == [THIS_YEAR]


def test_years_of_transactions_and_limits_newest_first(user):
    food = Category.create(user=user, name="Food", type="expense")
    add_transaction(user, "expense", 100, tx_date=date(2021, 12, 31))
    add_transaction(user, "income", 100, tx_date=date(2023, 1, 1))
    add_transaction(user, "expense", 100, tx_date=date(2023, 6, 1))        # same year: once
    set_budget(user, food, 5000, 2022, 5)                                  # a limit, no purchases
    assert get_years_with_data(user) == [THIS_YEAR, 2023, 2022, 2021]


def test_years_of_other_users_are_not_offered(user):
    other = User.create(name="Other", currency="USD")
    add_transaction(other, "expense", 100, tx_date=date(2020, 1, 1))
    assert get_years_with_data(user) == [THIS_YEAR]


def test_new_texts_exist_in_every_language():
    from utils.i18n import TRANSLATIONS
    for lang, strings in TRANSLATIONS.items():
        for key in ("export_pdf_title", "save_pdf", "year_col"):
            assert strings.get(key), (lang, key)
        assert strings["report_saved"].count("{}") == 1, lang
