# -*- coding: utf-8 -*-
"""Вкладка «Настройки» — название отделения, потребность в сменах (п. 3.1.4)."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from app.models import PROFESSIONS, ProjectData


class SettingsTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app = app
        self.data: ProjectData = app.data

        frm = ttk.LabelFrame(self, text="Отделение", padding=10)
        frm.pack(fill="x")
        row = ttk.Frame(frm)
        row.pack(fill="x", pady=3)
        ttk.Label(row, text="Название отделения:").pack(side="left")
        self.var_dep = tk.StringVar(value=self.data.settings.department_name)
        ttk.Entry(row, textvariable=self.var_dep, width=50).pack(
            side="left", padx=6)

        frm2 = ttk.LabelFrame(
            self, text="Минимальное количество сотрудников категории "
                       "в сутки (покрытие потребности)", padding=10)
        frm2.pack(fill="x", pady=8)
        ttk.Label(frm2, foreground="#555", text=
                  "Дневная смена — покрытие в дневное время (смены Д/В);\n"
                  "Ночное дежурство — суточные дежурства (смены Н).\n"
                  "Значения по умолчанию: врач 2/1, медсестра 2/1, санитар 1/0."
                  ).pack(anchor="w")

        grid = ttk.Frame(frm2)
        grid.pack(pady=8)
        ttk.Label(grid, text="Категория").grid(row=0, column=0, padx=6, sticky="w")
        ttk.Label(grid, text="Дневная смена, чел.").grid(row=0, column=1, padx=6)
        ttk.Label(grid, text="Ночное дежурство, чел.").grid(row=0, column=2, padx=6)
        self.spin_day: dict[str, tk.StringVar] = {}
        self.spin_night: dict[str, tk.StringVar] = {}
        for i, prof in enumerate(PROFESSIONS, start=1):
            ttk.Label(grid, text=prof).grid(row=i, column=0, padx=6, sticky="w")
            vd = tk.StringVar(value=str(self.data.settings.demand[prof]["day"]))
            vn = tk.StringVar(value=str(self.data.settings.demand[prof]["night"]))
            ttk.Spinbox(grid, from_=0, to=20, width=6,
                        textvariable=vd).grid(row=i, column=1, padx=6)
            ttk.Spinbox(grid, from_=0, to=20, width=6,
                        textvariable=vn).grid(row=i, column=2, padx=6)
            self.spin_day[prof] = vd
            self.spin_night[prof] = vn

        ttk.Button(self, text="Сохранить настройки",
                   command=self.apply).pack(anchor="w", pady=6)
        self.lbl = ttk.Label(self, foreground="#444")
        self.lbl.pack(anchor="w")

    def apply(self):
        errors = []
        name = self.var_dep.get().strip()
        if not name:
            errors.append("Название отделения не может быть пустым.")
        demand = {}
        for prof in PROFESSIONS:
            try:
                d = int(str(self.spin_day[prof].get()).strip())
                n = int(str(self.spin_night[prof].get()).strip())
            except ValueError:
                errors.append(f"{prof}: количество должно быть целым числом.")
                continue
            if d < 0 or n < 0:
                errors.append(f"{prof}: значения не могут быть отрицательными.")
                continue
            demand[prof] = {"day": d, "night": n}
        if errors:
            from app.gui.common import show_errors
            show_errors(self, errors)
            return
        self.data.settings.department_name = name
        self.data.settings.demand = demand
        self.app.mark_dirty()
        self.lbl.config(text="Настройки сохранены.")

    def refresh(self):
        self.var_dep.set(self.data.settings.department_name)
        for prof in PROFESSIONS:
            self.spin_day[prof].set(str(self.data.settings.demand[prof]["day"]))
            self.spin_night[prof].set(str(self.data.settings.demand[prof]["night"]))
