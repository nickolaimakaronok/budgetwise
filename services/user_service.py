"""
services/user_service.py
Changes to the user's profile.
"""

import re

from models.models import Category, User
from services.currency_service import normalize_currency_code
from utils.i18n import TRANSLATIONS

THEMES = ("Light", "Dark", "System")     # the names CustomTkinter uses


def set_theme(user: User, theme: str) -> None:
    """Saves the theme. Writes only this column, so an older `user` object can't undo other changes."""
    if theme not in THEMES:
        raise ValueError(f"Unknown theme: {theme}")
    User.update(theme=theme).where(User.id == user.id).execute()
    user.theme = theme


def repair_profile(user: User) -> None:
    """
    Replaces settings the app can't work with. The windows never save such
    values, but a database taken over from another computer may have them.
    """
    fixed = {}
    if not 1 <= user.month_start <= 28:
        fixed["month_start"] = 1
    if user.theme not in THEMES:
        fixed["theme"] = "System"
    if user.language not in TRANSLATIONS:
        fixed["language"] = "en"
    try:
        normalize_currency_code(user.currency)
    except ValueError:
        fixed["currency"] = "USD"
    if fixed:
        User.update(**fixed).where(User.id == user.id).execute()
        for name, value in fixed.items():
            setattr(user, name, value)

    for cat in Category.select():
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", cat.color):          # the charts can't draw it
            Category.update(color=Category.color.default).where(Category.id == cat.id).execute()
