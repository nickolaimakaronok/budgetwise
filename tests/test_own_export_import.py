"""
tests/test_own_export_import.py
The app's own CSV export is recognised and imported back completely.
Before, only date, amount and note were read: the currency of a purchase and
its tags were lost, and the category was guessed from the note.
Run with: python -m pytest tests/test_own_export_import.py -v
"""

import csv
from datetime import date

import pytest
from peewee import SqliteDatabase

from models.models import ALL_MODELS, Category, Tag, Transaction, User
from services.csv_export_service import export_transactions_csv, is_own_header
from services.csv_import_service import missing_categories, prepare_own_import, read_csv_preview, save_import
from services.currency_service import add_transaction_in_currency
from services.tag_service import get_transaction_tags, set_transaction_tags
from services.transaction_service import add_transaction, filter_transactions
from utils.i18n import set_language

test_db = SqliteDatabase(":memory:")
HEADER = "Date,Type,Category,Amount,Note,Tags,Original amount,Currency,Rate\n"


@pytest.fixture(autouse=True)
def setup_db():
    set_language("en")
    test_db.bind(ALL_MODELS, bind_refs=False, bind_backrefs=False)
    test_db.connect()
    test_db.create_tables(ALL_MODELS)
    yield
    set_language("en")
    test_db.drop_tables(ALL_MODELS)
    test_db.close()


@pytest.fixture
def user():
    return User.create(name="Nick", currency="ILS")


@pytest.fixture
def other():
    """The same person on a new computer: nothing there yet."""
    return User.create(name="Other", currency="ILS")


def _system(name, type="expense"):
    return Category.create(user=None, name=name, type=type)


def _export(user, tmp_path):
    path = str(tmp_path / "out.csv")
    export_transactions_csv(filter_transactions(user), path)
    return path


def _file(tmp_path, rows, header=HEADER):
    path = tmp_path / "edited.csv"
    path.write_text(header + rows, encoding="utf-8")
    return str(path)


def _everything(user):
    """All that the file keeps about each transaction."""
    return sorted(
        (tx.date, tx.type, tx.amount_cents, tx.note, tx.category.name if tx.category else "",
         tx.currency or "", tx.original_amount_cents or 0, tx.exchange_rate or "",
         tuple(tag.name for tag in get_transaction_tags(tx)))
        for tx in Transaction.select().where(Transaction.user == user)
    )


def _import(user, path):
    plan = prepare_own_import(user, path)
    assert plan["errors"] == []
    save_import(user, plan["new"])
    return plan


def test_round_trip_keeps_everything(user, other, tmp_path):
    fun, transport = _system("Entertainment"), _system("Transport")
    salary = _system("Salary", "income")
    museum = add_transaction_in_currency(user, "expense", 2000, "EUR", "3.95", category=fun,
                                         tx_date=date(2026, 3, 5), note="Transport museum")
    set_transaction_tags(museum, user, ["berlin", "vacation"])
    add_transaction(user, "expense", 590, transport, date(2026, 3, 6), 'Bus; "line 5", back\nand forth')
    add_transaction(user, "income", 1200000, salary, date(2026, 3, 1), "x" * 300)
    add_transaction(user, "expense", 700, None, date(2026, 3, 7), "Transport?")       # no category: stays so

    _import(other, _export(user, tmp_path))

    assert _everything(other) == _everything(user)
    assert Category.select().count() == 3                          # nothing was created


def test_amount_is_taken_from_the_file_not_converted_again(user, tmp_path):
    """After a change of the main currency amount ≠ original × rate, to the cent."""
    path = _file(tmp_path, "05.03.2026,Expense,Uncategorized,-79.01,Museum,,-20.00,EUR,3.95\n")
    _import(user, path)
    tx = Transaction.get()
    assert (tx.amount_cents, tx.original_amount_cents, tx.exchange_rate) == (7901, 2000, "3.95")


@pytest.mark.parametrize("lang", ["en", "ru", "de"])
def test_file_in_another_language(user, other, tmp_path, lang):
    """System categories are renamed with the language; the file has the old names."""
    groceries = _system("Groceries")
    add_transaction(user, "expense", 100, groceries, date(2026, 3, 1), "a")
    add_transaction(user, "expense", 200, None, date(2026, 3, 2), "b")
    set_language(lang)
    Category.update(name={"en": "Groceries", "ru": "Продукты", "de": "Lebensmittel"}[lang]).execute()
    path = _export(user, tmp_path)

    set_language("ru")
    Category.update(name="Продукты").execute()
    _import(other, path)

    rows = {tx.note: tx.category for tx in Transaction.select().where(Transaction.user == other)}
    assert rows == {"a": groceries, "b": None}
    assert Category.select().count() == 1


def test_missing_category_is_created_once(user, other, tmp_path):
    dog = Category.create(user=user, name="Dog", icon="🐕", type="expense")
    for day in (1, 2):
        add_transaction(user, "expense", 100, dog, date(2026, 3, day), "food")
    path = _export(user, tmp_path)

    plan = prepare_own_import(other, path)
    assert missing_categories(plan["new"]) == ["Dog"]
    assert Category.select().where(Category.user == other).count() == 0        # asked first
    save_import(other, plan["new"])

    [created] = Category.select().where(Category.user == other)
    assert (created.name, created.type) == ("Dog", "expense")
    assert Transaction.select().where(Transaction.category == created).count() == 2


def test_archived_category_is_used_not_doubled(user, tmp_path):
    old = Category.create(user=user, name="Old hobby", type="expense", is_archived=True)
    _import(user, _file(tmp_path, "05.03.2026,Expense,Old hobby,-5.00,Glue,,,,\n"))
    assert Transaction.get().category == old
    assert Category.select().count() == 1


def test_category_of_the_other_type_does_not_match(user, tmp_path):
    _system("Gifts", "expense")
    plan = prepare_own_import(user, _file(tmp_path, "05.03.2026,Income,Gifts,5.00,Aunt,,,,\n"))
    assert missing_categories(plan["new"]) == ["Gifts"]


def test_same_file_twice_gives_duplicates(user, tmp_path):
    add_transaction_in_currency(user, "expense", 2000, "EUR", "3.95", tx_date=date(2026, 3, 5), note="n" * 250)
    plan = prepare_own_import(user, _export(user, tmp_path))
    assert (len(plan["new"]), len(plan["duplicates"])) == (0, 1)


def test_all_or_nothing(user, tmp_path, monkeypatch):
    """A failure on the last row takes back the rows, categories and tags before it."""
    from services import tag_service
    path = _file(tmp_path, "05.03.2026,Expense,Dog,-5.00,a,#one,,,\n06.03.2026,Expense,Dog,-6.00,b,#two,,,\n")
    plan = prepare_own_import(user, path)
    real = tag_service.set_transaction_tags

    def fail_on_second(tx, user, names):
        if names == ["two"]:
            raise OSError("disk full")
        return real(tx, user, names)
    monkeypatch.setattr(tag_service, "set_transaction_tags", fail_on_second)

    with pytest.raises(OSError):
        save_import(user, plan["new"])
    assert [m.select().count() for m in (Transaction, Category, Tag)] == [0, 0, 0]


@pytest.mark.parametrize("row", [
    "2026-03-05,Expense,,-5.00,x,,,,",                  # another date format
    "05.03.2026,Something,,-5.00,x,,,,",                # unknown type
    "05.03.2026,Expense,,5.00,x,,,,",                   # an expense must be negative
    "05.03.2026,Expense,,-79.00,x,,-20.00,EUR,",        # the rate is missing
    "05.03.2026,Expense,,-79.00,x,,-20.00,EUR,abc",
    "05.03.2026,Expense,,-79.00",                       # cut off
])
def test_broken_rows_are_errors(user, tmp_path, row):
    plan = prepare_own_import(user, _file(tmp_path, row + "\n06.03.2026,Expense,,-1.00,ok,,,,\n"))
    assert len(plan["errors"]) == 1 and plan["errors"][0].startswith("Row 2")
    assert [r["note"] for r in plan["new"]] == ["ok"]


def test_warns_about_another_main_currency(user, tmp_path):
    """A purchase "in ₪" inside a file means its other amounts are not in ₪."""
    foreign = "05.03.2026,Expense,,-20.00,Taxi,,-79.00,ILS,0.2532\n"
    assert prepare_own_import(user, _file(tmp_path, foreign))["other_currency"]
    usual = "05.03.2026,Expense,,-79.00,Taxi,,-20.00,EUR,3.95\n"
    assert not prepare_own_import(user, _file(tmp_path, usual))["other_currency"]


def test_export_of_version_2_0(user, tmp_path):
    """It had no currency columns yet."""
    path = _file(tmp_path, "05.03.2026,Expense,Uncategorized,-5.00,Kiosk,#a #b\n",
                 header="Date,Type,Category,Amount,Note,Tags\n")
    assert read_csv_preview(path)["own"]
    _import(user, path)
    assert _everything(user) == [(date(2026, 3, 5), "expense", 500, "Kiosk", "", "", 0, "", ("a", "b"))]


def test_file_saved_again_by_excel(user, tmp_path):
    """Excel in Europe writes semicolons and decimal commas; commas in notes must not confuse it."""
    path = _file(tmp_path, "05.03.2026;Expense;;-79,00;a, b, c, d;#x;-20,00;EUR;3,95\n",
                 header=HEADER.replace(",", ";"))
    assert read_csv_preview(path)["own"]
    _import(user, path)
    tx = Transaction.get()
    assert (tx.note, tx.amount_cents, tx.exchange_rate) == ("a, b, c, d", 7900, "3.95")


def test_which_files_are_our_own(tmp_path):
    for lang in ("en", "ru", "de"):
        set_language(lang)
        path = str(tmp_path / f"{lang}.csv")
        export_transactions_csv([], path)
        set_language("en")
        with open(path, encoding="utf-8-sig", newline="") as f:
            assert is_own_header(next(csv.reader(f)))
    assert not is_own_header(["Date", "Amount", "Description"])
    assert not is_own_header(["Date", "Category", "Type", "Amount", "Note", "Tags"])      # columns moved
    assert not is_own_header(["Date", "Type", "Category", "Amount", "Note", "Tags", "Balance"])
    assert not is_own_header([])


def test_texts_are_translated():
    from utils.i18n import TRANSLATIONS
    for key in ("own_file", "own_file_hint", "own_file_other_currency", "import_new_categories"):
        texts = [TRANSLATIONS[lang][key] for lang in ("en", "ru", "de")]
        assert len(set(texts)) == 3
        assert len({text.count("{}") for text in texts}) == 1


# ── The main currency of the file ──

def test_file_from_before_a_change_of_the_main_currency_is_refused(user, tmp_path, monkeypatch):
    """400 ₪ came back as 400 €, next to the 100 € it had become."""
    from services import currency_service as cs
    monkeypatch.setattr(cs, "_backup_before_change", lambda: None)
    add_transaction(user, "expense", 40000, None, date(2026, 3, 5), "Rent")
    path = _export(user, tmp_path)
    cs.change_main_currency(user, "EUR", cs.MODE_CONVERT, "4")

    with pytest.raises(ValueError) as error:
        prepare_own_import(user, path)
    assert "ILS" in str(error.value) and "EUR" in str(error.value)
    assert Transaction.select().count() == 1


def test_file_names_its_main_currency(user, other, tmp_path):
    add_transaction(user, "expense", 100, None, date(2026, 3, 5), "a")
    path = _export(user, tmp_path)
    assert read_csv_preview(path)["main_currencies"] == {"ILS"}
    plan = _import(other, path)
    assert plan["currency_known"]


def test_two_files_with_different_main_currencies_put_together(user, tmp_path):
    header = HEADER.replace("Rate", "Rate,Main currency")
    path = _file(tmp_path, "05.03.2026,Expense,,-5.00,a,,,,,ILS\n06.03.2026,Expense,,-6.00,b,,,,,USD\n", header)
    assert read_csv_preview(path)["main_currencies"] == {"ILS", "USD"}
    with pytest.raises(ValueError):
        prepare_own_import(user, path)


def test_older_files_do_not_name_the_currency(user, tmp_path):
    """The window has to ask then."""
    path = _file(tmp_path, "05.03.2026,Expense,,-5.00,a,,,,\n")
    assert read_csv_preview(path)["own"] and read_csv_preview(path)["main_currencies"] == set()
    assert not prepare_own_import(user, path)["currency_known"]
    header = HEADER.replace("Rate", "Rate,Main currency")
    partly = _file(tmp_path, "05.03.2026,Expense,,-5.00,a,,,,,ILS\n06.03.2026,Expense,,-6.00,b,,,,,\n", header)
    assert not prepare_own_import(user, partly)["currency_known"]


def test_wrong_currency_code_is_an_error_of_the_row(user, tmp_path):
    header = HEADER.replace("Rate", "Rate,Main currency")
    plan = prepare_own_import(user, _file(tmp_path, "05.03.2026,Expense,,-5.00,a,,,,,12\n", header))
    assert len(plan["errors"]) == 1 and plan["new"] == []


def test_purchase_in_the_main_currency_is_never_saved_as_a_foreign_one(user, tmp_path):
    """The Edit window would turn such an amount into the original one."""
    plan = prepare_own_import(user, _file(tmp_path, "05.03.2026,Expense,,-20.00,Taxi,,-79.00,ILS,0.2532\n"))
    with pytest.raises(ValueError):
        save_import(user, plan["new"])
    assert Transaction.select().count() == 0


def test_new_texts_are_translated():
    from utils.i18n import TRANSLATIONS
    for key in ("main_currency", "own_file_wrong_currency", "own_file_ask_currency"):
        texts = [TRANSLATIONS[lang][key] for lang in ("en", "ru", "de")]
        assert len(set(texts)) == 3
        assert len({text.count("{}") for text in texts}) == 1
