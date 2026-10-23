# -*- coding: utf-8 -*-
"""Вкладка «Экспорт» — сохранение графика в PDF/XLSX (п. 3.1.6 ТЗ)."""
from __future__ import annotations

import os
import subprocess
import sys
import tkinter as tk
from datetime import date
from tkinter import filedialog, ttk

from app.models import ProjectData, month_name_ru, month_range
from app.exporting import export_pdf, export_xlsx
from app.gui.common import show_errors


class ExportTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app = app
        self.data: ProjectData = app.data

        frm = ttk.LabelFrame(self, text="Экспорт графика", padding=10)
        frm.pack(fill="x")

        row = ttk.Frame(frm)
        row.pack(fill="x", pady=4)
        ttk.Label(row, text="Месяц:").pack(side="left")
        self.var_year = tk.StringVar(value=str(date.today().year))
        ttk.Spinbox(row, from_=2020, to=2100, textvariable=self.var_year,
                    width=7).pack(side="left", padx=2)
        self.cmb_month = ttk.Combobox(
            row, state="readonly", width=12,
            values=[month_name_ru(m) for m in range(1, 13)])
        self.cmb_month.current(date.today().month - 1)
        self.cmb_month.pack(side="left", padx=4)

        row2 = ttk.Frame(frm)
        row2.pack(fill="x", pady=8)
        ttk.Button(row2, text="Сохранить как PDF…",
                   command=self.save_pdf).pack(side="left", padx=4)
        ttk.Button(row2, text="Сохранить как XLSX…",
                   command=self.save_xlsx).pack(side="left", padx=4)
        ttk.Button(row2, text="Открыть файл после сохранения",
                   command=lambda: self.var_open.set(True)).pack(side="left", padx=12)
        self.var_open = tk.BooleanVar(value=False)
        ttk.Checkbutton(row2, text="открыть", variable=self.var_open)\
            .pack(side="left")

        self.lbl_info = ttk.Label(self, foreground="#555", justify="left",
                                  wraplength=600)
        self.lbl_info.pack(anchor="w", pady=10)
        self._update_info()

    def ym(self) -> str:
        return f"{int(self.var_year.get()):04d}-{self.cmb_month.current() + 1:02d}"

    def _update_info(self):
        try:
            ym = self.ym()
            year, month = map(int, ym.split("-"))
            ndays = len(month_range(year, month))
            n_emp = sum(1 for e in self.data.employees if e.active)
            filled = sum(1 for e in self.data.employees if e.active
                         for d in range(1, ndays + 1)
                         if self.data.get_cell(ym, e.id, d)[0])
            self.lbl_info.config(
                text=f"Отделение: {self.data.settings.department_name}\n"
                     f"Период экспорта: {month_name_ru(month)} {year} "
                     f"({ndays} дн.), сотрудников: {n_emp}, "
                     f"заполненных смен: {filled}.\n"
                     "Документ содержит таблицу графика, сводку по нагрузке "
                     "(смены/часы) и легенду обозначений.")
        except ValueError:
            self.lbl_info.config(text="Проверьте корректность выбранного месяца.")

    def refresh(self):
        self._update_info()

    # ------------------------------------------------------------------ actions
    def _default_name(self, ext: str) -> str:
        ym = self.ym()
        dep = "".join(c for c in self.data.settings.department_name
                      if c.isalnum() or c in " -_")[:40].strip().replace(" ", "_")
        return f"Grafik_{dep}_{ym}{ext}"

    def save_pdf(self):
        self._export(".pdf", export_pdf)

    def save_xlsx(self):
        self._export(".xlsx", export_xlsx)

    def _export(self, ext: str, fn):
        try:
            ym = self.ym()
        except ValueError:
            show_errors(self, ["Некорректный год."])
            return
        path = filedialog.asksaveasfilename(
            parent=self.winfo_toplevel(), title="Сохранить график",
            defaultextension=ext, initialfile=self._default_name(ext),
            filetypes=[(f"Файл {ext[1:].upper()}", "*" + ext), ("Все файлы", "*.*")])
        if not path:
            return
        try:
            fn(self.data, ym, path)
        except PermissionError:
            show_errors(self, ["Не удалось записать файл — возможно, он открыт "
                               "в другой программе. Закройте его и повторите."])
            return
        except Exception as exc:   # noqa: BLE001 — показываем пользователю
            show_errors(self, [f"Ошибка при экспорте: {exc}"])
            return
        self.app.show_info(f"График сохранён:\n{path}")
        if self.var_open.get():
            self._open_file(path)

    @staticmethod
    def _open_file(path: str):
        try:
            if sys.platform.startswith("win"):
                os.startfile(path)  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", path])
            else:
                subprocess.Popen(["xdg-open", path])
        except Exception:
            pass
