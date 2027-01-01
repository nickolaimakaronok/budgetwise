"""
tests/test_currency_edit.py
The Add / Edit windows with a currency: the live "≈ 79.00 ₪" preview,
editing a purchase in another currency, and amounts shown in their own currency.
"""

from decimal import Decimal

import pytest
from peewee import SqliteDatabase

from models.models import ALL_MODELS, Transaction, User
from services.currency_service import (
    add_transaction_in_currency, get_rate, preview_conversion, set_rate,
    update_transaction_in_currency,
)
from utils.formatters import format_money, parse_money, set_currency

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
    u = User.create(name="Nick", currency="ILS")
    set_rate(u, "EUR", "3.95")
    set_rate(u, "USD", "3.70")
    return u


def _fresh(tx):
    return Transaction.get_by_id(tx.id)


# ── Typing ────────────────────────────────────────────────────────────────────

def test_preview_while_typing():
    assert preview_conversion("20", "3.95") == 7900
    assert preview_conversion("20,50", "3,95") == 8098          # 80.975 → 80.98
    for amount, rate in [("", "3.95"), ("20", ""), ("2x", "3.95"), ("20", "abc"), ("inf", "3.95")]:
        assert preview_conversion(amount, rate) is None


def test_inf_is_not_an_amount():
    """Typing "inf" used to crash the Add window with OverflowError."""
    with pytest.raises(ValueError):
        parse_money("inf")


def test_amount_in_its_own_currency():
    set_currency("ILS")
    try:
        assert format_money(2000, currency="EUR") == "20.00 €"
        assert format_money(5000, currency="PLN") == "50.00 PLN"   # no symbol → the code
        assert format_money(7900) == "79.00 ₪"                      # main currency as before
    finally:
        set_currency("USD")


# ── Editing ───────────────────────────────────────────────────────────────────

def test_edit_keeps_the_purchase_rate(user):
    """The Edit window passes the purchase's own rate — a newer saved rate doesn't change it."""
    tx = add_transaction_in_currency(user, "expense", 2000, "EUR")
    set_rate(user, "EUR", "4.10")
    update_transaction_in_currency(tx, user, 3000, "EUR", tx.exchange_rate, note="dinner")
    tx = _fresh(tx)
    assert (tx.amount_cents, tx.original_amount_cents, tx.exchange_rate) == (11850, 3000, "3.95")
    assert tx.note == "dinner"


def test_edit_plain_purchase_into_euro(user):
    tx = add_transaction_in_currency(user, "expense", 7900)
    update_transaction_in_currency(tx, user, 2000, "EUR", "3.95")
    tx = _fresh(tx)
    assert (tx.currency, tx.original_amount_cents, tx.amount_cents) == ("EUR", 2000, 7900)


def test_edit_euro_purchase_back_to_main_currency(user):
    tx = add_transaction_in_currency(user, "expense", 2000, "EUR")
    update_transaction_in_currency(tx, user, 8000, None)
    tx = _fresh(tx)
    assert tx.amount_cents == 8000
    assert (tx.currency, tx.original_amount_cents, tx.exchange_rate) == (None, None, None)


def test_edit_to_another_currency_uses_its_saved_rate(user):
    tx = add_transaction_in_currency(user, "expense", 2000, "EUR")
    update_transaction_in_currency(tx, user, 1000, "USD")
    tx = _fresh(tx)
    assert (tx.currency, tx.amount_cents, tx.exchange_rate) == ("USD", 3700, "3.7")


def test_edit_zero_amount_is_rejected_and_nothing_changes(user):
    tx = add_transaction_in_currency(user, "expense", 2000, "EUR")
    with pytest.raises(ValueError):
        update_transaction_in_currency(tx, user, 0, "EUR", "3.95")
    tx = _fresh(tx)
    assert (tx.amount_cents, tx.original_amount_cents) == (7900, 2000)
    assert get_rate(user, "EUR") == Decimal("3.95")


def test_edit_works_on_the_app_database_object():
    """
    Regression: the models bound to the SAME database object the services use
    with `with db:` — as in the app. Nesting `with db:` inside a transaction
    crashed with "Attempting to close database while transaction is open".
    """
    import os
    from db.database import DB_PATH, db as app_db
    # Only ever on the throw-away folder from conftest.py — never on real data
    test_dir = os.environ.get("BUDGETWISE_DATA_DIR")
    assert test_dir and DB_PATH.startswith(os.path.abspath(test_dir))

    app_db.bind(ALL_MODELS, bind_refs=False, bind_backrefs=False)
    app_db.create_tables(ALL_MODELS)
    try:
        u = User.create(name="Nick", currency="ILS")
        set_rate(u, "EUR", "3.95")
        tx = add_transaction_in_currency(u, "expense", 2000, "EUR")
        update_transaction_in_currency(tx, u, 3000, "EUR", "3.95", note="dinner")
        tx = Transaction.get_by_id(tx.id)
        assert (tx.amount_cents, tx.original_amount_cents, tx.note) == (11850, 3000, "dinner")
    finally:
        app_db.drop_tables(ALL_MODELS)
        app_db.close()

# ── Third audit: saving without changes after the main currency was converted ──

def _after_switch(user, monkeypatch, cents):
    """A purchase in the old main currency: its amount was divided by the exact rate,
    but the rate saved with it has only 8 digits."""
    from services import currency_service as cs
    monkeypatch.setattr(cs, "_backup_before_change", lambda: None)
    tx = add_transaction_in_currency(user, "expense", cents, note="old")
    cs.change_main_currency(user, "EUR", cs.MODE_CONVERT, "3.9517")
    return Transaction.get_by_id(tx.id)


@pytest.mark.parametrize("cents", [1, 10 ** 9 + 7, 10 ** 12 + 1])
def test_editing_only_the_note_keeps_the_amount_to_the_cent(user, monkeypatch, cents):
    tx = _after_switch(user, monkeypatch, cents)
    before = (tx.amount_cents, tx.currency, tx.original_amount_cents, tx.exchange_rate)
    update_transaction_in_currency(tx, user, tx.original_amount_cents, tx.currency, tx.exchange_rate, note="new")
    saved = Transaction.get_by_id(tx.id)
    assert (saved.amount_cents, saved.currency, saved.original_amount_cents, saved.exchange_rate) == before
    assert saved.note == "new"


def test_a_changed_amount_or_rate_is_still_converted(user, monkeypatch):
    tx = _after_switch(user, monkeypatch, 10 ** 9 + 7)
    update_transaction_in_currency(tx, user, 2000, "ILS", tx.exchange_rate)
    assert Transaction.get_by_id(tx.id).amount_cents == 506          # 20.00 / 3.9517
    update_transaction_in_currency(tx, user, 2000, "ILS", "0.5")
    assert Transaction.get_by_id(tx.id).amount_cents == 1000
    update_transaction_in_currency(tx, user, 2000, "USD", "0.5")
    assert Transaction.get_by_id(tx.id).currency == "USD"


# ── All currencies in the window, not only those with a saved rate ──

def test_currencies_to_offer(user):
    from services.currency_service import currencies_to_offer
    from utils.currencies import CURRENCY_CODES
    set_rate(user, "PLN", "0.95")                      # not in the list of the app, but has a rate
    offered = currencies_to_offer(user)
    assert offered[:4] == ["ILS", "EUR", "PLN", "USD"]        # the main one, then the saved rates
    assert set(CURRENCY_CODES) < set(offered) and "BYN" in offered
    assert len(offered) == len(set(offered))
    # the Edit window: a currency that is not known any more
    assert currencies_to_offer(user, "HUF")[-1] == "HUF"
    assert currencies_to_offer(user, "BYN").count("BYN") == 1


def test_typed_rate_is_remembered_only_if_there_was_none(user):
    from services.currency_service import remember_rate
    remember_rate(user, "BYN", "1,10")
    assert get_rate(user, "BYN") == Decimal("1.1")
    remember_rate(user, "BYN", "2")                    # the rate of one purchase
    remember_rate(user, "EUR", "9")
    assert (get_rate(user, "BYN"), get_rate(user, "EUR")) == (Decimal("1.1"), Decimal("3.95"))
    remember_rate(user, None, None)                    # the main currency: nothing to do
    remember_rate(user, "ILS", "1")
    assert get_rate(user, "ILS") is None
