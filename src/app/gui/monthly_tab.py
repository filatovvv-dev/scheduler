# -*- coding: utf-8 -*-
"""Вкладка «Ежемесячные настройки» — отпуска/больничные и внутримесячные
изменения (пп. 3.1.2, 3.1.3 ТЗ)."""
from __future__ import annotations

import tkinter as tk
from datetime import date, timedelta
from tkinter import ttk

from app.models import Employee, Period, ProjectData, month_name_ru
from app.gui.common import ask_date, fmt_date, parse_date_ru, show_errors


class MonthlyTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=8)
        self.app = app
        self.data: ProjectData = app.data

        top = ttk.Frame(self)
        top.pack(fill="x")

        ttk.Label(top, text="Сотрудник:").pack(side="left")
        self.cmb_emp = ttk.Combobox(top, state="readonly", width=40)
        self.cmb_emp.pack(side="left", padx=6)
        self.cmb_emp.bind("<<ComboboxSelected>>", lambda e: self.refresh_periods())

        ttk.Label(top, text="Период:").pack(side="left", padx=(16, 2))
        self.var_year = tk.StringVar()
        self.var_month = tk.StringVar()
        sp_y = ttk.Spinbox(top, from_=2020, to=2100, textvariable=self.var_year,
                           width=7)
        sp_y.pack(side="left")
        cmb_m = ttk.Combobox(top, state="readonly", width=12,
                             values=[month_name_ru(m) for m in range(1, 13)])
        cmb_m.current(date.today().month - 1)
        cmb_m.pack(side="left", padx=4)
        self.cmb_month = cmb_m
        today = date.today()
        self.var_year.set(str(today.year))
        sp_y.configure(command=self._noop)

        # --- периоды отпуска/больничного ---------------------------------------
        frame = ttk.LabelFrame(self, text="Отпуска и больничные выбранного сотрудника "
                                          "(для выбранного месяца и любого другого)",
                               padding=6)
        frame.pack(fill="both", expand=True, pady=8)

        cols = ("kind", "start", "end")
        self.tree = ttk.Treeview(frame, columns=cols, show="headings", height=8)
        self.tree.heading("kind", text="Тип")
        self.tree.heading("start", text="Начало")
        self.tree.heading("end", text="Окончание")
        self.tree.column("kind", width=140)
        self.tree.column("start", width=140, anchor="center")
        self.tree.column("end", width=140, anchor="center")
        self.tree.pack(fill="both", expand=True)

        btns = ttk.Frame(frame)
        btns.pack(fill="x", pady=(6, 0))
        ttk.Button(btns, text="Добавить отпуск…",
                   command=lambda: self.add_period("vacation")).pack(side="left", padx=2)
        ttk.Button(btns, text="Добавить больничный…",
                   command=lambda: self.add_period("sick")).pack(side="left", padx=2)
        ttk.Button(btns, text="Добавить командировку…",
                   command=lambda: self.add_period("trip")).pack(side="left", padx=2)
        ttk.Button(btns, text="Отпросился (X)…",
                   command=lambda: self.add_period("noshow")).pack(side="left", padx=2)
        ttk.Button(btns, text="Удалить выбранный период",
                   command=self.remove_period).pack(side="left", padx=2)

        # --- внутримесячные изменения -------------------------------------------
        quick = ttk.LabelFrame(self, text="Быстрые внутримесячные изменения "
                                          "(п. 3.1.3 ТЗ)", padding=6)
        quick.pack(fill="x", pady=4)
        row = ttk.Frame(quick)
        row.pack(fill="x")
        ttk.Button(row, text="Уволить с даты…",
                   command=self.mark_fired).pack(side="left", padx=2)
        ttk.Button(row, text="Принять нового сотрудника…",
                   command=self.hire_new).pack(side="left", padx=2)
        ttk.Button(row, text="Выход на больничный (сегодня)…",
                   command=lambda: self.sick_event("start")).pack(side="left", padx=2)
        ttk.Button(row, text="Выход с больничного (сегодня)…",
                   command=lambda: self.sick_event("end")).pack(side="left", padx=2)
        ttk.Label(quick, foreground="#555",
                  text="Изменения сразу учитываются при переформировании графика."
                  ).pack(anchor="w", pady=(4, 0))

    def _noop(self):
        pass

    # ------------------------------------------------------------------ список
    def refresh_employees(self):
        emps = sorted(self.data.employees, key=lambda e: e.name)
        self._monthly_employees = emps
        self.cmb_emp["values"] = [f"{e.name} ({e.profession})" for e in emps]
        if emps:
            idx = self.cmb_emp.current()
            if idx < 0 or idx >= len(emps):
                self.cmb_emp.current(0)
        else:
            self.cmb_emp.set("")
        self.refresh_periods()

    def selected_employee(self) -> Employee | None:
        emps = getattr(self, "_monthly_employees", [])
        idx = self.cmb_emp.current()
        if idx is None or idx < 0 or idx >= len(emps):
            return None
        return emps[idx]

    def current_month_bounds(self) -> tuple[date, date] | None:
        try:
            year = int(self.var_year.get())
            month = self.cmb_month.current() + 1
            start = date(year, month, 1)
            nxt = date(year + (month == 12), 1 if month == 12 else month + 1, 1)
            return start, nxt - timedelta(days=1)
        except (ValueError, IndexError):
            return None

    def refresh_periods(self):
        self.tree.delete(*self.tree.get_children())
        emp = self.selected_employee()
        if not emp:
            return
        kind_map = {
            "vacation": "Отпуск",
            "sick": "Больничный",
            "trip": "Командировка",
            "noshow": "Отпросился",
        }
        for p in sorted(emp.periods, key=lambda p: p.start):
            kind_ru = kind_map.get(p.kind, p.kind)
            self.tree.insert("", "end", iid=str(p.id),
                             values=(kind_ru, fmt_date(p.start), fmt_date(p.end)))

    # ------------------------------------------------------------------ periods
    def add_period(self, kind: str):
        emp = self.selected_employee()
        if emp is None:
            show_errors(self, ["Выберите сотрудника."])
            return
        bounds = self.current_month_bounds()
        default_s = fmt_date(bounds[0]) if bounds else ""
        default_e = fmt_date(bounds[1]) if bounds else ""
        _km = {"vacation": "отпуска", "sick": "больничного",
               "trip": "командировки", "noshow": "отсутствия по просьбе"}
        kind_ru = _km.get(kind, "периода")
        start = ask_date(self.winfo_toplevel(), f"Начало {kind_ru}",
                         f"Дата начала {kind_ru} (ДД.ММ.ГГГГ):", default_s)
        if start is None:
            return
        end = ask_date(self.winfo_toplevel(), f"Окончание {kind_ru}",
                       f"Дата окончания {kind_ru} (ДД.ММ.ГГГГ):", default_e)
        if end is None:
            return
        errors = validate_period_input(emp, kind, start, end)
        if errors:
            show_errors(self, errors)
            return
        emp.periods.append(Period(id=self.data.new_id(), kind=kind,
                                  start=start, end=end))
        self.app.mark_dirty()
        self.refresh_periods()

    def remove_period(self):
        emp = self.selected_employee()
        sel = self.tree.selection()
        if emp is None or not sel:
            show_errors(self, ["Выберите сотрудника и период в списке."])
            return
        pid = int(sel[0])
        emp.periods = [p for p in emp.periods if p.id != pid]
        self.app.mark_dirty()
        self.refresh_periods()

    # --------------------------------------------------- внутримесячные события
    def mark_fired(self):
        emp = self.selected_employee()
        if emp is None:
            show_errors(self, ["Выберите сотрудника."])
            return
        d = ask_date(self.winfo_toplevel(), "Увольнение",
                     f"Дата увольнения {emp.name}\n"
                     "(первый нерабочий день, ДД.ММ.ГГГГ):", "")
        if d is None:
            return
        if emp.hired_from and d <= emp.hired_from:
            show_errors(self, ["Дата увольнения не может быть раньше даты приёма."])
            return
        if not self.app.confirm(
                f"Отметить сотрудника «{emp.name}» уволенным с {fmt_date(d)}?\n"
                "Все смены начиная с этой даты будут сняты при переформировании."):
            return
        emp.fired_from = d
        self.app.mark_dirty()
        self.app.refresh_all()

    def hire_new(self):
        """Приём нового сотрудника с указанием даты и базовых параметров."""
        from app.gui.employees_tab import EmployeeDialog
        dlg = EmployeeDialog(self.winfo_toplevel(),
                             "Приём на работу нового сотрудника",
                             data=self.data)
        if dlg.result is None:
            return
        emp = dlg.result
        d = ask_date(self.winfo_toplevel(), "Дата приёма",
                     f"Дата приёма на работу {emp.name} (ДД.ММ.ГГГГ):",
                     fmt_date(date.today()))
        if d is None:
            return
        emp.hired_from = d
        emp.active = True
        emp.id = self.data.new_id()
        self.data.employees.append(emp)
        self.app.mark_dirty()
        self.refresh_employees()
        self.app.refresh_all()

    def sick_event(self, mode: str):
        emp = self.selected_employee()
        if emp is None:
            show_errors(self, ["Выберите сотрудника."])
            return
        today = date.today()
        if mode == "start":
            d = ask_date(self.winfo_toplevel(), "Выход на больничный",
                         f"{emp.name}: дата начала больничного:", fmt_date(today))
            if d is None:
                return
            errors = validate_period_input(emp, "sick", d, d + timedelta(days=9))
            if errors:
                show_errors(self, errors + [
                    "Совет: укажите точную длительность через «Добавить больничный…»."])
                return
            emp.periods.append(Period(id=self.data.new_id(), kind="sick",
                                      start=d, end=d + timedelta(days=9)))
            self.app.show_info(
                "Открыт больничный лист.\n"
                "По умолчанию взят период 10 дней — уточните дату окончания "
                "командой «Выход с больничного» или редактированием периода.")
        else:
            # найти открытый больничный, заканчивающийся позже сегодня
            open_sicks = [p for p in emp.periods
                          if p.kind == "sick" and p.end >= today]
            if not open_sicks:
                show_errors(self, ["У сотрудника нет открытого больничного."])
                return
            d = ask_date(self.winfo_toplevel(), "Выход с больничного",
                         f"{emp.name}: дата закрытия больничного "
                         "(последний день):", fmt_date(today))
            if d is None:
                return
            p = min(open_sicks, key=lambda x: abs((x.end - d).days))
            if d < p.start:
                show_errors(self, ["Дата закрытия раньше даты открытия больничного."])
                return
            p.end = d
        self.app.mark_dirty()
        self.refresh_periods()
        self.app.refresh_all()


def validate_period_input(emp: Employee, kind: str, start: date, end: date,
                          exclude_id: int | None = None) -> list[str]:
    from app.validation import validate_period
    return validate_period(emp, kind, start, end, exclude_id)
