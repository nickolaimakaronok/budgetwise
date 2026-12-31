"""
services/category_service.py
Categories for the drop-down lists.
"""

from typing import Optional

from models.models import Category, User


def get_active_categories(user: User, type: Optional[str] = None) -> list[Category]:
    """
    System categories and the user's own ones, sorted by name, without archived.
    With type ("expense" / "income") — only categories of that type.
    """
    query = Category.select().where(
        (Category.user == user) | (Category.user.is_null()),
        Category.is_archived == False,
    )
    if type:
        query = query.where(Category.type == type)
    return list(query.order_by(Category.name))
