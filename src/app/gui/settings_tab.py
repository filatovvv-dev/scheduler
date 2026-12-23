# -*- coding: utf-8 -*-
"""Вкладка «Настройки» (ТЗ v0.3 + автосохранение)."""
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
        self._loading = False

        frm = ttk.LabelFrame(self, text="Организация и шапка графика", padding=10)
        frm.pack(fill="x")
        self.var_hosp = tk.StringVar(value=self.data.settings.hospital_name)
        self.var_dep = tk.StringVar(value=self.data.settings.department_name)
        self.var_head = tk.StringVar(value=self.data.settings.head_name)
        self.var_senior = tk.StringVar(value=self.data.settings.senior_nurse_name)
        self.var_footer = tk.StringVar(value=self.data.settings.footer_text)
        self.var_head_emp = tk.StringVar()

        for label, var, width in (
            ("Название больницы:", self.var_hosp, 56),
            ("Название отделения:", self.var_dep, 56),
            ("Зав. отделением (ФИО для шапки):", self.var_head, 40),
            ("Ст. медсестра (ФИО для шапки):", self.var_senior, 40),
            ("Текст в подвале графика:", self.var_footer, 56),
        ):
            row = ttk.Frame(frm)
            row.pack(fill="x", pady=2)
            ttk.Label(row, text=label, width=32, anchor="w").pack(side="left")
            ttk.Entry(row, textvariable=var, width=width).pack(
                side="left", padx=6, fill="x", expand=True)

        row = ttk.Frame(frm)
        row.pack(fill="x", pady=2)
        ttk.Label(row, text="Заведующий (сотрудник):", width=32, anchor="w")\
            .pack(side="left")
        self.cmb_head_emp = ttk.Combobox(row, textvariable=self.var_head_emp,
                                         state="readonly", width=40)
        self.cmb_head_emp.pack(side="left", padx=6)
        self.cmb_head_emp.bind("<<ComboboxSelected>>", self._on_head_emp)

        frm2 = ttk.LabelFrame(
            self, text="Минимальное количество сотрудников категории в сутки",
            padding=10)
        frm2.pack(fill="x", pady=8)
        grid = ttk.Frame(frm2)
        grid.pack(pady=8)
        ttk.Label(grid, text="Категория").grid(row=0, column=0, padx=6)
        ttk.Label(grid, text="День, чел.").grid(row=0, column=1, padx=6)
        ttk.Label(grid, text="Ночь, чел.").grid(row=0, column=2, padx=6)
        self.spin_day: dict[str, tk.StringVar] = {}
        self.spin_night: dict[str, tk.StringVar] = {}
        for i, prof in enumerate(PROFESSIONS, start=1):
            ttk.Label(grid, text=prof).grid(row=i, column=0, padx=6, sticky="w")
            vd = tk.StringVar(value=str(self.data.settings.demand.get(
                prof, {"day": 0})["day"]))
            vn = tk.StringVar(value=str(self.data.settings.demand.get(
                prof, {"night": 0})["night"]))
            ttk.Spinbox(grid, from_=0, to=20, width=6,
                        textvariable=vd).grid(row=i, column=1, padx=6)
            ttk.Spinbox(grid, from_=0, to=20, width=6,
                        textvariable=vn).grid(row=i, column=2, padx=6)
            self.spin_day[prof] = vd
            self.spin_night[prof] = vn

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
        for key, label in (
            ("holidays", "Нерабочие праздничные дни"),
            ("pre_holiday_dates", "Предпраздничные (сокращённые) дни"),
            ("transferred_working_days", "Рабочие субботы/воскресенья"),
            ("transferred_days_off", "Нерабочие будни (перенесённые выходные)"),
        ):
            f = ttk.Frame(calf)
            f.pack(fill="x", pady=2)
            ttk.Label(f, text=label + " (ДД.ММ.ГГГГ через ;):", width=38,
                      anchor="w").pack(side="left")
            var = tk.StringVar()
            self.cal_entries[key] = var
            ttk.Entry(f, textvariable=var).pack(side="left", fill="x", expand=True)
        self._load_calendar()

        posf = ttk.LabelFrame(self, text="Справочник должностей", padding=10)
        posf.pack(fill="x", pady=8)
        cols = ("name", "prof", "default", "shifts", "head", "demand_d", "demand_n", "active")
        self.tree_pos = ttk.Treeview(posf, columns=cols, show="headings", height=8)
        for c, txt, w in (("name", "Название", 220), ("prof", "Профессия", 130),
                          ("default", "По умолч.", 70),
                          ("shifts", "Дежурства", 70),
                          ("head", "Заведующий", 80),
                          ("demand_d", "День", 50),
                          ("demand_n", "Ночь", 50),
                          ("active", "Активна", 60)):
            self.tree_pos.heading(c, text=txt)
            self.tree_pos.column(c, width=w, anchor="w")
        self.tree_pos.pack(fill="x")
        pbar = ttk.Frame(posf)
        pbar.pack(anchor="w", pady=4)
        ttk.Button(pbar, text="Добавить…",
                   command=self._add_position).pack(side="left", padx=2)
        ttk.Button(pbar, text="Деактивировать",
                   command=self._deactivate_position).pack(side="left", padx=2)
        self._refresh_positions()

        ttk.Button(self, text="Сохранить настройки",
                   command=self.apply).pack(anchor="w", pady=6)
        self.lbl = ttk.Label(self, foreground="#444")
        self.lbl.pack(anchor="w")

        self._bind_autosave()

    # ------------------------------------------------------------------ автосохранение
    def _bind_autosave(self):
        for var in (self.var_hosp, self.var_dep, self.var_head, self.var_senior,
                    self.var_footer, self.var_head_emp, self.var_cal_year):
            var.trace_add("write", self._on_autosave)
        for prof in PROFESSIONS:
            self.spin_day[prof].trace_add("write", self._on_autosave)
            self.spin_night[prof].trace_add("write", self._on_autosave)
        for var in self.cal_entries.values():
            var.trace_add("write", self._on_autosave)

    def _on_autosave(self, *_):
        if self._loading:
            return
        self._push_to_settings()

    def _push_to_settings(self):
        s = self.data.settings
        s.hospital_name = self.var_hosp.get().strip()
        s.department_name = self.var_dep.get().strip()
        s.head_name = self.var_head.get().strip()
        s.senior_nurse_name = self.var_senior.get().strip()
        s.footer_text = self.var_footer.get().strip()
        for prof in PROFESSIONS:
            try:
                d = int(str(self.spin_day[prof].get()).strip())
                n = int(str(self.spin_night[prof].get()).strip())
                if d >= 0 and n >= 0:
                    s.demand.setdefault(prof, {})
                    s.demand[prof]["day"] = d
                    s.demand[prof]["night"] = n
            except (ValueError, TypeError):
                pass
        y = self._current_year()
        if y is not None:
            cal = YearCalendar(year=y)
            ok = True
            for key, var in self.cal_entries.items():
                try:
                    setattr(cal, key, self._parse_list(var.get()))
                except ValueError:
                    ok = False
                    break
            if ok:
                s.production_calendar[y] = cal
        self.app.mark_dirty()

    def apply(self):
        errors = []
        name = self.var_dep.get().strip()
        if not name:
            errors.append("Название отделения не может быть пустым.")
        cal_errors, cal = self._collect_calendar()
        errors.extend(cal_errors)
        demand = {}
        for prof in PROFESSIONS:
            try:
                d = int(str(self.spin_day[prof].get()).strip())
                n = int(str(self.spin_night[prof].get()).strip())
            except ValueError:
                errors.append(f"{prof}: количество должно быть целым.")
                continue
            if d < 0 or n < 0:
                errors.append(f"{prof}: значения не могут быть отрицательными.")
                continue
            demand[prof] = {"day": d, "night": n}
        if errors:
            show_errors(self, errors)
            return
        s = self.data.settings
        s.department_name = name
        s.hospital_name = self.var_hosp.get().strip()
        s.head_name = self.var_head.get().strip()
        s.senior_nurse_name = self.var_senior.get().strip()
        s.footer_text = self.var_footer.get().strip()
        s.demand = demand
        if cal is not None:
            s.production_calendar[cal.year] = cal
        self.app.mark_dirty()
        self.lbl.config(text="Настройки сохранены.")

    def refresh(self):
        self._loading = True
        try:
            s = self.data.settings
            self.var_hosp.set(s.hospital_name)
            self.var_dep.set(s.department_name)
            self.var_head.set(s.head_name)
            self.var_senior.set(s.senior_nurse_name)
            self.var_footer.set(s.footer_text)
            self._refresh_head_employee_choices()
            for prof in PROFESSIONS:
                self.spin_day[prof].set(str(s.demand.get(prof, {}).get("day", 0)))
                self.spin_night[prof].set(str(s.demand.get(prof, {}).get("night", 0)))
            self._refresh_positions()
        finally:
            self._loading = False

    def _refresh_head_employee_choices(self):
        vals = ["(не выбран)"] + [e.name for e in self.data.employees if e.active]
        self.cmb_head_emp["values"] = vals
        hid = self.data.settings.head_employee_id
        emp = self.data.employee_by_id(hid) if hid else None
        self.var_head_emp.set(emp.name if emp else "(не выбран)")

    def _on_head_emp(self, _e=None):
        name = self.var_head_emp.get()
        if name == "(не выбран)":
            self.data.settings.head_employee_id = None
        else:
            emp = next((e for e in self.data.employees if e.name == name), None)
            self.data.settings.head_employee_id = emp.id if emp else None
        self.app.mark_dirty()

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
        self._loading = True
        try:
            for key, var in self.cal_entries.items():
                days = getattr(cal, key, [])
                var.set("; ".join(d.strftime("%d.%m.%Y") for d in sorted(days)))
        finally:
            self._loading = False

    @staticmethod
    def _parse_list(text: str) -> list[date]:
        out = []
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
        errors = []
        for key, var in self.cal_entries.items():
            try:
                setattr(cal, key, self._parse_list(var.get()))
            except ValueError as exc:
                errors.append(f"{key}: {exc}")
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

    def _refresh_positions(self):
        t = self.tree_pos
        t.delete(*t.get_children())
        for p in self.data.settings.positions:
            t.insert("", "end", iid=str(p.id), values=(
                p.name, p.profession,
                "да" if p.is_default else "",
                "да" if p.can_do_shifts else "нет",
                "да" if p.is_head else "",
                str(p.demand_day or ""),
                str(p.demand_night or ""),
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
        pos = self.data.position_by_id(int(sel[0]))
        if pos is None:
            return
        if not self.app.confirm(f"Деактивировать «{pos.name}»?"):
            return
        pos.active = False
        self.app.mark_dirty()
        self._refresh_positions()