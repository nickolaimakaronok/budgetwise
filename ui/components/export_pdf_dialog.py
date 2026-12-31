"""
ui/components/export_pdf_dialog.py
The window behind "Export PDF": pick the month and year of the report, then the file.
"""

import customtkinter as ctk
from datetime import date
from tkinter import filedialog, messagebox

from services.analytics_service import get_years_with_data
from services.period_service import month_of
from utils.i18n import months_list, t

TEXT_SECONDARY = ("#64748B", "#94A3B8")


class ExportPdfDialog(ctk.CTkToplevel):

    def __init__(self, parent, user):
        super().__init__(parent)
        self.user = user

        self.title(t("export_pdf_title"))
        self.geometry("360x220")
        self.resizable(False, False)
        self.grab_set()
        self.grid_columnconfigure((0, 1), weight=1)
        self._build()

    def _build(self):
        year, month = month_of(self.user, date.today())
        self.month_var = ctk.StringVar(value=months_list()[month - 1])
        self.year_var  = ctk.StringVar(value=str(year))
        years = [str(year) for year in get_years_with_data(self.user)]

        for col, (label, values, var) in enumerate([
            (t("month_col"), months_list(), self.month_var),
            (t("year_col"),  years,         self.year_var),
        ]):
            padx = (28, 8) if col == 0 else (8, 28)
            ctk.CTkLabel(
                self, text=label, font=ctk.CTkFont(size=13), text_color=TEXT_SECONDARY,
            ).grid(row=0, column=col, padx=padx, pady=(28, 4), sticky="w")
            ctk.CTkOptionMenu(
                self, values=values, variable=var,
                width=140, height=40, corner_radius=8, font=ctk.CTkFont(size=14),
            ).grid(row=1, column=col, padx=padx, sticky="ew")

        ctk.CTkButton(
            self, text=t("save_pdf"), height=48, corner_radius=8,
            fg_color="#2563EB", hover_color="#1D4ED8",
            font=ctk.CTkFont(size=15, weight="bold"), command=self._save,
        ).grid(row=2, column=0, columnspan=2, padx=28, pady=28, sticky="ew")

    def _save(self):
        # imported here: it loads ReportLab, which is not needed until now
        from services.pdf_service import generate_monthly_report
        month_name = self.month_var.get()
        month      = months_list().index(month_name) + 1
        year       = int(self.year_var.get())

        filepath = filedialog.asksaveasfilename(
            parent=self,
            defaultextension=".pdf",
            filetypes=[("PDF files", "*.pdf")],
            initialfile=f"BudgetWise_{month_name}_{year}.pdf",
            title=t("export_pdf_title"),
        )
        if not filepath:
            return

        try:
            generate_monthly_report(self.user, year, month, filepath)
        except OSError as e:  # e.g. the file is open in another program, or no write access
            messagebox.showerror(t("error"), str(e), parent=self)
            return

        messagebox.showinfo(t("export_complete"), t("report_saved", filepath), parent=self)
        self.destroy()
