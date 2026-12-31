"""
tests/test_data_loss.py
Three ways to lose or spoil data in everyday use, found by the audit:
a stray quote in a bank CSV swallowed the rows after it, a typo in the year of
a monthly transaction added thousands of copies, and "Copy last month"
overwrote the limits that were set already.
Run with: python -m pytest tests/test_data_loss.py -v
"""

from datetime import date

import pytest
from peewee import SqliteDatabase

import services.csv_import_service as csv_import
from models.models import ALL_MODELS, Category, Transaction, User
from services import transaction_service as ts
from services.budget_service import copy_budgets_from_previous_month, get_budgets, set_budget

test_db = SqliteDatabase(":memory:")
DMY = "%d.%m.%Y"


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
    return User.create(name="Nick", currency="ILS")


def _prepare(user, tmp_path, rows, header="Date,Amount,Note\n", columns=(0, 1, 2)):
    path = tmp_path / "bank.csv"
    path.write_bytes((header + rows).encode("utf-8"))
    return csv_import.prepare_import(user, str(path), *columns, DMY)


# ── A quote that is never closed ──

@pytest.mark.parametrize("eol", ["\n", "\r\n"])
def test_stray_quote_is_reported(user, tmp_path, eol):
    plan = _prepare(user, tmp_path, eol.join([
        '01.01.2026,-5.00,Bread',
        '02.01.2026,-700.00,"Cafe Rose',
        '03.01.2026,-30.00,Taxi',
        '04.01.2026,-40.00,Milk',
        '05.01.2026,-9.00,"Club" bar', '']))
    assert [row["note"] for row in plan["new"]] == ["Bread"]
    [error] = plan["errors"]
    assert error.startswith("Row 3:") and "3" in error.removeprefix("Row 3:")


def test_stray_quote_in_a_column_nobody_picked(user, tmp_path):
    plan = _prepare(user, tmp_path,
                    '01.01.2026,-5,Bread,"shop\n02.01.2026,-6,Milk,shop\n',
                    header="Date,Amount,Note,Place\n")
    assert plan["new"] == [] and len(plan["errors"]) == 1


def test_a_real_note_in_two_lines_is_still_imported(user, tmp_path):
    plan = _prepare(user, tmp_path,
                    '01.01.2026,-5,"Rent, flat 4\nthank you, 02.01.2026"\n02.01.2026,-6,Milk\n')
    assert plan["errors"] == []
    assert [row["note"] for row in plan["new"]] == ["Rent, flat 4\nthank you, 02.01.2026", "Milk"]


# ── A typo in the year ──

@pytest.mark.parametrize("start, copies", [
    (date(2026, 12, 5), 0), (date(2026, 11, 30), 1), (date(2025, 12, 1), 12),
    (date(2016, 1, 1), 131), (date(2027, 3, 1), 0),
])
def test_number_of_copies_is_known_before_saving(user, start, copies):
    today = date(2026, 12, 31)
    assert ts.count_recurring_copies(start, today) == copies
    ts.add_transaction(user, "expense", 100, None, start, is_recurring=True)
    assert ts.create_recurring_for_month(user, today.year, today.month) == copies


@pytest.mark.parametrize("bad", [date(202, 1, 1), date(1969, 12, 31), date(2101, 1, 1), date(9999, 12, 31)])
def test_impossible_year_is_refused(user, tmp_path, bad):
    with pytest.raises(ValueError):
        ts.add_transaction(user, "expense", 100, None, bad)
    tx = ts.add_transaction(user, "expense", 100, None, date(2026, 1, 1))
    with pytest.raises(ValueError):
        ts.update_transaction(tx, amount_cents=500, tx_date=bad)
    saved = Transaction.get()
    assert (saved.amount_cents, saved.date) == (100, date(2026, 1, 1))
    assert (tx.amount_cents, tx.date) == (100, date(2026, 1, 1))      # the object on screen too

    # an import shows it as a wrong row instead of failing at the end
    plan = _prepare(user, tmp_path, f"01.01.{bad.year:04d},-5,Old\n02.01.2026,-6,Milk\n")
    assert [row["note"] for row in plan["new"]] == ["Milk"] and len(plan["errors"]) == 1


@pytest.mark.parametrize("good", [date(1970, 1, 1), date(2100, 12, 31)])
def test_first_and_last_allowed_day(user, good):
    assert ts.add_transaction(user, "expense", 100, None, good).date == good


def test_transaction_with_an_old_bad_date_can_still_be_edited(user):
    tx = Transaction.create(user=user, type="expense", amount_cents=100, date=date(202, 1, 1))
    ts.update_transaction(tx, note="x", tx_date=date(202, 1, 1))      # the date is not changed
    ts.update_transaction(tx, tx_date=date(2026, 1, 1))
    assert (Transaction.get().note, Transaction.get().date) == ("x", date(2026, 1, 1))


# ── Copy last month ──

def test_copy_keeps_the_limits_already_set(user):
    food, taxi = (Category.create(name=n, type="expense") for n in ("Food", "Taxi"))
    set_budget(user, food, 150000, 2026, 11)
    set_budget(user, taxi, 30000, 2026, 11)
    set_budget(user, food, 200000, 2026, 12)

    assert copy_budgets_from_previous_month(user, 2026, 12) == 1      # only the taxi
    assert {b.category.name: b.limit_cents for b in get_budgets(user, 2026, 12)} \
        == {"Food": 200000, "Taxi": 30000}
    assert copy_budgets_from_previous_month(user, 2026, 12) == 0


# ── Second audit: a closed quote with a date inside ──

@pytest.mark.parametrize("second_line", ["03.01.2026", "03.01.2026, Haifa", "03.01.2026,,"])
def test_a_note_whose_second_line_starts_with_a_date_is_imported(user, tmp_path, second_line):
    plan = _prepare(user, tmp_path, f'01.01.2026,-5,"Card purchase\n{second_line}"\n02.01.2026,-6,Milk\n')
    assert plan["errors"] == []
    assert [row["note"] for row in plan["new"]] == [f"Card purchase\n{second_line}", "Milk"]
