"""
services/csv_import_service.py
Parses bank CSV files and imports transactions.

Supports flexible column mapping — user picks which column is date,
amount, description/note. Handles multiple date formats and
positive/negative amount conventions.
"""

import csv
import io
import logging
import os
import re
from collections import Counter
from datetime import datetime, date
from typing import Optional

from models.models import Category, Transaction, User
from utils.category_translations import CATEGORY_TRANSLATIONS, find_english_name
from utils.currencies import CURRENCIES
from utils.formatters import MAX_CENTS, parse_money
from utils.i18n import TRANSLATIONS, t
from services import tag_service
from services.csv_export_service import COLUMNS, COLUMNS_2_0, is_own_header, unescape_formula
from services.currency_service import (
    add_transaction_in_currency, convert_cents, format_rate, get_rate, normalize_currency_code,
    parse_rate,
)
from services.transaction_service import add_transaction, check_year
from db.database import db

logger = logging.getLogger(__name__)

# Common date formats in bank CSVs
DATE_FORMATS = [
    ("%d.%m.%Y",   "DD.MM.YYYY"),
    ("%d/%m/%Y",   "DD/MM/YYYY"),
    ("%Y-%m-%d",   "YYYY-MM-DD"),
    ("%m/%d/%Y",   "MM/DD/YYYY"),
    ("%d-%m-%Y",   "DD-MM-YYYY"),
    ("%d.%m.%y",   "DD.MM.YY"),
]

# How to read the sign of the amount column (chosen in the import dialog)
SIGN_SIGNED      = "signed"    # "-45.50" → expense, "45.50" → income
SIGN_ALL_EXPENSE = "expense"   # every row is an expense, sign ignored
SIGN_ALL_INCOME  = "income"    # every row is income, sign ignored
SIGN_MODES       = (SIGN_SIGNED, SIGN_ALL_EXPENSE, SIGN_ALL_INCOME)


# More than anybody needs; without limits a file made for that can freeze the app
MAX_FILE_MB        = 50
MAX_NEW_CATEGORIES = 200
MAX_LENGTH         = {"note": 5000, "category": 200, "tag": 100}

# Text encodings a bank CSV can come in → names shown in the import dialog
ENCODING_LABELS = {
    "utf-8-sig": "UTF-8",
    "utf-16":    "UTF-16",
    "cp1252":    "Windows-1252 (Western)",
    "cp1255":    "Windows-1255 (עברית)",
    "cp1251":    "Windows-1251 (кириллица)",
    "latin-1":   "Latin-1",
}


def _looks_western(raw: bytes) -> bool:
    """
    German ä, French é or Spanish ñ (cp1252) use the same bytes as Hebrew and
    Cyrillic letters. Telling them apart: they stand inside words with plain
    Latin letters ("Bäcker"), while a Hebrew or Russian word has none.
    The majority decides, so "à" or a glued "IKEAХимки" doesn't matter.
    """
    inside_latin = alone = 0
    for word in re.findall(rb"[A-Za-z\xc0-\xff]+", raw):
        special = sum(byte >= 0xC0 for byte in word)
        if special < len(word):
            inside_latin += special
        else:
            alone += special
    return inside_latin > alone


def _looks_hebrew(raw: bytes) -> bool:
    """
    The old Windows code pages for Hebrew (cp1255) and Cyrillic (cp1251) use
    the same bytes, so a file decodes "without errors" both ways.
    Telling them apart: Hebrew letters are bytes 0xE0–0xFA, which in cp1251
    are only the lowercase letters а..ъ. Real Russian text practically always
    also has capitals (Д, С …) or ы ь э ю я ё — bytes Hebrew text never has.
    """
    try:
        as_hebrew = raw.decode("cp1255")
    except UnicodeDecodeError:
        return False                       # contains bytes that cp1255 doesn't have
    if not any("\u05d0" <= ch <= "\u05ea" for ch in as_hebrew):
        return False                       # no Hebrew letters at all
    as_cyrillic = raw.decode("cp1251", errors="replace")
    return all("\u0430" <= ch <= "\u044a"        # only а..ъ
               for ch in as_cyrillic if "\u0400" <= ch <= "\u04ff")


def detect_encoding(raw: bytes) -> str:
    """
    Picks the text encoding of a CSV file from its raw bytes:
      1. UTF-16 (Excel "Unicode text") — recognised by its BOM
      2. UTF-8, with or without BOM — what modern exports use
      3. Windows-1252 (German, French, Spanish …) — see _looks_western
      4. Windows-1255 (Hebrew) vs Windows-1251 (Cyrillic) — see _looks_hebrew
      5. Latin-1 — decodes anything, last resort
    """
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    try:
        raw.decode("utf-8-sig")
        return "utf-8-sig"
    except UnicodeDecodeError:
        pass
    if _looks_western(raw):
        try:
            raw.decode("cp1252")
            return "cp1252"
        except UnicodeDecodeError:         # a few bytes are not used in cp1252
            return "latin-1"
    if _looks_hebrew(raw):
        return "cp1255"
    try:
        raw.decode("cp1251")
        return "cp1251"
    except UnicodeDecodeError:
        return "latin-1"


MAIN_CURRENCY_COL = COLUMNS.index("main_currency")


def _main_currency(cells: list[str]) -> Optional[str]:
    """The main currency a row of our own export was written in; None before version 2.2.1."""
    text = cells[MAIN_CURRENCY_COL].strip() if len(cells) > MAIN_CURRENCY_COL else ""
    return normalize_currency_code(text) if text else None


class WrongMainCurrency(ValueError):
    """The amounts of the file are in another currency than the user's."""


def load_csv_text(filepath: str) -> dict:
    """
    Reads the file once and returns its decoded text, encoding and delimiter.
    Both the preview and the import use it, so they always read the file
    the same way.
    """
    if os.path.getsize(filepath) > MAX_FILE_MB * 1024 * 1024:
        raise ValueError(t("file_too_big", MAX_FILE_MB))
    with open(filepath, "rb") as f:
        raw = f.read()
    encoding = detect_encoding(raw)
    text = raw.decode(encoding)

    # our own export: the header says what the delimiter is, no need to guess
    # (Excel may have saved the file again with semicolons)
    for delimiter in (",", ";", "\t"):
        if is_own_header(next(csv.reader(io.StringIO(text), delimiter=delimiter), [])):
            return {"text": text, "encoding": encoding, "delimiter": delimiter, "own": True}

    try:
        delimiter = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|").delimiter
    except csv.Error:
        delimiter = ","                    # e.g. a file with a single column
    return {"text": text, "encoding": encoding, "delimiter": delimiter, "own": False}


def read_csv_preview(filepath: str, max_rows: int = 5) -> dict:
    """
    Reads a CSV file and returns headers + preview rows.

    Returns:
        {
            "headers":    ["Date", "Description", "Amount", "Balance"],
            "rows":       [["01.03.2025", "Grocery store", "-45.50", "1234.00"], ...],
            "total_rows": 156,
            "encoding":   "utf-8-sig",
            "delimiter":  ",",
            "own":        False,      # True: written by this app → prepare_own_import
            "main_currencies": set(), # own file: {"ILS"} — what its amounts are in, if it says so
        }
    """
    loaded = load_csv_text(filepath)
    reader = csv.reader(io.StringIO(loaded["text"]), delimiter=loaded["delimiter"])

    headers = next(reader, None)
    if not headers:
        raise ValueError("The CSV file is empty.")

    rows = []
    total = 0
    main_currencies = set()
    for row in reader:
        total += 1
        if loaded["own"]:
            try:
                main_currencies.add(_main_currency(row))
            except ValueError:
                pass                             # the import reports this row
        if len(rows) < max_rows:
            rows.append(row)

    return {
        "headers":    headers,
        "rows":       rows,
        "total_rows": total,
        "encoding":   loaded["encoding"],
        "delimiter":  loaded["delimiter"],
        "own":        loaded["own"],
        "main_currencies": main_currencies - {None},
    }


def parse_amount(text: str) -> tuple[int, str]:
    """
    Parses an amount string from a bank CSV.
    Returns (amount_cents, type).

    Handles:
      "-45.50"   → (4550, "expense")
      "45.50"    → (4550, "income")
      "+45.50"   → (4550, "income")
      "1,234.50" → (123450, "income")
      "1.234,50" → (123450, "income")  # European format
      "(45.50)"  → (4550, "expense")   # accounting style
    Thousands and cents are told apart by parse_money — one rule for the whole app.
    """
    # also accept the typographic minus "−" (U+2212) some exports use
    cleaned = "".join(text.split()).replace("\u2212", "-")

    # Remove currency codes and symbols ("ILS", "₪", "BYN", "Br", …) and "CHF"
    for code, (symbol, _name) in CURRENCIES.items():
        cleaned = cleaned.replace(code, "").replace(symbol, "")
    cleaned = cleaned.replace("CHF", "")

    if not cleaned:
        raise ValueError(f"Empty amount: '{text}'")

    # Some banks use parentheses for negative: (45.50)
    in_parentheses = cleaned.startswith("(") and cleaned.endswith(")")
    if in_parentheses:
        cleaned = cleaned[1:-1]

    try:
        cents = parse_money(cleaned)
    except ValueError:
        raise ValueError(f"Cannot parse amount: '{text}'")

    tx_type = "expense" if in_parentheses or cents < 0 else "income"
    return abs(cents), tx_type


def parse_date_flexible(text: str, fmt: str) -> date:
    """Parses a date string using the given format string."""
    cleaned = text.strip()
    return datetime.strptime(cleaned, fmt).date()


def find_category_by_name(user: User, name: str, tx_type: Optional[str] = None) -> Optional[Category]:
    """
    Tries to find a matching category by name (case-insensitive).
    Searches both system and user categories.
    With tx_type, only categories of that type can match — an expense
    never lands in "Salary", an income never in "Groceries".
    """
    if not name or not name.strip():
        return None

    clean = name.strip().lower()

    query = Category.select().where(
        (Category.user == user) | (Category.user.is_null()),
        Category.is_archived == False,
    )
    if tx_type:
        query = query.where(Category.type == tx_type)
    categories = list(query)

    for cat in categories:
        if cat.name.lower() == clean:
            return cat

    # Partial match — if the CSV description contains a category name
    for cat in categories:
        if cat.name.lower() in clean:
            return cat

    return None


def guess_sign_mode(rows: list[list[str]], amount_col: int) -> str:
    """
    Picks the default for the import dialog from the preview rows:
    any negative amount → the file is signed (minus = expense);
    no negatives at all → it's most likely a card statement that lists
    spending as positive numbers → treat every row as an expense.
    """
    for row in rows:
        if amount_col < len(row):
            text = row[amount_col].strip()
            if text.startswith(("-", "(", "\u2212")):
                return SIGN_SIGNED
    return SIGN_ALL_EXPENSE


def resolve_type(detected_type: str, sign_mode: str) -> str:
    """Final transaction type for one row, given the sign mode the user chose."""
    if sign_mode == SIGN_ALL_EXPENSE:
        return "expense"
    if sign_mode == SIGN_ALL_INCOME:
        return "income"
    return detected_type        # SIGN_SIGNED: minus → expense, otherwise income


def count_swallowed_rows(row: list[str], delimiter: str, date_col: int, amount_col: int, date_format: str) -> int:
    """
    How many other transactions ended up inside this row. A quote that is never
    closed ('"Cafe Rose') makes the csv module read the next lines as one long
    text. A real note may have several lines too, even one that starts with a
    date, so only the lines with a date AND an amount in their columns count.
    """
    found = 0
    for cell in row:
        lines = cell.splitlines()[1:]              # the first one belongs to this row
        for cells in csv.reader(lines, delimiter=delimiter):
            try:
                parse_date_flexible(cells[date_col], date_format)
                parse_amount(cells[amount_col])
                found += 1
            except (ValueError, IndexError):
                pass
    return found


def prepare_import(
    user: User,
    filepath: str,
    date_col: int,
    amount_col: int,
    note_col: Optional[int],
    date_format: str,
    sign_mode: str = SIGN_SIGNED,
    skip_header: bool = True,
    currency: Optional[str] = None,
    rate=None,
) -> dict:
    """
    Reads the whole CSV file and saves NOTHING: the user first sees which rows
    are new, which are in the app already and which can't be read.

    Args:
        user:         Current user
        filepath:     Path to CSV file
        date_col:     Column index for date (0-based)
        amount_col:   Column index for amount
        note_col:     Column index for description/note (None = skip)
        date_format:  strftime format string (e.g. "%d.%m.%Y")
        sign_mode:    how to read the amount column:
                SIGN_SIGNED      — "-45.50" expense, "45.50" income
                SIGN_ALL_EXPENSE — every row is an expense
                SIGN_ALL_INCOME  — every row is income
        skip_header:  Skip first row
        currency:     the currency the file is in (None = main currency) —
                      e.g. the statement of a euro card
        rate:         its rate, the same for every row; None = the saved rate

    Returns:
        {
            "new":        [row, ...],   # rows for save_import()
            "duplicates": [row, ...],   # the same, but already in the app
            "skipped":    3,            # empty rows and zero amounts
            "errors":     ["Row 15: invalid date '32.13.2025'", ...],
        }
    """
    if sign_mode not in SIGN_MODES:
        raise ValueError(f"Unknown sign_mode: {sign_mode!r}")

    # A file in another currency: check the rate ONCE, before any row —
    # not 500 identical "no rate" errors, one per row
    if currency is not None and normalize_currency_code(currency) != user.currency:
        currency = normalize_currency_code(currency)
        if rate is None:
            rate = get_rate(user, currency)
            if rate is None:
                raise ValueError(f"No exchange rate for {currency} — enter one in Settings")
        rate = parse_rate(rate)
    else:
        currency, rate = None, None

    loaded = load_csv_text(filepath)
    rows, errors = [], []
    skipped = 0

    with io.StringIO(loaded["text"]) as f:
        reader = csv.reader(f, delimiter=loaded["delimiter"])

        if skip_header:
            next(reader, None)

        for row_num, row in enumerate(reader, start=2 if skip_header else 1):
            try:
                # Skip empty rows
                if not row or all(cell.strip() == "" for cell in row):
                    skipped += 1
                    continue

                swallowed = count_swallowed_rows(row, loaded["delimiter"], date_col, amount_col, date_format)
                if swallowed:
                    raise ValueError(t("csv_open_quote", swallowed))

                # Parse date
                date_text = row[date_col].strip()
                if not date_text:
                    skipped += 1
                    continue
                tx_date = parse_date_flexible(date_text, date_format)
                check_year(tx_date)

                # Parse amount
                amount_text = row[amount_col].strip()
                if not amount_text:
                    skipped += 1
                    continue
                amount_cents, detected_type = parse_amount(amount_text)

                if amount_cents == 0:
                    skipped += 1
                    continue
                if currency is not None:
                    converted = convert_cents(amount_cents, rate)
                    if converted <= 0:
                        raise ValueError(f"Amount '{amount_text}' is less than 0.01 in {user.currency}")
                    if converted > MAX_CENTS:
                        raise ValueError(f"The amount is too big: '{amount_text}'")

                tx_type = resolve_type(detected_type, sign_mode)

                # Parse note/description
                note = ""
                if note_col is not None and note_col < len(row):
                    note = row[note_col].strip()
                    if loaded["own"]:            # our export, read with columns picked by hand
                        note = unescape_formula(note)

                rows.append({
                    "type":         tx_type,
                    "amount_cents": amount_cents,        # in the currency of the file
                    "currency":     currency,
                    "rate":         rate,
                    # auto-matched from the note (same type only)
                    "category":     find_category_by_name(user, note, tx_type),
                    "tx_date":      tx_date,
                    "note":         note[:200].strip(),  # limit note length
                })

            except Exception as e:
                errors.append(f"Row {row_num}: {str(e)}")

    new, duplicates = _split_duplicates(user, rows, currency)
    return {"new": new, "duplicates": duplicates, "skipped": skipped, "errors": errors}


def _split_duplicates(user: User, rows: list[dict], currency: Optional[str]) -> tuple[list, list]:
    """
    Splits rows into (new, already in the app). The same purchase: same day,
    type, note and amount. Equal rows are counted, not just looked up: two
    coffees in the file and one in the app → one of them is new.
    """
    if not rows:
        return [], []

    dates = [row["tx_date"] for row in rows]
    saved = Transaction.select().where(
        Transaction.user == user,
        Transaction.date >= min(dates),
        Transaction.date <= max(dates),
    )
    if currency is not None:
        # compared by what was paid: the converted amount depends on the rate
        saved = saved.where(Transaction.currency == currency)
    left = Counter(
        (tx.date, tx.type, tx.note, tx.amount_cents if currency is None else tx.original_amount_cents)
        for tx in saved
    )

    new, duplicates = [], []
    for row in rows:
        key = (row["tx_date"], row["type"], row["note"], row["amount_cents"])
        if left[key] > 0:
            left[key] -= 1
            duplicates.append(row)
        else:
            new.append(row)
    return new, duplicates


# ── The app's own export ──────────────────────────────────────────────────────

def _key_of(text: str, *keys: str) -> Optional[str]:
    """Which of these i18n keys has this text, in any language: "Расход" → "type_expense"."""
    for texts in TRANSLATIONS.values():
        for key in keys:
            if texts[key].lower() == text.lower():
                return key
    return None


def _find_exact_category(user: User, name: str, tx_type: str) -> Optional[Category]:
    """
    The category with this name — the whole name, unlike find_category_by_name.
    System categories are renamed with the language of the app, so their names
    in the other languages count too. Archived ones as well: it is old data.
    """
    names = {name.lower()}
    english = find_english_name(name)
    system_names = names | {n.lower() for n in CATEGORY_TRANSLATIONS.get(english, {}).values()}
    found = [
        cat for cat in Category.select().where(
            (Category.user == user) | (Category.user.is_null()), Category.type == tx_type)
        if cat.name.lower() in (system_names if cat.user_id is None else names)
    ]
    # an active one first, then the user's own one
    return min(found, key=lambda cat: (cat.is_archived, cat.user_id is None), default=None)


def _read_own_row(user: User, row: list[str]) -> Optional[dict]:
    """One line of our own export → a row for save_import(), None for an empty line."""
    if all(cell.strip() == "" for cell in row):
        return None
    if len(row) < len(COLUMNS_2_0):
        raise ValueError("The row is cut off")
    cell = dict(zip(COLUMNS, [text.strip() for text in row] + [""] * len(COLUMNS)))

    type_key = _key_of(cell["type"], "type_expense", "type_income")
    if type_key is None:
        raise ValueError(f"Unknown type: '{cell['type']}'")
    tx_type = "expense" if type_key == "type_expense" else "income"

    amount_cents, type_by_sign = parse_amount(cell["amount"])
    if amount_cents == 0:
        raise ValueError("The amount is zero")
    if type_by_sign != tx_type:
        raise ValueError(f"'{cell['type']}' does not fit the sign of '{cell['amount']}'")

    currency = original = rate = None
    if cell["currency"]:
        currency = normalize_currency_code(cell["currency"])
        original, _ = parse_amount(cell["original_amount"])
        rate = format_rate(parse_rate(cell["exchange_rate"]))

    tx_date = parse_date_flexible(cell["date"], "%d.%m.%Y")
    check_year(tx_date)

    name, note = unescape_formula(cell["category"]), unescape_formula(cell["note"])
    tags = tag_service.parse_tags_string(unescape_formula(cell["tags"]))
    for text, kind in [(name, "category"), (note, "note"), *((tag, "tag") for tag in tags)]:
        if len(text) > MAX_LENGTH[kind]:
            raise ValueError(f"The {kind} is longer than {MAX_LENGTH[kind]} characters")
    if _key_of(name, "uncategorized"):
        name = ""
    return {
        "type":                  tx_type,
        "amount_cents":          amount_cents,       # in the main currency
        "category":              _find_exact_category(user, name, tx_type) if name else None,
        "category_name":         name,
        "tx_date":               tx_date,
        "note":                  note,
        "tags":                  tags,
        "currency":              currency,
        "original_amount_cents": original,
        "exchange_rate":         rate,
    }


def prepare_own_import(user: User, filepath: str) -> dict:
    """
    prepare_import() for a file written by this app: nothing to choose, and the
    category, tags and currency of every transaction are read too. Saves nothing.
    Raises WrongMainCurrency if the file says its amounts are in another currency.

    Returns the same as prepare_import, plus:
        "currency_known": True if every row names the main currency. Files from
            before 2.2.1 don't, so the user has to be asked.
        "other_currency": True if such an older file certainly comes from another
            main currency: a purchase in ₪ is written as a foreign one only if
            the main currency was not ₪.
    """
    loaded = load_csv_text(filepath)
    rows, errors = [], []
    skipped = 0
    currency_known = True
    # newline="": a note may contain line breaks
    reader = csv.reader(io.StringIO(loaded["text"], newline=""), delimiter=loaded["delimiter"])
    next(reader, None)
    for row_num, cells in enumerate(reader, start=2):
        try:
            row = _read_own_row(user, cells)
            main = _main_currency(cells)
            if main not in (None, user.currency):
                raise WrongMainCurrency(t("own_file_wrong_currency", main, user.currency))
        except WrongMainCurrency:
            raise                                # not a bad row: the whole file
        except Exception as e:
            errors.append(f"Row {row_num}: {e}")
            continue
        if row is None:
            skipped += 1
        else:
            rows.append(row)
            currency_known = currency_known and main is not None

    if len(missing_categories(rows)) > MAX_NEW_CATEGORIES:
        raise ValueError(t("too_many_categories", MAX_NEW_CATEGORIES))

    new, duplicates = _split_duplicates(user, rows, None)
    return {
        "new": new, "duplicates": duplicates, "skipped": skipped, "errors": errors,
        "currency_known": currency_known,
        "other_currency": any(row["currency"] == user.currency for row in rows),
    }


def missing_categories(rows: list[dict]) -> list[str]:
    """Names of the categories save_import() will create for these rows."""
    return sorted({row["category_name"] for row in rows
                   if row.get("category_name") and row["category"] is None})


def _save_own_row(user: User, row: dict) -> None:
    if row["currency"] == user.currency:
        # the Edit window would take the original amount for the main one
        raise ValueError(t("own_file_other_currency", user.currency))
    row = dict(row)
    name, tags = row.pop("category_name"), row.pop("tags")
    if name and row["category"] is None:
        # looked up again: a row before this one may have created it
        row["category"] = (_find_exact_category(user, name, row["type"])
                           or Category.create(user=user, name=name, type=row["type"]))
    # not add_transaction_in_currency: that converts, and the file has the exact
    # amount — after a change of the main currency they can differ by a cent
    tx = add_transaction(user, **row)
    if tags:
        tag_service.set_transaction_tags(tx, user, tags)


def save_import(user: User, rows: list[dict]) -> int:
    """
    Saves rows from prepare_import() or prepare_own_import() in one database
    transaction: all or none. Returns how many were saved.
    """
    with Transaction._meta.database.atomic():
        for row in rows:
            if "tags" in row:                        # from our own export
                _save_own_row(user, row)
            else:
                # main currency: saved as is; another one: converted with the rate
                add_transaction_in_currency(user, **row)
    logger.info(f"CSV import: {len(rows)} saved")
    return len(rows)


def import_transactions(user: User, *args, **kwargs) -> dict:
    """
    prepare_import() + save_import() without questions: saves the new rows,
    leaves out duplicates and rows with errors. Same arguments as prepare_import.
    """
    plan = prepare_import(user, *args, **kwargs)
    return {
        "imported":   save_import(user, plan["new"]),
        "duplicates": len(plan["duplicates"]),
        "skipped":    plan["skipped"],
        "errors":     plan["errors"],
    }
