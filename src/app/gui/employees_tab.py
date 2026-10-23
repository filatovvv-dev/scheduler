# -*- coding: utf-8 -*-
"""Вкладка «Сотрудники» — базовая настройка (п. 3.1.1 ТЗ)."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from app.models import PROFESSIONS, Employee, ProjectData
from app.gui.common import RateCombo, fmt_date, show_errors
from app.validation import validate_employee_basic


class EmployeesTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=8)
        self.app = app
        self.data: ProjectData = app.data

        # --- список сотрудников ------------------------------------------------
        left = ttk.LabelFrame(self, text="Список сотрудников", padding=6)
        left.pack(side="left", fill="both", expand=True, padx=(0, 8))

        cols = ("name", "profession", "position", "rate", "flags")
        self.tree = ttk.Treeview(left, columns=cols, show="headings",
                                 selectmode="browse")
        headings = {"name": ("ФИО", 220), "profession": ("Профессия", 130),
                    "position": ("Должность", 160), "rate": ("Ставка", 60),
                    "flags": ("Особые условия", 220)}
        for c in cols:
            self.tree.heading(c, text=headings[c][0])
            self.tree.column(c, width=headings[c][1],
                             anchor="w" if c != "rate" else "center")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        btns = ttk.Frame(left)
        btns.pack(fill="x", pady=(6, 0))
        ttk.Button(btns, text="Добавить…", command=self.add_employee)\
            .pack(side="left", padx=2)
        ttk.Button(btns, text="Изменить…", command=lambda: self.edit_employee())\
            .pack(side="left", padx=2)
        ttk.Button(btns, text="Удалить", command=self.delete_employee)\
            .pack(side="left", padx=2)

        # --- карточка сотрудника -------------------------------------------------
        self.form = EmployeeForm(self, on_apply=self._apply_edits)

    # ------------------------------------------------------------------ helpers
    def refresh(self):
        sel = self.tree.selection()
        sel_id = int(sel[0]) if sel else None
        self.tree.delete(*self.tree.get_children())
        for e in self.data.employees:
            flags = []
            if e.external_part_time:
                flags.append("совм.")
            if e.narcotics_access:
                flags.append("допуск Н/С")
            if e.day_only:
                flags.append("только дн.")
            if e.no_duty:
                flags.append("без суточных")
            if not e.active:
                flags.append("не активен")
            self.tree.insert("", "end", iid=str(e.id), values=(
                e.name, e.profession, e.position, f"{e.rate:g}",
                ", ".join(flags)))
        if sel_id is not None and self.data.employee_by_id(sel_id):
            self.tree.selection_set(str(sel_id))

    def selected_id(self) -> int | None:
        sel = self.tree.selection()
        return int(sel[0]) if sel else None

    def _on_select(self, _event=None):
        eid = self.selected_id()
        emp = self.data.employee_by_id(eid) if eid else None
        if emp:
            self.form.load(emp)
            self.form.set_enabled(True)
        else:
            self.form.clear()
            self.form.set_enabled(False)

    # ------------------------------------------------------------------ actions
    def add_employee(self):
        dlg = EmployeeDialog(self.winfo_toplevel(), "Новый сотрудник")
        if dlg.result is None:
            return
        emp = dlg.result
        emp.id = self.data.new_id()
        self.data.employees.append(emp)
        self.app.mark_dirty()
        self.refresh()
        self.tree.selection_set(str(emp.id))

    def edit_employee(self):
        eid = self.selected_id()
        emp = self.data.employee_by_id(eid) if eid else None
        if emp is None:
            show_errors(self, ["Сначала выберите сотрудника в списке."])
            return
        dlg = EmployeeDialog(self.winfo_toplevel(), "Изменение сотрудника", emp)
        if dlg.result is None:
            return
        new = dlg.result
        # сохраняем id/периоды/признаки внутримесячных изменений
        new.id = emp.id
        new.periods = emp.periods
        new.hired_from = new.hired_from or emp.hired_from
        new.fired_from = new.fired_from or emp.fired_from
        idx = self.data.employees.index(emp)
        self.data.employees[idx] = new
        self.app.mark_dirty()
        self.refresh()
        self.tree.selection_set(str(new.id))

    def delete_employee(self):
        eid = self.selected_id()
        emp = self.data.employee_by_id(eid) if eid else None
        if emp is None:
            show_errors(self, ["Сначала выберите сотрудника в списке."])
            return
        if not self.app.confirm(
                f"Удалить сотрудника «{emp.name}»?\n"
                "Его данные и назначения в графиках будут потеряны."):
            return
        self.data.employees.remove(emp)
        for ym in list(self.data.schedules.keys()):
            cells = self.data.month_cells(ym)
            for k in [k for k in cells if k.startswith(f"{eid}:")]:
                cells.pop(k, None)
        self.app.mark_dirty()
        self.form.clear()
        self.form.set_enabled(False)
        self.refresh()

    def _apply_edits(self):
        """Быстрое применение правок из формы справа."""
        eid = self.selected_id()
        emp = self.data.employee_by_id(eid) if eid else None
        if emp is None:
            return
        errors = self.form.collect_into(emp)
        if errors:
            show_errors(self, errors)
            return
        self.app.mark_dirty()
        self.refresh()
        self.tree.selection_set(str(emp.id))


class EmployeeForm(ttk.LabelFrame):
    """Форма карточки сотрудника (используется и в диалоге, и на вкладке)."""

    def __init__(self, master, title="Карточка сотрудника", on_apply=None):
        super().__init__(master, text=title, padding=8)
        self.on_apply = on_apply
        grid = ttk.Frame(self)
        grid.pack(fill="both", expand=True)

        self.var_name = tk.StringVar()
        self.var_position = tk.StringVar()
        self.var_prof = tk.StringVar(value=PROFESSIONS[0])
        self.var_external = tk.BooleanVar()
        self.var_narc = tk.BooleanVar()
        self.var_day_only = tk.BooleanVar()
        self.var_no_duty = tk.BooleanVar()
        self.var_hired = tk.StringVar()
        self.var_fired = tk.StringVar()
        self.var_active = tk.BooleanVar(value=True)
        self.cmb_rate = RateCombo(grid)

        r = 0
        def row(label, widget, span=1):
            nonlocal r
            ttk.Label(grid, text=label).grid(row=r, column=0, sticky="w", pady=2)
            widget.grid(row=r, column=1, columnspan=span, sticky="ew", pady=2)
            r += 1

        row("ФИО:", ttk.Entry(grid, textvariable=self.var_name, width=32))
        row("Профессия:", ttk.Combobox(grid, textvariable=self.var_prof,
                                       values=PROFESSIONS, state="readonly"))
        row("Должность:", ttk.Entry(grid, textvariable=self.var_position, width=32))
        row("Ставка:", self.cmb_rate)
        row("Внешнее совместительство:",
            ttk.Checkbutton(grid, variable=self.var_external, text="да"))
        row("Допуск к наркотическим/сильнодействующим:",
            ttk.Checkbutton(grid, variable=self.var_narc, text="есть"))
        row("Только дневная работа:",
            ttk.Checkbutton(grid, variable=self.var_day_only, text="да"))
        row("Исключение суточных дежурств:",
            ttk.Checkbutton(grid, variable=self.var_no_duty, text="да"))
        row("Принят с (ДД.ММ.ГГГГ, пусто — всегда):",
            ttk.Entry(grid, textvariable=self.var_hired, width=14))
        row("Уволен с (ДД.ММ.ГГГГ, пусто — работает):",
            ttk.Entry(grid, textvariable=self.var_fired, width=14))
        row("Участвует в графике:",
            ttk.Checkbutton(grid, variable=self.var_active, text="да"))
        grid.columnconfigure(1, weight=1)

        if on_apply:
            bar = ttk.Frame(self)
            bar.pack(fill="x", pady=(6, 0))
            ttk.Button(bar, text="Применить правки", command=on_apply).pack()

        self._widgets = [w for w in grid.winfo_children()]

    def set_enabled(self, enabled: bool):
        state = "normal" if enabled else "disabled"
        for w in self._widgets:
            try:
                w.configure(state=state)
            except tk.TclError:
                pass
        if enabled:
            self.cmb_rate.configure(state="readonly")
            # combobox профессии остаётся readonly
        else:
            self.cmb_rate.configure(state="disabled")

    def load(self, emp: Employee):
        self.var_name.set(emp.name)
        self.var_prof.set(emp.profession)
        self.var_position.set(emp.position)
        self.cmb_rate.set(f"{emp.rate:g}")
        self.var_external.set(emp.external_part_time)
        self.var_narc.set(emp.narcotics_access)
        self.var_day_only.set(emp.day_only)
        self.var_no_duty.set(emp.no_duty)
        self.var_hired.set(fmt_date(emp.hired_from))
        self.var_fired.set(fmt_date(emp.fired_from))
        self.var_active.set(emp.active)

    def clear(self):
        for v in (self.var_name, self.var_position, self.var_hired, self.var_fired):
            v.set("")
        self.var_prof.set(PROFESSIONS[0])
        self.cmb_rate.set("1")
        for v in (self.var_external, self.var_narc, self.var_day_only,
                  self.var_no_duty):
            v.set(False)
        self.var_active.set(True)

    def build_employee(self) -> tuple[Employee | None, list[str]]:
        from app.gui.common import parse_date_ru
        emp = Employee(id=0)
        errors = self.collect_into(emp)
        return (emp if not errors else None), errors

    def collect_into(self, emp: Employee) -> list[str]:
        """Заполнить ``emp`` из формы; вернуть список ошибок."""
        from app.gui.common import parse_date_ru
        errors: list[str] = []
        emp.name = self.var_name.get().strip()
        emp.profession = self.var_prof.get()
        emp.position = self.var_position.get().strip()
        emp.rate = self.cmb_rate.get_rate()
        emp.external_part_time = self.var_external.get()
        emp.narcotics_access = self.var_narc.get()
        emp.day_only = self.var_day_only.get()
        emp.no_duty = self.var_no_duty.get()
        emp.active = self.var_active.get()
        try:
            emp.hired_from = parse_date_ru(self.var_hired.get())
        except ValueError as exc:
            errors.append(f"Дата приёма: {exc}")
        try:
            emp.fired_from = parse_date_ru(self.var_fired.get())
        except ValueError as exc:
            errors.append(f"Дата увольнения: {exc}")
        errors.extend(validate_employee_basic(emp))
        return errors


class EmployeeDialog:
    """Модальный диалог добавления/изменения сотрудника."""

    def __init__(self, parent, title: str, emp: Employee | None = None):
        self.result: Employee | None = None
        dlg = tk.Toplevel(parent)
        dlg.title(title)
        dlg.transient(parent)
        dlg.grab_set()
        frm = EmployeeForm(dlg, title="Параметры сотрудника")
        frm.pack(fill="both", expand=True, padx=8, pady=8)
        if emp:
            frm.load(emp)
        tmp = Employee(id=0)

        def do_ok():
            errors = frm.collect_into(tmp)
            if errors:
                show_errors(dlg, errors)
                return
            self.result = tmp
            dlg.destroy()

        bar = ttk.Frame(dlg)
        bar.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Button(bar, text="Сохранить", command=do_ok).pack(side="right", padx=4)
        ttk.Button(bar, text="Отмена", command=dlg.destroy).pack(side="right")
        dlg.wait_window()
