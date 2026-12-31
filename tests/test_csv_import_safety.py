"""
tests/test_csv_import_safety.py
The CSV import reads the whole file before saving anything, recognises rows
that are already in the app, and saves all rows or none.
Before, every row was saved as soon as it was read: importing a file twice
doubled it, and a wrong date format left half of the file in the database.
Run with: python -m pytest tests/test_csv_import_safety.py -v
"""

from datetime import date

import pytest
from peewee import SqliteDatabase

import services.csv_import_service as csv_import
from models.models import ALL_MODELS, Transaction, User
from services.currency_service import add_transaction_in_currency
from services.transaction_service import add_transaction

test_db = SqliteDatabase(":memory:")
HEADER = "Date,Amount,Note\n"
DMY, MDY = "%d.%m.%Y", "%m.%d.%Y"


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


@pytest.fixture
def csv_file(tmp_path):
    def write(rows: str) -> str:
        path = tmp_path / "bank.csv"
        path.write_text(HEADER + rows, encoding="utf-8")
        return str(path)
    return write


def _prepare(user, path, fmt=DMY, **kwargs):
    return csv_import.prepare_import(user, path, 0, 1, 2, fmt, **kwargs)


def _notes():
    return sorted(tx.note for tx in Transaction.select())


# ── Nothing is saved before the user has seen the result ──

def test_prepare_saves_nothing_and_lists_errors(user, csv_file):
    path = csv_file("05.03.2026,-10,Coffee\n25.03.2026,-20,Shop\nTotal,-30,\n")
    plan = _prepare(user, path)
    assert ([r["note"] for r in plan["new"]], plan["duplicates"], plan["skipped"]) == (["Coffee", "Shop"], [], 0)
    assert len(plan["errors"]) == 1 and plan["errors"][0].startswith("Row 4:")      # only the totals row
    assert Transaction.select().count() == 0


def test_wrong_date_format_is_visible_before_saving(user, csv_file):
    plan = _prepare(user, csv_file("05.03.2026,-10,Coffee\n25.03.2026,-20,Shop\n"), fmt=MDY)
    assert len(plan["errors"]) == 1
    assert Transaction.select().count() == 0


def test_every_error_is_counted(user, csv_file):
    plan = _prepare(user, csv_file("oops,-1,x\n" * 80 + "05.03.2026,-10,Coffee\n"))
    assert (len(plan["errors"]), len(plan["new"])) == (80, 1)       # before: stopped after 50


def test_amount_too_small_for_the_main_currency_is_a_row_error(user, csv_file):
    """0.01 at a rate of 0.02 is 0 — an error of this row, not a crash while saving."""
    plan = _prepare(user, csv_file("05.03.2026,-0.01,Dust\n05.03.2026,-100,Shop\n"), currency="JPY", rate="0.02")
    assert (len(plan["errors"]), [r["note"] for r in plan["new"]]) == (1, ["Shop"])


# ── Duplicates ──

def test_importing_the_same_file_twice_adds_nothing(user, csv_file):
    path = csv_file("05.03.2026,-10,Coffee\n06.03.2026,-20,  Shop \n")
    for imported, duplicates in ((2, 0), (0, 2)):
        result = csv_import.import_transactions(user, path, 0, 1, 2, DMY)
        assert (result["imported"], result["duplicates"]) == (imported, duplicates)
    assert _notes() == ["Coffee", "Shop"]


def test_overlapping_statements_add_only_the_new_rows(user, csv_file):
    csv_import.import_transactions(user, csv_file("05.03.2026,-10,Coffee\n"), 0, 1, 2, DMY)
    csv_import.import_transactions(user, csv_file("05.03.2026,-10,Coffee\n07.03.2026,-5,Bus\n"), 0, 1, 2, DMY)
    assert _notes() == ["Bus", "Coffee"]


def test_two_equal_purchases_in_one_file_are_both_kept(user, csv_file):
    add_transaction(user, "expense", 1000, tx_date=date(2026, 3, 5), note="Coffee")
    plan = _prepare(user, csv_file("05.03.2026,-10,Coffee\n05.03.2026,-10,Coffee\n"))
    assert (len(plan["new"]), len(plan["duplicates"])) == (1, 1)    # one of the two is saved already


@pytest.mark.parametrize("row", [
    "06.03.2026,-10,Coffee",      # another day
    "05.03.2026,-11,Coffee",      # another amount
    "05.03.2026,10,Coffee",       # income
    "05.03.2026,-10,Tea",         # another note
])
def test_a_different_row_is_not_a_duplicate(user, csv_file, row):
    add_transaction(user, "expense", 1000, tx_date=date(2026, 3, 5), note="Coffee")
    assert len(_prepare(user, csv_file(row + "\n"))["new"]) == 1


def test_other_users_do_not_count(user, csv_file):
    other = User.create(name="Other", currency="ILS")
    add_transaction(other, "expense", 1000, tx_date=date(2026, 3, 5), note="Coffee")
    assert len(_prepare(user, csv_file("05.03.2026,-10,Coffee\n"))["new"]) == 1


def test_foreign_rows_are_compared_by_what_was_paid(user, csv_file):
    """The second import may use another rate — it is the same purchase anyway."""
    add_transaction_in_currency(user, "expense", 2000, "EUR", "3.95", tx_date=date(2026, 3, 5), note="Museum")
    path = csv_file("05.03.2026,-20,Museum\n")
    assert len(_prepare(user, path, currency="EUR", rate="4.10")["duplicates"]) == 1
    assert len(_prepare(user, path)["new"]) == 1                    # 20 ₪ is something else


# ── All or nothing ──

def test_a_failure_while_saving_saves_nothing(user, csv_file, monkeypatch):
    plan = _prepare(user, csv_file("05.03.2026,-10,A\n06.03.2026,-10,B\n07.03.2026,-10,C\n"))
    real, calls = csv_import.add_transaction_in_currency, []

    def fails_on_the_third(*args, **kwargs):
        calls.append(1)
        if len(calls) == 3:
            raise OSError("disk full")
        return real(*args, **kwargs)

    monkeypatch.setattr(csv_import, "add_transaction_in_currency", fails_on_the_third)
    with pytest.raises(OSError):
        csv_import.save_import(user, plan["new"])
    assert Transaction.select().count() == 0


def test_texts_exist_in_every_language():
    from utils.i18n import TRANSLATIONS
    for lang, strings in TRANSLATIONS.items():
        for key, values in (("import_review_title", 0), ("import_review_counts", 3),
                            ("import_review_hint", 0), ("skip_duplicates", 1)):
            assert strings.get(key) and strings[key].count("{}") == values, (lang, key)
