# -*- coding: utf-8 -*-
"""Вкладка «Сотрудники» (ТЗ v0.3)."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from app.models import (
    PROFESSIONS, RATE_CHOICES, SECONDARY_RATE_CHOICES, Employee, ExtraRow, ProjectData,
)
from app.gui.common import RateCombo, center_window, fmt_date, show_errors
from app.validation import validate_employee_basic


class EmployeesTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=8)
        self.app = app
        self.data: ProjectData = app.data

        left = ttk.LabelFrame(self, text="Список сотрудников", padding=6)
        left.pack(side="left", fill="both", expand=True, padx=(0, 8))

        cols = ("name", "profession", "position", "group", "rate", "sec", "flags")
        self.tree = ttk.Treeview(left, columns=cols, show="headings",
                                 selectmode="browse")
        headings = {"name": ("ФИО", 200), "profession": ("Профессия", 120),
                    "position": ("Должность", 170), "group": ("Группа", 100),
                    "rate": ("Ставка", 60), "sec": ("Совм.", 55),
                    "flags": ("Особые условия", 220)}
        for c in cols:
            self.tree.heading(c, text=headings[c][0])
            self.tree.column(c, width=headings[c][1],
                             anchor="w" if c not in ("rate", "sec") else "center")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Double-Button-1>", lambda e: self.edit_employee())

        btns = ttk.Frame(left)
        btns.pack(fill="x", pady=(6, 0))
        ttk.Button(btns, text="Добавить…", command=self.add_employee)\
            .pack(side="left", padx=2)
        ttk.Button(btns, text="Изменить…", command=lambda: self.edit_employee())\
            .pack(side="left", padx=2)
        ttk.Button(btns, text="Удалить", command=self.delete_employee)\
            .pack(side="left", padx=2)

        self.form = EmployeeForm(self, on_apply=self._apply_edits,
                                 data=self.data)

    def refresh(self):
        sel = self.tree.selection()
        sel_id = int(sel[0]) if sel else None
        self.tree.delete(*self.tree.get_children())
        for e in self.data.employees:
            flags = []
            if e.external_part_time:
                flags.append("совм.")
            if e.narcotics_access:
                flags.append("Н/С")
            if e.day_only:
                flags.append("только дн.")
            if e.no_duty:
                flags.append("без сут.")
            if e.internal_part_time:
                flags.append("внутр. совм.")
            if e.extra_rows:
                flags.append(f"доп: {len(e.extra_rows)}")
            if not e.active:
                flags.append("не активен")
            sec_lbl = "—"
            if e.internal_part_time and e.secondary_rate is not None:
                sec_lbl = f"{e.secondary_rate:g}"
            self.tree.insert("", "end", iid=str(e.id), values=(
                e.name, e.profession, e.position_name(self.data), e.group,
                f"{e.rate:g}", sec_lbl, ", ".join(flags)))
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

    def add_employee(self):
        dlg = EmployeeDialog(self.winfo_toplevel(), "Новый сотрудник",
                             data=self.data)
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
            show_errors(self, ["Выберите сотрудника."])
            return
        dlg = EmployeeDialog(self.winfo_toplevel(), "Изменение сотрудника",
                             emp=emp, data=self.data)
        if dlg.result is None:
            return
        new = dlg.result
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
            return
        if not self.app.confirm(f"Удалить «{emp.name}»?"):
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
        eid = self.selected_id()
        emp = self.data.employee_by_id(eid) if eid else None
        if emp is None:
            return
        errors = self.form.collect_into(emp)
        if errors:
            show_errors(self, errors)
            return
        for r in emp.extra_rows:
            if not r.id:
                r.id = self.data.next_spare_id()
        self.app.mark_dirty()
        self.refresh()
        self.tree.selection_set(str(emp.id))


class ExtraRowDialog:
    def __init__(self, parent, data: ProjectData):
        self.result: dict | None = None
        dlg = tk.Toplevel(parent)
        dlg.title("Дополнительная строка")
        dlg.transient(parent)
        dlg.grab_set()
        center_window(dlg, parent)
        frm = ttk.Frame(dlg, padding=10)
        frm.pack(fill="both", expand=True)

        ttk.Label(frm, text="Вид:").grid(row=0, column=0, sticky="w", pady=2)
        self.var_kind = tk.StringVar(value="внешнее подразделение")
        cmb_kind = ttk.Combobox(frm, textvariable=self.var_kind, state="readonly",
                                width=45,
                                values=["внешнее подразделение (ЦПМУ/поликлиника)"])
        cmb_kind.grid(row=0, column=1, sticky="ew", pady=2)

        ttk.Label(frm, text="Должность:").grid(row=1, column=0, sticky="w", pady=2)
        self.var_pos = tk.StringVar()
        positions = [p for p in data.settings.positions if p.active]
        self._pos_by_name = {p.name: p for p in positions}
        cmb_pos = ttk.Combobox(frm, textvariable=self.var_pos, state="readonly",
                               width=45, values=[p.name for p in positions])
        cmb_pos.grid(row=1, column=1, sticky="ew", pady=2)
        if positions:
            cmb_pos.current(0)
        bar = ttk.Frame(dlg)
        bar.pack(fill="x", padx=10, pady=6)

        def do_ok():
            pos = self._pos_by_name.get(self.var_pos.get())
            if pos is None:
                show_errors(dlg, ["Выберите должность."])
                return
            _v = self.var_kind.get()
            if "внешн" in _v:
                kind = "external_unit"
            elif "старшей" in _v:
                kind = "acting_senior"
            else:
                kind = "acting"
            self.result = {"kind": kind, "position_id": pos.id}
            dlg.destroy()

        ttk.Button(bar, text="ОК", command=do_ok).pack(side="right", padx=4)
        ttk.Button(bar, text="Отмена", command=dlg.destroy).pack(side="right")
        dlg.wait_window()


class EmployeeForm(ttk.LabelFrame):
    OVERRIDE_CHOICES = ("по должности", "разрешить", "запретить")

    def __init__(self, master, title="Карточка сотрудника", on_apply=None,
                 data: ProjectData | None = None):
        super().__init__(master, text=title, padding=8)
        self.app_data = data
        self.on_apply = on_apply
        grid = ttk.Frame(self)
        grid.pack(fill="both", expand=True)

        self.var_name = tk.StringVar()
        self.entry_name = ttk.Entry(grid, textvariable=self.var_name, width=32)
        self.var_position = tk.StringVar()
        self.var_prof = tk.StringVar(value=PROFESSIONS[0])
        self._position_id: int | None = None
        self._sec_position_id: int | None = None
        self.var_internal = tk.BooleanVar(value=False)
        self.var_override = tk.StringVar(value=self.OVERRIDE_CHOICES[0])
        self.var_external = tk.BooleanVar()
        self.var_narc = tk.BooleanVar()
        self.var_day_only = tk.BooleanVar()
        self.var_no_duty = tk.BooleanVar()
        self.var_hired = tk.StringVar()
        self.var_fired = tk.StringVar()
        self.var_active = tk.BooleanVar(value=True)
        self.var_group = tk.StringVar()
        self.cmb_rate = RateCombo(grid)
        self.cmb_rate["values"] = [f"{r:g}" for r in RATE_CHOICES]
        self._extra_rows: list[ExtraRow] = []

        r = 0

        def row(label, widget):
            nonlocal r
            ttk.Label(grid, text=label).grid(row=r, column=0, sticky="w", pady=2)
            widget.grid(row=r, column=1, columnspan=2, sticky="ew", pady=2)
            r += 1

        row("ФИО:", self.entry_name)
        cmb_prof = ttk.Combobox(grid, textvariable=self.var_prof,
                                values=PROFESSIONS, state="readonly")
        cmb_prof.bind("<<ComboboxSelected>>",
                      lambda e: self._reload_position_choices())
        row("Профессия:", cmb_prof)
        self.cmb_position = ttk.Combobox(grid, textvariable=self.var_position,
                                         state="readonly", width=40)
        row("Должность:", self.cmb_position)
        self.cmb_position.bind("<<ComboboxSelected>>", self._on_pos_selected)
        row("Ставка:", self.cmb_rate)
        row("Группа (пост):", ttk.Entry(grid, textvariable=self.var_group, width=20))
        row("Внутреннее совместительство:",
            ttk.Checkbutton(grid, variable=self.var_internal, text="да",
                            command=self._toggle_internal))
        self.var_sec_pos = tk.StringVar()
        self.cmb_sec_pos = ttk.Combobox(grid, textvariable=self.var_sec_pos,
                                        state="readonly", width=40)
        row("Вторая должность:", self.cmb_sec_pos)
        self.cmb_sec_pos.bind("<<ComboboxSelected>>", self._on_sec_selected)
        self.var_sec_rate = tk.StringVar(value="0.5")
        self.cmb_sec_rate = ttk.Combobox(
            grid, textvariable=self.var_sec_rate, state="readonly", width=7,
            values=[f"{r:g}" for r in SECONDARY_RATE_CHOICES])
        row("Ставка по совм.:", self.cmb_sec_rate)
        self.cmb_override = ttk.Combobox(grid, textvariable=self.var_override,
                                         state="readonly", width=14,
                                         values=list(self.OVERRIDE_CHOICES))
        row("Право на дежурства:", self.cmb_override)
        row("Внешнее совместительство:",
            ttk.Checkbutton(grid, variable=self.var_external, text="да"))
        row("Допуск к Н/С:", ttk.Checkbutton(grid, variable=self.var_narc, text="есть"))
        row("Только дневная работа:",
            ttk.Checkbutton(grid, variable=self.var_day_only, text="да"))
        row("Исключение суточных:",
            ttk.Checkbutton(grid, variable=self.var_no_duty, text="да"))
        row("Принят с (ДД.ММ.ГГГГ):",
            ttk.Entry(grid, textvariable=self.var_hired, width=14))
        row("Уволен с (ДД.ММ.ГГГГ):",
            ttk.Entry(grid, textvariable=self.var_fired, width=14))
        row("Участвует в графике:",
            ttk.Checkbutton(grid, variable=self.var_active, text="да"))

        ttk.Label(grid, text="Доп. строки (ЦПМУ/поликлиника/и.о.):")\
            .grid(row=r, column=0, sticky="nw", pady=2)
        self.lst_extras = tk.Listbox(grid, height=3, width=46)
        self.lst_extras.grid(row=r, column=1, sticky="ew", pady=2)
        ebar = ttk.Frame(grid)
        ebar.grid(row=r, column=2, sticky="nw", padx=4)
        ttk.Button(ebar, text="+", width=3,
                   command=self._add_extra_row).pack(pady=1)
        ttk.Button(ebar, text="−", width=3,
                   command=self._remove_extra_row).pack(pady=1)
        r += 1
        grid.columnconfigure(1, weight=1)

        if on_apply:
            bar = ttk.Frame(self)
            bar.pack(fill="x", pady=(6, 0))
            ttk.Button(bar, text="Применить правки", command=on_apply).pack()

        self._widgets = [w for w in grid.winfo_children()]
        self._initial_states = {}
        for w in self._widgets:
            try:
                if "state" in w.keys():
                    self._initial_states[w] = str(w.cget("state"))
            except tk.TclError:
                pass
        self._reload_position_choices(keep_current=False)

    def _positions_for_profession(self):
        if self.app_data is None:
            return []
        return [p for p in self.app_data.settings.positions
                if p.active and p.profession == self.var_prof.get()]

    def _reload_position_choices(self, keep_current=True):
        cur_main = self.var_position.get() if keep_current else ""
        cur_sec = self.var_sec_pos.get() if keep_current else ""
        plist = self._positions_for_profession()
        names = [p.name for p in plist]
        self.cmb_position["values"] = names
        if not any(p.id == self._position_id for p in plist):
            if cur_main in names:
                pos = next((p for p in plist if p.name == cur_main), None)
                self._position_id = pos.id if pos else None
            elif plist:
                default = next((p for p in plist if p.is_default), plist[0])
                self._position_id = default.id
                cur_main = default.name
            else:
                self._position_id = None
                cur_main = ""
            self.var_position.set(cur_main)
        sec_list = [p for p in self.app_data.settings.positions if p.active] \
            if self.app_data is not None else []
        snames = [p.name for p in sec_list]
        self.cmb_sec_pos["values"] = snames
        if not any(p.id == self._sec_position_id for p in sec_list):
            if cur_sec in snames:
                pos = next((p for p in sec_list if p.name == cur_sec), None)
                self._sec_position_id = pos.id if pos else None
            else:
                self._sec_position_id = None
                self.var_sec_pos.set("")
        self._toggle_internal()

    def _on_pos_selected(self, _e=None):
        for p in self._positions_for_profession():
            if p.name == self.var_position.get():
                self._position_id = p.id
                break

    def _on_sec_selected(self, _e=None):
        if self.app_data is not None:
            pos = self.app_data.find_position_by_name(self.var_sec_pos.get())
            self._sec_position_id = pos.id if pos else None

    def _toggle_internal(self):
        on = bool(self.var_internal.get())
        st = "readonly" if on else "disabled"
        self.cmb_sec_pos.configure(state=st)
        self.cmb_sec_rate.configure(state=st)

    def set_enabled(self, enabled: bool):
        for w in self._widgets:
            try:
                w.configure(state=self._initial_states.get(w, "normal")
                            if enabled else "disabled")
            except tk.TclError:
                pass
        if enabled:
            self.cmb_rate.configure(state="readonly")
            self._toggle_internal()

    def load(self, emp: Employee):
        self.var_name.set(emp.name)
        self.var_prof.set(emp.profession)
        self._position_id = emp.position_id
        self._sec_position_id = emp.secondary_position_id
        self.var_position.set(emp.position_name(self.app_data))
        self.var_internal.set(bool(emp.internal_part_time))
        if (self.app_data is not None and emp.secondary_position_id is not None
                and self.app_data.position_by_id(emp.secondary_position_id)):
            self.var_sec_pos.set(
                self.app_data.position_by_id(emp.secondary_position_id).name)
        else:
            self.var_sec_pos.set("")
        self.var_sec_rate.set(
            f"{emp.secondary_rate:g}" if emp.secondary_rate is not None else "0.5")
        ov = emp.can_do_shifts_override
        self.var_override.set(
            self.OVERRIDE_CHOICES[0] if ov is None
            else (self.OVERRIDE_CHOICES[1] if ov else self.OVERRIDE_CHOICES[2]))
        self._reload_position_choices()
        self.cmb_rate.set(f"{emp.rate:g}")
        self.var_external.set(emp.external_part_time)
        self.var_narc.set(emp.narcotics_access)
        self.var_day_only.set(emp.day_only)
        self.var_no_duty.set(emp.no_duty)
        self.var_hired.set(fmt_date(emp.hired_from))
        self.var_fired.set(fmt_date(emp.fired_from))
        self.var_active.set(emp.active)
        self.var_group.set(emp.group or "")
        self._extra_rows = list(emp.extra_rows)
        self._refresh_extras_list()

    def clear(self):
        for v in (self.var_name, self.var_position, self.var_hired,
                  self.var_fired, self.var_sec_pos, self.var_group):
            v.set("")
        self._position_id = None
        self._sec_position_id = None
        self.var_prof.set(PROFESSIONS[0])
        self.cmb_rate.set("1")
        self.var_internal.set(False)
        self.var_sec_rate.set("0.5")
        self.var_override.set(self.OVERRIDE_CHOICES[0])
        for v in (self.var_external, self.var_narc, self.var_day_only,
                  self.var_no_duty):
            v.set(False)
        self.var_active.set(True)
        self._extra_rows = []
        self._refresh_extras_list()
        self._reload_position_choices(keep_current=False)

    def _refresh_extras_list(self):
        self.lst_extras.delete(0, "end")
        for r in self._extra_rows:
            pos = (self.app_data.position_by_id(r.position_id)
                   if self.app_data else None)
            pname = pos.name if pos else f"#{r.position_id}"
            kind = {"external_unit": "ЦПМУ/поликл.",
                    "acting": "и.о. зав.",
                    "acting_senior": "и.о. ст.м/с"}.get(r.kind, r.kind)
            self.lst_extras.insert("end", f"{kind}: {pname}")

    def _add_extra_row(self):
        if self.app_data is None:
            return
        dlg = ExtraRowDialog(self.winfo_toplevel(), self.app_data)
        if dlg.result is None:
            return
        self._extra_rows.append(ExtraRow(
            id=0,
            position_id=dlg.result["position_id"],
            kind=dlg.result["kind"], active=True))
        self._refresh_extras_list()

    def _remove_extra_row(self):
        sel = self.lst_extras.curselection()
        if not sel:
            return
        self._extra_rows.pop(sel[0])
        self._refresh_extras_list()

    def collect_into(self, emp: Employee) -> list[str]:
        from app.gui.common import parse_date_ru
        errors: list[str] = []
        emp.name = self.var_name.get().strip()
        emp.profession = self.var_prof.get()
        emp.position = self.var_position.get().strip()
        emp.position_id = self._position_id
        emp.rate = self.cmb_rate.get_rate()
        emp.internal_part_time = bool(self.var_internal.get())
        emp.secondary_position_id = (self._sec_position_id
                                     if emp.internal_part_time else None)
        try:
            emp.secondary_rate = (float(self.var_sec_rate.get().replace(",", "."))
                                  if emp.internal_part_time else None)
        except ValueError:
            emp.secondary_rate = None
        ov = self.var_override.get()
        emp.can_do_shifts_override = {
            self.OVERRIDE_CHOICES[0]: None,
            self.OVERRIDE_CHOICES[1]: True,
            self.OVERRIDE_CHOICES[2]: False}.get(ov)
        emp.external_part_time = self.var_external.get()
        emp.narcotics_access = self.var_narc.get()
        emp.day_only = self.var_day_only.get()
        emp.no_duty = self.var_no_duty.get()
        emp.active = self.var_active.get()
        emp.group = self.var_group.get().strip()
        emp.extra_rows = list(self._extra_rows)
        try:
            emp.hired_from = parse_date_ru(self.var_hired.get())
        except ValueError as exc:
            errors.append(f"Дата приёма: {exc}")
        try:
            emp.fired_from = parse_date_ru(self.var_fired.get())
        except ValueError as exc:
            errors.append(f"Дата увольнения: {exc}")
        errors.extend(validate_employee_basic(emp, self.app_data))
        return errors


class EmployeeDialog:
    def __init__(self, parent, title: str, emp: Employee | None = None,
                 data: ProjectData | None = None):
        self.result: Employee | None = None
        dlg = tk.Toplevel(parent)
        dlg.title(title)
        dlg.transient(parent)
        dlg.grab_set()
        frm = EmployeeForm(dlg, title="Параметры сотрудника", data=data)
        frm.pack(fill="both", expand=True, padx=8, pady=8)
        frm.entry_name.focus_set()
        center_window(dlg, parent)
        if emp:
            frm.load(emp)
        tmp = Employee(id=0)

        def do_ok():
            errors = frm.collect_into(tmp)
            if errors:
                show_errors(dlg, errors)
                return
            for r in tmp.extra_rows:
                if r.id == 0 and data is not None:
                    r.id = data.next_spare_id()
            self.result = tmp
            dlg.destroy()

        bar = ttk.Frame(dlg)
        bar.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Button(bar, text="Сохранить", command=do_ok).pack(side="right", padx=4)
        ttk.Button(bar, text="Отмена", command=dlg.destroy).pack(side="right")
        dlg.wait_window()