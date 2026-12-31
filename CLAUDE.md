# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

BudgetWise is a local-first personal finance desktop app: Python 3.12–3.14, CustomTkinter, Peewee/SQLite. It ships as PyInstaller builds for macOS and Windows.

## Commands

Use the `.venv` interpreter, and `python -m pytest` rather than bare `pytest`.

```bash
BUDGETWISE_DATA_DIR=/tmp/bw-dev python main.py        # run against throw-away data
python main.py                                        # uses the REAL user database: never run this yourself
python -m pip install -r requirements.txt

python -m pytest tests/ -q                            # everything, opens real windows
CI=true python -m pytest tests/ -q                    # skips the window test (as in CI)
python -m pytest tests/test_recurring.py::test_idempotent

python -m PyInstaller --noconfirm --clean BudgetWise.spec
```

No linter is configured. CI runs the tests on Ubuntu, macOS and Windows with Python 3.12, 3.13 and 3.14.

**Release:** `APP_VERSION` in `utils/constants.py` is the version the spec reads. Pushing a `v*` tag runs `build.yml`, which builds the apps, runs each with `BUDGETWISE_SMOKE_TEST=1` (`utils/smoke_test.py` opens every page and builds a PDF), then publishes the GitHub release.

## Architecture

`ui/` → `services/` → `models/` (Peewee) → `db/`. Business logic belongs in `services/`, which must stay testable without a window. The exceptions in `ui/pages/` are known debt: pages query `Category` for drop-downs, and `ui/pages/settings.py` saves the user profile and categories directly. New UI code must go through `services/`.

Startup (`main.py`): offer a backup if the database is lost or damaged (`services/restore_service.py`) → move legacy data → backup → migrations → seed categories → onboarding if there is no `User` → set global language and currency → generate recurring transactions → notification thread → `ui.app.App`. `App.show_page()` destroys the current page and builds a new one, so pages reload their data on every visit.

The current language (`utils/i18n.py`) and main currency (`utils/formatters.py`) are module-level globals. When `user.language` or `user.currency` changes, `set_language` / `set_currency` must be called too.

### Money and currencies

- Amounts are integer cents (`*_cents`). Exchange rates are `Decimal` stored as text, never float.
- `Transaction.amount_cents` is always in the main currency, so totals, budgets and charts need no currency handling. For a foreign purchase, `currency`, `original_amount_cents` and `exchange_rate` hold what was paid; all three are NULL otherwise and must be written together with the amount.
- Create or edit transactions that may be foreign through `add_transaction_in_currency` / `update_transaction_in_currency` in `currency_service`, not `transaction_service` directly.
- Conversion happens once, on save. Changing a saved rate (`ExchangeRate`) must never alter past transactions; only `change_main_currency` rewrites amounts, after a backup and in one database transaction.
- `services/rates_online.py` (Frankfurter API) only updates saved rates and raises `RatesUnavailable` when offline. It is not connected to the UI yet.
- `currency_service` imports `transaction_service`; the reverse import is done inside a function to avoid a cycle.

### Recurring transactions

A series is one template (`is_recurring=True`) plus copies (`recurring_parent` → template, `is_recurring=False`). The template's `recurring_last_month` makes generation idempotent, catches up missed months and keeps deleted copies deleted. Copy dates are computed from the template: `recurring_day` (31 = last day of the month) if set, otherwise its date. Deleting a template promotes its newest copy and saves the day in `recurring_day`, because the copy's own date may be shortened (30 Jan → 28 Feb); editing the template's date clears it; stopping a series is `set_recurring(tx, False)`. `update_transaction` saves only the edited columns so that a stale object can't overwrite the series counter.

### Months

A month starts on `user.month_start` (1–28) and is named after the calendar month it starts in: with day 10, "March" is 10 March – 9 April. Anything that counts by month gets its dates from `services/period_service.py` (`month_range`, `month_of`), never from the 1st or `today.month`. Recurring transactions are the exception: they follow calendar months.

### Database migrations (`db/migrations.py`)

- New column on an existing table: add it to the model and to `_NEW_COLUMNS`. New tables only need to be in `ALL_MODELS`.
- `_add_missing_columns()` must run before `create_tables()`. The other order once corrupted databases through an index on a missing foreign-key column.
- One-time data changes go in `_apply_data_migrations()`, tracked with `PRAGMA user_version`.

## Conventions

- OS-specific code goes in `utils/platform_utils.py`; nothing else checks the platform.
- UI text goes through `t("key")`, with the key added to `en`, `ru` and `de` in `utils/i18n.py`. Missing keys silently fall back to English.
- Widget colors are `(light, dark)` tuples from `utils/theme.py`.
- Supported currencies are defined only in `utils/currencies.py`.
- System categories (`user=NULL`) are renamed in the database when the language changes, so don't look them up by English name. A new one also needs an entry in `utils/category_translations.py`.
- Modules imported dynamically must be listed in `hiddenimports` in `BudgetWise.spec`, or only the packaged app will crash.
- Network access goes only through `_http_get` in `services/rates_online.py`; tests monkeypatch it.
- The log may be sent to somebody for help: log ids, never names, notes or amounts.
- Text of the user goes into a CSV through `escape_formula` and comes back through `unescape_formula` (`services/csv_export_service.py`).
- Drop-down lists of categories are built with `category_labels()`: names may repeat.
- Errors nobody expected are shown by `ui/error_window.py`; a new main window needs its `report_callback_exception`.
- Background threads never touch Tk widgets. Hand results to the main thread, e.g. a queue polled with `after()`.

## Tests

- `tests/conftest.py` sets `BUDGETWISE_DATA_DIR` to a temporary folder before anything imports `db.database`, which computes its path at import time.
- Most test files bind the models to their own in-memory database with `test_db.bind(ALL_MODELS, ...)`. The global `db` in `db.database` is then a different database, so service code that needs a real transaction should use `Transaction._meta.database.atomic()`, as `change_main_currency` does, not `db.atomic()`.
- `tests/test_smoke_big.py` drives the real windows end to end. It needs a screen and is skipped when `CI` is set, so run it locally after UI changes.

## Data safety

- Never read or change the real data folder (`~/Library/Application Support/BudgetWise`).
- A schema change needs a migration in `db/migrations.py` (see above) and a test.

## Workflow

- Work on a branch `feature/<name>`, `fix/<name>` or `chore/<name>`. Never commit to `main`.
- Bug fix: first a failing test, then the fix.
- Never edit an existing test just to make it pass. If a test pins wrong behaviour, stop and ask.
- New code parses money with `Decimal`, never float.
- Before saying "done", run the full test suite and show the summary line.
- Commit messages: English, imperative, under 72 characters; details go in the body.
