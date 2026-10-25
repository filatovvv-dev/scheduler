# -*- coding: utf-8 -*-
"""Вкладка «Настройки» — название отделения, потребность в сменах (п. 3.1.4)."""
from __future__ import annotations

import tkinter as tk
from datetime import date
from tkinter import ttk

from app.calendar_norm import get_calendar
from app.gui.common import parse_date_ru, show_errors
from app.models import (
    PROFESSIONS, Position, ProjectData, YearCalendar,
    fill_standard_russian_holidays,
)


class SettingsTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app = app
        self.data: ProjectData = app.data

        frm = ttk.LabelFrame(self, text="Организация", padding=10)
        frm.pack(fill="x")
        rowh = ttk.Frame(frm)
        rowh.pack(fill="x", pady=3)
        ttk.Label(rowh, text="Название больницы:").pack(side="left")
        self.var_hosp = tk.StringVar(value=self.data.settings.hospital_name)
        ttk.Entry(rowh, textvariable=self.var_hosp, width=56).pack(
            side="left", padx=6)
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

        # --- производственный календарь (ТЗ v0.2, п. 6.5) ------------------
        calf = ttk.LabelFrame(
            self, text="Производственный календарь "
                       "(сверяйте с официальным календарём РФ!)", padding=10)
        calf.pack(fill="x", pady=8)
        crow = ttk.Frame(calf)
        crow.pack(fill="x")
        ttk.Label(crow, text="Год:").pack(side="left")
        self.var_cal_year = tk.StringVar(value=str(date.today().year))
        ttk.Spinbox(crow, from_=2020, to=2100, width=7,
                    textvariable=self.var_cal_year,
                    command=self._load_calendar).pack(side="left", padx=4)
        ttk.Button(crow, text="Заполнить стандартными праздниками РФ",
                   command=self._fill_std).pack(side="left", padx=6)
        self.cal_entries: dict[str, tk.StringVar] = {}
        fields = [("holidays", "Нерабочие праздничные дни"),
                  ("pre_holiday_dates", "Предпраздничные (сокращённые) дни"),
                  ("transferred_working_days", "Рабочие субботы/воскресенья"),
                  ("transferred_days_off", "Нерабочие будни (перенесённые выходные)")]
        for key, label in fields:
            f = ttk.Frame(calf)
            f.pack(fill="x", pady=2)
            ttk.Label(f, text=label + " (ДД.ММ.ГГГГ через ;):", width=38,
                      anchor="w").pack(side="left")
            var = tk.StringVar()
            self.cal_entries[key] = var
            ttk.Entry(f, textvariable=var).pack(side="left", fill="x", expand=True)
        self._load_calendar()

        # --- справочник должностей (просмотр/деактивация) --------------------
        posf = ttk.LabelFrame(self, text="Справочник должностей", padding=10)
        posf.pack(fill="x", pady=8)
        cols = ("name", "prof", "default", "shifts", "active")
        self.tree_pos = ttk.Treeview(posf, columns=cols, show="headings",
                                     height=8)
        for c, txt, w in (("name", "Название", 260), ("prof", "Профессия", 140),
                          ("default", "По умолчанию", 90),
                          ("shifts", "Дежурства", 80),
                          ("active", "Активна", 70)):
            self.tree_pos.heading(c, text=txt)
            self.tree_pos.column(c, width=w, anchor="w")
        self.tree_pos.pack(fill="x")
        pbar = ttk.Frame(posf)
        pbar.pack(anchor="w", pady=4)
        ttk.Button(pbar, text="Добавить…", command=self._add_position)            .pack(side="left", padx=2)
        ttk.Button(pbar, text="Деактивировать", command=self._deactivate_position)            .pack(side="left", padx=2)
        self._refresh_positions()

        ttk.Button(self, text="Сохранить настройки",
                   command=self.apply).pack(anchor="w", pady=6)
        self.lbl = ttk.Label(self, foreground="#444")
        self.lbl.pack(anchor="w")

    def apply(self):
        errors = []
        name = self.var_dep.get().strip()
        if not name:
            errors.append("Название отделения не может быть пустым.")
        hosp = self.var_hosp.get().strip()
        cal_errors, cal = self._collect_calendar()
        errors.extend(cal_errors)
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
        if errors:
            show_errors(self, errors)
            return
        self.data.settings.department_name = name
        self.data.settings.hospital_name = hosp
        self.data.settings.demand = demand
        if cal is not None:
            self.data.settings.production_calendar[cal.year] = cal
        self.app.mark_dirty()
        self.lbl.config(text="Настройки сохранены.")

    def refresh(self):
        self.var_dep.set(self.data.settings.department_name)
        self.var_hosp.set(self.data.settings.hospital_name)
        for prof in PROFESSIONS:
            self.spin_day[prof].set(str(self.data.settings.demand[prof]["day"]))
            self.spin_night[prof].set(str(self.data.settings.demand[prof]["night"]))


    # ------------------------------------------------------------- календарь
    def _current_year(self) -> int | None:
        try:
            return int(str(self.var_cal_year.get()).strip())
        except ValueError:
            return None

    def _load_calendar(self):
        y = self._current_year()
        if y is None:
            return
        cal = get_calendar(self.data, y) or YearCalendar(year=y)
        for key, var in self.cal_entries.items():
            days = getattr(cal, key, [])
            var.set("; ".join(d.strftime("%d.%m.%Y") for d in sorted(days)))

    @staticmethod
    def _parse_list(text: str) -> list[date]:
        out: list[date] = []
        for part in text.replace(",", ";").split(";"):
            part = part.strip()
            if not part:
                continue
            out.append(parse_date_ru(part))
        return sorted(set(out))

    def _collect_calendar(self) -> tuple[list[str], YearCalendar | None]:
        y = self._current_year()
        if y is None:
            return ["Некорректный год календаря."], None
        cal = YearCalendar(year=y)
        errors: list[str] = []
        for key, var in self.cal_entries.items():
            try:
                setattr(cal, key, self._parse_list(var.get()))
            except ValueError as exc:
                errors.append(f"{key}: {exc}")
        for d in cal.holidays + cal.pre_holiday_dates \
                + cal.transferred_working_days + cal.transferred_days_off:
            if d.year != y:
                errors.append(f"Дата {d:%d.%m.%Y} не относится к году {y}.")
                break
        return errors, (None if errors else cal)

    def _fill_std(self):
        y = self._current_year()
        if y is None:
            show_errors(self, ["Укажите корректный год."])
            return
        cal = get_calendar(self.data, y) or YearCalendar(year=y)
        fill_standard_russian_holidays(cal)
        self.data.settings.production_calendar[y] = cal
        self._load_calendar()
        self.app.mark_dirty()

    # ------------------------------------------------------------- должности
    def _refresh_positions(self):
        t = self.tree_pos
        t.delete(*t.get_children())
        for p in self.data.settings.positions:
            t.insert("", "end", iid=str(p.id), values=(
                p.name, p.profession,
                "да" if p.is_default else "",
                "да" if p.can_do_shifts else "нет",
                "да" if p.active else "нет"))

    def _add_position(self):
        from app.gui.setup_wizard import PositionEditDialog
        dlg = PositionEditDialog(self.winfo_toplevel(), self.data)
        self.wait_window(dlg)
        if dlg.result:
            pid = self.data.next_spare_id()
            self.data.settings.positions.append(Position(id=pid, **dlg.result))
            self.app.mark_dirty()
            self._refresh_positions()

    def _deactivate_position(self):
        sel = self.tree_pos.selection()
        if not sel:
            return
        pid = int(sel[0])
        pos = self.data.position_by_id(pid)
        if pos is None:
            return
        if not self.app.confirm(
                f"Деактивировать должность «{pos.name}»?\n"
                "Сотрудники с этой должностью останутся, но новая выбор "
                "будет недоступна."):
            return
        pos.active = False
        self.app.mark_dirty()
        self._refresh_positions()
