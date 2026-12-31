"""
tests/test_legacy_import.py
"I have data from version 1.x" on the first screen of the downloaded app.
Before, a 1.x user who installed 2.x saw an empty app: the built app never
looks into ~/Documents by itself, so that macOS doesn't ask for permission.
Everything happens in pytest's temporary folders — the real data is never touched.
Run with: python -m pytest tests/test_legacy_import.py -v
"""

import os
import sqlite3

import pytest
from peewee import SqliteDatabase

import db.database
import db.migrations as migrations
from db.data_move import MOVED_NAME, NOTE_NAME
from models.models import ALL_MODELS, Category, Transaction, User
from services.legacy_import_service import NoLegacyData, import_legacy_data
from tests.test_migrations import V180_SCHEMA


@pytest.fixture
def old_dir(tmp_path):
    """~/Documents/BudgetWise as version 1.8 left it."""
    folder = tmp_path / "Documents" / "BudgetWise"
    (folder / "backups").mkdir(parents=True)
    (folder / "backups" / "budget_backup_20261020_120000.db").write_bytes(b"manual")
    con = sqlite3.connect(folder / "budget.db")
    con.executescript(V180_SCHEMA)
    con.execute("INSERT INTO users VALUES (1, 'Nick', '', 'ILS', 1, 'ru', '2026-05-01 10:00:00')")
    con.execute("INSERT INTO transactions VALUES (1, 1, 'expense', 450000, NULL, '2026-05-30', 'rent', "
                "'2026-05-01 10:00:00', 0)")
    con.commit()
    con.close()
    return folder


@pytest.fixture
def new_dir(tmp_path, monkeypatch):
    """The first start of 2.x: the database is made, nobody is in it yet."""
    folder = tmp_path / "Application Support" / "BudgetWise"
    folder.mkdir(parents=True)
    path = str(folder / "budget.db")
    new_db = SqliteDatabase(path, pragmas={"journal_mode": "wal", "foreign_keys": 1})
    new_db.bind(ALL_MODELS, bind_refs=False, bind_backrefs=False)
    monkeypatch.setattr(migrations, "db", new_db)
    monkeypatch.setattr(db.database, "DB_PATH", path)
    migrations.run()
    assert User.select().count() == 0
    yield folder
    new_db.close()


def _notes(path):
    con = sqlite3.connect(path)
    try:
        return [row[0] for row in con.execute("SELECT note FROM transactions")]
    finally:
        con.close()


def _nothing_happened(old_dir, new_dir):
    assert _notes(old_dir / "budget.db") == ["rent"]
    assert not (old_dir / MOVED_NAME).exists()
    assert User.select().count() == 0
    assert Category.select().count() == len(migrations.SYSTEM_CATEGORIES)    # the new database works
    assert {name for name in os.listdir(new_dir) if name.startswith("budget.db")} \
        <= {"budget.db", "budget.db-wal", "budget.db-shm"}                   # no leftovers


def test_old_data_is_taken_over(old_dir, new_dir):
    user = import_legacy_data(str(old_dir))

    assert (user.name, user.currency, user.language) == ("Nick", "ILS", "ru")
    assert user.theme == "System"                                            # migrated to 2.x
    assert Transaction.get().note == "rent"
    assert Category.select().count() == len(migrations.SYSTEM_CATEGORIES)
    assert (new_dir / "backups" / "budget_backup_20261020_120000.db").exists()
    # nothing is deleted: the old database is renamed, with a note next to it
    assert _notes(old_dir / MOVED_NAME) == ["rent"]
    assert str(new_dir) in (old_dir / NOTE_NAME).read_text(encoding="utf-8")
    assert not [name for name in os.listdir(new_dir) if name.endswith((".part", ".fresh"))]


def test_next_start_keeps_the_data(old_dir, new_dir):
    import_legacy_data(str(old_dir))
    migrations.run()
    assert (User.get().name, Transaction.select().count()) == ("Nick", 1)


def test_the_documents_folder_itself_can_be_chosen(old_dir, new_dir):
    assert import_legacy_data(str(old_dir.parent)).name == "Nick"


def test_no_database_there(tmp_path, new_dir):
    with pytest.raises(NoLegacyData):
        import_legacy_data(str(tmp_path / "Documents"))
    assert User.select().count() == 0


def test_database_without_a_user(old_dir, new_dir):
    con = sqlite3.connect(old_dir / "budget.db")
    con.execute("DELETE FROM users")
    con.commit()
    con.close()
    with pytest.raises(NoLegacyData):
        import_legacy_data(str(old_dir))
    _nothing_happened(old_dir, new_dir)


def test_some_other_database(old_dir, new_dir):
    (old_dir / "budget.db").unlink()
    con = sqlite3.connect(old_dir / "budget.db")
    con.execute("CREATE TABLE something (id INTEGER)")
    con.close()
    with pytest.raises(NoLegacyData):
        import_legacy_data(str(old_dir))
    assert (old_dir / "budget.db").exists() and User.select().count() == 0


def test_broken_database(old_dir, new_dir):
    garbage = b"this is not a database " * 100
    (old_dir / "budget.db").write_bytes(garbage)
    with pytest.raises(sqlite3.DatabaseError):
        import_legacy_data(str(old_dir))
    assert (old_dir / "budget.db").read_bytes() == garbage
    assert User.select().count() == 0


def test_failed_migration_puts_everything_back(old_dir, new_dir, monkeypatch):
    def fail():
        raise RuntimeError("disk full")
    monkeypatch.setattr(migrations, "seed_categories", fail)
    with pytest.raises(RuntimeError):
        import_legacy_data(str(old_dir))
    _nothing_happened(old_dir, new_dir)


def test_existing_data_is_never_replaced(old_dir, new_dir):
    User.create(name="Somebody", currency="USD")
    with pytest.raises(RuntimeError):
        import_legacy_data(str(old_dir))
    assert User.get().name == "Somebody"
    assert _notes(old_dir / "budget.db") == ["rent"]


def test_old_folder_that_cannot_be_tidied(old_dir, new_dir, monkeypatch):
    """No write access to ~/Documents: the data is taken over anyway."""
    import db.data_move as data_move

    def denied(*args):
        raise PermissionError("Operation not permitted")
    monkeypatch.setattr(data_move, "_retire_old_database", denied)
    assert import_legacy_data(str(old_dir)).name == "Nick"
    assert _notes(old_dir / "budget.db") == ["rent"]


def test_main_starts_with_the_old_user(old_dir, new_dir, monkeypatch):
    """The window closes without a result when the old data was taken over."""
    import main
    from ui.pages.onboarding import OnboardingWindow
    monkeypatch.setattr(OnboardingWindow, "run", lambda: import_legacy_data(str(old_dir)) and None)
    assert main._get_or_create_user().name == "Nick"
    assert User.select().count() == 1


def test_main_exits_if_onboarding_was_closed(new_dir, monkeypatch):
    import main
    from ui.pages.onboarding import OnboardingWindow
    monkeypatch.setattr(OnboardingWindow, "run", lambda: None)
    assert main._get_or_create_user() is None


def test_texts_are_translated():
    from utils.i18n import TRANSLATIONS
    for key in ("have_old_data", "old_data_failed", "old_data_choose", "old_data_done"):
        texts = [TRANSLATIONS[lang][key] for lang in ("en", "ru", "de")]
        assert len(set(texts)) == 3
        assert len({text.count("{}") for text in texts}) == 1
