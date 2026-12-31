"""
services/category_service.py
Categories for the drop-down lists.
"""

from collections import Counter
from typing import Optional

from models.models import Category, User
from utils.i18n import t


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


def category_labels(categories: list[Category], own: Optional[Category] = None) -> dict[str, Category]:
    """
    {"🍞 Food": <Category>} for a drop-down list, in the same order. Categories
    with the same icon and name get their type, and a number if that is not
    enough: "🎁 Gift (Income) 2" — otherwise only one of them could be picked.
    own: the category of the transaction being edited; it keeps its plain name.
    """
    names = Counter(f"{c.icon} {c.name}" for c in categories)
    labels = {}
    for c in categories:
        label = f"{c.icon} {c.name}"
        if names[label] > 1 and c != own:
            label += f" ({t('type_income') if c.type == 'income' else t('type_expense')})"
        unique, n = label, 2
        while unique in labels:
            unique, n = f"{label} {n}", n + 1
        labels[unique] = c
    return labels
