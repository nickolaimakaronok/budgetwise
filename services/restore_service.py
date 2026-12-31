"""
services/restore_service.py
Is the database usable, which backups are good, and putting one of them back.

Two situations:
  - at startup the database is lost or damaged: main.py offers the newest good backup
  - in Settings the user picks a backup while the app is running
"""

import logging
import os
import re
import shutil
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

from db import data_move, database, migrations
from db.backup import create_backup, default_backup_dir
from utils.i18n import t
from utils.platform_utils import make_private

logger = logging.getLogger(__name__)

SAFETY_PREFIX = "before_restore_"
_STAMP = re.compile(r"(\d{8}_\d{6})(?:_\d+)?\.db$")      # auto_backup_20261113_100500_1.db


MAX_WAIT_SECONDS = 10          # for another program that is writing to the database


class DatabaseInUse(Exception):
    """Another program holds the database, so it can't be replaced now."""


class NotABackup(Exception):
    """The file is not a BudgetWise database, is damaged, or nobody is in it."""


@dataclass
class Backup:
    path: str
    made: datetime
    transactions: int
    language: str


def database_state() -> str:
    """The state of the app's own database — see data_move.database_state."""
    return data_move.database_state(database.DB_PATH)


def read_backup(path: str) -> Backup:
    """Checks a backup without changing it. Raises NotABackup if it can't be used."""
    if os.path.exists(database.DB_PATH) and os.path.exists(path) and os.path.samefile(path, database.DB_PATH):
        raise NotABackup(t("restore_own_file"))
    try:
        # immutable: a backup is a finished file, SQLite must not put -wal files next to it
        con = sqlite3.connect(Path(path).absolute().as_uri() + "?immutable=1", uri=True)
        try:
            data_move.check_database(con)
            columns = [row[1] for row in con.execute("PRAGMA table_info(users)")]
            language = "language" if "language" in columns else "'en'"      # added in 1.7
            user = con.execute(f"SELECT {language} FROM users ORDER BY id").fetchone()
            count = con.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
        finally:
            con.close()
    except (sqlite3.Error, OSError) as e:
        raise NotABackup(str(e)) from e
    if user is None:
        raise NotABackup("The database is empty")

    stamp = _STAMP.search(path)
    try:
        made = datetime.strptime(stamp[1], "%Y%m%d_%H%M%S") if stamp else None
    except ValueError:
        made = None
    return Backup(path, made or datetime.fromtimestamp(os.path.getmtime(path)), count, user[0] or "en")


def newest_backup() -> Optional[Backup]:
    """The newest backup that can be used; one without transactions only if there is nothing better."""
    folder = default_backup_dir(database.DB_PATH)
    if not os.path.isdir(folder):
        return None
    good = []
    for name in os.listdir(folder):
        if name.endswith(".db"):
            try:
                good.append(read_backup(os.path.join(folder, name)))
            except NotABackup:
                continue
    return max(good, key=lambda b: (b.transactions > 0, b.made), default=None)


def restore_backup(path: str) -> None:
    """
    Puts a backup in the place of the database and upgrades it if it is older.
    What was there is kept: a usable database as a backup "before_restore_…", a
    damaged one as budget.db.damaged_…. If anything fails, it is put back.
    """
    read_backup(path)
    db_path = database.DB_PATH
    usable = os.path.exists(db_path) and database_state() != "damaged"
    migrations.db.close()

    part = db_path + ".part"
    try:
        # A plain copy, not data_move.copy_and_check: SQLite wants to write next to
        # the file it opens, and the backup may be on a read-only disk
        shutil.copyfile(path, part)
        make_private(part)
        read_backup(part)
        if usable:
            # Written INTO the open file, not renamed over it: the notification
            # thread has its own connection, and Windows can't replace an open file
            safety = create_backup(db_path, prefix=SAFETY_PREFIX)

            def undo():
                _overwrite(safety, db_path)
            _overwrite(part, db_path)
        else:
            damaged = f"{db_path}.damaged_{datetime.now():%Y%m%d_%H%M%S}"
            data_move.rename_database(db_path, damaged)

            def undo():
                data_move.rename_database(damaged, db_path)
            data_move.rename_database(part, db_path)
        try:
            migrations.run()
        except BaseException:
            migrations.db.close()
            undo()
            raise
    finally:
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(part + suffix):
                os.remove(part + suffix)
    logger.info(f"Database restored from {path}")


def _overwrite(src_path: str, dst_path: str) -> None:
    """
    Replaces everything in dst, or nothing. src.backup() would wait forever for a
    program that holds dst. SQLite calls progress() after every attempt, and an
    exception raised there stops the copy; SQLite then undoes what it has written.
    """
    deadline = time.monotonic() + MAX_WAIT_SECONDS

    def progress(status, _remaining, _total):
        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) and time.monotonic() > deadline:
            raise DatabaseInUse(t("database_busy"))

    src, dst = sqlite3.connect(src_path), sqlite3.connect(dst_path, timeout=0)
    try:
        src.backup(dst, progress=progress)
    finally:
        dst.close()
        src.close()
