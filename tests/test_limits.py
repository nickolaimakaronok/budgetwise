"""
tests/test_limits.py
Values nobody means, found by the audit: amounts and rates too big to save,
formulas in a CSV export, endless texts, categories with the same name.
Run with: python -m pytest tests/test_limits.py -v
"""

import csv
from datetime import date
from decimal import Decimal

import pytest
from peewee import SqliteDatabase

import services.csv_import_service as csv_import
import services.rates_online as rates_online
import utils.platform_utils as platform_utils
from models.models import ALL_MODELS, Category, Goal, Transaction, User
from services import transaction_service as ts
from services.category_service import category_labels
from services.csv_export_service import export_transactions_csv
from services.currency_service import add_transaction_in_currency, parse_rate
from services.goal_service import add_goal, contribute_to_goal
from services.period_service import month_range
from utils.draw_text import drawable
from utils.formatters import MAX_CENTS, parse_money

test_db = SqliteDatabase(":memory:")
OWN_HEADER = "Date,Type,Category,Amount,Note,Tags,Original amount,Currency,Rate\n"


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


# ── Amounts and rates ──

def test_amount_too_big_to_save_is_an_invalid_amount(user):
    assert parse_money("1000000000000") == MAX_CENTS
    for text in ("1000000000000.01", "9" * 20):
        with pytest.raises(ValueError):
            parse_money(text)
    with pytest.raises(ValueError):                       # the converted amount counts too
        add_transaction_in_currency(user, "expense", MAX_CENTS, "EUR", "3.95")
    tx = ts.add_transaction(user, "expense", 100)
    with pytest.raises(ValueError):
        ts.update_transaction(tx, amount_cents=MAX_CENTS + 1)


@pytest.mark.parametrize("bad", ["1e30", "1e-30", "1e999999", "1e-999999", "1." + "1" * 100])
def test_absurd_rate_is_refused(bad):
    with pytest.raises(ValueError):
        parse_rate(bad)


def test_unusual_but_real_rates_are_fine():
    for rate in ("0.000025", "0.21640900123", "150000000"):
        assert parse_rate(rate) == Decimal(rate)


def test_huge_amount_in_a_bank_file_is_a_wrong_row(user, tmp_path):
    path = tmp_path / "bank.csv"
    path.write_text("Date,Amount,Note\n01.01.2026,-5000,a\n02.01.2026,-900000000000,b\n", encoding="utf-8")
    plan = csv_import.prepare_import(user, str(path), 0, 1, 2, "%d.%m.%Y", currency="EUR", rate="3.95")
    assert [row["note"] for row in plan["new"]] == ["a"] and len(plan["errors"]) == 1


# ── Formulas in the export ──

NOTES = ["=1+1", "+1", "-1+1", "@SUM(A1)", "'=1", "''=1", "'quoted'", "a=b", "＝1", "-"]


def test_formulas_are_text_in_excel_and_come_back_unchanged(user, tmp_path):
    evil = Category.create(user=user, name="=cmd", type="expense")
    for note in NOTES:
        ts.add_transaction(user, "expense", 100, evil, date(2026, 1, 1), note=note)
    path = str(tmp_path / "out.csv")
    export_transactions_csv(list(Transaction.select().order_by(Transaction.id)), path)

    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))[1:]
    for row in rows:
        assert row[2][0] not in "=+-@＝" and row[4][0] not in "=+-@＝"
        assert row[3] == "-1.00"                          # the amount stays a number

    other = User.create(name="B", currency="ILS")
    plan = csv_import.prepare_own_import(other, path)
    assert plan["errors"] == [] and [r["note"] for r in plan["new"]] == NOTES
    assert {r["category_name"] for r in plan["new"]} == {"=cmd"}


# ── A file made to choke the app ──

def test_own_file_with_endless_texts_or_categories_is_refused(user, tmp_path):
    path = tmp_path / "own.csv"
    row = "01.01.2026,Expense,{},-1.00,{},{},,,\n"
    path.write_text(OWN_HEADER + row.format("C" * 201, "n", "") + row.format("", "n" * 5001, "")
                    + row.format("", "n", "#" + "t" * 101) + row.format("", "fine", "#ok"), encoding="utf-8")
    plan = csv_import.prepare_own_import(user, str(path))
    assert [r["note"] for r in plan["new"]] == ["fine"] and len(plan["errors"]) == 3

    path.write_text(OWN_HEADER + "".join(row.format(f"cat{i}", "n", "") for i in range(201)), encoding="utf-8")
    with pytest.raises(ValueError):
        csv_import.prepare_own_import(user, str(path))


def test_too_big_file_is_not_read(tmp_path, monkeypatch):
    path = tmp_path / "big.csv"
    path.write_text("Date,Amount\n" + "x" * 100, encoding="utf-8")
    monkeypatch.setattr(csv_import, "MAX_FILE_MB", 0.0001)
    with pytest.raises(ValueError):
        csv_import.load_csv_text(str(path))


def test_long_text_is_cut_quickly():
    calls = []

    def fits(text):
        calls.append(1)
        return len(text) <= 28
    assert drawable("W" * 100_000, fits) == "W" * 27 + "…"
    assert len(calls) < 40                                # was one call for every letter


# ── The rest ──

def test_categories_with_the_same_name_can_all_be_picked(user):
    cats = [Category.create(user=user, name="Gift", icon="🎁", type=kind)
            for kind in ("expense", "income", "income")] + [Category.create(user=user, name="Food", icon="🍞")]
    labels = category_labels(cats)
    assert sorted(c.id for c in labels.values()) == [c.id for c in cats]
    assert labels["🍞 Food"] == cats[3]                    # a name used once looks as before
    labels = category_labels(cats, own=cats[1])           # and so does the one being edited
    assert labels["🎁 Gift"] == cats[1] and len(labels) == 4


def test_two_windows_adding_to_one_goal(user):
    first = add_goal(user, "Bike", 1000)
    second = Goal.get_by_id(first.id)
    contribute_to_goal(first, 300)
    contribute_to_goal(second, 700)
    assert (Goal.get().current_cents, Goal.get().status) == (1000, "completed")


def test_the_last_month_there_is():
    user = User(name="A", month_start=10)
    assert month_range(user, 9999, 12) == (date(9999, 12, 10), date(9999, 12, 31))


@pytest.mark.parametrize("answer", [
    b'[{"quote":"EUR","rate":1e-9999999}]', b'[{"quote":"EUR","rate":1e9999999}]',
    b'[{"quote":"EUR","rate":1e-20}]', b"[" * 100_000,
])
def test_strange_answer_of_the_rates_service(monkeypatch, answer):
    monkeypatch.setattr(rates_online, "_http_get", lambda url: answer)
    with pytest.raises(rates_online.RatesUnavailable):
        rates_online.fetch_rate("ILS", "EUR")


def test_long_notification_is_cut_for_windows(monkeypatch):
    import plyer
    sent = {}
    monkeypatch.setattr(platform_utils, "is_mac", lambda: False)
    monkeypatch.setattr(plyer.notification, "notify", lambda **k: sent.update(k), raising=False)
    assert platform_utils.show_notification("t" * 500, "m" * 500)
    assert (len(sent["title"]), len(sent["message"])) == (63, 255)       # one place is for the final zero


def test_missed_months_are_counted_before_they_are_created(user):
    ts.add_transaction(user, "expense", 1, None, date(2026, 11, 5), is_recurring=True)
    ts.add_transaction(user, "expense", 2, None, date(2026, 12, 5), is_recurring=True)
    assert ts.count_due_copies(user, 2027, 2) == 5
    assert ts.create_recurring_for_month(user, 2027, 2) == 5
    assert ts.count_due_copies(user, 2027, 2) == 0


# ── Second audit ──

HIDDEN = ["x;=1+1", "x\t=1+1", "a\n=1+1", 'x;"=1+1;y', "x; =1", "a;-5", "a;'=1", "a;b", "a - b", ";;=1;+2", "a\n'\n@x"]


def test_formula_behind_a_semicolon_or_a_new_line(user, tmp_path):
    """Excel with Russian or German settings splits the file at ";", not at ","."""
    for note in HIDDEN:
        tx = ts.add_transaction(user, "expense", 100, None, date(2026, 1, 1), note=note)
    from services.tag_service import set_transaction_tags
    set_transaction_tags(tx, user, ["x;=2+2"])
    path = str(tmp_path / "out.csv")
    export_transactions_csv(list(Transaction.select().order_by(Transaction.id)), path)

    with open(path, encoding="utf-8-sig", newline="") as f:
        text = f.read()
    for delimiter in (";", "\t", ","):
        for row in csv.reader(text.splitlines(), delimiter=delimiter):
            for cell in row:
                assert not cell.strip(' "').startswith(("=", "+", "@")), (delimiter, cell)

    plan = csv_import.prepare_own_import(User.create(name="B", currency="ILS"), path)
    assert plan["errors"] == [] and [r["note"] for r in plan["new"]] == HIDDEN
    assert plan["new"][-1]["tags"] == ["x;=2+2"]


def test_escaping_can_always_be_undone():
    import random
    from services.csv_export_service import escape_formula, unescape_formula
    rnd = random.Random(1)
    for _ in range(20_000):
        text = "".join(rnd.choice("=+-@';\t\n\r \"ab＝") for _ in range(rnd.randint(0, 9)))
        assert unescape_formula(escape_formula(text)) == text


@pytest.mark.parametrize("year", [1, 1969, 2101, 9999])
def test_goal_deadline_with_an_impossible_year(user, year):
    with pytest.raises(ValueError):
        add_goal(user, "Bike", 1000, deadline=date(year, 1, 1))
    assert add_goal(user, "Bike", 1000, deadline=date(2100, 1, 1)).deadline.year == 2100


def test_currency_change_that_makes_amounts_too_big(user, monkeypatch):
    from services import currency_service as cs
    from utils.i18n import t
    monkeypatch.setattr(cs, "_backup_before_change", lambda: None)
    ts.add_transaction(user, "expense", 5)
    ts.add_transaction(user, "expense", 10 ** 13)
    add_transaction_in_currency(user, "expense", 10 ** 12, "EUR", "3.95")
    with pytest.raises(ValueError) as error:
        cs.change_main_currency(user, "USD", cs.MODE_CONVERT, "0.000000001")
    assert str(error.value) == t("converted_too_big")
    assert (user.currency, User.get().currency) == ("ILS", "ILS")
    assert [tx.amount_cents for tx in Transaction.select().order_by(Transaction.id)] == [5, 10 ** 13, 395 * 10 ** 10]
