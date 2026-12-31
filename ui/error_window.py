"""
ui/error_window.py
What happens when a button fails in a way nobody expected.

Tk only prints such an error to the terminal. The built app has none, so the
button seemed to do nothing. Now the error goes to the log and the user sees it.
"""

import logging
from tkinter import TclError, messagebox

from utils.i18n import t
from utils.logging_config import LOG_FILE

logger = logging.getLogger(__name__)

_open = False


def report_error(exc_type, exc, tb) -> None:
    """For report_callback_exception of the main windows: Tk calls it for every failed callback."""
    global _open
    logger.error("Unexpected error", exc_info=(exc_type, exc, tb))
    # TclError: a late callback of a window that is closed already, nothing to tell the user.
    # _open: an error that repeats must not open a hundred windows
    if _open or issubclass(exc_type, TclError):
        return
    _open = True
    try:
        messagebox.showerror(t("error"), t("unexpected_error", exc_type.__name__, LOG_FILE))
    finally:
        _open = False
