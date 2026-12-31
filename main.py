"""
main.py
Entry point for BudgetWise.
──────────────────────────────────────────────────────────────
WHAT CHANGED for v1.8.0 (onboarding):

1. Added _get_or_create_user() — checks if User exists in DB
2. If no user → runs OnboardingWindow.run() to collect name/currency/language
3. Creates User in DB with onboarding data
4. Sets i18n language from user.language BEFORE building the app
5. If user exists → business as usual
──────────────────────────────────────────────────────────────
"""

import sys
import logging
from datetime import date

from utils.logging_config import setup_logging, LOG_FILE

setup_logging(debug=False)
logger = logging.getLogger(__name__)

from db.database import db
from db.migrations import run as run_migrations
from models.models import User
from services import restore_service
from services.user_service import repair_profile
from utils.i18n import set_language, t
from utils.formatters import format_date, set_currency
from utils import smoke_test


def _get_or_create_user() -> User | None:
    """
    Returns the existing user or runs onboarding to create one.
    Returns None if user closed onboarding without finishing.
    """
    # Check if a user already exists
    user = User.select().first()

    if user is not None:
        return user

    # Self-check of the built app (release workflow) — no onboarding window
    if smoke_test.enabled():
        return User.create(name="Smoke Test", currency="USD", language="en")

    # ── No user → show onboarding ─────────────────────────────────────────
    logger.info("No user found — launching onboarding")

    from ui.pages.onboarding import OnboardingWindow
    result = OnboardingWindow.run()

    # "I have data from version 1.x": its user is in the database now
    user = User.select().first()
    if user is not None:
        return user

    if result is None:
        # User closed the window without finishing
        logger.info("Onboarding cancelled by user")
        return None

    # Create user with onboarding data
    with db:
        user = User.create(
            name=result["name"],
            currency=result["currency"],
            language=result["language"],
        )
    logger.info(
        f"Created user {user.id} "
        f"(currency={user.currency}, language={user.language})"
    )

    return user


def _show_startup_error(error: Exception) -> None:
    """The .app has no terminal — without this window a failed start shows nothing at all."""
    from tkinter import Tk, messagebox
    root = Tk()
    root.withdraw()
    messagebox.showerror(
        "BudgetWise",
        f"BudgetWise could not open its data:\n\n{error}\n\nDetails: {LOG_FILE}",
    )
    root.destroy()


def _ask(question: str) -> bool:
    """A yes/no question before the main window exists."""
    from tkinter import Tk, messagebox
    root = Tk()
    root.withdraw()
    try:
        return messagebox.askyesno("BudgetWise", question)
    finally:
        root.destroy()


def _offer_restore() -> None:
    """If the database is lost or damaged and there is a good backup, offers to put it back."""
    state = restore_service.database_state()
    if state == "ok" or smoke_test.enabled():
        return
    backup = restore_service.newest_backup()
    if backup is None:
        return                                   # a new user, or nothing to offer
    set_language(backup.language)
    if _ask(t("start_damaged" if state == "damaged" else "start_empty",
              backup.made.strftime("%d.%m.%Y %H:%M"), backup.transactions)):
        restore_service.restore_backup(backup.path)


# So many missed monthly transactions mean a long break, or a clock that is years ahead
MISSED_WITHOUT_ASKING = 12


def _create_recurring(user: User) -> None:
    from services.transaction_service import count_due_copies, create_recurring_for_month
    today = date.today()
    due = count_due_copies(user, today.year, today.month)
    if due > MISSED_WITHOUT_ASKING and not _ask(t("clock_question", format_date(today), due)):
        logger.info("Recurring transactions not created: the date is wrong")
        return
    created = create_recurring_for_month(user, today.year, today.month)
    if created:
        logger.info(f"Created {created} recurring transactions for {today.month}/{today.year}")


def main():
    """Any error on the way to the main window is shown, not only one of the database."""
    try:
        _start()
    except Exception as e:
        logger.exception("BudgetWise could not start")
        _show_startup_error(e)
        sys.exit(1)


def _start():
    # 1. Move data from ~/Documents if needed, run migrations (creates tables + seeds categories)
    _offer_restore()
    run_migrations()

    # 2. Get or create user (may show onboarding)
    user = _get_or_create_user()
    if user is None:
        logger.info("No user — exiting")
        sys.exit(0)

    # 3. Set language and currency from user profile
    repair_profile(user)
    set_language(user.language)
    set_currency(user.currency)

    # 4. Process recurring transactions for current month
    _create_recurring(user)

    # 5. Start notification worker
    from utils.notifications import start_notification_worker
    start_notification_worker(user)

    # 6. Launch the app
    from ui.app import App
    app = App(user)
    if smoke_test.enabled():
        smoke_test.schedule(app)
    app.mainloop()

    if smoke_test.enabled():
        sys.exit(1 if smoke_test.errors else 0)


if __name__ == "__main__":
    main()
