"""
services/transaction_service.py
All business logic for creating, reading, updating and deleting transactions.
UI never touches the database directly — it only calls functions from here.
"""

import calendar
from datetime import date
from datetime import date as date_type
from typing import Optional

import logging
logger = logging.getLogger(__name__)
from peewee import JOIN, fn
from models.models import Transaction, Category, User
from db.database import db
from utils.formatters import MAX_CENTS

# Default for update_transaction(category=...): "not passed, leave it as it is".
# None can't mean that — for a category None is a real value: "no category".
_UNCHANGED = object()


# A date outside these years is a typo: 0202 or 9999 instead of 2026
MIN_YEAR, MAX_YEAR = 1970, 2100


def check_year(d: date_type) -> None:
    """Raises ValueError if the year can't be right."""
    if not MIN_YEAR <= d.year <= MAX_YEAR:
        raise ValueError(f"The year must be between {MIN_YEAR} and {MAX_YEAR}: {d.year}")


def _check_amount(cents: int) -> None:
    if cents <= 0:
        raise ValueError("Amount must be greater than zero")
    if cents > MAX_CENTS:
        raise ValueError("The amount is too big")


def _first_of_month(d: date_type) -> date_type:
    """date(2026, 11, 23) → date(2026, 11, 1)"""
    return date(d.year, d.month, 1)


def _add_months(d: date_type, n: int) -> date_type:
    """First day of the month n months after d's month: (2026-11-23, 2) → 2027-01-01."""
    idx = d.year * 12 + (d.month - 1) + n
    return date(idx // 12, idx % 12 + 1, 1)


def add_transaction(
    user: User,
    type: str,
    amount_cents: int,
    category: Optional[Category] = None,
    tx_date: Optional[date_type] = None,
        note: str = "",
        is_recurring: bool = False,
        currency: Optional[str] = None,
        original_amount_cents: Optional[int] = None,
        exchange_rate: Optional[str] = None,
    ) -> Transaction:
    """
    Creates and saves a new transaction.
    With is_recurring=True it becomes the TEMPLATE of a monthly series:
    copies for the following months are made by create_recurring_for_month().
    The three currency fields are filled by
    currency_service.add_transaction_in_currency() — amount_cents is then
    already converted to the main currency.


Usage:
    tx = add_transaction(user, "expense", 50000, category=groceries_cat)
    # → saves a 500.00 expense to the database
"""
    _check_amount(amount_cents)
    if type not in ("income", "expense"):
        raise ValueError("Type must be 'income' or 'expense'")

    tx_date = tx_date or date_type.today()
    check_year(tx_date)
    # not "with db": that closes the database at the end, which fails inside a
    # bigger transaction (a CSV import saves all its rows or none)
    with Transaction._meta.database.atomic():
        tx = Transaction.create(
            user=user,
            type=type,
            amount_cents=amount_cents,
            category=category,
            date=tx_date,
            note=note.strip(),
            is_recurring=is_recurring,
            # the template itself already covers its own month
            recurring_last_month=_first_of_month(tx_date) if is_recurring else None,
            currency=currency,
            original_amount_cents=original_amount_cents,
            exchange_rate=exchange_rate,
        )
        return tx


def get_transactions(
    user: User,
    date_from: Optional[date_type] = None,
    date_to: Optional[date_type] = None,
    type: Optional[str] = None,
    category: Optional[Category] = None,
    limit: Optional[int] = None,
) -> list[Transaction]:
    """
    Returns a filtered list of transactions, newest first.
    No limit by default — callers that only need a few rows
    (the dashboard) pass one explicitly.
    The category is loaded in the same query (JOIN), so reading
    tx.category costs no extra query per row.

    Usage:
        txs = get_transactions(user, date_from=date(2025,3,1))
        txs = get_transactions(user, type="expense", category=groceries_cat)
    """
    query = (
        Transaction
        .select(Transaction, Category)
        .join(Category, JOIN.LEFT_OUTER)     # LEFT: keep rows without a category
        .where(Transaction.user == user)
        .order_by(Transaction.date.desc(), Transaction.created_at.desc(), Transaction.id.desc())
    )

    if date_from:
        query = query.where(Transaction.date >= date_from)
    if date_to:
        query = query.where(Transaction.date <= date_to)
    if type:
        query = query.where(Transaction.type == type)
    if category:
        query = query.where(Transaction.category == category)
    if limit is not None:
        query = query.limit(limit)

    return list(query)


def filter_transactions(
    user: User,
    date_from: Optional[date_type] = None,
    date_to: Optional[date_type] = None,
    type: Optional[str] = None,
    category: Optional[Category] = None,
    tag=None,
    search: str = "",
) -> list[Transaction]:
    """
    Everything the Transactions page filters by, in one place:
    date range, type, category, tag and the search box. No row limit.

    Each returned transaction gets a `tag_names` attribute (list of str),
    loaded for ALL rows with a single query — the page no longer asks
    the database for tags row by row.

    Search is case-insensitive (Cyrillic too) and matches the category
    name, the note and the tag names; a leading "#" is ignored.
    """
    from services.tag_service import get_tag_names_by_transaction

    txs = get_transactions(user, date_from, date_to, type, category)
    tags_by_tx = get_tag_names_by_transaction(user)

    if tag is not None:
        txs = [tx for tx in txs if tag.name in tags_by_tx.get(tx.id, ())]

    for tx in txs:
        tx.tag_names = tags_by_tx.get(tx.id, [])

    needle = search.strip().lower().lstrip("#")
    if needle:
        def matches(tx) -> bool:
            cat_name = tx.category.name.lower() if tx.category else ""
            return (
                needle in cat_name
                or needle in tx.note.lower()
                or any(needle in name for name in tx.tag_names)
            )
        txs = [tx for tx in txs if matches(tx)]

    return txs


def get_recent_transactions(user: User, limit: int = 5) -> list[Transaction]:
    """Returns the N most recent transactions. Used on the dashboard."""
    return get_transactions(user, limit=limit)


def update_transaction(
    tx: Transaction,
    amount_cents: Optional[int] = None,
    category: Optional[Category] = _UNCHANGED,
    tx_date: Optional[date_type] = None,
    note: Optional[str] = None,
    type: Optional[str] = None,
    currency_fields: Optional[dict] = None,
) -> Transaction:
    """
    Updates an existing transaction. Only updates fields that are passed in.
    category=None removes the category; leave it out to keep the current one.
    currency_fields — {"currency", "original_amount_cents", "exchange_rate"},
    filled by currency_service.update_transaction_in_currency; saved in the
    same single UPDATE as the rest, so they can never get out of step.

    Usage:
        update_transaction(tx, amount_cents=75000, note="Updated note")
    """
    if tx_date is not None and tx_date != tx.date:
        check_year(tx_date)      # before anything on the object is changed
    fields = []  # only the columns that were actually edited
    if amount_cents is not None:
        _check_amount(amount_cents)
        tx.amount_cents = amount_cents
        fields.append(Transaction.amount_cents)
    if category is not _UNCHANGED:
        tx.category = category
        fields.append(Transaction.category)
    if tx_date is not None:
        if tx_date != tx.date:
            # a new date moves the series too. Only if it really changed:
            # the Edit window passes the date every time
            tx.recurring_day = None
            fields.append(Transaction.recurring_day)
        tx.date = tx_date
        fields.append(Transaction.date)
    if note is not None:
        tx.note = note.strip()
        fields.append(Transaction.note)
    if type is not None:
        if type not in ("income", "expense"):
            raise ValueError("Type must be 'income' or 'expense'")
        tx.type = type
        fields.append(Transaction.type)

    if currency_fields is not None:
        for name, value in currency_fields.items():
            setattr(tx, name, value)
            fields.append(getattr(Transaction, name))

    # Save ONLY the edited columns. The Edit dialog holds an object loaded
    # earlier; a full save() would overwrite recurring_last_month (and the
    # other recurring columns) with stale values written meanwhile.
    if fields:
        with db:
            tx.save(only=fields)
    return tx


def delete_transaction(tx: Transaction) -> None:
    """
    Permanently deletes a transaction.
    Deleting the TEMPLATE of a recurring series doesn't end the series:
    its newest copy becomes the new template and the other copies move to it.
    The series keeps its day: 30 Jan → 28 Feb (new template) → 30 Mar.
    (To stop a series, use set_recurring(tx, False) instead.)
    """
    with db:
        # re-read from the DB: the caller's object may be older than the
        # last create_recurring_for_month() run
        fresh = Transaction.get_or_none(Transaction.id == tx.id)
        if fresh is not None and fresh.is_recurring:
            copies = list(
                Transaction.select()
                .where(Transaction.recurring_parent == fresh.id)
                .order_by(Transaction.date.desc(), Transaction.id.desc())
            )
            if copies:
                heir = copies[0]
                last = max(
                    fresh.recurring_last_month or _first_of_month(fresh.date),
                    _first_of_month(heir.date),
                )
                (Transaction
                 .update(is_recurring=True, recurring_parent=None, recurring_last_month=last,
                         recurring_day=fresh.recurring_day or _series_day(fresh.date))
                 .where(Transaction.id == heir.id)
                 .execute())
                (Transaction
                 .update(recurring_parent=heir.id)
                 .where((Transaction.recurring_parent == fresh.id) & (Transaction.id != heir.id))
                 .execute())
        tx.delete_instance()


def get_totals(
    user: User,
    date_from: Optional[date_type] = None,
    date_to: Optional[date_type] = None,
) -> dict:
    """
    Returns total income, total expenses, and net balance for a period.
    Summed by the database itself (SUM ... GROUP BY type) —
    counts every transaction, no row limit, nothing loaded into Python.

    Returns:
        {
            "income_cents":  250000,
            "expense_cents": 180000,
            "balance_cents":  70000,
        }
    """
    query = (
        Transaction
        .select(Transaction.type, fn.SUM(Transaction.amount_cents).alias("total"))
        .where(Transaction.user == user)
        .group_by(Transaction.type)
    )
    if date_from:
        query = query.where(Transaction.date >= date_from)
    if date_to:
        query = query.where(Transaction.date <= date_to)

    sums = {row.type: row.total or 0 for row in query}
    income  = sums.get("income", 0)
    expense = sums.get("expense", 0)

    return {
        "income_cents":  income,
        "expense_cents": expense,
        "balance_cents": income - expense,
    }


def _series_day(d: date_type) -> int:
    """The day a series started on this date repeats on; 31 = the last day of the month."""
    last_day = calendar.monthrange(d.year, d.month)[1]
    return 31 if d.day == last_day else d.day


def _date_in_month(day: int, year: int, month: int) -> date_type:
    """
    That day of the month, or its last day if the month is shorter:
      15 → 15 Feb,  30 → 28 Feb and 30 Mar,  31 → 28 Feb (29 in a leap year) and 30 Apr
    """
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def get_recurring_transactions(user) -> list:
    """Returns the TEMPLATES of all active recurring series."""
    return list(Transaction.select().where(
        Transaction.user         == user,
        Transaction.is_recurring == True,
    ).order_by(Transaction.date.desc()))


def count_recurring_copies(start: date_type, today: date_type) -> int:
    """
    How many copies a new monthly series from this date gets at once — one for
    every month after it, up to the current one. The Add window asks before
    saving many: a typo in the year would add hundreds.
    """
    return max((today.year - start.year) * 12 + today.month - start.month, 0)


def count_due_copies(user, year: int, month: int) -> int:
    """How many copies create_recurring_for_month() is going to add."""
    target = date(year, month, 1)
    return sum(count_recurring_copies(tpl.recurring_last_month or tpl.date, target)
               for tpl in get_recurring_transactions(user))


def create_recurring_for_month(user, year: int, month: int) -> int:
    """
    Creates the missing monthly copies of every recurring series,
    up to and including (year, month). Returns the number created.

    Called automatically on app startup from main.py.
    Each template remembers the last month it generated (recurring_last_month):
      - nothing is duplicated, however often this runs;
      - a copy the user deleted is NOT re-created;
      - months the app wasn't opened in are caught up.
    The day always comes from the TEMPLATE (recurring_day, or its date), so it
    doesn't drift.
    """
    # imported here, not at the top: currency_service itself imports this module
    from services.currency_service import recurring_copy_money

    target  = date(year, month, 1)
    created = 0

    with db:
        for tpl in get_recurring_transactions(user):
            last = tpl.recurring_last_month or _first_of_month(tpl.date)
            month_start = _add_months(last, 1)
            if month_start > target:
                continue                      # already up to date

            # amount (+ currency fields): a 10 € subscription is converted with today's rate
            money = recurring_copy_money(user, tpl)
            day = tpl.recurring_day or _series_day(tpl.date)

            while month_start <= target:
                copy_date = _date_in_month(day, month_start.year, month_start.month)
                Transaction.create(
                    user             = user,
                    type             = tpl.type,
                    category         = tpl.category_id,
                    date             = copy_date,
                    note             = tpl.note,
                    is_recurring     = False,   # a copy is NOT a template
                    recurring_parent = tpl,
                    **money,
                )
                created += 1
                logger.info(
                    f"Auto-created a copy of recurring transaction {tpl.id} → {copy_date}"
                )
                month_start = _add_months(month_start, 1)

            # move the counter — update just this column
            (Transaction
             .update(recurring_last_month=target)
             .where(Transaction.id == tpl.id)
             .execute())

    return created


def get_series_template(tx: Transaction):
    """The template of the series tx belongs to (tx itself if it is one), or None."""
    if tx.is_recurring:
        return tx
    if tx.recurring_parent_id:
        return Transaction.get_or_none(Transaction.id == tx.recurring_parent_id)
    return None


def is_series_active(tx: Transaction) -> bool:
    """True if tx is a template, or a copy whose template still repeats."""
    template = get_series_template(tx)
    return template is not None and template.is_recurring


def set_recurring(tx: Transaction, enabled: bool, today=None) -> Transaction:
    """
    Turns monthly repetition on or off for the series tx belongs to.
    Works on the template or on any of its copies. Returns the template.

    Turning it back on continues from the current month —
    months that passed while it was off are NOT back-filled.
    """
    today = today or date_type.today()

    with db:
        template = get_series_template(tx) or tx
        template = Transaction.get_by_id(template.id)   # fresh from the DB

        if not enabled:
            changes = {"is_recurring": False}
        elif not template.is_recurring:
            latest = (
                Transaction.select(fn.MAX(Transaction.date))
                .where((Transaction.recurring_parent == template.id) | (Transaction.id == template.id))
                .scalar()
            ) or template.date
            if isinstance(latest, str):
                latest = date.fromisoformat(latest)
            changes = {
                "is_recurring": True,
                "recurring_last_month": max(
                    template.recurring_last_month or _first_of_month(template.date),
                    _first_of_month(latest),
                    _add_months(today, -1),
                ),
            }
        else:
            return template                    # already on — nothing to do

        Transaction.update(**changes).where(Transaction.id == template.id).execute()
        for field, value in changes.items():
            setattr(template, field, value)
            if tx.id == template.id:
                setattr(tx, field, value)       # keep the caller's object in sync

    return template