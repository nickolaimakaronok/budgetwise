"""
ui/pages/transactions.py
Transactions page — full CRUD for transactions with filters, tags, and CSV export.
"""

import customtkinter as ctk
from datetime import date
from tkinter import messagebox, filedialog
from services.transaction_service import (
    filter_transactions, delete_transaction,
    set_recurring, is_series_active, create_recurring_for_month,
    count_recurring_copies, check_year, MIN_YEAR, MAX_YEAR,
)
from services.category_service import category_labels, get_active_categories
from services.tag_service import (
    get_all_tags, get_transaction_tags, set_transaction_tags,
    parse_tags_string, format_tags_edit,
)
from services.csv_export_service import COLUMNS, export_transactions_csv
from services.currency_service import (
    add_transaction_in_currency, currencies_to_offer, get_rates, parse_rate, remember_rate,
    update_transaction_in_currency,
)
from ui.components.amount_currency_field import AmountCurrencyField
from ui.components.export_pdf_dialog import ExportPdfDialog
from models.models import Category
from utils.currencies import currency_symbol
from utils.formatters import format_money, format_money_short, format_date, set_currency, parse_money, parse_date
from utils.i18n import t

# ── Theme colors — (light, dark) tuples ──────────────────────────────────────
BG_PAGE        = ("#F8FAFC", "#1A1A2E")
BG_CARD        = ("#FFFFFF", "#16213E")
BG_HEADER      = ("#FFFFFF", "#0F0F23")
BG_INPUT       = ("#F1F5F9", "#0F3460")
BG_ROW_EVEN    = ("#FFFFFF", "#16213E")
BG_ROW_ODD     = ("#F8FAFC", "#1A1A2E")
BG_TOGGLE      = ("#F1F5F9", "#0F3460")
BG_TAG         = ("#EFF6FF", "#1E3A5F")
TEXT_PRIMARY   = ("#1E293B", "#E2E8F0")
TEXT_SECONDARY = ("#64748B", "#94A3B8")
TEXT_MUTED     = ("#94A3B8", "#64748B")
TEXT_TAG       = ("#2563EB", "#3B82F6")
HOVER_BLUE     = ("#EFF6FF", "#1E3A5F")
HOVER_RED      = ("#FEE2E2", "#3D1A1A")
BTN_SECONDARY  = ("#F1F5F9", "#0F3460")
BTN_SECONDARY_HOVER = ("#E2E8F0", "#1A4A7A")

# Each row is ~10 real widgets, so the list draws this many at a time;
# "Show more" adds the next batch. Filters and search always cover ALL rows.
PAGE_SIZE = 200

class TransactionsPage(ctk.CTkFrame):

    def __init__(self, parent, user, app):
        super().__init__(parent, fg_color=BG_PAGE, corner_radius=0)
        self.user = user
        self.app  = app

        set_currency(user.currency)

        self.filter_type      = "all"
        self.filter_category  = None
        self.filter_date_from = None
        self.filter_date_to   = None
        self.filter_tag       = None
        self.search_var       = ctk.StringVar()

        self._all_txs: list   = []    # current filtered result — ALL matching rows
        self._shown           = 0     # how many of them are drawn
        self._more_btn        = None  # the "Show more" button, if any

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)

        self._build_header()
        self._build_filters()
        self._build_table()

    def _build_header(self):
        header = ctk.CTkFrame(self, fg_color=BG_HEADER, corner_radius=0, height=72)
        header.grid(row=0, column=0, sticky="ew")
        header.grid_columnconfigure(0, weight=1)
        header.grid_propagate(False)

        ctk.CTkLabel(
            header, text=t("transactions"),
            font=ctk.CTkFont(size=22, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).grid(row=0, column=0, padx=32, pady=20, sticky="w")

        btn_frame = ctk.CTkFrame(header, fg_color="transparent")
        btn_frame.grid(row=0, column=1, padx=32, pady=16, sticky="e")

        ctk.CTkButton(
            btn_frame, text=t("import_csv"),
            width=130, height=36, corner_radius=8,
            fg_color=BTN_SECONDARY, hover_color=BTN_SECONDARY_HOVER,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(size=13),
            command=self._open_import_dialog,
        ).grid(row=0, column=0, padx=(0, 8))

        ctk.CTkButton(
            btn_frame, text=t("export_csv"),
            width=130, height=36, corner_radius=8,
            fg_color=BTN_SECONDARY, hover_color=BTN_SECONDARY_HOVER,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(size=13),
            command=self._export_csv,
        ).grid(row=0, column=1, padx=(0, 8))

        ctk.CTkButton(
            btn_frame, text=t("export_pdf"),
            width=130, height=36, corner_radius=8,
            fg_color=BTN_SECONDARY, hover_color=BTN_SECONDARY_HOVER,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(size=13),
            command=self._export_pdf,
        ).grid(row=0, column=2, padx=(0, 8))

        ctk.CTkButton(
            btn_frame, text=t("add_transaction"),
            width=160, height=36, corner_radius=8,
            fg_color="#2563EB", hover_color="#1D4ED8",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._open_add_dialog,
        ).grid(row=0, column=3)

    def _build_filters(self):
        filters = ctk.CTkFrame(self, fg_color=BG_HEADER, corner_radius=0, height=100)
        filters.grid(row=1, column=0, sticky="ew")
        filters.grid_propagate(False)
        filters.grid_columnconfigure(4, weight=1)

        search_row = ctk.CTkFrame(filters, fg_color="transparent")
        search_row.grid(row=0, column=0, columnspan=9, padx=32, pady=(10, 0), sticky="ew")
        search_row.grid_columnconfigure(0, weight=1)

        # trace_add works on Tk 8.6 AND Tk 9 — the old trace("w") was removed in Tk 9
        self.search_var.trace_add("write", lambda *args: self._on_search())

        self.search_entry = ctk.CTkEntry(
            search_row,
            textvariable=self.search_var,
            placeholder_text=t("search_placeholder"),
            height=34, corner_radius=8,
            font=ctk.CTkFont(size=13),
        )
        self.search_entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        ctk.CTkButton(
            search_row, text=t("search"),
            width=80, height=34, corner_radius=8,
            fg_color="#2563EB", hover_color="#1D4ED8",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._on_search,
        ).grid(row=0, column=1)

        self.type_var = ctk.StringVar(value=t("all"))
        ctk.CTkSegmentedButton(
            filters,
            values=[t("all"), t("income"), t("expense")],
            variable=self.type_var,
            font=ctk.CTkFont(size=12),
            width=200, height=32,
            command=self._on_type_filter,
        ).grid(row=1, column=0, padx=(32, 12), pady=(8, 12))

        categories = list(Category.select().where(
            (Category.user == self.user) | (Category.user.is_null())
        ).order_by(Category.name))

        self.cat_options = {t("all_categories"): None}
        self.cat_options.update(category_labels(categories))

        self.cat_var = ctk.StringVar(value=t("all_categories"))
        ctk.CTkOptionMenu(
            filters,
            values=list(self.cat_options.keys()),
            variable=self.cat_var,
            width=180, height=32, corner_radius=6,
            font=ctk.CTkFont(size=12),
            command=self._on_category_filter,
        ).grid(row=1, column=1, padx=(0, 12), pady=(8, 12))

        # ── Tag filter ────────────────────────────────────────────────────────
        user_tags = get_all_tags(self.user)
        self.tag_options = {t("all_tags"): None}
        for tg in user_tags:
            self.tag_options[f"#{tg.name}"] = tg

        self.tag_var = ctk.StringVar(value=t("all_tags"))
        self.tag_menu = ctk.CTkOptionMenu(
            filters,
            values=list(self.tag_options.keys()),
            variable=self.tag_var,
            width=140, height=32, corner_radius=6,
            font=ctk.CTkFont(size=12),
            command=self._on_tag_filter,
        )
        self.tag_menu.grid(row=1, column=2, padx=(0, 12), pady=(8, 12))

        ctk.CTkLabel(
            filters, text=t("date_from"),
            font=ctk.CTkFont(size=12), text_color=TEXT_SECONDARY,
        ).grid(row=1, column=3, padx=(0, 4), pady=(8, 12))

        self.date_from_entry = ctk.CTkEntry(
            filters, placeholder_text="DD.MM.YYYY",
            width=110, height=32, corner_radius=6,
            font=ctk.CTkFont(size=12),
        )
        self.date_from_entry.grid(row=1, column=4, padx=(0, 8), pady=(8, 12))

        ctk.CTkLabel(
            filters, text=t("date_to"),
            font=ctk.CTkFont(size=12), text_color=TEXT_SECONDARY,
        ).grid(row=1, column=5, padx=(0, 4), pady=(8, 12), sticky="e")

        self.date_to_entry = ctk.CTkEntry(
            filters, placeholder_text="DD.MM.YYYY",
            width=110, height=32, corner_radius=6,
            font=ctk.CTkFont(size=12),
        )
        self.date_to_entry.grid(row=1, column=6, padx=(0, 8), pady=(8, 12))

        ctk.CTkButton(
            filters, text=t("apply"),
            width=70, height=32, corner_radius=6,
            fg_color="#2563EB", hover_color="#1D4ED8",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._apply_date_filter,
        ).grid(row=1, column=7, padx=(0, 8), pady=(8, 12))

        ctk.CTkButton(
            filters, text=t("reset"),
            width=70, height=32, corner_radius=6,
            fg_color=BTN_SECONDARY, hover_color=BTN_SECONDARY_HOVER,
            text_color=TEXT_SECONDARY,
            font=ctk.CTkFont(size=12),
            command=self._reset_filters,
        ).grid(row=1, column=8, padx=(0, 32), pady=(8, 12))

    def _on_type_filter(self, value: str):
        mapping = {
            t("all"):     "all",
            t("income"):  "income",
            t("expense"): "expense",
        }
        self.filter_type = mapping.get(value, "all")
        self._load_rows()

    def _on_category_filter(self, value: str):
        self.filter_category = self.cat_options.get(value)
        self._load_rows()

    def _on_tag_filter(self, value: str):
        self.filter_tag = self.tag_options.get(value)
        self._load_rows()

    def _apply_date_filter(self):
        from_text = self.date_from_entry.get().strip()
        to_text   = self.date_to_entry.get().strip()

        try:
            self.filter_date_from = parse_date(from_text) if from_text else None
        except ValueError:
            messagebox.showerror(t("error"), "Invalid 'From' date. Use DD.MM.YYYY")
            return

        try:
            self.filter_date_to = parse_date(to_text) if to_text else None
        except ValueError:
            messagebox.showerror(t("error"), "Invalid 'To' date. Use DD.MM.YYYY")
            return

        self._load_rows()

    def _on_search(self):
        self._load_rows()

    def _reset_filters(self):
        self.filter_type      = "all"
        self.filter_category  = None
        self.filter_date_from = None
        self.filter_date_to   = None
        self.filter_tag       = None
        self.type_var.set(t("all"))
        self.cat_var.set(t("all_categories"))
        self.tag_var.set(t("all_tags"))
        self.date_from_entry.delete(0, "end")
        self.date_to_entry.delete(0, "end")
        self.search_entry.delete(0, "end")
        self._load_rows()

    def _build_table(self):
        headers_frame = ctk.CTkFrame(self, fg_color=BG_INPUT, corner_radius=0, height=40)
        headers_frame.grid(row=2, column=0, sticky="ew", padx=32, pady=(8, 0))
        headers_frame.grid_propagate(False)
        headers_frame.grid_columnconfigure(1, weight=1)

        for col, (text, width) in enumerate([
            ("",              40),
            (t("category"),    0),
            (t("date"),      100),
            (t("note"),      180),
            (t("amount"),    120),
            ("",             120),
        ]):
            ctk.CTkLabel(
                headers_frame, text=text,
                font=ctk.CTkFont(size=12, weight="bold"),
                text_color=TEXT_SECONDARY, width=width, anchor="w",
            ).grid(row=0, column=col, padx=(12 if col == 0 else 8, 8), pady=10, sticky="w")

        self.rows_frame = ctk.CTkScrollableFrame(
            self, fg_color=BG_CARD, corner_radius=12
        )
        self.rows_frame.grid(row=3, column=0, sticky="nsew", padx=32, pady=(0, 32))
        self.rows_frame.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(3, weight=1)

        self._load_rows()

    def _current_filtered(self) -> list:
        """All transactions matching the current filters + search (no row limit)."""
        type_filter = None if self.filter_type == "all" else self.filter_type
        return filter_transactions(
            self.user,
            date_from=self.filter_date_from,
            date_to=self.filter_date_to,
            type=type_filter,
            category=self.filter_category,
            tag=self.filter_tag,
            search=self.search_entry.get(),
        )

    def _load_rows(self):
        for widget in self.rows_frame.winfo_children():
            widget.destroy()
        self._more_btn = None

        self._all_txs = self._current_filtered()
        self._shown = 0

        if not self._all_txs:
            ctk.CTkLabel(
                self.rows_frame,
                text=t("no_transactions_found"),
                font=ctk.CTkFont(size=14),
                text_color=TEXT_MUTED,
            ).grid(row=0, column=0, columnspan=6, pady=48)
            return

        self._show_more()

    def _show_more(self):
        """Draws the next PAGE_SIZE rows, plus a 'Show more' button if any remain."""
        if self._more_btn is not None:
            self._more_btn.destroy()
            self._more_btn = None

        start = self._shown
        end = min(self._shown + PAGE_SIZE, len(self._all_txs))
        for i in range(start, end):
            bg = BG_ROW_EVEN if i % 2 == 0 else BG_ROW_ODD
            self._transaction_row(i, self._all_txs[i], bg)
        self._shown = end

        remaining = len(self._all_txs) - self._shown
        if remaining > 0:
            self._more_btn = ctk.CTkButton(
                self.rows_frame,
                text=f"{t('shown_of', self._shown, len(self._all_txs))}  ·  "
                     f"{t('load_more', min(PAGE_SIZE, remaining))}",
                height=36, corner_radius=8,
                fg_color=BTN_SECONDARY, hover_color=BTN_SECONDARY_HOVER,
                text_color=TEXT_PRIMARY,
                font=ctk.CTkFont(size=13),
                command=self._show_more,
            )
            self._more_btn.grid(row=self._shown, column=0, columnspan=6, pady=12)



    def _transaction_row(self, row_idx: int, tx, bg):
        f = ctk.CTkFrame(self.rows_frame, fg_color=bg, corner_radius=0, height=52)
        f.grid(row=row_idx, column=0, columnspan=6, sticky="ew", pady=0)
        f.grid_columnconfigure(1, weight=1)
        f.grid_propagate(False)

        icon = tx.category.icon if tx.category else "💳"
        name = tx.category.name if tx.category else t("uncategorized")

        ctk.CTkLabel(f, text=icon, font=ctk.CTkFont(size=18), width=40
                     ).grid(row=0, column=0, padx=(16, 4), pady=14)

        # Category name + tags inline (tag_names preloaded by filter_transactions)
        tag_names = getattr(tx, "tag_names", [])
        tag_str = ""
        if tag_names:
            tag_str = "  " + " ".join(f"#{name}" for name in tag_names[:3])

        cat_label = ctk.CTkFrame(f, fg_color="transparent")
        cat_label.grid(row=0, column=1, padx=8, sticky="w")

        ctk.CTkLabel(cat_label, text=name, font=ctk.CTkFont(size=14),
                     text_color=TEXT_PRIMARY, anchor="w"
                     ).grid(row=0, column=0, sticky="w")

        if tag_str:
            ctk.CTkLabel(cat_label, text=tag_str, font=ctk.CTkFont(size=11),
                         text_color=TEXT_TAG, anchor="w"
                         ).grid(row=0, column=1, padx=(4, 0), sticky="w")

        ctk.CTkLabel(f, text=format_date(tx.date), font=ctk.CTkFont(size=13),
                     text_color=TEXT_SECONDARY, width=100
                     ).grid(row=0, column=2, padx=8)

        note_text = tx.note[:28] + "…" if len(tx.note) > 28 else tx.note
        if tx.is_recurring_series:  # template OR copy of a series
            note_text = f"🔄 {note_text}"

        ctk.CTkLabel(f, text=note_text,
                     font=ctk.CTkFont(size=13), text_color=TEXT_MUTED, width=180, anchor="w"
                     ).grid(row=0, column=3, padx=8, sticky="w")

        color = "#16A34A" if tx.type == "income" else "#DC2626"
        sign  = "+" if tx.type == "income" else "-"
        amount_text = f"{sign}{format_money_short(tx.amount_cents)}"
        if tx.is_foreign:
            # -79 ₪ and, under it in grey, what was actually paid: 20.00 €
            amount_box = ctk.CTkFrame(f, fg_color="transparent")
            amount_box.grid(row=0, column=4, padx=8)
            ctk.CTkLabel(
                amount_box, text=amount_text, height=22,
                font=ctk.CTkFont(size=14, weight="bold"),
                text_color=color, width=120,
            ).grid(row=0, column=0)
            ctk.CTkLabel(
                amount_box, text=format_money(tx.original_amount_cents, currency=tx.currency),
                height=16, font=ctk.CTkFont(size=11),
                text_color=TEXT_MUTED, width=120,
            ).grid(row=1, column=0)
        else:
            ctk.CTkLabel(
                f, text=amount_text,
                font=ctk.CTkFont(size=14, weight="bold"),
                text_color=color, width=120,
            ).grid(row=0, column=4, padx=8)

        action_frame = ctk.CTkFrame(f, fg_color="transparent")
        action_frame.grid(row=0, column=5, padx=(4, 16))

        ctk.CTkButton(
            action_frame, text="✏️", width=32, height=28,
            corner_radius=6, fg_color="transparent",
            hover_color=HOVER_BLUE, text_color=("#2563EB", "#3B82F6"),
            command=lambda tx=tx: self._open_edit_dialog(tx),
        ).grid(row=0, column=0, padx=(0, 4))

        ctk.CTkButton(
            action_frame, text="🗑", width=32, height=28,
            corner_radius=6, fg_color="transparent",
            hover_color=HOVER_RED, text_color="#DC2626",
            command=lambda tx=tx: self._delete(tx),
        ).grid(row=0, column=1)

    def _export_csv(self):
        filepath = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV files", "*.csv")],
            initialfile="transactions.csv",
            title=t("export_csv_title"),
        )
        if not filepath:
            return

        # Exactly what is on screen: all filters + search + tag, no row limit
        txs = self._current_filtered()

        try:
            count = export_transactions_csv(txs, filepath)
        except OSError as e:  # e.g. the file is open in Excel, or no write access
            messagebox.showerror(t("error"), str(e))
            return

        messagebox.showinfo(
            t("export_complete"),
            t("saved_to", count, filepath),
        )

    def _export_pdf(self):
        ExportPdfDialog(self, self.user)

    def _open_import_dialog(self):
        ImportCSVDialog(self, self.user, on_save=self._on_dialog_save)

    def _open_add_dialog(self):
        AddTransactionDialog(self, self.user, on_save=self._on_dialog_save)

    def _open_edit_dialog(self, tx):
        EditTransactionDialog(self, self.user, tx, on_save=self._on_dialog_save)

    def _on_dialog_save(self):
        """Reload rows and refresh tag filter options."""
        # Refresh tag filter dropdown
        user_tags = get_all_tags(self.user)
        self.tag_options = {t("all_tags"): None}
        for tg in user_tags:
            self.tag_options[f"#{tg.name}"] = tg
        # The menu keeps its own copy of the list, so it must be given the new one
        self.tag_menu.configure(values=list(self.tag_options.keys()))
        self._load_rows()

    def _delete(self, tx):
        ok = messagebox.askyesno(
            t("delete_transaction"),
            f"{t('delete_confirm')}\n"
            f"{tx.category.name if tx.category else t('uncategorized')} "
            f"— {format_money_short(tx.amount_cents)}",
        )
        if ok:
            delete_transaction(tx)
            self._load_rows()


# A new monthly series that adds more copies than this at once is confirmed first
COPIES_WITHOUT_ASKING = 12


def _year_is_fine(tx_date) -> bool:
    """False after a message if the year is an obvious typo (0202, 9999)."""
    try:
        check_year(tx_date)
        return True
    except ValueError:
        messagebox.showerror(t("error"), t("check_year", MIN_YEAR, MAX_YEAR))
        return False


# ── Add Transaction Dialog ────────────────────────────────────────────────────

class AddTransactionDialog(ctk.CTkToplevel):

    def __init__(self, parent, user, on_save):
        super().__init__(parent)
        self.user    = user
        self.on_save = on_save

        self.title(t("add_transaction_title"))
        self.geometry("420x730")
        self.resizable(False, False)
        self.grab_set()
        self.grid_columnconfigure(0, weight=1)
        self._build()

    def _build(self):
        pad = {"padx": 28, "sticky": "ew"}

        self.type_var = ctk.StringVar(value="expense")
        toggle = ctk.CTkFrame(self, fg_color=BG_TOGGLE, corner_radius=8)
        toggle.grid(row=0, column=0, padx=28, pady=(28, 0), sticky="ew")
        toggle.grid_columnconfigure((0, 1), weight=1)

        for col, (label, val) in enumerate([
            (t("expense"), "expense"),
            (t("income"),  "income"),
        ]):
            ctk.CTkRadioButton(
                toggle, text=label, variable=self.type_var, value=val,
                font=ctk.CTkFont(size=14, weight="bold"),
            ).grid(row=0, column=col, padx=16, pady=12)

        ctk.CTkLabel(self, text=t("amount_label"), font=ctk.CTkFont(size=13),
                     text_color=TEXT_SECONDARY).grid(row=1, column=0, padx=28, pady=(20, 4), sticky="w")

        # amount + currency (+ rate row for another currency) — see ui/components
        self.amount_field = AmountCurrencyField(self, self.user)
        self.amount_field.grid(row=2, column=0, **pad)
        self.amount_entry = self.amount_field.amount_entry
        self.amount_entry.focus()

        ctk.CTkLabel(self, text=t("category_label"), font=ctk.CTkFont(size=13),
                     text_color=TEXT_SECONDARY).grid(row=3, column=0, padx=28, pady=(16, 4), sticky="w")
        categories = get_active_categories(self.user)

        # "No category" comes first, as in the Edit window, but the first real
        # category is preselected: most new transactions should have one
        self.cat_map = {t("uncategorized"): None}
        self.cat_map.update(category_labels(categories))
        default_key = next((key for key, cat in self.cat_map.items() if cat is not None),
                           t("uncategorized"))
        self.cat_var = ctk.StringVar(value=default_key)
        ctk.CTkOptionMenu(
            self, values=list(self.cat_map.keys()),
            variable=self.cat_var,
            font=ctk.CTkFont(size=14), height=40, corner_radius=8,
        ).grid(row=4, column=0, **pad)

        ctk.CTkLabel(self, text=t("date_label"), font=ctk.CTkFont(size=13),
                     text_color=TEXT_SECONDARY).grid(row=5, column=0, padx=28, pady=(16, 4), sticky="w")
        self.date_entry = ctk.CTkEntry(
            self, placeholder_text="DD.MM.YYYY",
            font=ctk.CTkFont(size=14), height=40, corner_radius=8,
        )
        self.date_entry.insert(0, date.today().strftime("%d.%m.%Y"))
        self.date_entry.grid(row=6, column=0, **pad)

        ctk.CTkLabel(self, text=t("note_label"), font=ctk.CTkFont(size=13),
                     text_color=TEXT_SECONDARY).grid(row=7, column=0, padx=28, pady=(16, 4), sticky="w")
        self.note_entry = ctk.CTkEntry(
            self, placeholder_text=t("note_placeholder"),
            font=ctk.CTkFont(size=14), height=40, corner_radius=8,
        )
        self.note_entry.grid(row=8, column=0, **pad)

        # ── Tags field ────────────────────────────────────────────────────────
        ctk.CTkLabel(self, text=t("tags_label"), font=ctk.CTkFont(size=13),
                     text_color=TEXT_SECONDARY).grid(row=9, column=0, padx=28, pady=(16, 4), sticky="w")
        self.tags_entry = ctk.CTkEntry(
            self, placeholder_text=t("tags_placeholder"),
            font=ctk.CTkFont(size=14), height=40, corner_radius=8,
        )
        self.tags_entry.grid(row=10, column=0, **pad)

        self.recurring_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            self,
            text=t("recurring"),
            variable=self.recurring_var,
            font=ctk.CTkFont(size=13),
            text_color=TEXT_PRIMARY,
            checkbox_width=20, checkbox_height=20,
        ).grid(row=11, column=0, padx=28, pady=(16, 0), sticky="w")

        ctk.CTkButton(
            self, text=t("save_transaction"),
            height=48, corner_radius=8,
            fg_color="#2563EB", hover_color="#1D4ED8",
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self._save,
        ).grid(row=12, column=0, padx=28, pady=28, sticky="ew")

    def _save(self):
        try:
            amount_cents = parse_money(self.amount_entry.get())
        except ValueError:
            messagebox.showerror(t("error"), t("invalid_amount"))
            return

        currency, rate_text = self.amount_field.currency_and_rate()
        if currency:
            try:
                parse_rate(rate_text)
            except ValueError:
                messagebox.showerror(t("error"), t("rate_invalid"))
                return

        try:
            tx_date = parse_date(self.date_entry.get())
        except ValueError:
            messagebox.showerror(t("error"), t("invalid_date"))
            return
        if not _year_is_fine(tx_date):
            return

        if self.recurring_var.get():
            copies = count_recurring_copies(tx_date, date.today())
            if copies > COPIES_WITHOUT_ASKING and not messagebox.askyesno(
                    t("recurring"), t("many_copies", copies, format_date(tx_date)), parent=self):
                return                       # the window stays open: the date can be corrected

        category = self.cat_map.get(self.cat_var.get())

        try:
            tx = add_transaction_in_currency(
                self.user, self.type_var.get(), amount_cents, currency, rate_text,
                category=category,
                tx_date=tx_date,
                note=self.note_entry.get(),
                is_recurring=self.recurring_var.get(),
            )
        except ValueError:  # 0 or a negative amount
            messagebox.showerror(t("error"), t("invalid_amount"))
            return

        remember_rate(self.user, currency, rate_text)

        # Save tags
        tag_names = parse_tags_string(self.tags_entry.get())
        if tag_names:
            set_transaction_tags(tx, self.user, tag_names)

        # Recurring transaction dated in an earlier month (e.g. rent since
        # August): create the copies up to this month right away,
        # instead of waiting for the next app launch.
        if tx.is_recurring:
            today = date.today()
            create_recurring_for_month(self.user, today.year, today.month)

        self.on_save()
        self.destroy()


# ── Edit Transaction Dialog ───────────────────────────────────────────────────

class EditTransactionDialog(ctk.CTkToplevel):

    def __init__(self, parent, user, tx, on_save):
        super().__init__(parent)
        self.user    = user
        self.tx      = tx
        self.on_save = on_save

        self.title(t("edit_transaction_title"))
        self.geometry("420x710")
        self.resizable(False, False)
        self.grab_set()
        self.grid_columnconfigure(0, weight=1)
        self._build()

    def _build(self):
        pad = {"padx": 28, "sticky": "ew"}

        self.type_var = ctk.StringVar(value=self.tx.type)
        toggle = ctk.CTkFrame(self, fg_color=BG_TOGGLE, corner_radius=8)
        toggle.grid(row=0, column=0, padx=28, pady=(28, 0), sticky="ew")
        toggle.grid_columnconfigure((0, 1), weight=1)

        for col, (label, val) in enumerate([
            (t("expense"), "expense"),
            (t("income"),  "income"),
        ]):
            ctk.CTkRadioButton(
                toggle, text=label, variable=self.type_var, value=val,
                font=ctk.CTkFont(size=14, weight="bold"),
            ).grid(row=0, column=col, padx=16, pady=12)

        ctk.CTkLabel(self, text=t("amount_label"), font=ctk.CTkFont(size=13),
                     text_color=TEXT_SECONDARY).grid(row=1, column=0, padx=28, pady=(20, 4), sticky="w")

        # A purchase in another currency is edited in that currency, with its own rate
        shown_cents = self.tx.original_amount_cents if self.tx.is_foreign else self.tx.amount_cents
        self.amount_field = AmountCurrencyField(
            self, self.user, amount_text=f"{shown_cents / 100:.2f}",
            currency=self.tx.currency, rate=self.tx.exchange_rate,
        )
        self.amount_field.grid(row=2, column=0, **pad)
        self.amount_entry = self.amount_field.amount_entry
        self.amount_entry.focus()

        ctk.CTkLabel(self, text=t("category_label"), font=ctk.CTkFont(size=13),
                     text_color=TEXT_SECONDARY).grid(row=3, column=0, padx=28, pady=(16, 4), sticky="w")
        categories = get_active_categories(self.user)
        # "No category" comes first and is preselected when the transaction has none
        # (e.g. after a CSV import) — saving must not assign a category nobody picked
        if self.tx.category and self.tx.category not in categories:
            categories.append(self.tx.category)          # its own category stays even if archived
        self.cat_map = {t("uncategorized"): None}
        self.cat_map.update(category_labels(categories, own=self.tx.category))
        # looked up by the category, not by the text: another one may have the same name
        current_cat_key = next(key for key, cat in self.cat_map.items() if cat == self.tx.category)

        self.cat_var = ctk.StringVar(value=current_cat_key)
        ctk.CTkOptionMenu(
            self, values=list(self.cat_map.keys()),
            variable=self.cat_var,
            font=ctk.CTkFont(size=14), height=40, corner_radius=8,
        ).grid(row=4, column=0, **pad)

        ctk.CTkLabel(self, text=t("date_label"), font=ctk.CTkFont(size=13),
                     text_color=TEXT_SECONDARY).grid(row=5, column=0, padx=28, pady=(16, 4), sticky="w")
        self.date_entry = ctk.CTkEntry(
            self, font=ctk.CTkFont(size=14), height=40, corner_radius=8,
        )
        self.date_entry.insert(0, self.tx.date.strftime("%d.%m.%Y"))
        self.date_entry.grid(row=6, column=0, **pad)

        ctk.CTkLabel(self, text=t("note_label"), font=ctk.CTkFont(size=13),
                     text_color=TEXT_SECONDARY).grid(row=7, column=0, padx=28, pady=(16, 4), sticky="w")
        self.note_entry = ctk.CTkEntry(
            self, font=ctk.CTkFont(size=14), height=40, corner_radius=8,
        )
        self.note_entry.insert(0, self.tx.note)
        self.note_entry.grid(row=8, column=0, **pad)

        # ── Tags field (pre-filled with existing tags) ────────────────────────
        ctk.CTkLabel(self, text=t("tags_label"), font=ctk.CTkFont(size=13),
                     text_color=TEXT_SECONDARY).grid(row=9, column=0, padx=28, pady=(16, 4), sticky="w")
        self.tags_entry = ctk.CTkEntry(
            self, placeholder_text=t("tags_placeholder"),
            font=ctk.CTkFont(size=14), height=40, corner_radius=8,
        )
        existing_tags = get_transaction_tags(self.tx)
        if existing_tags:
            self.tags_entry.insert(0, format_tags_edit(existing_tags))
        self.tags_entry.grid(row=10, column=0, **pad)

        # ── Repeat monthly — applies to the whole series (template or copy) ──
        self.was_recurring = is_series_active(self.tx)
        self.recurring_var = ctk.BooleanVar(value=self.was_recurring)
        ctk.CTkCheckBox(
            self,
            text=t("recurring"),
            variable=self.recurring_var,
            font=ctk.CTkFont(size=13),
            text_color=TEXT_PRIMARY,
            checkbox_width=20, checkbox_height=20,
        ).grid(row=11, column=0, padx=28, pady=(16, 0), sticky="w")

        ctk.CTkButton(
            self, text=t("save_changes"),
            height=48, corner_radius=8,
            fg_color="#2563EB", hover_color="#1D4ED8",
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self._save,
        ).grid(row=12, column=0, padx=28, pady=28, sticky="ew")

    def _save(self):
        try:
            amount_cents = parse_money(self.amount_entry.get())
        except ValueError:
            messagebox.showerror(t("error"), t("invalid_amount"))
            return

        try:
            tx_date = parse_date(self.date_entry.get())
        except ValueError:
            messagebox.showerror(t("error"), t("invalid_date"))
            return
        # an old wrong date is not in the way of editing the rest
        if tx_date != self.tx.date and not _year_is_fine(tx_date):
            return

        currency, rate_text = self.amount_field.currency_and_rate()
        if currency:
            try:
                parse_rate(rate_text)
            except ValueError:
                messagebox.showerror(t("error"), t("rate_invalid"))
                return

        category = self.cat_map.get(self.cat_var.get())
        # before the update changes self.tx
        same_rate = (currency == self.tx.currency
                     and (not currency or parse_rate(rate_text) == parse_rate(self.tx.exchange_rate)))

        try:
            update_transaction_in_currency(
                self.tx, self.user, amount_cents, currency, rate_text,
                category=category,
                tx_date=tx_date,
                note=self.note_entry.get(),
                type=self.type_var.get(),
            )
        except ValueError:  # 0 or a negative amount
            messagebox.showerror(t("error"), t("invalid_amount"))
            return

        if not same_rate:          # a rate deleted in Settings must not come back by itself
            remember_rate(self.user, currency, rate_text)

        # Update tags
        tag_names = parse_tags_string(self.tags_entry.get())
        set_transaction_tags(self.tx, self.user, tag_names)

        # Start / stop the monthly series — only if the checkbox was changed
        wants_recurring = self.recurring_var.get()
        if wants_recurring != self.was_recurring:
            set_recurring(self.tx, wants_recurring)
            if wants_recurring:
                today = date.today()
                create_recurring_for_month(self.user, today.year, today.month)

        self.on_save()
        self.destroy()


# ── Import CSV Dialog ─────────────────────────────────────────────────────────

class ImportCSVDialog(ctk.CTkToplevel):
    """
    CSV import wizard:
    1. Pick file → preview first rows
    2. Map columns (date, amount, note) via dropdowns
    3. Pick date format
    4. Import — if some rows have errors or are in the app already, first
       shows them and asks; nothing is saved before that
    """

    def __init__(self, parent, user, on_save):
        super().__init__(parent)
        self.user    = user
        self.on_save = on_save
        self.preview = None

        self.title(t("import_csv_title"))
        self.geometry("620x740")
        self.resizable(False, False)
        self.grab_set()
        self.grid_columnconfigure(0, weight=1)
        self._build_step1()

    def _build_step1(self):
        """Step 1: Pick file."""
        for w in self.winfo_children():
            w.destroy()

        ctk.CTkLabel(
            self, text=t("import_csv_title"),
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).grid(row=0, column=0, padx=28, pady=(28, 4), sticky="w")

        ctk.CTkLabel(
            self, text=t("import_csv_sub"),
            font=ctk.CTkFont(size=13),
            text_color=TEXT_SECONDARY,
        ).grid(row=1, column=0, padx=28, pady=(0, 20), sticky="w")

        ctk.CTkButton(
            self, text=t("choose_file"),
            height=48, corner_radius=8,
            fg_color="#2563EB", hover_color="#1D4ED8",
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self._pick_file,
        ).grid(row=2, column=0, padx=28, pady=(0, 12), sticky="ew")

        self.status_label = ctk.CTkLabel(
            self, text="",
            font=ctk.CTkFont(size=12), text_color=TEXT_MUTED,
        )
        self.status_label.grid(row=3, column=0, padx=28, pady=(0, 8), sticky="w")

    def _pick_file(self):
        filepath = filedialog.askopenfilename(
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
            title=t("choose_file"),
        )
        if not filepath:
            return

        self.filepath = filepath

        try:
            from services.csv_import_service import read_csv_preview
            # 50 rows: enough to guess the amount sign; only 4 are shown
            self.preview = read_csv_preview(filepath, max_rows=50)
        except Exception as e:
            messagebox.showerror(t("error"), str(e))
            return

        self._build_step2()

    def _build_step2(self):
        """Step 2: Map columns + preview + import."""
        for w in self.winfo_children():
            w.destroy()

        headers = self.preview["headers"]
        col_options = [f"{i}: {h}" for i, h in enumerate(headers)]

        ctk.CTkLabel(
            self, text=t("import_csv_title"),
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).grid(row=0, column=0, padx=28, pady=(28, 4), sticky="w")

        from services.csv_import_service import ENCODING_LABELS
        encoding = ENCODING_LABELS.get(self.preview["encoding"], self.preview["encoding"])
        info_text = (f'{t("import_file_info", self.preview["total_rows"])}'
                     f'  ·  {t("encoding")}: {encoding}')
        info = ctk.CTkFrame(self, fg_color="transparent")
        info.grid(row=1, column=0, padx=28, pady=(0, 16), sticky="ew")
        ctk.CTkLabel(
            info, text=info_text,
            font=ctk.CTkFont(size=12), text_color=TEXT_SECONDARY,
        ).grid(row=0, column=0, sticky="w")

        # A file written by this app: everything is read from it, no columns to pick
        self.own_file_var = ctk.BooleanVar(value=self.preview["own"])
        if self.preview["own"]:
            ctk.CTkCheckBox(
                info, text=t("own_file"), variable=self.own_file_var,
                font=ctk.CTkFont(size=13, weight="bold"), text_color=TEXT_PRIMARY,
                checkbox_width=20, checkbox_height=20, command=self._on_own_file,
            ).grid(row=1, column=0, pady=(8, 0), sticky="w")
            ctk.CTkLabel(
                info, text=t("own_file_hint", currency_symbol(self.user.currency)),
                font=ctk.CTkFont(size=12), text_color=TEXT_SECONDARY, wraplength=550, justify="left",
            ).grid(row=2, column=0, pady=(4, 0), sticky="w")

        # ── Column mapping ────────────────────────────────────────────────
        mapping = ctk.CTkFrame(self, fg_color=BG_CARD, corner_radius=12)
        mapping.grid(row=2, column=0, padx=28, pady=(0, 12), sticky="ew")
        mapping.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            mapping, text=t("column_mapping"),
            font=ctk.CTkFont(size=14, weight="bold"), text_color=TEXT_PRIMARY,
        ).grid(row=0, column=0, columnspan=2, padx=16, pady=(12, 8), sticky="w")

        # Date column
        ctk.CTkLabel(mapping, text=t("date_column"),
                     font=ctk.CTkFont(size=12), text_color=TEXT_SECONDARY,
                     ).grid(row=1, column=0, padx=16, pady=4, sticky="w")
        self.date_col_var = ctk.StringVar(value=col_options[0])
        ctk.CTkOptionMenu(
            mapping, values=col_options, variable=self.date_col_var,
            font=ctk.CTkFont(size=12), height=32, corner_radius=6,
        ).grid(row=1, column=1, padx=16, pady=4, sticky="ew")

        # Amount column
        ctk.CTkLabel(mapping, text=t("amount_column"),
                     font=ctk.CTkFont(size=12), text_color=TEXT_SECONDARY,
                     ).grid(row=2, column=0, padx=16, pady=4, sticky="w")
        amt_default = col_options[min(1, len(col_options) - 1)]
        self.amount_col_var = ctk.StringVar(value=amt_default)
        ctk.CTkOptionMenu(
            mapping, values=col_options, variable=self.amount_col_var,
            font=ctk.CTkFont(size=12), height=32, corner_radius=6,
            command=lambda _value: self._guess_sign_mode(),  # re-guess for the new column
        ).grid(row=2, column=1, padx=16, pady=4, sticky="ew")

        # Note/description column
        ctk.CTkLabel(mapping, text=t("note_column"),
                     font=ctk.CTkFont(size=12), text_color=TEXT_SECONDARY,
                     ).grid(row=3, column=0, padx=16, pady=4, sticky="w")
        note_options = [t("skip_column")] + col_options
        # note_options[0] is "skip", so CSV column 2 sits at index 3
        note_default = note_options[3] if len(col_options) >= 3 else note_options[0]
        self.note_col_var = ctk.StringVar(value=note_default)
        ctk.CTkOptionMenu(
            mapping, values=note_options, variable=self.note_col_var,
            font=ctk.CTkFont(size=12), height=32, corner_radius=6,
        ).grid(row=3, column=1, padx=16, pady=4, sticky="ew")

        # Date format
        ctk.CTkLabel(mapping, text=t("date_format"),
                     font=ctk.CTkFont(size=12), text_color=TEXT_SECONDARY,
                     ).grid(row=4, column=0, padx=16, pady=4, sticky="w")
        from services.csv_import_service import (
            DATE_FORMATS, SIGN_SIGNED, SIGN_ALL_EXPENSE, SIGN_ALL_INCOME,
        )
        fmt_options = [label for _, label in DATE_FORMATS]
        self.date_fmt_var = ctk.StringVar(value=fmt_options[0])
        ctk.CTkOptionMenu(
            mapping, values=fmt_options, variable=self.date_fmt_var,
            font=ctk.CTkFont(size=12), height=32, corner_radius=6,
        ).grid(row=4, column=1, padx=16, pady=4, sticky="ew")

        # Amount sign — many banks list spending as positive numbers
        ctk.CTkLabel(mapping, text=t("amount_sign"),
                     font=ctk.CTkFont(size=12), text_color=TEXT_SECONDARY,
                     ).grid(row=5, column=0, padx=16, pady=(4, 12), sticky="w")
        self.sign_options = {
            t("sign_signed"): SIGN_SIGNED,
            t("sign_all_expense"): SIGN_ALL_EXPENSE,
            t("sign_all_income"): SIGN_ALL_INCOME,
        }
        self.sign_var = ctk.StringVar()
        ctk.CTkOptionMenu(
            mapping, values=list(self.sign_options.keys()), variable=self.sign_var,
            font=ctk.CTkFont(size=12), height=32, corner_radius=6,
        ).grid(row=5, column=1, padx=16, pady=(4, 12), sticky="ew")
        self._guess_sign_mode()

        # File currency — e.g. the statement of a euro card
        self._build_currency_row(mapping, row=6)

        # everything the user can set by hand; locked while the file is read as our own
        self.mapping_inputs = [w for frame in (mapping, *mapping.winfo_children())
                               for w in frame.winfo_children()
                               if isinstance(w, (ctk.CTkOptionMenu, ctk.CTkEntry))]
        if self.preview["own"]:
            self.amount_col_var.set(col_options[COLUMNS.index("amount")])
            self.note_col_var.set(col_options[COLUMNS.index("note")])
            self._guess_sign_mode()
            self._on_own_file()

        # ── Preview table ─────────────────────────────────────────────────
        ctk.CTkLabel(
            self, text=t("preview"),
            font=ctk.CTkFont(size=14, weight="bold"), text_color=TEXT_PRIMARY,
        ).grid(row=3, column=0, padx=28, pady=(0, 4), sticky="w")

        preview_frame = ctk.CTkFrame(self, fg_color=BG_CARD, corner_radius=8)
        preview_frame.grid(row=4, column=0, padx=28, pady=(0, 12), sticky="ew")

        # Header row
        for i, h in enumerate(headers[:6]):  # max 6 columns shown
            ctk.CTkLabel(
                preview_frame, text=h,
                font=ctk.CTkFont(size=11, weight="bold"),
                text_color=TEXT_SECONDARY, width=80,
            ).grid(row=0, column=i, padx=6, pady=6)

        # Data rows
        shown_rows = 2 if self.preview["own"] else 4         # the tick above needs the room
        for r, row in enumerate(self.preview["rows"][:shown_rows]):
            for i, cell in enumerate(row[:6]):
                display = cell[:15] + "…" if len(cell) > 15 else cell
                ctk.CTkLabel(
                    preview_frame, text=display,
                    font=ctk.CTkFont(size=11),
                    text_color=TEXT_PRIMARY, width=80,
                ).grid(row=r + 1, column=i, padx=6, pady=3)

        # ── Import button ─────────────────────────────────────────────────
        self.result_label = ctk.CTkLabel(
            self, text="", font=ctk.CTkFont(size=12), text_color=TEXT_SECONDARY,
        )
        self.result_label.grid(row=5, column=0, padx=28, pady=(0, 4), sticky="w")

        btn_row = ctk.CTkFrame(self, fg_color="transparent")
        btn_row.grid(row=6, column=0, padx=28, pady=(0, 28), sticky="ew")
        btn_row.grid_columnconfigure(1, weight=1)

        ctk.CTkButton(
            btn_row, text=t("back"),
            width=100, height=44, corner_radius=8,
            fg_color=BTN_SECONDARY, hover_color=BTN_SECONDARY_HOVER,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(size=14),
            command=self._build_step1,
        ).grid(row=0, column=0, padx=(0, 8))

        ctk.CTkButton(
            btn_row, text=t("import_btn", self.preview["total_rows"]),
            height=48, corner_radius=8,
            fg_color="#16A34A", hover_color="#15803D",
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self._do_import,
        ).grid(row=0, column=1, sticky="ew")

    def _on_own_file(self):
        state = "disabled" if self.own_file_var.get() else "normal"
        for widget in self.mapping_inputs:
            widget.configure(state=state)

    def _build_currency_row(self, mapping, row: int):
        """File currency: [EUR ▾]  1 EUR = [3.95] ₪ — the saved rate, editable; empty if there is none."""
        self.file_currency_var = ctk.StringVar(value=self.user.currency)
        self.saved_rates = {r.currency: r.rate for r in get_rates(self.user)}

        ctk.CTkLabel(mapping, text=t("file_currency"),
                     font=ctk.CTkFont(size=12), text_color=TEXT_SECONDARY,
                     ).grid(row=row, column=0, padx=16, pady=(0, 12), sticky="w")
        line = ctk.CTkFrame(mapping, fg_color="transparent")
        line.grid(row=row, column=1, padx=16, pady=(0, 12), sticky="w")
        ctk.CTkOptionMenu(
            line, values=currencies_to_offer(self.user),
            variable=self.file_currency_var, width=90,
            font=ctk.CTkFont(size=12), height=32, corner_radius=6,
            command=lambda _code: self._on_file_currency(),
        ).grid(row=0, column=0)
        self.file_rate_label = ctk.CTkLabel(line, text="", font=ctk.CTkFont(size=12))
        self.file_rate_label.grid(row=0, column=1, padx=(12, 6))
        self.file_rate_entry = ctk.CTkEntry(line, width=80, height=32, corner_radius=6,
                                            font=ctk.CTkFont(size=12))
        self.file_rate_entry.grid(row=0, column=2)
        self.file_rate_symbol = ctk.CTkLabel(line, text=currency_symbol(self.user.currency),
                                             font=ctk.CTkFont(size=12))
        self.file_rate_symbol.grid(row=0, column=3, padx=(6, 0))
        self._on_file_currency()

    def _on_file_currency(self):
        """Shows "1 EUR = [3.95] ₪" for another currency, hides it for the main one."""
        code = self.file_currency_var.get()
        rate_widgets = (self.file_rate_label, self.file_rate_entry, self.file_rate_symbol)
        if code == self.user.currency:
            for w in rate_widgets:
                w.grid_remove()
            return
        for w in rate_widgets:
            w.grid()
        self.file_rate_label.configure(text=f"1 {code} =")
        self.file_rate_entry.delete(0, "end")
        self.file_rate_entry.insert(0, self.saved_rates.get(code, ""))

    def _guess_sign_mode(self):
        """Pre-selects the sign option from the preview rows of the chosen amount column."""
        from services.csv_import_service import guess_sign_mode
        amount_col = int(self.amount_col_var.get().split(":")[0])
        mode = guess_sign_mode(self.preview["rows"], amount_col)
        for label, value in self.sign_options.items():
            if value == mode:
                self.sign_var.set(label)
                break

    def _do_import(self):
        from services.csv_import_service import (
            DATE_FORMATS, missing_categories, prepare_import, prepare_own_import,
        )

        self.typed_rate = (None, None)               # for remember_rate(), after saving
        if self.own_file_var.get():
            try:
                plan = prepare_own_import(self.user, self.filepath)
            except Exception as e:
                messagebox.showerror(t("error"), str(e))
                return
            # The amounts would be saved in the wrong currency: 400 ₪ as 400 €
            if plan["other_currency"]:
                messagebox.showerror(t("error"), t("own_file_other_currency", self.user.currency))
                return
            if (not plan["currency_known"]
                    and not messagebox.askyesno(t("import_csv_title"),
                                                t("own_file_ask_currency", self.user.currency))):
                return
            if plan["errors"] or plan["duplicates"] or missing_categories(plan["new"]):
                self._build_review(plan)
            else:
                self._save_rows(plan, plan["new"])
            return

        # Parse column indices from dropdown values ("0: Date" → 0)
        date_col = int(self.date_col_var.get().split(":")[0])
        amount_col = int(self.amount_col_var.get().split(":")[0])

        note_val = self.note_col_var.get()
        note_col = None
        if note_val != t("skip_column"):
            note_col = int(note_val.split(":")[0])

        # Find date format string
        fmt_label = self.date_fmt_var.get()
        date_format = "%d.%m.%Y"  # default
        for fmt_str, label in DATE_FORMATS:
            if label == fmt_label:
                date_format = fmt_str
                break

        # Our own file with the columns picked by hand: it says what its amounts are in
        chosen = self.file_currency_var.get()
        wrong = self.preview["main_currencies"] - {chosen}
        if wrong and amount_col == COLUMNS.index("amount"):
            messagebox.showerror(t("error"), t("own_file_wrong_currency", ", ".join(sorted(wrong)), chosen))
            return

        # Another currency: every row is converted with this one rate
        currency, rate = None, None
        if self.file_currency_var.get() != self.user.currency:
            currency, rate = self.file_currency_var.get(), self.file_rate_entry.get()
            try:
                parse_rate(rate)
            except ValueError:
                messagebox.showerror(t("error"), t("rate_invalid"))
                return
            self.typed_rate = (currency, rate)

        try:
            plan = prepare_import(
                user=self.user,
                filepath=self.filepath,
                date_col=date_col,
                amount_col=amount_col,
                note_col=note_col,
                date_format=date_format,
                sign_mode=self.sign_options[self.sign_var.get()],
                currency=currency,
                rate=rate,
            )
        except Exception as e:
            messagebox.showerror(t("error"), str(e))
            return

        if plan["errors"] or plan["duplicates"]:
            self._build_review(plan)
        else:
            self._save_rows(plan, plan["new"])

    def _build_review(self, plan):
        """Step 3, only if needed: what is wrong with the file, before anything is saved."""
        # hidden, not destroyed: Back must keep the chosen columns and date format
        self.step2_widgets = self.winfo_children()
        for w in self.step2_widgets:
            w.grid_remove()

        self.review = ctk.CTkFrame(self, fg_color="transparent")
        self.review.grid(row=0, column=0, padx=28, pady=28, sticky="nsew")
        self.review.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            self.review, text=t("import_review_title"),
            font=ctk.CTkFont(size=18, weight="bold"), text_color=TEXT_PRIMARY,
        ).grid(row=0, column=0, columnspan=2, sticky="w")
        ctk.CTkLabel(
            self.review,
            text=t("import_review_counts", len(plan["new"]), len(plan["duplicates"]), len(plan["errors"])),
            font=ctk.CTkFont(size=14), text_color=TEXT_PRIMARY, justify="left",
        ).grid(row=1, column=0, columnspan=2, pady=(12, 12), sticky="w")

        if plan["errors"]:
            ctk.CTkLabel(
                self.review, text=t("import_review_hint"),
                font=ctk.CTkFont(size=12), text_color=TEXT_SECONDARY, wraplength=550, justify="left",
            ).grid(row=2, column=0, columnspan=2, pady=(0, 8), sticky="w")
            box = ctk.CTkTextbox(self.review, height=220, font=ctk.CTkFont(size=12))
            box.insert("1.0", "\n".join(plan["errors"]))
            box.configure(state="disabled")                 # read only
            box.grid(row=3, column=0, columnspan=2, pady=(0, 12), sticky="ew")

        self.skip_duplicates_var = ctk.BooleanVar(value=True)
        if plan["duplicates"]:
            ctk.CTkCheckBox(
                self.review, text=t("skip_duplicates", len(plan["duplicates"])),
                variable=self.skip_duplicates_var, font=ctk.CTkFont(size=13), text_color=TEXT_PRIMARY,
                checkbox_width=20, checkbox_height=20, command=lambda: self._update_review_button(plan),
            ).grid(row=4, column=0, columnspan=2, pady=(0, 16), sticky="w")

        # our own export: which categories will be created
        self.new_categories_label = ctk.CTkLabel(
            self.review, text="", font=ctk.CTkFont(size=13), text_color=TEXT_PRIMARY,
            wraplength=550, justify="left",
        )
        self.new_categories_label.grid(row=5, column=0, columnspan=2, pady=(0, 12), sticky="w")

        ctk.CTkButton(
            self.review, text=t("back"), width=100, height=44, corner_radius=8,
            fg_color=BTN_SECONDARY, hover_color=BTN_SECONDARY_HOVER, text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(size=14), command=self._close_review,
        ).grid(row=7, column=0, padx=(0, 8))
        self.review_button = ctk.CTkButton(
            self.review, height=48, corner_radius=8, fg_color="#16A34A", hover_color="#15803D",
            font=ctk.CTkFont(size=15, weight="bold"),
            command=lambda: self._save_rows(plan, self._chosen_rows(plan)),
        )
        self.review_button.grid(row=7, column=1, sticky="ew")
        self._update_review_button(plan)

    def _chosen_rows(self, plan) -> list:
        return plan["new"] if self.skip_duplicates_var.get() else plan["new"] + plan["duplicates"]

    def _update_review_button(self, plan):
        from services.csv_import_service import missing_categories
        rows = self._chosen_rows(plan)
        count = len(rows)
        self.review_button.configure(text=t("import_btn", count), state="normal" if count else "disabled")

        names = missing_categories(rows)
        if names:
            shown = ", ".join(names[:10]) + (" …" if len(names) > 10 else "")
            self.new_categories_label.configure(text=t("import_new_categories", len(names), shown))
            self.new_categories_label.grid()
        else:
            self.new_categories_label.grid_remove()

    def _close_review(self):
        self.review.destroy()
        for w in self.step2_widgets:
            w.grid()

    def _save_rows(self, plan, rows):
        from services.csv_import_service import save_import
        try:
            imported = save_import(self.user, rows)
        except Exception as e:                              # all or nothing: no row was saved
            messagebox.showerror(t("error"), str(e))
            return

        if imported:
            remember_rate(self.user, *self.typed_rate)

        left_out = len(plan["new"]) + len(plan["duplicates"]) - imported
        msg = t("import_result", imported, plan["skipped"] + left_out, len(plan["errors"]))
        if plan["errors"]:
            msg += "\n\n" + "\n".join(plan["errors"][:10])

        messagebox.showinfo(t("import_complete"), msg)
        self.on_save()
        self.destroy()