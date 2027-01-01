"""
services/csv_export_service.py
Writes transactions to a CSV file.

Columns: Date | Type | Category | Amount | Note | Tags | Original amount | Currency | Rate
         | Main currency
  - Amount is in the main currency and signed: expenses negative, income
    positive, "." as decimal separator — the file can be summed in a
    spreadsheet and imported back with "Minus = expense, plus = income".
  - The three after Tags are filled only for a purchase in another currency:
    "-20.00" | "EUR" | "3.95" — what was actually paid and the rate used.
    They come after the old six, so files and habits built on those still work.
  - Main currency ("ILS") is on every row: Amount means nothing without it, and
    the main currency may be changed before the file is imported back.
  - Saved as UTF-8 with BOM ("utf-8-sig"): Excel on Windows needs the BOM
    to show Cyrillic/Hebrew correctly; our own importer strips it.
"""

import csv
import re

from utils.formatters import format_date
from utils.i18n import TRANSLATIONS, t

# The header, as keys of utils/i18n.py. The importer recognises our own files by
# it, so a new column goes to the END; the first six are all that 2.0 wrote.
COLUMNS = ("date", "type", "category", "amount", "note", "tags",
           "original_amount", "currency", "exchange_rate", "main_currency")
COLUMNS_2_0 = COLUMNS[:6]
COLUMNS_2_2 = COLUMNS[:9]                    # 2.1 and 2.2


def is_own_header(headers: list[str]) -> bool:
    """True for the first line of a file written by export_transactions_csv, in any language."""
    headers = [h.strip() for h in headers]
    return any(
        headers == [texts[key] for key in columns]
        for texts in TRANSLATIONS.values()
        for columns in (COLUMNS, COLUMNS_2_2, COLUMNS_2_0)
    )


# Excel runs a cell that starts with one of these as a formula, and the note of
# a transaction may come from a stranger: a bank transfer has a description.
# An apostrophe in front makes it plain text. A text that has such an apostrophe
# itself gets one more, so removing one always gives the original back.
# Not only at the start: Excel with Russian or German settings splits the file
# at ";", so "=1" in "x;=1" would become a cell of its own. A tab or a new line
# can do the same.
_CELL_START = r"((?:^|[;\t\r\n])[ \"]*)"
_SIGN       = r"[=+\-@\uff1d\uff0b\uff0d\uff20]"
_FORMULA    = re.compile(_CELL_START + rf"('*{_SIGN})")
_ESCAPED    = re.compile(_CELL_START + rf"'('*{_SIGN})")


def escape_formula(text: str) -> str:
    """"=1+1" → "'=1+1", "x;=1" → "x;'=1"."""
    return _FORMULA.sub(r"\1'\2", text)


def unescape_formula(text: str) -> str:
    """The opposite, for the import of our own file."""
    return _ESCAPED.sub(r"\1\2", text)


def _signed_text(cents: int, tx_type: str) -> str:
    """45050, "expense" → "-450.50". Integer math — no float rounding."""
    cents = cents if tx_type == "income" else -cents
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}{cents // 100}.{cents % 100:02d}"


def signed_amount_text(tx) -> str:
    """45050 cents expense → "-450.50" (in the main currency)."""
    return _signed_text(tx.amount_cents, tx.type)


def export_transactions_csv(txs, filepath: str) -> int:
    """
    Writes txs to filepath and returns how many rows were written.
    Uses tx.tag_names when present (filter_transactions preloads it),
    otherwise loads the tags of each transaction.
    """
    from services.tag_service import get_transaction_tags

    main_currency = txs[0].user.currency if txs else ""      # one user — one query
    with open(filepath, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow([t(key) for key in COLUMNS])
        for tx in txs:
            tag_names = getattr(tx, "tag_names", None)
            if tag_names is None:
                tag_names = [tg.name for tg in get_transaction_tags(tx)]
            if tx.is_foreign:
                paid = [_signed_text(tx.original_amount_cents, tx.type), tx.currency, tx.exchange_rate]
            else:
                paid = ["", "", ""]
            writer.writerow([
                format_date(tx.date),
                t("type_income") if tx.type == "income" else t("type_expense"),
                escape_formula(tx.category.name) if tx.category else t("uncategorized"),
                signed_amount_text(tx),
                escape_formula(tx.note),
                escape_formula(" ".join(f"#{name}" for name in tag_names)),
                *paid,
                main_currency,
            ])
    return len(txs)