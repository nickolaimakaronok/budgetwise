"""
tests/test_theme.py
The theme picked in Settings is saved in the user's profile.
Before, it was only applied to the open window and forgotten on exit.
Run with: python -m pytest tests/test_theme.py -v
"""

import pytest
from peewee import SqliteDatabase

from models.models import ALL_MODELS, User
from services.user_service import set_theme

test_db = SqliteDatabase(":memory:")


@pytest.fixture(autouse=True)
def setup_db():
    test_db.bind(ALL_MODELS, bind_refs=False, bind_backrefs=False)
    test_db.connect()
    test_db.create_tables(ALL_MODELS)
    yield
    test_db.drop_tables(ALL_MODELS)
    test_db.close()


def test_new_user_follows_the_system():
    assert User.create(name="Nick", currency="USD").theme == "System"


@pytest.mark.parametrize("theme", ["Light", "Dark", "System"])
def test_theme_is_saved(theme):
    user = User.create(name="Nick", currency="USD")
    set_theme(user, theme)
    assert (user.theme, User.get_by_id(user.id).theme) == (theme, theme)


def test_only_the_theme_is_written():
    """The page may hold an older copy of the user — it must not undo other changes."""
    user = User.create(name="Nick", currency="USD")
    User.update(name="Nickolas").where(User.id == user.id).execute()
    set_theme(user, "Dark")
    assert User.get_by_id(user.id).name == "Nickolas"


def test_unknown_theme_is_rejected():
    user = User.create(name="Nick", currency="USD")
    with pytest.raises(ValueError):
        set_theme(user, "Тёмная")                    # the text of the button, not the value
    assert User.get_by_id(user.id).theme == "System"
