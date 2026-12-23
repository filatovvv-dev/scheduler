# -*- coding: utf-8 -*-
"""Мастер первоначальной настройки (ТЗ v0.2, п. 6.1).

Показывается при первом запуске (пустая больница и нет сотрудников) либо
повторно через меню «Файл → Мастер настройки…».
Шаги: 1 — названия больницы/отделения; 2 — справочник должностей;
3 — производственный календарь 2026/2027 (просмотр); 4 — «Начать работу».
"""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from app.models import (
    DEFAULT_DEPARTMENT_NAME, DEFAULT_HOSPITAL_NAME, PROFESSIONS,
    default_positions,
)


class PositionEditDialog(tk.Toplevel):
    """Диалог добавления/редактирования должности."""

    def __init__(self, parent, data, position=None, catalog=None):
        super().__init__(parent)
        self.data = data
        # список для проверки дубликатов (в мастере — редактируемый буфер)
        self.catalog = catalog if catalog is not None else data.settings.positions
        self.position = position
        self.result = None
        self.title("Должность")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        frm = ttk.Frame(self, padding=12)
        frm.grid(sticky="nsew")
        self.var_name = tk.StringVar(value=position.name if position else "")
        self.var_prof = tk.StringVar(
            value=position.profession if position else "врач")
        self.var_default = tk.BooleanVar(
            value=bool(position.is_default) if position else False)
        self.var_shifts = tk.BooleanVar(
            value=bool(position.can_do_shifts) if position else False)
        self.var_active = tk.BooleanVar(
            value=bool(position.active) if position else True)

        rows = [
            ("Название:", ttk.Entry(frm, textvariable=self.var_name, width=42)),
            ("Профессия:", ttk.Combobox(frm, textvariable=self.var_prof,
                                        state="readonly", width=20,
                                        values=list(PROFESSIONS))),
        ]
        for i, (lab, w) in enumerate(rows):
            ttk.Label(frm, text=lab).grid(row=i, column=0, sticky="e", pady=2)
            w.grid(row=i, column=1, sticky="w", pady=2)
        ttk.Checkbutton(frm, text="По умолчанию для профессии",
                        variable=self.var_default).grid(
            row=2, column=1, sticky="w")
        ttk.Checkbutton(frm, text="Разрешены дежурства",
                        variable=self.var_shifts).grid(
            row=3, column=1, sticky="w")
        ttk.Checkbutton(frm, text="Активна",
                        variable=self.var_active).grid(
            row=4, column=1, sticky="w")
        self.var_head = tk.BooleanVar(
            value=bool(position.is_head) if position else False)
        self.var_dd = tk.StringVar(
            value=str(position.demand_day if position else 0))
        self.var_dn = tk.StringVar(
            value=str(position.demand_night if position else 0))
        ttk.Checkbutton(frm, text="Заведующий отделением",
                        variable=self.var_head).grid(
            row=5, column=1, sticky="w")
        ttk.Label(frm, text="Потребность днём (чел.):").grid(
            row=6, column=0, sticky="e", pady=2)
        ttk.Spinbox(frm, from_=0, to=20, width=5,
                    textvariable=self.var_dd).grid(
            row=6, column=1, sticky="w", pady=2)
        ttk.Label(frm, text="Потребность ночью (чел.):").grid(
            row=7, column=0, sticky="e", pady=2)
        ttk.Spinbox(frm, from_=0, to=20, width=5,
                    textvariable=self.var_dn).grid(
            row=7, column=1, sticky="w", pady=2)

        btns = ttk.Frame(frm)
        btns.grid(row=8, column=0, columnspan=2, pady=(10, 0))
        ttk.Button(btns, text="ОК", command=self._ok()).pack(side="left", padx=4)
        ttk.Button(btns, text="Отмена", command=self.destroy).pack(side="left")

    def _ok(self):
        def handler():
            name = self.var_name.get().strip()
            if not name:
                messagebox.showerror("Ошибка", "Введите название должности.",
                                     parent=self)
                return
            dup = next((p for p in self.catalog if p.name == name), None)
            if dup is not None and (self.position is None or dup.id != self.position.id):
                messagebox.showerror("Ошибка",
                                     f"Должность «{name}» уже есть в справочнике.",
                                     parent=self)
                return
            self.result = {
                "name": name,
                "profession": self.var_prof.get(),
                "is_default": bool(self.var_default.get()),
                "can_do_shifts": bool(self.var_shifts.get()),
                "is_head": bool(self.var_head.get()),
                "demand_day": int(str(self.var_dd.get()).strip() or 0),
                "demand_night": int(str(self.var_dn.get()).strip() or 0),
                "active": bool(self.var_active.get()),
            }
            self.destroy()
        return handler


class SetupWizard(tk.Toplevel):
    """Одно окно с четырьмя шагами мастера."""

    def __init__(self, parent, data, reconfigure: bool = False):
        super().__init__(parent)
        self.app = parent
        self.data = data
        self.reconfigure = reconfigure
        self.applied = False
        self.title("Мастер первоначальной настройки")
        self.geometry("780x680")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        # предзаполнение из текущих настроек / стандартных значений
        s = self.data.settings
        prefill_hosp = (s.hospital_name or "").strip() or DEFAULT_HOSPITAL_NAME
        prefill_dep = (s.department_name or "").strip() or DEFAULT_DEPARTMENT_NAME

        pad = dict(padx=14, pady=6)
        frm = ttk.Frame(self, padding=10)
        frm.pack(fill="both", expand=True)

        # --- Шаг 4 (упаковывается первым — фиксирован внизу окна) ------------
        step4 = ttk.Frame(frm)
        step4.pack(side="bottom", fill="x", **pad)

        # --- Шаг 1 -----------------------------------------------------------
        step1 = ttk.LabelFrame(frm, text="Шаг 1. Название организации", padding=10)
        step1.pack(side="top", fill="x", **pad)
        self.var_hospital = tk.StringVar(value=prefill_hosp)
        self.var_department = tk.StringVar(value=prefill_dep)
        ttk.Label(step1, text="Название больницы:").grid(row=0, column=0, sticky="e")
        entry_hospital = ttk.Entry(step1, textvariable=self.var_hospital, width=60)
        entry_hospital.grid(row=0, column=1, sticky="w", pady=2)
        ttk.Label(step1, text="Название отделения:").grid(row=1, column=0, sticky="e")
        ttk.Entry(step1, textvariable=self.var_department, width=60).grid(
            row=1, column=1, sticky="w", pady=2)

        # --- Шаг 2 -----------------------------------------------------------
        step2 = ttk.LabelFrame(frm, text="Шаг 2. Справочник должностей", padding=10)
        step2.pack(side="top", fill="both", expand=True, **pad)
        self.var_use_defaults = tk.BooleanVar(value=True)
        ttk.Checkbutton(step2, text="Использовать предустановленные",
                        variable=self.var_use_defaults,
                        command=self._reload_positions).pack(anchor="w")
        cols = ("name", "prof", "default", "shifts", "head")
        self.tree_pos = ttk.Treeview(step2, columns=cols, show="headings",
                                     height=9)
        for c, txt, w in (("name", "Должность", 280),
                          ("prof", "Профессия", 140),
                          ("default", "По умолчанию", 100),
                          ("shifts", "Дежурства", 90),
                          ("head", "Заведующий", 90)):
            self.tree_pos.heading(c, text=txt)
            self.tree_pos.column(c, width=w, anchor="w")
        self.tree_pos.pack(fill="both", expand=True, pady=4)
        bar = ttk.Frame(step2)
        bar.pack(anchor="w")
        ttk.Button(bar, text="Добавить", command=self._add_pos).pack(side="left", padx=2)
        ttk.Button(bar, text="Изменить", command=self._edit_pos).pack(side="left", padx=2)
        ttk.Button(bar, text="Удалить", command=self._del_pos).pack(side="left", padx=2)
        self._pending_positions = None
        self._reload_positions()

        # --- Шаг 3 -----------------------------------------------------------
        step3 = ttk.LabelFrame(frm, text="Шаг 3. Производственный календарь "
                                        "(просмотр; редактирование — на вкладке «Настройки»)",
                               padding=10)
        step3.pack(side="top", fill="x", **pad)
        self.lbl_cal = ttk.Label(step3, justify="left")
        self.lbl_cal.pack(anchor="w")
        self._render_calendar_info()

        # --- Шаг 4 -----------------------------------------------------------
        ttk.Button(step4, text="Начать работу", command=self._apply).pack(
            side="right")
        if self.reconfigure:
            ttk.Label(step4, foreground="#a00", text=(
                "Внимание: справочники будут заменены выбранными значениями.")
            ).pack(side="left")
        entry_hospital.focus_set()

    # ------------------------------------------------------------ helpers
    def _positions(self):
        if self._pending_positions is not None:
            return self._pending_positions
        return self.data.settings.positions

    def _ensure_pending(self):
        if self._pending_positions is None:
            import copy
            self._pending_positions = copy.deepcopy(self.data.settings.positions)

    def _reload_positions(self):
        self._ensure_pending()
        if self.var_use_defaults.get():
            self._pending_positions = default_positions(start_id=1)
        self._refresh_tree()

    def _refresh_tree(self):
        t = self.tree_pos
        t.delete(*t.get_children())
        for p in self._positions():
            t.insert("", "end", values=(
                p.name, p.profession,
                "да" if p.is_default else "",
                "да" if p.can_do_shifts else "нет",
                "да" if p.is_head else ""))

    def _selected(self):
        sel = self.tree_pos.selection()
        if not sel:
            return None
        idx = self.tree_pos.index(sel[0])
        return self._positions()[idx]

    def _add_pos(self):
        dlg = PositionEditDialog(self, self.data, catalog=self._positions())
        self.wait_window(dlg)
        if dlg.result:
            self._ensure_pending()
            from app.models import Position
            pid = max((p.id for p in self._pending_positions), default=0) + 1
            self._pending_positions.append(Position(id=pid, **dlg.result))
            self._refresh_tree()

    def _edit_pos(self):
        pos = self._selected()
        if pos is None:
            return
        dlg = PositionEditDialog(self, self.data, pos, catalog=self._positions())
        self.wait_window(dlg)
        if dlg.result:
            self._ensure_pending()
            for i, p in enumerate(self._pending_positions):
                if p.id == pos.id:
                    p.name = dlg.result["name"]
                    p.profession = dlg.result["profession"]
                    p.is_default = dlg.result["is_default"]
                    p.can_do_shifts = dlg.result["can_do_shifts"]
                    p.is_head = dlg.result.get("is_head", False)
                    p.demand_day = dlg.result.get("demand_day", 0)
                    p.demand_night = dlg.result.get("demand_night", 0)
                    p.active = dlg.result["active"]
            self._refresh_tree()

    def _del_pos(self):
        pos = self._selected()
        if pos is None:
            return
        if not messagebox.askyesno("Подтверждение",
                                   f"Удалить должность «{pos.name}»?", parent=self):
            return
        self._ensure_pending()
        self._pending_positions = [p for p in self._pending_positions
                                   if p.id != pos.id]
        self._refresh_tree()

    def _fmt_days(self, days):
        return ", ".join(d.strftime("%d.%m") for d in sorted(days)) or "—"

    def _render_calendar_info(self):
        from app.models import default_production_calendar
        lines = []
        for year, yc in sorted(default_production_calendar().items()):
            lines.append(
                f"{year}: праздники — {self._fmt_days(yc.holidays)}\n"
                f"      предпраздничные — {self._fmt_days(yc.pre_holiday_dates)}\n"
                f"      рабочие переносы — {self._fmt_days(yc.transferred_working_days)}\n"
                f"      выходные переносы — {self._fmt_days(yc.transferred_days_off)}")
        self.lbl_cal.config(text="\n".join(lines))

    def _apply(self):
        hosp = self.var_hospital.get().strip()
        dep = self.var_department.get().strip()
        if not hosp or not dep:
            messagebox.showerror("Ошибка",
                                 "Заполните название больницы и отделения.",
                                 parent=self)
            return
        positions = self._positions()
        if not positions:
            messagebox.showerror("Ошибка",
                                 "Справочник должностей не может быть пустым.",
                                 parent=self)
            return
        s = self.data.settings
        s.hospital_name = hosp
        s.department_name = dep
        s.positions = positions
        self.data.ensure_shift_templates()
        self.data.ensure_production_calendar()
        self.applied = True
        self.destroy()
