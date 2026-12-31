"""
ui/pages/analytics.py
Analytics page — pie chart by category, bar chart by days, yearly overview,
year statistics with best/worst month and month comparison table.
"""

import customtkinter as ctk
from datetime import date

import matplotlib.ticker as ticker
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
# Figure, not pyplot: plt.subplots() also creates a window of its own for every
# chart, and destroying a native macOS one crashed Python (tests/test_charts.py)
from matplotlib.figure import Figure

from services.analytics_service import (
    get_spending_by_category, get_daily_totals, get_month_summary, get_years_with_data
)
from services.period_service import month_of, month_range, month_range_text
from utils.draw_text import drawable, slice_label
from utils.formatters import format_money_short, set_currency
from utils.i18n import t, months_list

# ── Theme colors — (light, dark) tuples ──────────────────────────────────────
BG_PAGE        = ("#F8FAFC", "#1A1A2E")
BG_CARD        = ("#FFFFFF", "#16213E")
BG_HEADER      = ("#FFFFFF", "#0F0F23")
BG_ROW_EVEN    = ("#FFFFFF", "#16213E")
BG_ROW_ODD     = ("#F8FAFC", "#1A1A2E")
BG_BAR         = ("#F1F5F9", "#0F3460")
TEXT_PRIMARY   = ("#1E293B", "#E2E8F0")
TEXT_SECONDARY = ("#64748B", "#94A3B8")
TEXT_MUTED     = ("#94A3B8", "#64748B")

def _is_dark():
    return ctk.get_appearance_mode() == "Dark"

def _chart_bg():
    return "#1A1A2E" if _is_dark() else "white"

def _chart_text():
    return "#94A3B8" if _is_dark() else "#64748B"

def _chart_grid():
    return "#2D2D44" if _is_dark() else "#F1F5F9"

def _chart_spine():
    return "#2D2D44" if _is_dark() else "#E2E8F0"


def _category_name(category) -> str:
    return category.name if category else t("uncategorized")


def _pie_figure(categories) -> Figure:
    """
    The pie chart with its legend. The "constrained" layout first reserves room
    for the legend at the right edge, then fits the pie into the rest — again
    on every resize.
    """
    bg     = _chart_bg()
    labels = [drawable(_category_name(c["category"]), lambda s: len(s) <= 26) for c in categories]
    sizes  = [c["spent_cents"] for c in categories]
    colors = [c["color"] for c in categories]

    fig = Figure(figsize=(7, 3.6), facecolor=bg, layout="constrained")
    ax = fig.subplots()
    ax.set_facecolor(bg)
    wedges, texts, autotexts = ax.pie(
        sizes, labels=None, colors=colors,
        autopct=slice_label, startangle=90,
        pctdistance=0.75,
        wedgeprops={"width": 0.6, "edgecolor": bg, "linewidth": 2},
    )
    for at in autotexts:
        at.set_fontsize(9)
        at.set_color("white")
        at.set_fontweight("bold")

    fig.legend(
        wedges, labels,
        loc="outside right center",
        fontsize=9, frameon=False,
        labelcolor=_chart_text(),
    )
    return fig


def _show_chart(card, fig: Figure) -> None:
    """Puts a chart into its card. weight=1 lets it shrink and grow with the window."""
    card.grid_columnconfigure(0, weight=1)
    canvas = FigureCanvasTkAgg(fig, master=card)
    canvas.draw()
    canvas.get_tk_widget().grid(row=1, column=0, padx=24, pady=(0, 20), sticky="ew")


class AnalyticsPage(ctk.CTkFrame):

    def __init__(self, parent, user, app):
        super().__init__(parent, fg_color=BG_PAGE, corner_radius=0)
        self.user  = user
        self.app   = app
        set_currency(user.currency)

        self.year, self.month = month_of(user, date.today())

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        self._build_header()
        self._build_body()

    def _build_header(self):
        header = ctk.CTkFrame(self, fg_color=BG_HEADER, corner_radius=0, height=72)
        header.grid(row=0, column=0, sticky="ew")
        header.grid_columnconfigure(0, weight=1)
        header.grid_propagate(False)

        ctk.CTkLabel(
            header, text=t("analytics"),
            font=ctk.CTkFont(size=22, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).grid(row=0, column=0, padx=32, pady=20, sticky="w")

        # the dates of the month, if it doesn't start on the 1st
        self.range_label = ctk.CTkLabel(
            header, text="", font=ctk.CTkFont(size=13), text_color=TEXT_MUTED,
        )
        self.range_label.grid(row=0, column=1, sticky="e")

        self.month_var = ctk.StringVar(value=months_list()[self.month - 1])

        ctk.CTkOptionMenu(
            header,
            values=months_list(),
            variable=self.month_var,
            width=140, height=34, corner_radius=8,
            font=ctk.CTkFont(size=13),
            command=self._on_month_change,
        ).grid(row=0, column=2, padx=(16, 8), pady=16, sticky="e")

        self.year_var = ctk.StringVar(value=str(self.year))

        ctk.CTkOptionMenu(
            header,
            values=[str(year) for year in get_years_with_data(self.user)],
            variable=self.year_var,
            width=90, height=34, corner_radius=8,
            font=ctk.CTkFont(size=13),
            command=self._on_year_change,
        ).grid(row=0, column=3, padx=(0, 32), pady=16, sticky="e")

    def _on_month_change(self, value):
        self.month = months_list().index(value) + 1
        self._refresh()

    def _on_year_change(self, value):
        self.year = int(value)
        self._refresh()

    def _build_body(self):
        self.scroll = ctk.CTkScrollableFrame(
            self, fg_color=BG_PAGE, corner_radius=0
        )
        self.scroll.grid(row=1, column=0, sticky="nsew", padx=0, pady=0)
        self.scroll.grid_columnconfigure(0, weight=1)
        self.update_idletasks()
        self._render_charts()

    def _refresh(self):
        for w in self.scroll.winfo_children():
            w.destroy()
        self._render_charts()

    def _render_charts(self):
        date_from, date_to = month_range(self.user, self.year, self.month)
        self.range_label.configure(text=month_range_text(self.user, self.year, self.month))

        summary    = get_month_summary(self.user, self.year, self.month)
        categories = get_spending_by_category(self.user, date_from, date_to)
        daily      = get_daily_totals(self.user, date_from, date_to)

        self._build_summary_cards(summary)
        self._build_pie_chart(categories)
        self._build_bar_chart(daily)
        self._build_category_table(categories)
        self._build_yearly_chart(self.scroll)
        self._build_year_stats(self.scroll)
        self._build_month_comparison(self.scroll)

    def _build_summary_cards(self, summary):
        row = ctk.CTkFrame(self.scroll, fg_color="transparent")
        row.grid(row=0, column=0, padx=32, pady=(24, 16), sticky="ew")
        row.grid_columnconfigure((0, 1, 2), weight=1)

        cards = [
            (f"📥 {t('income')}",   summary["income_cents"],  "#16A34A"),
            (f"📤 {t('expenses')}", summary["expense_cents"], "#DC2626"),
            (f"🏦 {t('saved')}",    summary["balance_cents"], "#2563EB"),
        ]
        for i, (label, cents, color) in enumerate(cards):
            card = ctk.CTkFrame(row, fg_color=BG_CARD, corner_radius=12)
            card.grid(row=0, column=i, padx=(0 if i == 0 else 12, 0), sticky="ew")

            ctk.CTkLabel(
                card, text=label,
                font=ctk.CTkFont(size=12), text_color=TEXT_SECONDARY,
            ).grid(row=0, column=0, padx=20, pady=(16, 4), sticky="w")

            ctk.CTkLabel(
                card, text=format_money_short(cents),
                font=ctk.CTkFont(size=20, weight="bold"), text_color=color,
            ).grid(row=1, column=0, padx=20, pady=(0, 16), sticky="w")

    def _build_pie_chart(self, categories):
        card = ctk.CTkFrame(self.scroll, fg_color=BG_CARD, corner_radius=12)
        card.grid(row=1, column=0, padx=32, pady=(0, 16), sticky="ew")

        ctk.CTkLabel(
            card, text=t("spending_by_category"),
            font=ctk.CTkFont(size=15, weight="bold"), text_color=TEXT_PRIMARY,
        ).grid(row=0, column=0, padx=24, pady=(20, 12), sticky="w")

        if not categories:
            ctk.CTkLabel(
                card, text=t("no_expense_data"),
                font=ctk.CTkFont(size=13), text_color=TEXT_MUTED,
            ).grid(row=1, column=0, padx=24, pady=(0, 24))
            return

        _show_chart(card, _pie_figure(categories))

    def _build_bar_chart(self, daily):
        card = ctk.CTkFrame(self.scroll, fg_color=BG_CARD, corner_radius=12)
        card.grid(row=2, column=0, padx=32, pady=(0, 16), sticky="ew")

        ctk.CTkLabel(
            card, text=t("daily_expenses"),
            font=ctk.CTkFont(size=15, weight="bold"), text_color=TEXT_PRIMARY,
        ).grid(row=0, column=0, padx=24, pady=(20, 12), sticky="w")

        amounts = [d["amount_cents"] / 100 for d in daily]
        labels  = [str(d["date"].day) for d in daily]
        bg      = _chart_bg()
        grid_c  = _chart_grid()
        text_c  = _chart_text()
        empty_c = "#2D2D44" if _is_dark() else "#F1F5F9"

        fig = Figure(figsize=(7, 2.8), facecolor=bg, layout="tight")
        ax = fig.subplots()
        ax.set_facecolor(bg)

        ax.bar(
            range(len(amounts)), amounts,
            color=["#DC2626" if a > 0 else empty_c for a in amounts],
            width=0.7, zorder=2,
        )

        ax.set_xticks(range(len(labels)))
        ax.set_xticklabels(labels, fontsize=8, color=text_c)
        ax.tick_params(axis="y", labelsize=8, colors=text_c)
        ax.spines[["top", "right", "left"]].set_visible(False)
        ax.spines["bottom"].set_color(grid_c)
        ax.yaxis.grid(True, color=grid_c, zorder=1)
        ax.set_axisbelow(True)
        _show_chart(card, fig)

    def _build_category_table(self, categories):
        if not categories:
            return

        card = ctk.CTkFrame(self.scroll, fg_color=BG_CARD, corner_radius=12)
        card.grid(row=3, column=0, padx=32, pady=(0, 16), sticky="ew")
        card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            card, text=t("breakdown"),
            font=ctk.CTkFont(size=15, weight="bold"), text_color=TEXT_PRIMARY,
        ).grid(row=0, column=0, columnspan=3, padx=24, pady=(20, 12), sticky="w")

        # Fixed column widths for consistent alignment
        def _configure_row(frame):
            frame.grid_columnconfigure(0, minsize=160)
            frame.grid_columnconfigure(1, weight=1)
            frame.grid_columnconfigure(2, minsize=180)

        for i, c in enumerate(categories):
            bg = BG_ROW_EVEN if i % 2 == 0 else BG_ROW_ODD

            row_f = ctk.CTkFrame(card, fg_color=bg, corner_radius=0)
            row_f.grid(row=i + 1, column=0, columnspan=3, padx=0, pady=0, sticky="ew")
            _configure_row(row_f)

            ctk.CTkLabel(
                row_f,
                text=f"{c['icon']}  {_category_name(c['category'])}",
                font=ctk.CTkFont(size=13), text_color=TEXT_PRIMARY,
            ).grid(row=0, column=0, padx=24, pady=12, sticky="w")

            bar_bg = ctk.CTkFrame(row_f, fg_color=BG_BAR, corner_radius=3, height=6)
            bar_bg.grid(row=0, column=1, padx=16, sticky="ew")
            bar_bg.grid_propagate(False)

            pct = c["percent"] / 100
            if pct > 0:
                ctk.CTkFrame(
                    bar_bg, fg_color=c["color"], corner_radius=3, height=6
                ).place(relx=0, rely=0, relwidth=pct, relheight=1)

            ctk.CTkLabel(
                row_f,
                text=f"{format_money_short(c['spent_cents'])}  ·  {c['percent']}%",
                font=ctk.CTkFont(size=13, weight="bold"), text_color=TEXT_PRIMARY,
                width=160, anchor="e",
            ).grid(row=0, column=2, padx=(0, 24), pady=12, sticky="e")

    def _build_yearly_chart(self, parent):
        from services.analytics_service import get_yearly_totals

        data    = get_yearly_totals(self.user, self.year)
        months  = [d["month"] for d in data]
        income  = [d["income"]  / 100 for d in data]
        expense = [d["expense"] / 100 for d in data]

        # Short month labels (always in English for chart axis)
        month_labels = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                        "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

        bg      = _chart_bg()
        text_c  = _chart_text()
        grid_c  = _chart_grid()
        spine_c = _chart_spine()

        card = ctk.CTkFrame(parent, fg_color=BG_CARD, corner_radius=12)
        card.grid(row=4, column=0, padx=32, pady=(0, 16), sticky="ew")

        ctk.CTkLabel(
            card, text=t("year_overview", self.year),
            font=ctk.CTkFont(size=15, weight="bold"), text_color=TEXT_PRIMARY,
        ).grid(row=0, column=0, padx=24, pady=(20, 12), sticky="w")

        fig = Figure(figsize=(7, 3.5), facecolor=bg, layout="tight")
        ax = fig.subplots()
        ax.set_facecolor(bg)

        ax.plot(months, income,  color="#16A34A", linewidth=2.5,
                marker="o", markersize=5, label=t("income"))
        ax.plot(months, expense, color="#DC2626", linewidth=2.5,
                marker="o", markersize=5, label=t("expenses"))

        ax.fill_between(months, income,  alpha=0.08, color="#16A34A")
        ax.fill_between(months, expense, alpha=0.08, color="#DC2626")

        ax.set_xticks(months)
        ax.set_xticklabels(month_labels, fontsize=9, color=text_c)
        ax.tick_params(axis="y", labelsize=9, colors=text_c)
        ax.yaxis.set_major_formatter(
            ticker.FuncFormatter(lambda x, _: f"{int(x):,}".replace(",", " "))
        )
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.spines["left"].set_color(spine_c)
        ax.spines["bottom"].set_color(spine_c)
        ax.yaxis.grid(True, color=grid_c, linewidth=1)
        ax.legend(loc="upper right", fontsize=10, framealpha=0, labelcolor=text_c)
        _show_chart(card, fig)

    # ── v1.8.0 — Year statistics cards ────────────────────────────────────────

    def _build_year_stats(self, parent):
        from services.analytics_service import get_year_statistics

        stats = get_year_statistics(self.user, self.year)
        self._year_stats = stats  # save for month comparison table

        if stats["active_months"] == 0:
            return

        ml = months_list()

        card = ctk.CTkFrame(parent, fg_color=BG_CARD, corner_radius=12)
        card.grid(row=5, column=0, padx=32, pady=(0, 16), sticky="ew")
        card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            card, text=t("year_stats", self.year),
            font=ctk.CTkFont(size=15, weight="bold"), text_color=TEXT_PRIMARY,
        ).grid(row=0, column=0, padx=24, pady=(20, 16), sticky="w")

        # ── Top row: 3 cards (total income, total expense, savings rate) ──
        top_row = ctk.CTkFrame(card, fg_color="transparent")
        top_row.grid(row=1, column=0, padx=24, pady=(0, 12), sticky="ew")
        top_row.grid_columnconfigure((0, 1, 2), weight=1)

        top_cards = [
            (t("total_income_year"),  format_money_short(stats["total_income"]),  "#16A34A"),
            (t("total_expense_year"), format_money_short(stats["total_expense"]), "#DC2626"),
            (t("savings_rate"),       f"{stats['savings_rate']}%",                "#2563EB"),
        ]
        for i, (label, value, color) in enumerate(top_cards):
            mini = ctk.CTkFrame(top_row, fg_color=BG_ROW_ODD, corner_radius=8)
            mini.grid(row=0, column=i, padx=(0 if i == 0 else 8, 0), sticky="ew")

            ctk.CTkLabel(
                mini, text=label,
                font=ctk.CTkFont(size=11), text_color=TEXT_SECONDARY,
            ).grid(row=0, column=0, padx=16, pady=(12, 2), sticky="w")

            ctk.CTkLabel(
                mini, text=value,
                font=ctk.CTkFont(size=18, weight="bold"), text_color=color,
            ).grid(row=1, column=0, padx=16, pady=(0, 12), sticky="w")

        # ── Bottom row: 4 cards (best month, worst month, highest income, highest expense) ──
        bot_row = ctk.CTkFrame(card, fg_color="transparent")
        bot_row.grid(row=2, column=0, padx=24, pady=(0, 20), sticky="ew")
        bot_row.grid_columnconfigure((0, 1, 2, 3), weight=1)

        best_m  = stats["best_month"]
        worst_m = stats["worst_month"]
        hi_inc  = stats["highest_income"]
        hi_exp  = stats["highest_expense"]

        def _month_name(m: int) -> str:
            return ml[m - 1] if 1 <= m <= 12 else "—"

        bot_cards = [
            (
                f"🏆 {t('best_month')}",
                _month_name(best_m["month"]),
                format_money_short(best_m["saved_cents"]),
                "#16A34A",
            ),
            (
                f"📉 {t('worst_month')}",
                _month_name(worst_m["month"]),
                format_money_short(worst_m["saved_cents"]),
                "#DC2626",
            ),
            (
                f"📥 {t('highest_income')}",
                _month_name(hi_inc["month"]),
                format_money_short(hi_inc["amount_cents"]),
                "#16A34A",
            ),
            (
                f"📤 {t('highest_expense')}",
                _month_name(hi_exp["month"]),
                format_money_short(hi_exp["amount_cents"]),
                "#DC2626",
            ),
        ]

        for i, (label, month_name, value, color) in enumerate(bot_cards):
            mini = ctk.CTkFrame(bot_row, fg_color=BG_ROW_ODD, corner_radius=8)
            mini.grid(row=0, column=i, padx=(0 if i == 0 else 8, 0), sticky="ew")

            ctk.CTkLabel(
                mini, text=label,
                font=ctk.CTkFont(size=11), text_color=TEXT_SECONDARY,
            ).grid(row=0, column=0, padx=12, pady=(10, 0), sticky="w")

            ctk.CTkLabel(
                mini, text=month_name,
                font=ctk.CTkFont(size=14, weight="bold"), text_color=TEXT_PRIMARY,
            ).grid(row=1, column=0, padx=12, pady=(2, 0), sticky="w")

            ctk.CTkLabel(
                mini, text=value,
                font=ctk.CTkFont(size=12), text_color=color,
            ).grid(row=2, column=0, padx=12, pady=(0, 10), sticky="w")

    # ── v1.8.0 — Month comparison table ──────────────────────────────────────

    def _build_month_comparison(self, parent):
        stats = getattr(self, "_year_stats", None)
        if stats is None or stats["active_months"] == 0:
            return

        ml = months_list()

        card = ctk.CTkFrame(parent, fg_color=BG_CARD, corner_radius=12)
        card.grid(row=6, column=0, padx=32, pady=(0, 32), sticky="ew")
        card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            card, text=t("month_comparison"),
            font=ctk.CTkFont(size=15, weight="bold"), text_color=TEXT_PRIMARY,
        ).grid(row=0, column=0, padx=24, pady=(20, 12), sticky="w")

        # Column widths for labels (fixed so all rows align)
        W_MONTH  = 120
        W_NUM    = 130
        W_CHANGE = 110

        # Fixed column widths for consistent alignment across all rows
        def _configure_cols(frame):
            frame.grid_columnconfigure(0, weight=0, minsize=W_MONTH)
            frame.grid_columnconfigure(1, weight=1, minsize=W_NUM)
            frame.grid_columnconfigure(2, weight=1, minsize=W_NUM)
            frame.grid_columnconfigure(3, weight=1, minsize=W_NUM)
            frame.grid_columnconfigure(4, weight=0, minsize=W_CHANGE)

        # Table header
        header_f = ctk.CTkFrame(card, fg_color=BG_BAR, corner_radius=0)
        header_f.grid(row=1, column=0, padx=0, pady=0, sticky="ew")
        _configure_cols(header_f)

        headers = [
            (t("month_col"),     W_MONTH),
            (t("income"),        W_NUM),
            (t("expenses"),      W_NUM),
            (t("saved"),         W_NUM),
            (t("change_vs_prev"),W_CHANGE),
        ]
        for i, (h, w) in enumerate(headers):
            anchor = "w" if i == 0 else "e"
            ctk.CTkLabel(
                header_f, text=h,
                font=ctk.CTkFont(size=12, weight="bold"), text_color=TEXT_SECONDARY,
                width=w, anchor=anchor,
            ).grid(row=0, column=i, padx=16, pady=10, sticky=anchor)

        # Table rows
        for idx, m in enumerate(stats["months"]):
            if not m["has_data"]:
                continue

            bg = BG_ROW_EVEN if idx % 2 == 0 else BG_ROW_ODD

            row_f = ctk.CTkFrame(card, fg_color=bg, corner_radius=0)
            row_f.grid(row=idx + 2, column=0, padx=0, pady=0, sticky="ew")
            _configure_cols(row_f)

            # Month name
            ctk.CTkLabel(
                row_f, text=ml[m["month"] - 1],
                font=ctk.CTkFont(size=13, weight="bold"), text_color=TEXT_PRIMARY,
                width=W_MONTH, anchor="w",
            ).grid(row=0, column=0, padx=16, pady=10, sticky="w")

            # Income
            ctk.CTkLabel(
                row_f, text=format_money_short(m["income_cents"]),
                font=ctk.CTkFont(size=13), text_color="#16A34A",
                width=W_NUM, anchor="e",
            ).grid(row=0, column=1, padx=16, pady=10, sticky="e")

            # Expenses
            ctk.CTkLabel(
                row_f, text=format_money_short(m["expense_cents"]),
                font=ctk.CTkFont(size=13), text_color="#DC2626",
                width=W_NUM, anchor="e",
            ).grid(row=0, column=2, padx=16, pady=10, sticky="e")

            # Saved
            saved = m["saved_cents"]
            saved_color = "#16A34A" if saved >= 0 else "#DC2626"
            ctk.CTkLabel(
                row_f, text=format_money_short(saved),
                font=ctk.CTkFont(size=13, weight="bold"), text_color=saved_color,
                width=W_NUM, anchor="e",
            ).grid(row=0, column=3, padx=16, pady=10, sticky="e")

            # Change vs previous month (capped at ±999%)
            change = m["expense_change"]
            if change is None:
                change_text  = "—"
                change_color = TEXT_MUTED
            elif change > 999:
                change_text  = "▲ >999%"
                change_color = "#DC2626"
            elif change > 0:
                change_text  = f"▲ +{change}%"
                change_color = "#DC2626"
            elif change < -999:
                change_text  = "▼ <-999%"
                change_color = "#16A34A"
            elif change < 0:
                change_text  = f"▼ {change}%"
                change_color = "#16A34A"
            else:
                change_text  = "= 0%"
                change_color = TEXT_SECONDARY

            ctk.CTkLabel(
                row_f, text=change_text,
                font=ctk.CTkFont(size=12), text_color=change_color,
                width=W_CHANGE, anchor="e",
            ).grid(row=0, column=4, padx=16, pady=10, sticky="e")

        # ── Average row ──
        avg_f = ctk.CTkFrame(card, fg_color=BG_BAR, corner_radius=0)
        avg_f.grid(row=99, column=0, padx=0, pady=0, sticky="ew")
        _configure_cols(avg_f)

        # Round averages to whole currency units for clean display
        avg_income  = round(stats["avg_income"]  / 100) * 100
        avg_expense = round(stats["avg_expense"] / 100) * 100
        avg_saved   = avg_income - avg_expense

        ctk.CTkLabel(
            avg_f, text=t("average"),
            font=ctk.CTkFont(size=13, weight="bold"), text_color=TEXT_PRIMARY,
            width=W_MONTH, anchor="w",
        ).grid(row=0, column=0, padx=16, pady=10, sticky="w")

        ctk.CTkLabel(
            avg_f, text=format_money_short(avg_income),
            font=ctk.CTkFont(size=13, weight="bold"), text_color="#16A34A",
            width=W_NUM, anchor="e",
        ).grid(row=0, column=1, padx=16, pady=10, sticky="e")

        ctk.CTkLabel(
            avg_f, text=format_money_short(avg_expense),
            font=ctk.CTkFont(size=13, weight="bold"), text_color="#DC2626",
            width=W_NUM, anchor="e",
        ).grid(row=0, column=2, padx=16, pady=10, sticky="e")

        avg_saved_color = "#16A34A" if avg_saved >= 0 else "#DC2626"
        ctk.CTkLabel(
            avg_f, text=format_money_short(avg_saved),
            font=ctk.CTkFont(size=13, weight="bold"), text_color=avg_saved_color,
            width=W_NUM, anchor="e",
        ).grid(row=0, column=3, padx=16, pady=10, sticky="e")

        ctk.CTkLabel(
            avg_f, text="",
            font=ctk.CTkFont(size=12), text_color=TEXT_MUTED,
            width=W_CHANGE, anchor="e",
        ).grid(row=0, column=4, padx=16, pady=10, sticky="e")
