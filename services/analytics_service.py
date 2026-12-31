"""
services/analytics_service.py
Business logic for the Analytics page — balance, category breakdown, trends.
"""

from datetime import date, timedelta

from peewee import fn

from models.models import Budget, Transaction, Category, User
from db.database import db
from services.period_service import month_of, month_range

# How expenses without a category look in the breakdown. Lighter than the grey
# of the "Other" category, so the two can be told apart on the pie chart.
UNCATEGORIZED_ICON  = "💳"
UNCATEGORIZED_COLOR = "#94A3B8"


def get_years_with_data(user: User) -> list[int]:
    """
    Years to choose from on the pages and for the PDF report, newest first:
    every year with a transaction or a budget limit, and always the current one.
    """
    year  = Transaction.date.year
    years = {row[0] for row in Transaction.select(year).where(Transaction.user == user).distinct().tuples()}
    years |= {row[0] for row in
              Budget.select(Budget.period_year).where(Budget.user == user).distinct().tuples()}
    years.add(date.today().year)
    # with a month that starts on the 10th, 5 January belongs to last year's December
    years.add(month_of(user, date.today())[0])
    first = Transaction.select(fn.MIN(Transaction.date)).where(Transaction.user == user).scalar()
    if first:
        years.add(month_of(user, first)[0])
    return sorted(years, reverse=True)


def get_balance(user: User) -> dict:
    """
    Returns all-time balance.

    Returns:
        {
            "income_cents":  500000,
            "expense_cents": 320000,
            "balance_cents": 180000,
        }
    """
    txs     = list(Transaction.select().where(Transaction.user == user))
    income  = sum(t.amount_cents for t in txs if t.type == "income")
    expense = sum(t.amount_cents for t in txs if t.type == "expense")

    return {
        "income_cents":  income,
        "expense_cents": expense,
        "balance_cents": income - expense,
    }


def get_spending_by_category(
    user: User,
    date_from: date,
    date_to: date,
) -> list[dict]:
    """
    Returns spending broken down by category for a time period.
    Used for the pie chart on the Analytics page.

    Returns sorted list (largest first):
        [
            {
                "category":    <Category>,
                "spent_cents": 85000,
                "percent":     42.5,
                "color":       "#16A34A",
                "icon":        "🛒",
            },
            ...
        ]
    Expenses without a category are one row with "category": None; the caller
    names it, because the text depends on the language.
    """
    txs = list(
        Transaction
        .select()
        .where(
            Transaction.user == user,
            Transaction.type == "expense",
            Transaction.date >= date_from,
            Transaction.date <= date_to,
        )
    )

    totals: dict[int | None, int] = {}               # None — no category
    total_spent = 0

    for tx in txs:
        total_spent += tx.amount_cents
        totals[tx.category_id] = totals.get(tx.category_id, 0) + tx.amount_cents

    if not totals:
        return []

    categories = {
        c.id: c for c in Category.select().where(Category.id << list(totals.keys()))
    }

    result = []
    for cat_id, spent in totals.items():
        cat = categories.get(cat_id)
        if cat is None and cat_id is not None:
            continue
        result.append({
            "category":    cat,
            "spent_cents": spent,
            "percent":     round(spent / total_spent * 100, 1) if total_spent > 0 else 0.0,
            "color":       cat.color if cat else UNCATEGORIZED_COLOR,
            "icon":        cat.icon if cat else UNCATEGORIZED_ICON,
        })

    result.sort(key=lambda x: x["spent_cents"], reverse=True)
    return result


def get_daily_totals(
    user: User,
    date_from: date,
    date_to: date,
    type: str = "expense",
) -> list[dict]:
    """
    Returns daily totals for a period. Used for the bar chart.

    Returns:
        [
            {"date": date(2025, 3, 1), "amount_cents": 12000},
            {"date": date(2025, 3, 2), "amount_cents": 0},
            ...
        ]
    """
    txs = list(
        Transaction
        .select()
        .where(
            Transaction.user == user,
            Transaction.type == type,
            Transaction.date >= date_from,
            Transaction.date <= date_to,
        )
    )

    by_date: dict[date, int] = {}
    for tx in txs:
        by_date[tx.date] = by_date.get(tx.date, 0) + tx.amount_cents

    result  = []
    current = date_from
    while current <= date_to:
        result.append({"date": current, "amount_cents": by_date.get(current, 0)})
        current += timedelta(days=1)

    return result




def get_monthly_totals(user: User, year: int) -> list[dict]:
    """
    Returns income and expense totals for each month of a year, by the same
    months as the budget (see services/period_service.py).
    Used for the year-overview bar chart.
    """
    txs = list(
        Transaction
        .select()
        .where(
            Transaction.user == user,
            Transaction.date >= month_range(user, year, 1)[0],
            Transaction.date <= month_range(user, year, 12)[1],
        )
    )

    by_month: dict[int, dict] = {
        m: {"month": m, "income_cents": 0, "expense_cents": 0}
        for m in range(1, 13)
    }
    for tx in txs:
        _, m = month_of(user, tx.date)
        if tx.type == "income":
            by_month[m]["income_cents"] += tx.amount_cents
        else:
            by_month[m]["expense_cents"] += tx.amount_cents

    return list(by_month.values())


def get_top_categories(
    user: User,
    date_from: date,
    date_to: date,
    top_n: int = 5,
) -> list[dict]:
    """Returns the top N spending categories. Used on the Dashboard."""
    return get_spending_by_category(user, date_from, date_to)[:top_n]


def get_month_summary(user: User, year: int, month: int) -> dict:
    """
    Full summary for one month. Used on the Dashboard.

    Returns:
        {
            "income_cents":    200000,
            "expense_cents":   145000,
            "balance_cents":    55000,
            "top_categories":  [...],
            "days_left":        12,
            "daily_avg_cents":  4833,
        }
    """
    date_from, date_to = month_range(user, year, month)

    txs     = list(Transaction.select().where(
        Transaction.user == user,
        Transaction.date >= date_from,
        Transaction.date <= date_to,
    ))
    income  = sum(t.amount_cents for t in txs if t.type == "income")
    expense = sum(t.amount_cents for t in txs if t.type == "expense")

    today       = date.today()
    days_passed = (min(today, date_to) - date_from).days + 1
    days_left   = max(0, (date_to - today).days)
    daily_avg   = expense // days_passed if days_passed > 0 else 0

    return {
        "income_cents":    income,
        "expense_cents":   expense,
        "balance_cents":   income - expense,
        "top_categories":  get_top_categories(user, date_from, date_to, top_n=3),
        "days_left":       days_left,
        "daily_avg_cents": daily_avg,
    }


def get_yearly_totals(user, year: int) -> list[dict]:
    """
    Returns monthly income and expense totals for a given year.

    Returns list of 12 dicts:
    [
        {"month": 1, "income": 350000, "expense": 146000},
        ...
    ]
    """
    monthly = get_monthly_totals(user, year)
    return [
        {
            "month":   m["month"],
            "income":  m["income_cents"],
            "expense": m["expense_cents"],
        }
        for m in monthly
    ]


# ── v1.8.0 — Year statistics ─────────────────────────────────────────────────

def get_year_statistics(user, year: int) -> dict:
    """
    Calculates comprehensive year statistics:
    best/worst months, averages, savings rate, month-over-month changes.

    Returns:
        {
            "total_income":       3200000,
            "total_expense":      2100000,
            "total_saved":        1100000,
            "avg_income":          266666,
            "avg_expense":         175000,
            "savings_rate":          34.4,   # percent of income saved
            "best_month":  {"month": 3, "saved_cents": 250000},
            "worst_month": {"month": 7, "saved_cents": -30000},
            "highest_income":  {"month": 12, "amount_cents": 500000},
            "highest_expense": {"month": 1,  "amount_cents": 380000},
            "months": [
                {
                    "month":          1,
                    "income_cents":   300000,
                    "expense_cents":  250000,
                    "saved_cents":     50000,
                    "expense_change":  None,    # None for January (no prev month)
                    "has_data":        True,
                },
                ...
            ],
            "active_months": 9,   # months with at least one transaction
        }
    """
    monthly = get_monthly_totals(user, year)

    # Build enriched month data
    months_data = []
    for m in monthly:
        inc = m["income_cents"]
        exp = m["expense_cents"]
        has_data = (inc + exp) > 0
        months_data.append({
            "month":          m["month"],
            "income_cents":   inc,
            "expense_cents":  exp,
            "saved_cents":    inc - exp,
            "expense_change": None,  # filled below
            "has_data":       has_data,
        })

    # Calculate month-over-month expense change (percent)
    for i in range(1, 12):
        prev_exp = months_data[i - 1]["expense_cents"]
        curr_exp = months_data[i]["expense_cents"]
        if prev_exp > 0 and months_data[i]["has_data"]:
            change = round((curr_exp - prev_exp) / prev_exp * 100, 1)
            months_data[i]["expense_change"] = change

    # Filter months with data
    active = [m for m in months_data if m["has_data"]]
    active_count = len(active)

    # Totals
    total_income  = sum(m["income_cents"]  for m in months_data)
    total_expense = sum(m["expense_cents"] for m in months_data)
    total_saved   = total_income - total_expense

    # Averages (over active months only)
    avg_income  = total_income  // active_count if active_count > 0 else 0
    avg_expense = total_expense // active_count if active_count > 0 else 0

    # Savings rate
    savings_rate = round(total_saved / total_income * 100, 1) if total_income > 0 else 0.0

    # Best / worst month by savings (only among months with data)
    if active:
        best  = max(active, key=lambda m: m["saved_cents"])
        worst = min(active, key=lambda m: m["saved_cents"])
        hi_income  = max(active, key=lambda m: m["income_cents"])
        hi_expense = max(active, key=lambda m: m["expense_cents"])
    else:
        best = worst = hi_income = hi_expense = {"month": 0, "saved_cents": 0, "income_cents": 0, "expense_cents": 0}

    return {
        "total_income":     total_income,
        "total_expense":    total_expense,
        "total_saved":      total_saved,
        "avg_income":       avg_income,
        "avg_expense":      avg_expense,
        "savings_rate":     savings_rate,
        "best_month":       {"month": best["month"],       "saved_cents":  best["saved_cents"]},
        "worst_month":      {"month": worst["month"],      "saved_cents":  worst["saved_cents"]},
        "highest_income":   {"month": hi_income["month"],  "amount_cents": hi_income["income_cents"]},
        "highest_expense":  {"month": hi_expense["month"], "amount_cents": hi_expense["expense_cents"]},
        "months":           months_data,
        "active_months":    active_count,
    }
