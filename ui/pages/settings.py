"""
ui/pages/settings.py
Settings page — currency, appearance, language, categories, backup.
"""

import logging
import os
from tkinter import filedialog, messagebox

import customtkinter as ctk
from db.database import db, DB_PATH
from db.backup import create_backup, default_backup_dir
from models.models import Category, User
from utils.formatters import format_date
from utils.currencies import CURRENCY_CODES, currency_symbol
from services.currency_service import (
    delete_rate, get_rates, normalize_currency_code, parse_rate, set_rate,
)
from services.restore_service import NotABackup, read_backup, restore_backup
from services.user_service import set_theme
from utils.platform_utils import open_path, is_mac
from utils.i18n import t, set_language, get_language

logger = logging.getLogger(__name__)

# ── Theme colors — (light, dark) tuples ──────────────────────────────────────
BG_PAGE        = ("#F8FAFC", "#1A1A2E")
BG_CARD        = ("#FFFFFF", "#16213E")
BG_HEADER      = ("#FFFFFF", "#0F0F23")
BG_ROW         = ("#F8FAFC", "#1A1A2E")
TEXT_PRIMARY   = ("#1E293B", "#E2E8F0")
TEXT_SECONDARY = ("#64748B", "#94A3B8")
TEXT_MUTED     = ("#94A3B8", "#64748B")
HOVER_RED      = ("#FEE2E2", "#3D1A1A")
BTN_SECONDARY  = ("#F1F5F9", "#0F3460")
BTN_SECONDARY_HOVER = ("#E2E8F0", "#1A4A7A")

LANGUAGE_OPTIONS = {
    "English": "en",
    "Русский": "ru",
    "Deutsch": "de",
}
LANGUAGE_REVERSE = {v: k for k, v in LANGUAGE_OPTIONS.items()}


class SettingsPage(ctk.CTkFrame):

    def __init__(self, parent, user, app):
        super().__init__(parent, fg_color=BG_PAGE, corner_radius=0)
        self.user = user
        self.app  = app

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        self._build_header()
        self._build_body()

    def _build_header(self):
        header = ctk.CTkFrame(self, fg_color=BG_HEADER, corner_radius=0, height=72)
        header.grid(row=0, column=0, sticky="ew")
        header.grid_propagate(False)

        ctk.CTkLabel(
            header, text=t("settings"),
            font=ctk.CTkFont(size=22, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).grid(row=0, column=0, padx=32, pady=20, sticky="w")

    def _build_body(self):
        scroll = ctk.CTkScrollableFrame(
            self, fg_color=BG_PAGE, corner_radius=0
        )
        scroll.grid(row=1, column=0, sticky="nsew", padx=32, pady=16)
        scroll.grid_columnconfigure(0, weight=1)

        self._section_profile(scroll, 0)
        self._section_rates(scroll, 1)
        self._section_appearance(scroll, 2)
        self._section_categories(scroll, 3)
        self._section_data(scroll, 4)

    # ── Profile ───────────────────────────────────────────────────────────────

    def _section_profile(self, parent, row):
        card = self._card(parent, row, t("profile"))

        self._label(card, t("your_name"), 1)
        self.name_entry = ctk.CTkEntry(
            card, font=ctk.CTkFont(size=14), height=40, corner_radius=8,
        )
        self.name_entry.insert(0, self.user.name)
        self.name_entry.grid(row=2, column=0, padx=24, pady=(0, 12), sticky="ew")

        self._label(card, t("currency"), 3)
        self.currency_var = ctk.StringVar(value=self.user.currency)
        ctk.CTkOptionMenu(
            card,
            values=CURRENCY_CODES,
            variable=self.currency_var,
            font=ctk.CTkFont(size=14), height=40, corner_radius=8,
        ).grid(row=4, column=0, padx=24, pady=(0, 12), sticky="ew")

        self._label(card, t("month_starts"), 5)
        self.month_start_var = ctk.StringVar(value=str(self.user.month_start))
        ctk.CTkOptionMenu(
            card,
            values=[str(d) for d in range(1, 29)],
            variable=self.month_start_var,
            font=ctk.CTkFont(size=14), height=40, corner_radius=8,
        ).grid(row=6, column=0, padx=24, pady=(0, 20), sticky="ew")

        ctk.CTkButton(
            card, text=t("save_profile"),
            height=40, corner_radius=8,
            fg_color="#2563EB", hover_color="#1D4ED8",
            font=ctk.CTkFont(size=14, weight="bold"),
            command=self._save_profile,
        ).grid(row=7, column=0, padx=24, pady=(0, 24), sticky="ew")

    def _save_profile(self):
        new_currency = self.currency_var.get()
        with db:
            self.user.name = self.name_entry.get().strip() or self.user.name
            self.user.month_start = int(self.month_start_var.get())
            self.user.save()

        if new_currency == self.user.currency:
            messagebox.showinfo(t("saved_title"), t("profile_saved"))
            return

        # A new main currency affects every amount — ask how (only the symbol / convert)
        from ui.components.change_currency_dialog import ChangeCurrencyDialog
        ChangeCurrencyDialog(
            self, self.user, new_currency,
            on_done=lambda: self.app.show_page("settings"),
            on_cancel=lambda: self.currency_var.set(self.user.currency),
        )

    # ── Exchange rates ────────────────────────────────────────────────────────

    def _section_rates(self, parent, row):
        card = self._card(parent, row, t("exchange_rates"))
        main_symbol = currency_symbol(self.user.currency)

        ctk.CTkLabel(
            card, text=t("rates_hint").format(main_symbol),
            font=ctk.CTkFont(size=12), text_color=TEXT_SECONDARY,
            wraplength=560, justify="left",
        ).grid(row=1, column=0, padx=24, pady=(0, 12), sticky="w")

        rates = get_rates(self.user)
        if not rates:
            ctk.CTkLabel(
                card, text=t("no_rates"),
                font=ctk.CTkFont(size=13), text_color=TEXT_MUTED,
            ).grid(row=2, column=0, padx=24, pady=(0, 12), sticky="w")

        # One row per rate: 1 EUR = [3.95] ₪   updated 05.11.2026   [Save] [×]
        for i, rate in enumerate(rates):
            row_f = ctk.CTkFrame(card, fg_color=BG_ROW, corner_radius=8)
            row_f.grid(row=i + 2, column=0, padx=24, pady=(0, 8), sticky="ew")
            row_f.grid_columnconfigure(3, weight=1)

            ctk.CTkLabel(
                row_f, text=f"1 {rate.currency} =",
                font=ctk.CTkFont(size=13), text_color=TEXT_PRIMARY,
            ).grid(row=0, column=0, padx=(12, 8), pady=8)
            entry = ctk.CTkEntry(row_f, width=100, height=30, corner_radius=6,
                                 font=ctk.CTkFont(size=13))
            entry.insert(0, rate.rate)
            entry.grid(row=0, column=1)
            ctk.CTkLabel(
                row_f, text=main_symbol,
                font=ctk.CTkFont(size=13), text_color=TEXT_PRIMARY,
            ).grid(row=0, column=2, padx=(6, 12))
            ctk.CTkLabel(
                row_f, text=t("rate_updated").format(format_date(rate.updated_at.date())),
                font=ctk.CTkFont(size=11), text_color=TEXT_MUTED,
            ).grid(row=0, column=3, sticky="w")
            ctk.CTkButton(
                row_f, text=t("rate_save"), width=90, height=28, corner_radius=6,
                fg_color=BTN_SECONDARY, hover_color=BTN_SECONDARY_HOVER,
                text_color=TEXT_PRIMARY, font=ctk.CTkFont(size=12),
                command=lambda c=rate.currency, e=entry: self._save_rate(c, e.get()),
            ).grid(row=0, column=4, padx=(8, 4))
            ctk.CTkButton(
                row_f, text="×", width=32, height=28, corner_radius=6,
                fg_color="transparent", hover_color=HOVER_RED, text_color="#DC2626",
                font=ctk.CTkFont(size=18, weight="bold"),
                command=lambda c=rate.currency: self._delete_rate(c),
            ).grid(row=0, column=5, padx=(0, 8))

        # Add a rate: [EUR ▾ or any code] [3.95] [+ Add]
        add_row = ctk.CTkFrame(card, fg_color="transparent")
        add_row.grid(row=99, column=0, padx=24, pady=(8, 24), sticky="ew")
        add_row.grid_columnconfigure(1, weight=1)

        taken = {r.currency for r in rates} | {self.user.currency}
        free_codes = [c for c in CURRENCY_CODES if c not in taken]
        self.new_rate_code = ctk.CTkComboBox(  # a list to pick from, but any code can be typed
            add_row, values=free_codes, width=110, height=36, corner_radius=8,
            font=ctk.CTkFont(size=13),
        )
        self.new_rate_code.set(free_codes[0] if free_codes else "")
        self.new_rate_code.grid(row=0, column=0, padx=(0, 8))

        self.new_rate_value = ctk.CTkEntry(
            add_row, placeholder_text="3.95", height=36, corner_radius=8,
            font=ctk.CTkFont(size=13),
        )
        self.new_rate_value.grid(row=0, column=1, padx=(0, 8), sticky="ew")

        ctk.CTkButton(
            add_row, text=t("add"), width=80, height=36, corner_radius=8,
            fg_color="#2563EB", hover_color="#1D4ED8",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=lambda: self._save_rate(self.new_rate_code.get(), self.new_rate_value.get()),
        ).grid(row=0, column=2)

    def _rate_input_error(self, code_text, rate_text):
        """A message for the user, or None if the currency code and the rate are fine."""
        try:
            code = normalize_currency_code(code_text)
        except ValueError:
            return t("currency_code_invalid")
        if code == self.user.currency:
            return t("rate_is_main").format(code)
        try:
            parse_rate(rate_text)
        except ValueError:
            return t("rate_invalid")
        return None

    def _save_rate(self, code_text, rate_text):
        """Adds a new rate or replaces an existing one (same code)."""
        error = self._rate_input_error(code_text, rate_text)
        if error:
            messagebox.showerror(t("error"), error)
            return
        set_rate(self.user, code_text, rate_text)
        self.app.show_page("settings")

    def _delete_rate(self, code):
        if messagebox.askyesno(t("exchange_rates"), t("rate_delete_confirm").format(code)):
            delete_rate(self.user, code)
            self.app.show_page("settings")

    # ── Appearance ────────────────────────────────────────────────────────────

    def _section_appearance(self, parent, row):
        card = self._card(parent, row, t("appearance"))

        self._label(card, t("theme"), 1)
        self.theme_var = ctk.StringVar(value=t(self.user.theme.lower()))
        ctk.CTkSegmentedButton(
            card,
            values=[t("light"), t("dark"), t("system")],
            variable=self.theme_var,
            font=ctk.CTkFont(size=13),
            command=self._change_theme,
        ).grid(row=2, column=0, padx=24, pady=(0, 16), sticky="ew")

        self._label(card, t("language"), 3)
        current_lang_display = LANGUAGE_REVERSE.get(get_language(), "English")
        self.language_var = ctk.StringVar(value=current_lang_display)
        ctk.CTkOptionMenu(
            card,
            values=list(LANGUAGE_OPTIONS.keys()),
            variable=self.language_var,
            font=ctk.CTkFont(size=14), height=40, corner_radius=8,
            command=self._change_language,
        ).grid(row=4, column=0, padx=24, pady=(0, 24), sticky="ew")

    def _change_theme(self, value):
        theme_map = {
            t("light"):  "Light",
            t("dark"):   "Dark",
            t("system"): "System",
        }
        theme = theme_map[value]
        set_theme(self.user, theme)
        ctk.set_appearance_mode(theme)

    def _change_language(self, value):
        from utils.category_translations import update_system_category_translations

        lang_code = LANGUAGE_OPTIONS.get(value, "en")

        # 1. Update i18n language
        set_language(lang_code)

        # 2. Save to user profile
        with db:
            self.user.language = lang_code
            self.user.save()

        # 3. Update system category names in DB
        update_system_category_translations(lang_code)

        # 4. Rebuild nav labels
        self.app.rebuild_nav()

        # 5. Reload settings page
        self.app.show_page("settings")

    # ── Categories ────────────────────────────────────────────────────────────

    def _section_categories(self, parent, row):
        card = self._card(parent, row, t("custom_categories"))

        user_cats = list(Category.select().where(
            Category.user == self.user,
            Category.is_archived == False,
        ).order_by(Category.name))

        if not user_cats:
            ctk.CTkLabel(
                card, text=t("no_custom_categories"),
                font=ctk.CTkFont(size=13), text_color=TEXT_MUTED,
            ).grid(row=1, column=0, padx=24, pady=(0, 12), sticky="w")
        else:
            for i, cat in enumerate(user_cats):
                row_f = ctk.CTkFrame(card, fg_color=BG_ROW, corner_radius=8)
                row_f.grid(row=i + 1, column=0, padx=24, pady=(0, 8), sticky="ew")
                row_f.grid_columnconfigure(0, weight=1)

                ctk.CTkLabel(
                    row_f,
                    text=f"{cat.icon}  {cat.name}  ({cat.type})",
                    font=ctk.CTkFont(size=13), text_color=TEXT_PRIMARY,
                ).grid(row=0, column=0, padx=12, pady=10, sticky="w")

                ctk.CTkButton(
                    row_f, text=t("archive_category"), width=80, height=28,
                    corner_radius=6, fg_color="transparent",
                    hover_color=HOVER_RED, text_color="#DC2626",
                    font=ctk.CTkFont(size=12),
                    command=lambda c=cat: self._archive_category(c, card),
                ).grid(row=0, column=1, padx=8)

        add_row = ctk.CTkFrame(card, fg_color="transparent")
        add_row.grid(row=99, column=0, padx=24, pady=(8, 24), sticky="ew")
        add_row.grid_columnconfigure(0, weight=1)

        self.new_cat_entry = ctk.CTkEntry(
            add_row, placeholder_text=t("cat_name_placeholder"),
            font=ctk.CTkFont(size=13), height=36, corner_radius=8,
        )
        self.new_cat_entry.grid(row=0, column=0, padx=(0, 8), sticky="ew")

        self.new_cat_type = ctk.StringVar(value="expense")
        ctk.CTkOptionMenu(
            add_row, values=["expense", "income"],
            variable=self.new_cat_type,
            width=100, height=36, corner_radius=8,
            font=ctk.CTkFont(size=13),
        ).grid(row=0, column=1, padx=(0, 8))

        ctk.CTkButton(
            add_row, text=t("add"),
            width=80, height=36, corner_radius=8,
            fg_color="#2563EB", hover_color="#1D4ED8",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._add_category,
        ).grid(row=0, column=2)

    def _add_category(self):
        name = self.new_cat_entry.get().strip()
        if not name:
            messagebox.showerror(t("error"), t("cat_name_required"))
            return
        with db:
            Category.create(
                user=self.user, name=name,
                type=self.new_cat_type.get(),
                icon="📦",
            )
        self.app.show_page("settings")

    def _archive_category(self, cat, card):
        ok = messagebox.askyesno(
            t("archive_category"),
            t("archive_cat_confirm").format(cat.name),
        )
        if ok:
            with db:
                cat.is_archived = True
                cat.save()
            self.app.show_page("settings")

    # ── Data ──────────────────────────────────────────────────────────────────

    def _section_data(self, parent, row):
        card = self._card(parent, row, t("data_backup"))

        ctk.CTkLabel(
            card,
            text=f"{t('database')} {DB_PATH}",
            font=ctk.CTkFont(size=12), text_color=TEXT_SECONDARY,
        ).grid(row=1, column=0, padx=24, pady=(0, 16), sticky="w")

        btn_row = ctk.CTkFrame(card, fg_color="transparent")
        btn_row.grid(row=2, column=0, padx=24, pady=(0, 24), sticky="ew")
        btn_row.grid_columnconfigure((0, 1), weight=1)

        ctk.CTkButton(
            btn_row, text=t("restore_backup"),
            height=40, corner_radius=8,
            fg_color=BTN_SECONDARY, hover_color=BTN_SECONDARY_HOVER,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(size=13),
            command=self._restore,
        ).grid(row=1, column=0, columnspan=2, pady=(12, 0), sticky="ew")

        ctk.CTkButton(
            btn_row, text=t("backup_db"),
            height=40, corner_radius=8,
            fg_color=BTN_SECONDARY, hover_color=BTN_SECONDARY_HOVER,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(size=13),
            command=self._backup,
        ).grid(row=0, column=0, padx=(0, 8), sticky="ew")

        ctk.CTkButton(
            btn_row, text=t("open_backup_folder"),
            height=40, corner_radius=8,
            fg_color=BTN_SECONDARY, hover_color=BTN_SECONDARY_HOVER,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(size=13),
            command=self._open_backup_folder,
        ).grid(row=0, column=1, padx=(8, 0), sticky="ew")

        ctk.CTkButton(
            card, text=t("test_notifications"),
            height=40, corner_radius=8,
            fg_color=BTN_SECONDARY, hover_color=BTN_SECONDARY_HOVER,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(size=13),
            command=self._test_notifications,
        ).grid(row=3, column=0, padx=24, pady=(0, 24), sticky="ew")

    def _backup(self):
        # SQLite backup API — includes data still sitting in the WAL file
        try:
            backup_path = create_backup(DB_PATH)
        except Exception as e:
            messagebox.showerror(t("error"), str(e))
            return
        messagebox.showinfo(t("backup_db"), t("backup_saved").format(backup_path))

    def _restore(self):
        path = filedialog.askopenfilename(
            initialdir=default_backup_dir(DB_PATH), title=t("restore_backup"),
            filetypes=[("BudgetWise", "*.db")],
        )
        if not path:
            return
        try:
            backup = read_backup(path)
        except NotABackup as e:
            messagebox.showerror(t("error"), t("restore_bad_file", e))
            return
        if not messagebox.askyesno(t("restore_backup"), t(
                "restore_question", backup.made.strftime("%d.%m.%Y %H:%M"), backup.transactions)):
            return
        try:
            restore_backup(path)
        except Exception as e:                  # the data from before is back in place
            logger.exception("Could not restore a backup")
            messagebox.showerror(t("error"), t("restore_failed", e))
            return
        messagebox.showinfo(t("restore_backup"), t("restore_done"))
        # The profile, language and currency are loaded at startup, so start again.
        # after(): the button that was pressed has to finish first
        self.app.after(50, self.app.destroy)

    def _open_backup_folder(self):
        backup_dir = default_backup_dir(DB_PATH)
        os.makedirs(backup_dir, exist_ok=True)
        if not open_path(backup_dir):
            messagebox.showinfo(t("backup_db"), t("open_folder_failed").format(backup_dir))

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _card(self, parent, row, title) -> ctk.CTkFrame:
        card = ctk.CTkFrame(parent, fg_color=BG_CARD, corner_radius=12)
        card.grid(row=row, column=0, sticky="ew", pady=(0, 16))
        card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            card, text=title,
            font=ctk.CTkFont(size=15, weight="bold"), text_color=TEXT_PRIMARY,
        ).grid(row=0, column=0, padx=24, pady=(20, 12), sticky="w")

        return card

    def _label(self, parent, text, row):
        ctk.CTkLabel(
            parent, text=text,
            font=ctk.CTkFont(size=13), text_color=TEXT_SECONDARY,
        ).grid(row=row, column=0, padx=24, pady=(0, 4), sticky="w")

    def _test_notifications(self):
        from utils.notifications import check_now
        found, sent = check_now(self.user)
        if found == 0:
            messagebox.showinfo("Notifications", t("notifications_none"))
        elif sent == 0:
            messagebox.showwarning("Notifications", t("notifications_failed"))
        else:
            text = t("notifications_sent").format(sent)
            if is_mac():
                text += "\n\n" + t("notifications_hint_mac")
            messagebox.showinfo("Notifications", text)
