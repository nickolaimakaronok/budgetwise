"""
services/legacy_import_service.py
"I have data from version 1.x" on the first screen.

Versions up to 1.8 kept the database in ~/Documents/BudgetWise. The built app
never looks there by itself: macOS would ask every new user for permission.
Here the user asked for it, so the question makes sense.
"""

import os

from db import data_move, migrations
from db.data_move import NoLegacyData          # noqa: F401 — for the callers
from models.models import User


def import_legacy_data(folder: str) -> User:
    """
    Takes over the 1.x database in `folder` (or in its BudgetWise subfolder)
    and returns its user. Only while the new database has no user yet.

    Raises NoLegacyData if there is no 1.x data; other exceptions if it can't be
    read or upgraded. In every case the old data and the new database stay as
    they were.
    """
    from db.database import DB_PATH            # read now: tests point it elsewhere

    if User.select().exists():
        raise RuntimeError("There is data in the app already")

    inner = os.path.join(folder, "BudgetWise")
    if not os.path.exists(os.path.join(folder, data_move.DB_NAME)) and os.path.isdir(inner):
        folder = inner

    def upgrade():
        try:
            migrations.run()
        finally:
            migrations.db.close()

    migrations.db.close()                      # the file is about to be replaced
    data_move.replace_fresh_database(folder, os.path.dirname(DB_PATH), upgrade)
    return User.select().first()
