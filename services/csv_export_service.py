"""
services/csv_export_service.py
Writes transactions to a CSV file.

Columns: Date | Type | Category | Amount | Note | Tags | Original amount | Currency | Rate
  - Amount is in the main currency and signed: expenses negative, income
    positive, "." as decimal separator — the file can be summed in a
    spreadsheet and imported back with "Minus = expense, plus = income".
  - The last three are filled only for a purchase in another currency:
    "-20.00" | "EUR" | "3.95" — what was actually paid and the rate used.
    They come after the old six, so files and habits built on those still work.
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
           "original_amount", "currency", "exchange_rate")
COLUMNS_2_0 = COLUMNS[:6]


def is_own_header(headers: list[str]) -> bool:
    """True for the first line of a file written by export_transactions_csv, in any language."""
    headers = [h.strip() for h in headers]
    return any(
        headers == [texts[key] for key in columns]
        for texts in TRANSLATIONS.values()
        for columns in (COLUMNS, COLUMNS_2_0)
    )


# Excel runs a cell that starts with one of these as a formula, and the note of
# a transaction may come from a stranger: a bank transfer has a description.
# An apostrophe in front makes it plain text. A text that has such an apostrophe
# itself gets one more, so removing one always gives the original back.
_FORMULA = re.compile(r"'*[=+\-@\t\r\uff1d\uff0b\uff0d\uff20]")


def escape_formula(text: str) -> str:
    """"=1+1" → "'=1+1"."""
    return "'" + text if _FORMULA.match(text) else text


def unescape_formula(text: str) -> str:
    """The opposite, for the import of our own file."""
    return text[1:] if text.startswith("'") and _FORMULA.match(text) else text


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
                " ".join(f"#{name}" for name in tag_names),
                *paid,
            ])
    return len(txs)