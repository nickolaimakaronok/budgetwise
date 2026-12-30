"""
services/user_service.py
Changes to the user's profile.
"""

from models.models import User

THEMES = ("Light", "Dark", "System")     # the names CustomTkinter uses


def set_theme(user: User, theme: str) -> None:
    """Saves the theme. Writes only this column, so an older `user` object can't undo other changes."""
    if theme not in THEMES:
        raise ValueError(f"Unknown theme: {theme}")
    User.update(theme=theme).where(User.id == user.id).execute()
    user.theme = theme
