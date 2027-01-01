"""
tests/test_smoke_big.py
One long walk through the app the way a user does it — real windows, real
buttons, the same database object as the app (in the throw-away folder from
conftest.py):

  onboarding → every page → exchange rates → add transactions (main currency,
  euro, recurring, tags, Cmd+N, wrong input) → search and filters → edit and
  delete → CSV export, CSV import (own export + a euro statement), PDF report →
  budget limits → goals → analytics → settings (profile, rates, categories,
  theme, languages, backup, notifications) → change the main currency and back.

The other tests check the services one by one. This one checks that the
windows call them correctly — Add calls "add", Edit saves the note — and that
no window crashes. Buttons are pressed through their own command (invoke),
so a wrong command= is caught too.

Needs a real screen, so it runs on a developer's computer: skipped where Tk
can't open a window (Linux without a display) and on CI machines, where
Python crashes inside Tk on the hosted macOS runners.
System dialogs (message boxes, file pickers), opening Finder/Explorer and
system notifications are replaced, so nothing waits for a click.
"""

import csv
import os
import tkinter
from datetime import date, timedelta
from tkinter import filedialog, messagebox

import pytest

import customtkinter as ctk
from models.models import ALL_MODELS, Budget, Category, ExchangeRate, Goal, Transaction, User
from utils.formatters import set_currency
from utils.i18n import months_list, set_language, t


# ── Setup ─────────────────────────────────────────────────────────────────────

def _can_open_window() -> bool:
    try:
        root = tkinter.Tk()
        root.destroy()
        return True
    except tkinter.TclError:
        return False


# GitHub Actions sets CI=true. Checked first, so no Tk window is even tried there.
pytestmark = pytest.mark.skipif(
    bool(os.environ.get("CI")) or not _can_open_window(),
    reason="needs a real screen for Tk windows (skipped on CI)",
)


class Recorder:
    """What the replaced system dialogs were asked to show."""

    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.infos, self.errors, self.tk_errors = [], [], []
        self.opened_folders, self.notifications = [], []
        self.save_path = self.open_path = ""
        self.expected_errors = 0


@pytest.fixture
def rec(monkeypatch, tmp_path):
    from db.database import DB_PATH, db as app_db
    from db.migrations import run as run_migrations
    import ui.pages.settings as settings_page
    import utils.notifications as notifications

    # Only ever on the throw-away folder from conftest.py — never on real data
    test_dir = os.environ.get("BUDGETWISE_DATA_DIR")
    assert test_dir and DB_PATH.startswith(os.path.abspath(test_dir))

    app_db.bind(ALL_MODELS, bind_refs=False, bind_backrefs=False)
    app_db.drop_tables(ALL_MODELS)
    run_migrations()                                  # tables + system categories, as at startup

    r = Recorder(tmp_path)
    monkeypatch.setattr(messagebox, "showinfo", lambda title, msg, **k: r.infos.append(msg))
    monkeypatch.setattr(messagebox, "showwarning", lambda title, msg, **k: r.infos.append(msg))
    monkeypatch.setattr(messagebox, "showerror", lambda title, msg, **k: r.errors.append(msg))
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    monkeypatch.setattr(filedialog, "asksaveasfilename", lambda **k: r.save_path)
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **k: r.open_path)
    monkeypatch.setattr(settings_page, "open_path", lambda path: r.opened_folders.append(path) or True)
    monkeypatch.setattr(notifications, "show_notification",
                        lambda title, msg: r.notifications.append(title) or True)
    yield r

    set_language("en")
    set_currency("USD")
    app_db.drop_tables(ALL_MODELS)
    app_db.close()


# ── Helpers ───────────────────────────────────────────────────────────────────

def pump(app, ms: int = 0):
    """Lets the windows draw and run their callbacks (ms: also wait that long)."""
    app.update()
    if ms:
        app.after(ms)
        app.update()


def find(root, cls) -> list:
    """All widgets of class cls inside root — dialogs too (they are children of pages)."""
    found, stack = [], [root]
    while stack:
        widget = stack.pop()
        if isinstance(widget, cls):
            found.append(widget)
        stack.extend(widget.winfo_children())
    return found


def window(app, cls):
    """The one open window of this class; waits a moment so it finishes opening."""
    pump(app, 250)
    [win] = find(app, cls)
    return win


def click(root, text: str):
    """Presses the button with this text inside root — through its own command."""
    buttons = [b for b in find(root, ctk.CTkButton) if b.cget("text") == text]
    assert len(buttons) == 1, f"expected one button {text!r}, found {len(buttons)}"
    buttons[0].invoke()


def row_of(root, label_text: str):
    """The frame that holds the label with this text (one row of a list)."""
    [label] = [w for w in find(root, ctk.CTkLabel) if w.cget("text") == label_text]
    return label.master


def type_in(entry, text: str):
    entry.delete(0, "end")
    entry.insert(0, text)


def expect_error(r: Recorder, message: str, action):
    """action must show exactly this error message — and save nothing."""
    before = Transaction.select().count()
    action()
    r.expected_errors += 1
    assert r.errors[-1] == message
    assert len(r.errors) == r.expected_errors
    assert Transaction.select().count() == before


def tx(note: str) -> Transaction:
    """The first transaction with this note (importing our own export makes a second one)."""
    found = Transaction.select().where(Transaction.note == note).order_by(Transaction.id).first()
    assert found is not None, f"no transaction {note!r}"
    return found


def category_key(cat_map: dict, kind: str) -> str:
    """The option-menu text of the first category of this type ("expense" / "income")."""
    return next(key for key, cat in cat_map.items() if cat is not None and cat.type == kind)


# ── The walk ──────────────────────────────────────────────────────────────────

def test_smoke_big(rec):
    from ui.app import App

    user = _onboarding()
    user.theme = "Dark"                                  # as if picked before the last exit
    user.save()
    app = App(user)
    assert ctk.get_appearance_mode() == "Dark"
    app.geometry("1200x800+0+0")

    def on_tk_error(exc_type, exc, tb):
        # a late callback of a window that was already closed is not our bug
        text = str(exc)
        if isinstance(exc, tkinter.TclError) and ("bad window path" in text or "invalid command" in text):
            return
        import traceback
        rec.tk_errors.append("".join(traceback.format_exception(exc_type, exc, tb)))
    app.report_callback_exception = on_tk_error

    try:
        pump(app, 300)
        _visit_every_page(app)
        _exchange_rates(app, rec, user)
        _add_transactions(app, rec, user)
        _search_and_filters(app, rec)
        _edit_and_delete(app, rec, user)
        _export_and_import(app, rec, user)
        _budget(app, rec)
        _goals(app, rec)
        _analytics(app)
        _archived_category(app, user)
        _past_year(app, rec, user)
        _settings(app, rec, user)
        _change_main_currency(app, rec)
        _visit_every_page(app)
        pump(app, 300)
    finally:
        app.destroy()

    assert rec.tk_errors == []
    assert len(rec.errors) == rec.expected_errors     # no error message nobody expected


def _onboarding() -> User:
    from ui.pages.onboarding import CURRENCY_LABELS, OnboardingWindow

    win = OnboardingWindow()
    win.update()
    win._select_language("ru")                          # step 1: the "Русский" button
    win._go_step_2()
    win._go_step_3()                                     # no name yet → stays on step 2
    assert win.step == 2 and win.error_label.cget("text") == t("name_required")
    win.name_entry.insert(0, "Nick")
    win.currency_var.set(CURRENCY_LABELS["ILS"])
    win._go_step_3()
    assert win.step == 3
    win._finish()                                        # the "Start" button — closes the window
    result = OnboardingWindow._result
    assert result == {"name": "Nick", "currency": "ILS", "language": "ru"}

    # what main.py does next
    user = User.create(**result)
    set_language(user.language)
    set_currency(user.currency)
    return user


def _visit_every_page(app):
    from utils.constants import NAV_ITEMS
    for page_id, _emoji, _key in NAV_ITEMS:
        app.nav_buttons[page_id].invoke()
        pump(app)
        assert app.current_frame is not None, page_id


def _exchange_rates(app, rec, user):
    app.nav_buttons["settings"].invoke()
    pump(app)
    page = app.current_frame
    add_row = page.new_rate_code.master

    page.new_rate_code.set("EURO")
    type_in(page.new_rate_value, "3.95")
    expect_error(rec, t("currency_code_invalid"), lambda: click(add_row, t("add")))
    page.new_rate_code.set("ILS")
    expect_error(rec, t("rate_is_main").format("ILS"), lambda: click(add_row, t("add")))
    page.new_rate_code.set("EUR")
    type_in(page.new_rate_value, "abc")
    expect_error(rec, t("rate_invalid"), lambda: click(add_row, t("add")))

    type_in(page.new_rate_value, "3,95")
    click(add_row, t("add"))
    pump(app)
    assert ExchangeRate.get(ExchangeRate.currency == "EUR").rate == "3.95"


def _add_transactions(app, rec, user):
    app.nav_buttons["transactions"].invoke()
    pump(app)
    page = app.current_frame
    from services.tag_service import get_transaction_tags
    from ui.pages.transactions import AddTransactionDialog

    # ── an expense with tags ──
    click(page, t("add_transaction"))
    d = window(app, AddTransactionDialog)
    type_in(d.amount_entry, "45,50")
    d.cat_var.set(category_key(d.cat_map, "expense"))
    type_in(d.note_entry, "Coffee")
    type_in(d.tags_entry, "#food #test")
    click(d, t("save_transaction"))
    pump(app)
    coffee = tx("Coffee")
    assert (coffee.type, coffee.amount_cents, coffee.currency) == ("expense", 4550, None)
    assert sorted(tg.name for tg in get_transaction_tags(coffee)) == ["food", "test"]
    # the new tags are in the filter menu at once, without leaving the page
    [tag_menu] = [m for m in find(page, ctk.CTkOptionMenu) if t("all_tags") in m.cget("values")]
    assert tag_menu.cget("values") == [t("all_tags"), "#food", "#test"]

    # ── income ──
    click(page, t("add_transaction"))
    d = window(app, AddTransactionDialog)
    d.type_var.set("income")
    type_in(d.amount_entry, "5000")
    d.cat_var.set(category_key(d.cat_map, "income"))
    type_in(d.note_entry, "Salary")
    click(d, t("save_transaction"))
    pump(app)
    assert (tx("Salary").type, tx("Salary").amount_cents) == ("income", 500000)

    # ── "No category" can be picked, but a real category is still preselected ──
    from services.transaction_service import delete_transaction
    click(page, t("add_transaction"))
    d = window(app, AddTransactionDialog)
    assert any(t("uncategorized") in menu.cget("values") for menu in find(d, ctk.CTkOptionMenu))
    assert d.cat_map[d.cat_var.get()] is not None
    d.cat_var.set(t("uncategorized"))
    type_in(d.amount_entry, "7")
    type_in(d.note_entry, "Unsorted")
    click(d, t("save_transaction"))
    pump(app)
    assert tx("Unsorted").category is None
    delete_transaction(tx("Unsorted"))

    # ── recurring, started two months ago → the copies up to this month appear at once ──
    started = (date.today().replace(day=1) - timedelta(days=40)).replace(day=10)
    click(page, t("add_transaction"))
    d = window(app, AddTransactionDialog)
    type_in(d.amount_entry, "150")
    type_in(d.date_entry, started.strftime("%d.%m.%Y"))
    type_in(d.note_entry, "Gym")
    d.recurring_var.set(True)
    click(d, t("save_transaction"))
    pump(app)
    gym = Transaction.select().where(Transaction.note == "Gym").order_by(Transaction.date)
    assert [g.date.month for g in gym][-1] == date.today().month
    assert gym.count() == 3 and gym[0].is_recurring

    # ── in euro: the hint shows the converted amount while typing ──
    click(page, t("add_transaction"))
    d = window(app, AddTransactionDialog)
    field = d.amount_field
    field.currency_var.set("EUR")
    field._on_currency()                                 # what picking EUR in the menu does
    type_in(d.amount_entry, "20")
    field._refresh_hint()                                # what a key press does
    assert "79.00" in field.hint.cget("text")
    assert field.rate_entry.get() == "3.95"
    type_in(d.note_entry, "Vilnius dinner")
    click(d, t("save_transaction"))
    pump(app)
    dinner = tx("Vilnius dinner")
    assert (dinner.amount_cents, dinner.currency, dinner.original_amount_cents, dinner.exchange_rate) \
        == (7900, "EUR", 2000, "3.95")

    # ── wrong input: a message, the window stays open, nothing saved ──
    click(page, t("add_transaction"))
    d = window(app, AddTransactionDialog)
    for amount in ("abc", "0", "inf"):
        type_in(d.amount_entry, amount)
        expect_error(rec, t("invalid_amount"), lambda: click(d, t("save_transaction")))
    type_in(d.amount_entry, "10")
    type_in(d.date_entry, "31.02.2026")
    expect_error(rec, t("invalid_date"), lambda: click(d, t("save_transaction")))
    type_in(d.date_entry, "01.01.0202")
    expect_error(rec, t("check_year", 1970, 2100), lambda: click(d, t("save_transaction")))

    # ── a monthly one since ten years ago (a typo?): asked first, "No" saves nothing ──
    type_in(d.date_entry, f"01.01.{date.today().year - 10}")
    d.recurring_var.set(True)
    questions, before = [], Transaction.select().count()
    yes = messagebox.askyesno
    messagebox.askyesno = lambda title, msg, **k: bool(questions.append(msg))      # "No"
    try:
        click(d, t("save_transaction"))
    finally:
        messagebox.askyesno = yes
    copies = 120 + date.today().month - 1
    assert questions == [t("many_copies", copies, f"01.01.{date.today().year - 10}")]
    assert d.winfo_exists() and Transaction.select().count() == before
    d.recurring_var.set(False)
    type_in(d.date_entry, date.today().strftime("%d.%m.%Y"))
    d.amount_field.currency_var.set("EUR")
    d.amount_field._on_currency()
    type_in(d.amount_field.rate_entry, "")
    expect_error(rec, t("rate_invalid"), lambda: click(d, t("save_transaction")))
    d.destroy()

    # ── Cmd+N from another page ──
    app.nav_buttons["dashboard"].invoke()
    pump(app)
    app._quick_add_transaction()
    d = window(app, AddTransactionDialog)
    type_in(d.amount_entry, "12.30")
    type_in(d.note_entry, "Bus")
    click(d, t("save_transaction"))
    pump(app)
    assert tx("Bus").amount_cents == 1230
    assert type(app.current_frame).__name__ == "TransactionsPage"   # shows the new entry


def _search_and_filters(app, rec):
    app.nav_buttons["transactions"].invoke()
    pump(app)
    page = app.current_frame

    type_in(page.search_entry, "coffee")
    page._on_search()
    assert [x.note for x in page._all_txs] == ["Coffee"]
    page._reset_filters()

    page._on_type_filter(t("income"))
    assert {x.type for x in page._all_txs} == {"income"}
    page._reset_filters()

    page._on_tag_filter("#food")
    assert [x.note for x in page._all_txs] == ["Coffee"]
    page._reset_filters()

    category = tx("Coffee").category
    key = next(k for k, c in page.cat_options.items() if c is not None and c.id == category.id)
    page._on_category_filter(key)
    assert "Coffee" in [x.note for x in page._all_txs]
    page._reset_filters()

    today = date.today().strftime("%d.%m.%Y")
    type_in(page.date_from_entry, today)
    type_in(page.date_to_entry, today)
    click(page, t("apply"))
    assert all(x.date == date.today() for x in page._all_txs)
    type_in(page.date_from_entry, "99.99.2026")
    expect_error(rec, "Invalid 'From' date. Use DD.MM.YYYY", lambda: click(page, t("apply")))
    page._reset_filters()
    assert len(page._all_txs) == Transaction.select().count()


def _edit_and_delete(app, rec, user):
    from services.currency_service import set_rate
    from ui.pages.transactions import EditTransactionDialog
    page = app.current_frame

    # ── amount and note of a plain purchase ──
    page._open_edit_dialog(tx("Coffee"))                 # the ✏️ button of the row
    e = window(app, EditTransactionDialog)
    assert e.amount_entry.get() == "45.50"
    type_in(e.amount_entry, "50")
    type_in(e.note_entry, "Coffee and cake")
    click(e, t("save_changes"))
    pump(app)
    assert tx("Coffee and cake").amount_cents == 5000

    # ── a euro purchase keeps its own rate, even after the saved rate changes ──
    set_rate(user, "EUR", "4.10")
    page = app.current_frame
    page._open_edit_dialog(tx("Vilnius dinner"))
    e = window(app, EditTransactionDialog)
    assert (e.amount_entry.get(), e.amount_field.currency_var.get(), e.amount_field.rate_entry.get()) \
        == ("20.00", "EUR", "3.95")
    type_in(e.amount_entry, "30")
    click(e, t("save_changes"))
    pump(app)
    assert (tx("Vilnius dinner").amount_cents, tx("Vilnius dinner").exchange_rate) == (11850, "3.95")

    # ── ...and can become a plain purchase again ──
    page = app.current_frame
    page._open_edit_dialog(tx("Vilnius dinner"))
    e = window(app, EditTransactionDialog)
    e.amount_field.currency_var.set(user.currency)
    e.amount_field._on_currency()
    type_in(e.amount_entry, "120")
    click(e, t("save_changes"))
    pump(app)
    assert (tx("Vilnius dinner").amount_cents, tx("Vilnius dinner").currency) == (12000, None)

    # ── no category (typical after a CSV import): editing the note doesn't pick one ──
    from services.transaction_service import add_transaction, delete_transaction
    add_transaction(user, "income", 1000000, note="Transfer")
    page = app.current_frame
    page._open_edit_dialog(tx("Transfer"))
    e = window(app, EditTransactionDialog)
    assert e.cat_var.get() == t("uncategorized")
    type_in(e.note_entry, "November transfer")
    click(e, t("save_changes"))
    pump(app)
    assert tx("November transfer").category is None

    # ── ...a category can be set, and removed again ──
    for pick_category in (True, False):
        page = app.current_frame
        page._open_edit_dialog(tx("November transfer"))
        e = window(app, EditTransactionDialog)
        key = next(k for k, c in e.cat_map.items() if (c is not None) == pick_category)
        e.cat_var.set(key)
        click(e, t("save_changes"))
        pump(app)
        assert (tx("November transfer").category is not None) == pick_category
    delete_transaction(tx("November transfer"))

    # ── wrong amount in Edit ──
    page = app.current_frame
    page._open_edit_dialog(tx("Bus"))
    e = window(app, EditTransactionDialog)
    type_in(e.amount_entry, "0")
    expect_error(rec, t("invalid_amount"), lambda: click(e, t("save_changes")))
    e.destroy()

    # ── delete ──
    page = app.current_frame
    page._delete(tx("Bus"))                              # the 🗑 button; "Yes" in the question
    pump(app)
    assert not Transaction.select().where(Transaction.note == "Bus").exists()


def _export_and_import(app, rec, user):
    from ui.pages.transactions import ImportCSVDialog
    page = app.current_frame
    count = Transaction.select().count()

    # ── CSV export: what is on screen ──
    rec.save_path = str(rec.tmp / "export.csv")
    click(page, t("export_csv"))
    with open(rec.save_path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    assert len(rows) == count + 1
    assert rows[0][-4:] == [t("original_amount"), t("currency"), t("exchange_rate"), t("main_currency")]
    assert rec.infos[-1] == t("saved_to", count, rec.save_path)

    # ── PDF report ──
    from ui.components.export_pdf_dialog import ExportPdfDialog
    rec.save_path = str(rec.tmp / "report.pdf")
    click(page, t("export_pdf"))
    d = window(app, ExportPdfDialog)
    today = date.today()
    assert (d.month_var.get(), d.year_var.get()) == (months_list()[today.month - 1], str(today.year))
    click(d, t("save_pdf"))
    pump(app)
    assert os.path.getsize(rec.save_path) > 1000
    assert rec.infos[-1] == t("report_saved", rec.save_path)
    assert find(app, ExportPdfDialog) == []              # done → closed

    # ── a PDF that can't be written: an error, not "saved"; the window stays open ──
    infos = len(rec.infos)
    rec.save_path = str(rec.tmp / "no_such_folder" / "report.pdf")
    click(page, t("export_pdf"))
    d = window(app, ExportPdfDialog)
    click(d, t("save_pdf"))
    rec.expected_errors += 1
    assert len(rec.errors) == rec.expected_errors and "no_such_folder" in rec.errors[-1]
    assert len(rec.infos) == infos
    d.destroy()

    # ── import our own export back (Amount is column 3, Note column 4) ──
    rec.open_path = str(rec.tmp / "export.csv")
    click(page, t("import_csv"))
    d = window(app, ImportCSVDialog)
    click(d, t("choose_file"))
    pump(app)
    headers = d.preview["headers"]
    d.amount_col_var.set(f"3: {headers[3]}")
    d.note_col_var.set(f"4: {headers[4]}")
    d._guess_sign_mode()                                 # what picking the amount column does
    click(d, t("import_btn", d.preview["total_rows"]))
    pump(app)
    # every row is in the app already: nothing is saved, the window asks first
    assert Transaction.select().count() == count
    assert d.skip_duplicates_var.get() and d.review_button.cget("state") == "disabled"
    find(d.review, ctk.CTkCheckBox)[0].toggle()          # "import them anyway"
    click(d.review, t("import_btn", count))
    pump(app)
    assert rec.infos[-1] == t("import_result", count, 0, 0)
    assert Transaction.select().count() == 2 * count

    # the file was recognised: the copies have the category, tags and currency too
    from services.tag_service import get_tag_names_by_transaction
    tags = get_tag_names_by_transaction(user)
    copies = {}
    for row in Transaction.select():
        key = (row.date, row.type, row.amount_cents, row.note, row.category_id, row.currency,
               row.original_amount_cents, row.exchange_rate, tuple(tags.get(row.id, [])))
        copies[key] = copies.get(key, 0) + 1
    assert all(n % 2 == 0 for n in copies.values())
    assert any(key[8] for key in copies)                 # there were tags to lose

    # ── the tick can be removed: then the columns are picked by hand, as for a bank file ──
    rec.open_path = str(rec.tmp / "export.csv")
    click(app.current_frame, t("import_csv"))
    d = window(app, ImportCSVDialog)
    click(d, t("choose_file"))
    pump(app)
    assert d.own_file_var.get()
    assert {menu.cget("state") for menu in d.mapping_inputs} == {"disabled"}
    find(d, ctk.CTkCheckBox)[0].toggle()
    assert {menu.cget("state") for menu in d.mapping_inputs} == {"normal"}
    d.destroy()

    # ── a file with a totals row: Back keeps the choices, then the good rows are saved ──
    totals = rec.tmp / "totals.csv"
    totals.write_text("Date,Amount,Description\n04.11.2026,-9.00,Kiosk\nTotal,-9.00,\n", encoding="utf-8")
    rec.open_path = str(totals)
    click(app.current_frame, t("import_csv"))
    d = window(app, ImportCSVDialog)
    click(d, t("choose_file"))
    pump(app)
    note_column = d.note_col_var.get()
    click(d, t("import_btn", 2))
    pump(app)
    assert not Transaction.select().where(Transaction.note == "Kiosk").exists()
    click(d.review, t("back"))
    pump(app)
    assert d.note_col_var.get() == note_column
    click(d, t("import_btn", 2))
    click(d.review, t("import_btn", 1))
    pump(app)
    assert rec.infos[-1].startswith(t("import_result", 1, 0, 1))
    assert tx("Kiosk").amount_cents == 900

    # ── a statement of a euro card ──
    statement = rec.tmp / "euro.csv"
    statement.write_text("Date,Amount,Description\n02.11.2026,-20.00,Museum\n03.11.2026,-10.50,Taxi\n",
                         encoding="utf-8")
    rec.open_path = str(statement)
    page = app.current_frame
    click(page, t("import_csv"))
    d = window(app, ImportCSVDialog)
    click(d, t("choose_file"))
    pump(app)
    d.file_currency_var.set("EUR")
    d._on_file_currency()
    assert d.file_rate_entry.get() == "4.1"              # the saved rate, editable
    type_in(d.file_rate_entry, "")
    expect_error(rec, t("rate_invalid"), lambda: click(d, t("import_btn", 2)))
    type_in(d.file_rate_entry, "4")
    click(d, t("import_btn", 2))
    pump(app)
    museum, taxi = tx("Museum"), tx("Taxi")
    assert (museum.amount_cents, museum.currency, museum.original_amount_cents) == (8000, "EUR", 2000)
    assert (taxi.amount_cents, taxi.exchange_rate) == (4200, "4")


def _budget(app, rec):
    from ui.pages.budget import SetLimitDialog
    app.nav_buttons["budget"].invoke()
    pump(app)
    page = app.current_frame
    cafe = tx("Coffee and cake").category

    # a limit smaller than what was spent → "exceeded" (used by the notifications later)
    click(page, t("set_limit"))
    d = window(app, SetLimitDialog)
    d.cat_var.set(next(k for k, c in d.cat_map.items() if c.id == cafe.id))
    for limit in ("abc", "0"):
        type_in(d.limit_entry, limit)
        expect_error(rec, t("invalid_limit"), lambda: click(d, t("save_limit")))
    assert Budget.select().count() == 0
    type_in(d.limit_entry, "40")
    click(d, t("save_limit"))
    pump(app)
    assert Budget.get(Budget.category == cafe.id).limit_cents == 4000

    # a second limit, then removed
    page = app.current_frame
    click(page, t("set_limit"))
    d = window(app, SetLimitDialog)
    other = next(k for k, c in d.cat_map.items() if c.id != cafe.id)
    d.cat_var.set(other)
    type_in(d.limit_entry, "100")
    click(d, t("save_limit"))
    pump(app)
    assert Budget.select().count() == 2
    page = app.current_frame
    page._delete_budget(Budget.get(Budget.category == d.cat_map[other].id))   # the ✕ of the row
    pump(app)
    assert Budget.select().count() == 1

    # nothing to copy from last month → a message
    page = app.current_frame
    click(page, t("copy_last_month"))
    assert rec.infos[-1] == t("no_prev_month")

    # another month and back
    page._on_month_change(months_list()[(date.today().month - 2) % 12])
    pump(app)
    page._on_month_change(months_list()[date.today().month - 1])
    pump(app)


def _goals(app, rec):
    from ui.pages.goals import AddGoalDialog, ContributeDialog
    app.nav_buttons["goals"].invoke()
    pump(app)
    page = app.current_frame

    click(page, t("new_goal"))
    d = window(app, AddGoalDialog)
    expect_error(rec, t("goal_name_required"), lambda: click(d, t("create_goal")))
    type_in(d.name_entry, "New laptop")
    type_in(d.amount_entry, "3500")
    type_in(d.deadline_entry, "31.12.2027")
    click(d, t("create_goal"))
    pump(app)
    goal = Goal.get(Goal.name == "New laptop")
    assert goal.target_cents == 350000

    page = app.current_frame
    click(page, t("contribute"))
    d = window(app, ContributeDialog)
    type_in(d.amount_entry, "500")
    click(d, t("contribute_btn"))
    pump(app)
    assert Goal.get_by_id(goal.id).current_cents == 50000

    page = app.current_frame
    page._archive(Goal.get_by_id(goal.id))               # the ✕ of the card; "Yes"
    pump(app)
    assert Goal.get_by_id(goal.id).status == "archived"


def _analytics(app):
    # an expense without a category is in the breakdown, under its own name
    from services.transaction_service import add_transaction, delete_transaction
    unsorted = add_transaction(User.get(), "expense", 2500, note="No category")
    app.nav_buttons["analytics"].invoke()
    pump(app, 300)
    page = app.current_frame
    assert row_of(page, f"💳  {t('uncategorized')}")
    delete_transaction(unsorted)
    page._on_month_change(months_list()[(date.today().month - 2) % 12])
    pump(app, 300)
    page._on_month_change(months_list()[date.today().month - 1])
    pump(app, 300)

    # in the narrowest window the charts shrink instead of being cut off
    size = app.geometry()
    app.geometry("900x600")
    pump(app, 500)
    charts = [w for w in find(page.scroll, tkinter.Canvas) if hasattr(w.master, "grid_columnconfigure")
              and type(w) is tkinter.Canvas and isinstance(w.master, ctk.CTkFrame)]
    assert len(charts) == 3
    for chart in charts:
        assert chart.winfo_x() + chart.winfo_width() <= chart.master.winfo_width()
    app.geometry(size)
    pump(app, 300)


def _archived_category(app, user):
    """An archived category can't be picked any more, but its old purchases keep it."""
    from services.transaction_service import add_transaction, delete_transaction
    from ui.pages.budget import SetLimitDialog
    from ui.pages.transactions import AddTransactionDialog, EditTransactionDialog
    old = Category.create(user=user, name="Hobby", icon="🎨", type="expense", is_archived=True)
    add_transaction(user, "expense", 3000, category=old, note="Paint")

    app.nav_buttons["budget"].invoke()
    pump(app)
    click(app.current_frame, t("set_limit"))
    d = window(app, SetLimitDialog)
    assert "🎨 Hobby" not in d.cat_map
    d.destroy()

    app.nav_buttons["transactions"].invoke()
    pump(app)
    page = app.current_frame
    assert "🎨 Hobby" in page.cat_options                # the filter still finds old purchases
    click(page, t("add_transaction"))
    d = window(app, AddTransactionDialog)
    assert "🎨 Hobby" not in d.cat_map
    d.destroy()

    page._open_edit_dialog(tx("Coffee and cake"))        # somebody else's archived category
    e = window(app, EditTransactionDialog)
    assert "🎨 Hobby" not in e.cat_map
    e.destroy()

    # its own category stays, even next to a new category with the same name
    twin = None
    for with_twin in (False, True):
        if with_twin:
            twin = Category.create(user=user, name="Hobby", icon="🎨", type="expense")
        page._open_edit_dialog(tx("Paint"))
        e = window(app, EditTransactionDialog)
        assert e.cat_var.get() == "🎨 Hobby"
        click(e, t("save_changes"))
        pump(app)
        assert tx("Paint").category_id == old.id

    delete_transaction(tx("Paint"))
    twin.delete_instance()
    old.delete_instance()


def _past_year(app, rec, user):
    """Data of an earlier year can be opened: analytics, budget limits, PDF report."""
    import services.pdf_service as pdf_service
    from services.budget_service import delete_budget, set_budget
    from services.transaction_service import add_transaction, delete_transaction
    from ui.components.export_pdf_dialog import ExportPdfDialog
    cafe = tx("Coffee and cake").category
    old_tx = add_transaction(user, "expense", 7700, category=cafe, tx_date=date(2024, 12, 15), note="Old")
    old_limit = set_budget(user, cafe, 10000, 2024, 12)
    december = months_list()[11]
    # in January "two months ago" is the year before, so the years come from the data
    years = sorted({str(x.date.year) for x in Transaction.select()} | {str(date.today().year)}, reverse=True)

    def year_menu(root):
        [menu] = [m for m in find(root, ctk.CTkOptionMenu) if "2024" in m.cget("values")]
        assert menu.cget("values") == years
        return menu

    app.nav_buttons["analytics"].invoke()
    pump(app, 300)
    page = app.current_frame
    page._on_month_change(december)
    year_menu(page)._dropdown_callback("2024")           # what picking 2024 in the menu does
    pump(app, 300)
    assert (page.year, page.month) == (2024, 12)
    assert row_of(page, f"{cafe.icon}  {cafe.name}")
    assert row_of(page, t("year_overview", 2024))

    app.nav_buttons["budget"].invoke()
    pump(app)
    page = app.current_frame
    page._on_month_change(december)
    year_menu(page)._dropdown_callback("2024")
    pump(app)
    assert any("77" in w.cget("text") and "100" in w.cget("text") for w in find(page.body, ctk.CTkLabel))

    app.nav_buttons["transactions"].invoke()
    pump(app)
    click(app.current_frame, t("export_pdf"))
    d = window(app, ExportPdfDialog)
    d.month_var.set(december)
    year_menu(d)._dropdown_callback("2024")
    asked, real = [], pdf_service.generate_monthly_report
    pdf_service.generate_monthly_report = lambda u, y, m, path: (asked.append((y, m)), real(u, y, m, path))
    try:
        rec.save_path = str(rec.tmp / "december.pdf")
        click(d, t("save_pdf"))
    finally:
        pdf_service.generate_monthly_report = real
    pump(app)
    assert asked == [(2024, 12)] and os.path.getsize(rec.save_path) > 1000

    delete_budget(old_limit)
    delete_transaction(old_tx)


def _settings(app, rec, user):
    app.nav_buttons["settings"].invoke()
    pump(app)
    page = app.current_frame

    # ── profile (same currency → just saved) ──
    type_in(page.name_entry, "Nickolas")
    page.month_start_var.set("10")
    click(page, t("save_profile"))
    assert rec.infos[-1] == t("profile_saved")
    assert (User.get_by_id(user.id).name, User.get_by_id(user.id).month_start) == ("Nickolas", 10)

    # the pages now show the month that starts on the 10th, with its dates
    from services.period_service import month_of, month_range_text
    year, month = month_of(user, date.today())
    dates = month_range_text(user, year, month)
    for name in ("dashboard", "analytics", "budget"):
        app.nav_buttons[name].invoke()
        pump(app, 300)
        page = app.current_frame
        assert any(dates in w.cget("text") for w in find(page, ctk.CTkLabel)), name
        if name != "dashboard":
            assert (page.year, page.month) == (year, month)
            page._on_month_change(months_list()[month % 12])          # the next one in the menu
            pump(app, 300)
            assert any(month_range_text(user, year, month % 12 + 1) in w.cget("text")
                       for w in find(page, ctk.CTkLabel)), name
    app.nav_buttons["settings"].invoke()
    pump(app)
    page = app.current_frame

    # ── rates: change EUR in its row, add USD, delete it ──
    eur_row = row_of(page, "1 EUR =")
    type_in(find(eur_row, ctk.CTkEntry)[0], "4")
    click(eur_row, t("rate_save"))
    pump(app)
    assert ExchangeRate.get(ExchangeRate.currency == "EUR").rate == "4"
    page = app.current_frame
    page.new_rate_code.set("USD")
    type_in(page.new_rate_value, "3.70")
    click(page.new_rate_code.master, t("add"))
    pump(app)
    page = app.current_frame
    click(row_of(page, "1 USD ="), "×")
    pump(app)
    assert not ExchangeRate.select().where(ExchangeRate.currency == "USD").exists()

    # ── own category: add, archive ──
    page = app.current_frame
    expect_error(rec, t("cat_name_required"), lambda: click(page.new_cat_entry.master, t("add")))
    type_in(page.new_cat_entry, "Books")
    click(page.new_cat_entry.master, t("add"))
    pump(app)
    assert Category.get(Category.name == "Books").user_id == user.id
    page = app.current_frame
    click(page, t("archive_category"))
    pump(app)
    assert Category.get(Category.name == "Books").is_archived

    # ── theme and language ──
    page = app.current_frame
    assert page.theme_var.get() == t("dark")             # the saved one, in the user's language
    for name, saved in (("system", "System"), ("light", "Light")):
        page._change_theme(t(name))
        pump(app)
        assert User.get_by_id(user.id).theme == saved
        app.show_page("settings")
        pump(app)
        page = app.current_frame
        assert page.theme_var.get() == t(name)
    assert ctk.get_appearance_mode() == "Light"
    for language, code in (("Deutsch", "de"), ("English", "en")):
        app.current_frame._change_language(language)
        pump(app)
        assert User.get_by_id(user.id).language == code
        assert t("dashboard") in app.nav_buttons["dashboard"].cget("text")

    # ── backup, its folder, notifications ──
    from db.database import DB_PATH
    page = app.current_frame
    backups = os.path.join(os.path.dirname(DB_PATH), "backups")
    before = len(os.listdir(backups)) if os.path.isdir(backups) else 0
    click(page, t("backup_db"))
    assert len(os.listdir(backups)) == before + 1
    click(page, t("open_backup_folder"))
    assert rec.opened_folders == [backups]
    # the month starts on the 10th now: before that day it is still the last month, without a limit
    from services.budget_service import set_budget
    set_budget(user, tx("Coffee and cake").category, 4000, *month_of(user, date.today()))
    click(page, t("test_notifications"))
    assert len(rec.notifications) == 1 and rec.infos[-1].startswith(t("notifications_sent").format(1))


def _change_main_currency(app, rec):
    from services.currency_service import MODE_CONVERT
    from ui.components.change_currency_dialog import ChangeCurrencyDialog
    salary_before = tx("Salary").amount_cents
    museum_eur = tx("Museum").original_amount_cents

    # ── cancel: nothing changes ──
    page = app.current_frame
    page.currency_var.set("EUR")
    click(page, t("save_profile"))
    d = window(app, ChangeCurrencyDialog)
    click(d, t("cancel"))
    pump(app)
    assert page.currency_var.get() == "ILS" and User.get().currency == "ILS"

    # ── convert everything to euro with the saved rate (4) ──
    page.currency_var.set("EUR")
    click(page, t("save_profile"))
    d = window(app, ChangeCurrencyDialog)
    d.mode_var.set(MODE_CONVERT)
    d._on_mode()
    assert d.rate_entry.get() == "4"
    click(d, t("apply"))
    pump(app)
    assert User.get().currency == "EUR"
    assert tx("Salary").amount_cents == salary_before // 4          # 5000 ₪ → 1250 €
    museum = tx("Museum")
    assert (museum.amount_cents, museum.currency) == (museum_eur, None)   # paid in euro → exact

    # ── back to shekels, only the symbol ──
    page = app.current_frame
    page.currency_var.set("ILS")
    click(page, t("save_profile"))
    d = window(app, ChangeCurrencyDialog)
    click(d, t("apply"))                                  # "only the symbol" is the default
    pump(app)
    assert User.get().currency == "ILS"
    assert tx("Salary").amount_cents == salary_before // 4          # numbers untouched

def test_old_data_button(monkeypatch, tmp_path):
    """First screen: "I have data from 1.x" → not found → pick the folder → done."""
    from services.legacy_import_service import NoLegacyData
    from ui.pages import onboarding

    tried, questions, infos, errors = [], [], [], []

    def fake_import(folder):
        tried.append(folder)
        if folder != "right":
            raise NoLegacyData(folder)
    monkeypatch.setattr(onboarding, "import_legacy_data", fake_import)
    monkeypatch.setattr(onboarding, "legacy_data_dir", lambda: "standard")
    monkeypatch.setattr(onboarding.OnboardingWindow, "_result", None)            # run() does it
    monkeypatch.setattr(messagebox, "askyesno", lambda title, text, **kw: questions.append(text) or True)
    monkeypatch.setattr(messagebox, "showinfo", lambda title, text, **kw: infos.append(text))
    monkeypatch.setattr(messagebox, "showerror", lambda title, text, **kw: errors.append(text))
    set_language("en")

    win = onboarding.OnboardingWindow()
    try:
        win.update()
        monkeypatch.setattr(filedialog, "askdirectory", lambda **kw: "")         # cancelled
        click(win, t("have_old_data"))
        assert tried == ["standard"] and "standard" in questions[0]
        assert win.step == 1 and not infos and not errors

        monkeypatch.setattr(filedialog, "askdirectory", lambda **kw: "wrong")
        click(win, t("have_old_data"))
        assert tried[1:] == ["standard", "wrong"] and "wrong" in errors[0]
        assert win.winfo_exists()                                                # can still go on

        monkeypatch.setattr(filedialog, "askdirectory", lambda **kw: "right")
        click(win, t("have_old_data"))
        assert infos == [t("old_data_done")]
        assert onboarding.OnboardingWindow._result is None                       # main.py finds the user
    finally:
        try:
            win.destroy()
        except tkinter.TclError:
            pass                                                                 # closed itself, as it should


# ── Restoring a backup, and an error nobody expected ──────────────────────────

def test_restore_button_and_error_window(rec):
    from db.backup import create_backup
    from db.database import DB_PATH
    from services.transaction_service import add_transaction
    from ui.app import App

    user = User.create(name="Nick", currency="ILS", language="en")
    add_transaction(user, "expense", 100, note="in the backup")
    good = create_backup(DB_PATH)
    add_transaction(user, "expense", 200, note="after it")

    app = App(user)
    app.after(1, lambda: 1 / 0)                          # a button that fails
    pump(app, 50)
    assert len(rec.errors) == 1 and "ZeroDivisionError" in rec.errors[0]

    app.nav_buttons["settings"].invoke()
    pump(app)
    bad = rec.tmp / "bad.db"
    bad.write_bytes(b"not a database" * 100)
    rec.open_path = str(bad)
    click(app.current_frame, t("restore_backup"))
    assert len(rec.errors) == 2 and Transaction.select().count() == 2

    rec.open_path = good
    click(app.current_frame, t("restore_backup"))
    assert rec.infos[-1] == t("restore_done")
    app.mainloop()                                       # ends: the app closes itself
    assert [x.note for x in Transaction.select()] == ["in the backup"]


# ── Our own export and a changed main currency ────────────────────────────────

def test_import_window_checks_the_currency_of_our_own_file(rec, monkeypatch):
    """400 ₪ from an old export must not become 400 €."""
    from services.csv_export_service import export_transactions_csv
    from services.currency_service import MODE_CONVERT, change_main_currency
    from services.transaction_service import add_transaction
    from ui.app import App
    from ui.pages.transactions import ImportCSVDialog

    user = User.create(name="Nick", currency="ILS", language="en")
    add_transaction(user, "expense", 40000, note="rent")
    new_file, old_file = rec.tmp / "new.csv", rec.tmp / "old.csv"
    export_transactions_csv(list(Transaction.select()), str(new_file))
    old_file.write_text("Date,Type,Category,Amount,Note,Tags,Original amount,Currency,Rate\n"
                        "05.03.2026,Expense,Uncategorized,-7.00,kiosk,,,,\n", encoding="utf-8")
    change_main_currency(user, "EUR", MODE_CONVERT, "4")
    set_currency("EUR")

    app = App(user)
    app.nav_buttons["transactions"].invoke()
    pump(app)

    def open_file(path):
        rec.open_path = str(path)
        click(app.current_frame, t("import_csv"))
        d = window(app, ImportCSVDialog)
        click(d, t("choose_file"))
        pump(app)
        return d

    # the file says ILS: refused, with the tick and with the columns picked by hand
    d = open_file(new_file)
    click(d, t("import_btn", 1))
    assert rec.errors == [t("own_file_wrong_currency", "ILS", "EUR")]
    find(d, ctk.CTkCheckBox)[0].toggle()
    click(d, t("import_btn", 1))
    assert len(rec.errors) == 2 and Transaction.select().count() == 1

    # by hand with the right currency: it is found as the one that is here already
    d.file_currency_var.set("ILS")
    d._on_file_currency()
    click(d, t("import_btn", 1))
    pump(app)
    assert d.review_button.cget("state") == "disabled" and Transaction.select().count() == 1
    d.destroy()

    # an older file doesn't say: "No" imports nothing, "Yes" imports
    questions = []
    monkeypatch.setattr(messagebox, "askyesno", lambda title, text, **k: bool(questions.append(text)))
    d = open_file(old_file)
    click(d, t("import_btn", 1))
    assert questions == [t("own_file_ask_currency", "EUR")] and Transaction.select().count() == 1
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    click(d, t("import_btn", 1))
    pump(app)
    assert tx("kiosk").amount_cents == 700
    app.destroy()


# ── A currency without a saved rate ───────────────────────────────────────────

def test_currency_without_a_saved_rate(rec):
    """BYN could not be found in the window before its rate was added in Settings."""
    from services.currency_service import get_rate
    from ui.app import App
    from ui.pages.transactions import AddTransactionDialog, EditTransactionDialog, ImportCSVDialog

    user = User.create(name="Nick", currency="ILS", language="en")
    set_currency("ILS")
    app = App(user)
    app.nav_buttons["transactions"].invoke()
    pump(app)

    def pick(field, code):
        [menu] = [m for m in find(field, ctk.CTkOptionMenu) if "BYN" in m.cget("values")]
        assert code in menu.cget("values")
        field.currency_var.set(code)
        field._on_currency()

    # Add: no rate yet, so it is asked for, and then remembered
    click(app.current_frame, t("add_transaction"))
    d = window(app, AddTransactionDialog)
    type_in(d.amount_entry, "20")
    type_in(d.note_entry, "Minsk")
    pick(d.amount_field, "BYN")
    assert d.amount_field.rate_entry.get() == "" and d.amount_field.hint.cget("text") == t("rate_needed")
    expect_error(rec, t("rate_invalid"), lambda: click(d, t("save_transaction")))
    assert d.winfo_exists() and Transaction.select().count() == 0
    type_in(d.amount_field.rate_entry, "1,10")
    d.amount_field._refresh_hint()
    assert "22.00" in d.amount_field.hint.cget("text")
    click(d, t("save_transaction"))
    pump(app)
    saved = tx("Minsk")
    assert (saved.amount_cents, saved.currency, saved.exchange_rate) == (2200, "BYN", "1.1")
    assert str(get_rate(user, "BYN")) == "1.1"

    # the next time the rate is there; another one is only for that purchase
    click(app.current_frame, t("add_transaction"))
    d = window(app, AddTransactionDialog)
    type_in(d.amount_entry, "10")
    type_in(d.note_entry, "Brest")
    pick(d.amount_field, "BYN")
    assert d.amount_field.rate_entry.get() == "1.1"
    type_in(d.amount_field.rate_entry, "2")
    click(d, t("save_transaction"))
    pump(app)
    assert tx("Brest").amount_cents == 2000 and str(get_rate(user, "BYN")) == "1.1"

    # Edit: a rate deleted in Settings does not come back just because a note is edited
    ExchangeRate.delete().execute()
    e = EditTransactionDialog(app.current_frame, user, tx("Brest"), on_save=lambda: None)
    pump(app)
    type_in(e.note_entry, "Brest 2")
    e._save()
    assert tx("Brest 2").amount_cents == 2000 and get_rate(user, "BYN") is None

    # Import: the same list, and the rate is remembered too
    statement = rec.tmp / "byn.csv"
    statement.write_text("Date,Amount,Description\n02.11.2026,-20.00,Museum\n", encoding="utf-8")
    rec.open_path = str(statement)
    click(app.current_frame, t("import_csv"))
    d = window(app, ImportCSVDialog)
    click(d, t("choose_file"))
    pump(app)
    d.file_currency_var.set("BYN")
    d._on_file_currency()
    assert d.file_rate_entry.get() == ""
    expect_error(rec, t("rate_invalid"), lambda: click(d, t("import_btn", 1)))
    type_in(d.file_rate_entry, "1.2")
    click(d, t("import_btn", 1))
    pump(app)
    assert tx("Museum").amount_cents == 2400 and str(get_rate(user, "BYN")) == "1.2"
    app.destroy()
