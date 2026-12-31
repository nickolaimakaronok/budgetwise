"""
tests/test_restore.py
A lost or damaged database: the app finds the backups, offers the newest good
one and can put it back. Also: what the log and the file permissions give away.
Run with: python -m pytest tests/test_restore.py -v
"""

import glob
import logging
import os
import sqlite3
import stat
import sys
from datetime import date

import pytest

import db.database as database
from db import migrations
from db.backup import create_backup
from models.models import ALL_MODELS, Category, Transaction, User
from services import restore_service as rs
from services.goal_service import add_goal, contribute_to_goal
from services.tag_service import get_or_create_tag
from services.transaction_service import add_transaction, create_recurring_for_month
from services.user_service import repair_profile


@pytest.fixture
def path(tmp_path, monkeypatch):
    """A real database file of its own, as after the first start."""
    old = database.db.database
    new = str(tmp_path / "data" / "budget.db")
    os.makedirs(os.path.dirname(new))
    database.db.close()
    database.db.bind(ALL_MODELS, bind_refs=False, bind_backrefs=False)
    database.db.init(new)
    monkeypatch.setattr(database, "DB_PATH", new)
    migrations.run()
    yield new
    database.db.close()
    database.db.init(old)


def _use(n=1):
    user = User.select().first() or User.create(name="Nick", currency="ILS", language="ru")
    for i in range(n):
        add_transaction(user, "expense", 100, None, date(2026, 1, 1), note=f"n{i}")
    return user


def _lose(path, content=None):
    database.db.close()
    for f in glob.glob(path + "*"):
        os.remove(f)
    if content is not None:
        with open(path, "wb") as f:
            f.write(content)


# ── Which state the database is in ──

def test_state(path):
    assert rs.database_state() == "empty"                # tables, but nobody uses it yet
    _use()
    database.db.close()
    assert rs.database_state() == "ok"
    whole = open(path, "rb").read()
    _lose(path, b"hello" * 1000)
    assert rs.database_state() == "damaged"
    _lose(path, whole[:len(whole) // 2])
    assert rs.database_state() == "damaged"
    _lose(path, b"")
    assert rs.database_state() == "empty"
    _lose(path)
    assert rs.database_state() == "empty"
    assert not os.path.exists(path)                      # looking must not create it


# ── Backups ──

def test_newest_backup_skips_empty_and_broken_ones(path):
    assert rs.newest_backup() is None
    _use(3)
    database.db.close()
    good = create_backup(path)
    folder = os.path.dirname(good)
    open(os.path.join(folder, "auto_backup_20990101_000000.db"), "wb").write(b"garbage" * 500)
    open(os.path.join(folder, "auto_backup_20990102_000000.db"), "wb").close()
    found = rs.newest_backup()
    assert (found.path, found.transactions, found.language) == (good, 3, "ru")


@pytest.mark.parametrize("content", [None, b"", b"hello" * 1000])
def test_starting_without_a_good_database_does_not_push_backups_out(path, content):
    _use()
    database.db.close()
    good = create_backup(path, prefix="auto_backup_")
    before = sorted(os.listdir(os.path.dirname(good)))
    for _ in range(12):
        _lose(path, content)
        try:
            migrations.run()
        except Exception:
            pass
    assert sorted(os.listdir(os.path.dirname(good))) == before


def test_failed_backup_leaves_no_file(path):
    _lose(path, b"hello" * 1000)
    with pytest.raises(sqlite3.DatabaseError):
        create_backup(path)
    assert os.listdir(os.path.join(os.path.dirname(path), "backups")) == []


# ── Putting one back ──

@pytest.mark.parametrize("content", [None, b"hello" * 1000])
def test_restore_after_the_database_was_lost(path, content):
    _use(3)
    database.db.close()
    good = create_backup(path)
    _lose(path, content)
    rs.restore_backup(good)
    assert Transaction.select().count() == 3 and User.get().name == "Nick"
    kept = glob.glob(path + ".damaged_*")
    assert len(kept) == (1 if content else 0)            # the broken file is not thrown away


def test_restore_while_the_app_is_running(path):
    _use(3)
    good = create_backup(path)
    _use(2)
    other = sqlite3.connect(path)                        # the notification thread has its own connection
    assert other.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 5
    try:
        rs.restore_backup(good)
        assert Transaction.select().count() == 3
        assert other.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 3
    finally:
        other.close()
    [safety] = glob.glob(os.path.join(os.path.dirname(good), "before_restore_*.db"))
    assert rs.read_backup(safety).transactions == 5      # the restore itself can be undone


def test_failed_restore_changes_nothing(path, monkeypatch):
    _use(3)
    good = create_backup(path)
    _use(2)

    def fail():
        raise RuntimeError("no space")
    monkeypatch.setattr(migrations, "run", fail)
    with pytest.raises(RuntimeError):
        rs.restore_backup(good)
    assert Transaction.select().count() == 5


def test_a_file_that_is_no_backup_is_refused(path, tmp_path):
    _use(3)
    bad = tmp_path / "photo.db"
    bad.write_bytes(b"not a database" * 100)
    with pytest.raises(rs.NotABackup):
        rs.restore_backup(str(bad))
    assert Transaction.select().count() == 3


def test_a_database_with_a_program_inside_is_refused(path):
    _use(3)
    database.db.close()
    evil = create_backup(path)
    con = sqlite3.connect(evil)
    con.execute("CREATE TRIGGER t AFTER INSERT ON transactions BEGIN DELETE FROM transactions; END")
    con.commit()
    con.close()
    with pytest.raises(rs.NotABackup):
        rs.restore_backup(evil)

    from services.legacy_import_service import import_legacy_data
    old = os.path.join(os.path.dirname(path), "old")
    os.makedirs(old)
    os.replace(evil, os.path.join(old, "budget.db"))
    _lose(path)
    migrations.run()
    with pytest.raises(sqlite3.DatabaseError):
        import_legacy_data(old)


# ── At startup ──

@pytest.fixture
def asked(monkeypatch):
    """main.py with the question window replaced: asked.answer is what the user presses."""
    import main

    class Asked(list):
        answer = True
    questions = Asked()
    monkeypatch.setattr(main, "_ask", lambda text: questions.append(text) or questions.answer)
    return questions


def test_startup_offers_the_backup(path, asked):
    import main
    from utils.i18n import set_language
    main._offer_restore()                                # a new user: nothing to ask
    _use(3)
    main._offer_restore()                                # all is well
    assert asked == []
    database.db.close()
    create_backup(path)
    _lose(path)
    try:
        asked.answer = False
        main._offer_restore()
        assert len(asked) == 1 and not os.path.exists(path)
        asked.answer = True
        main._offer_restore()
        assert Transaction.select().count() == 3
        assert "копия" in asked[-1]      # in the user's language
    finally:
        set_language("en")


def test_a_clock_years_ahead_is_noticed(path, asked, monkeypatch):
    import main
    user = _use(0)
    add_transaction(user, "expense", 1, None, date(2026, 12, 5), is_recurring=True)

    class Future(date):
        @classmethod
        def today(cls):
            return cls(2099, 1, 1)
    monkeypatch.setattr(main, "date", Future)
    asked.answer = False
    main._create_recurring(user)
    assert len(asked) == 1 and Transaction.select().count() == 1

    monkeypatch.setattr(Future, "today", classmethod(lambda cls: cls(2027, 2, 1)))
    main._create_recurring(user)                         # two months: no question
    assert len(asked) == 1 and Transaction.select().count() == 3


# ── A profile from a foreign file ──

def test_impossible_settings_are_repaired(path):
    user = User.create(name="N", currency="<b>", language="zz", theme="x", month_start=31)
    cat = Category.create(user=user, name="c", color="red; drop")
    repair_profile(user)
    user = User.get()
    assert (user.currency, user.language, user.theme, user.month_start) == ("USD", "en", "System", 1)
    assert Category.get_by_id(cat.id).color == "#64748B"

    good = User.create(name="G", currency="PLN", language="de", theme="Dark", month_start=28)
    repair_profile(good)
    good = User.get_by_id(good.id)
    assert (good.currency, good.language, good.theme, good.month_start) == ("PLN", "de", "Dark", 28)


# ── What others can see ──

def test_log_has_no_personal_data(path, caplog):
    caplog.set_level(logging.DEBUG)
    user = _use()
    contribute_to_goal(add_goal(user, "SECRET goal", 10), 10)
    get_or_create_tag(user, "secret-tag")
    add_transaction(user, "expense", 98765, None, date(2026, 1, 1), note="SECRET note", is_recurring=True)
    create_recurring_for_month(user, 2026, 2)
    # peewee is silenced in setup_logging, which the tests don't call
    text = " ".join(r.getMessage() for r in caplog.records if r.name != "peewee").lower()
    assert "created goal" in text and "secret" not in text and "98765" not in text


@pytest.mark.skipif(sys.platform.startswith("win"), reason="Windows has no such permissions")
def test_files_are_only_for_their_owner(path):
    _use()
    backup = create_backup(path)
    migrations.run()
    for f in (path, backup):
        assert stat.S_IMODE(os.stat(f).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(os.path.dirname(backup)).st_mode) == 0o700


def test_log_does_not_grow_forever():
    from logging.handlers import RotatingFileHandler
    from utils.logging_config import file_handler
    handler = file_handler()
    handler.close()
    assert isinstance(handler, RotatingFileHandler) and handler.maxBytes and handler.backupCount


# ── Second audit ──

def test_restore_does_not_wait_forever_for_another_program(path, monkeypatch):
    import threading
    _use(3)
    good = create_backup(path)
    _use(2)
    monkeypatch.setattr(rs, "MAX_WAIT_SECONDS", 0.5)
    other = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    other.execute("BEGIN IMMEDIATE")                     # an editor with changes that are not saved
    safety_net = threading.Timer(15, other.rollback)     # so that the old code fails instead of hanging
    safety_net.start()
    try:
        with pytest.raises(rs.DatabaseInUse):
            rs.restore_backup(good)
    finally:
        safety_net.cancel()
        other.close()
    assert Transaction.select().count() == 5
    assert glob.glob(path + ".part*") == []
    rs.restore_backup(good)                              # the other program is closed: works
    assert Transaction.select().count() == 3


@pytest.mark.skipif(sys.platform.startswith("win"), reason="folder permissions work differently on Windows")
def test_restore_from_a_read_only_folder(path, tmp_path):
    import shutil
    _use(3)
    usb = tmp_path / "usb"
    usb.mkdir()
    copy = str(usb / "backup.db")
    shutil.copy(create_backup(path), copy)
    _use(2)
    os.chmod(copy, 0o400)
    os.chmod(usb, 0o500)
    try:
        rs.restore_backup(copy)
    finally:
        os.chmod(usb, 0o700)
    assert Transaction.select().count() == 3
    _use(1)                                              # and the database can be written to
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_the_database_in_use_is_not_a_backup(path):
    from utils.i18n import t
    _use(3)
    with pytest.raises(rs.NotABackup) as error:
        rs.read_backup(path)
    assert str(error.value) == t("restore_own_file")
    assert Transaction.select().count() == 3
