"""
utils/logging_config.py
Centralized logging configuration for BudgetWise.
Replaces all print() calls with proper logging.

Log levels:
  DEBUG   — detailed info for development
  INFO    — normal app events (goal created, backup saved)
  WARNING — something unexpected but not critical
  ERROR   — something failed
"""

import logging
import os
import sys
from logging.handlers import RotatingFileHandler

from utils.platform_utils import app_data_dir, make_private

# Log file location — same folder as the database
LOG_DIR  = app_data_dir()
LOG_FILE = os.path.join(LOG_DIR, "budgetwise.log")


MAX_LOG_BYTES = 1_000_000      # then it becomes budgetwise.log.1 and a new one starts


def file_handler() -> logging.Handler:
    """
    Writes to budgetwise.log, two files of 1 MB at most. The log may be sent to
    somebody for help: names, notes and amounts must not be logged, only ids.
    """
    return RotatingFileHandler(LOG_FILE, maxBytes=MAX_LOG_BYTES, backupCount=1, encoding="utf-8")


def setup_logging(debug: bool = False) -> None:
    """
    Sets up logging for the entire application.
    Call once at the start of main.py before anything else.

    Args:
        debug: If True, sets level to DEBUG (very verbose).
               If False, sets level to INFO (normal).
    """
    os.makedirs(LOG_DIR, exist_ok=True)

    level = logging.DEBUG if debug else logging.INFO

    # Format: 2025-03-21 10:30:00 | INFO     | module_name | message
    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # ── File handler — writes to budgetwise.log ───────────────────────────────
    to_file = file_handler()
    to_file.setFormatter(formatter)
    to_file.setLevel(level)
    make_private(LOG_FILE)

    # ── Root logger — applies to all modules ─────────────────────────────────
    root_logger = logging.getLogger()
    root_logger.setLevel(level)
    root_logger.addHandler(to_file)

    # ── Console handler — prints to terminal ──────────────────────────────────
    # The built Windows app has no terminal at all (sys.stderr is None there)
    if sys.stderr is not None:
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(formatter)
        console_handler.setLevel(level)
        root_logger.addHandler(console_handler)

    # In debug mode peewee writes every query with its values: notes, names, amounts
    logging.getLogger("peewee").setLevel(logging.WARNING)

    logging.info(f"Logging started → {LOG_FILE}")