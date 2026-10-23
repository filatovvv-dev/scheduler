# -*- coding: utf-8 -*-
"""Вкладка «График» — просмотр, формирование, ручная корректировка (пп. 3.1.4–3.1.5)."""
from __future__ import annotations

import tkinter as tk
from datetime import date
from tkinter import ttk

from app.models import (
    SHIFT_NAMES, STATUS_OK, ProjectData, month_name_ru, month_range,
)
from app.scheduler import generate_schedule
from app.gui.common import show_errors, show_warnings
from app.validation import check_assignment

STATUS_MARK = {"vacation": "ОТ", "sick": "Б", "hired": "—", "fired": "ув"}

CELL_COLORS = {
    "Д": "#cfe6ff",   # дневная
    "В": "#ffe9c9",   # вечерняя
    "Н": "#d8f0cf",   # суточное дежурство
    "С": "#ece0fa",   # сокращённая
}
LOCKED_BORDER = "#e07b39"
WEEKEND_BG = "#fff2dc"
BLOCKED_BG = "#f2f2f2"


class ScheduleTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=8)
        self.app = app
        self.data: ProjectData = app.data
        self._cells: dict[tuple[int, int], tk.Label] = {}

        top = ttk.Frame(self)
        top.pack(fill="x")
        ttk.Label(top, text="Месяц:").pack(side="left")
        self.var_year = tk.StringVar(value=str(date.today().year))
        sp = ttk.Spinbox(top, from_=2020, to=2100, textvariable=self.var_year,
                         width=7, command=self.refresh)
        sp.pack(side="left", padx=2)
        self.cmb_month = ttk.Combobox(
            top, state="readonly", width=12,
            values=[month_name_ru(m) for m in range(1, 13)])
        self.cmb_month.current(date.today().month - 1)
        self.cmb_month.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        self.cmb_month.pack(side="left", padx=4)

        ttk.Button(top, text="Сформировать график",
                   command=self.generate).pack(side="left", padx=8)
        ttk.Button(top, text="Переформировать с учётом корректировок",
                   command=lambda: self.generate(respect_locked=True)).pack(
            side="left", padx=4)
        ttk.Button(top, text="Очистить месяц",
                   command=self.clear_month).pack(side="left", padx=4)

        self.lbl_status = ttk.Label(self, foreground="#444", anchor="w")
        self.lbl_status.pack(fill="x", pady=2)

        hint = ttk.Label(
            self, wraplength=900, foreground="#555",
            text="Клик по ячейке — выбрать/сменить тип смены; правый клик — снять "
                 "смену; двойной клик — заблокировать/разблокировать ручную "
                 "корректировку (оранжевая рамка = заблокировано).")
        hint.pack(fill="x", pady=(0, 4))

        # таблица в two canvas-совместимом фрейме с прокруткой
        table_wrap = ttk.Frame(self)
        table_wrap.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(table_wrap, highlightthickness=0)
        vsb = ttk.Scrollbar(table_wrap, orient="vertical", command=self.canvas.yview)
        hsb = ttk.Scrollbar(table_wrap, orient="horizontal", command=self.canvas.xview)
        self.inner = ttk.Frame(self.canvas)
        self._inner_id = self.canvas.create_window((0, 0), window=self.inner,
                                                   anchor="nw")
        self.inner.bind("<Configure>",
                        lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        table_wrap.rowconfigure(0, weight=1)
        table_wrap.columnconfigure(0, weight=1)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Button-4>", lambda e: self.canvas.yview_scroll(-1, "units"))
        self.canvas.bind("<Button-5>", lambda e: self.canvas.yview_scroll(1, "units"))

    def _on_wheel(self, event):
        self.canvas.yview_scroll(int(-event.delta / 120), "units")

    # ------------------------------------------------------------------ данные
    def ym(self) -> str:
        return f"{int(self.var_year.get()):04d}-{self.cmb_month.current() + 1:02d}"

    def refresh(self):
        try:
            ym = self.ym()
        except ValueError:
            show_errors(self, ["Некорректный год."])
            return
        for w in self.inner.winfo_children():
            w.destroy()
        self._cells.clear()

        days = month_range(*map(int, ym.split("-")))
        emps = [e for e in self.data.employees if e.active]

        # заголовок
        ttk.Label(self.inner, text="ФИО", font=("", 9, "bold"),
                  relief="solid", width=28, anchor="w").grid(row=0, column=0,
                                                             sticky="nsew")
        for j, d in enumerate(days):
            lbl = tk.Label(self.inner, text=str(d.day), width=4,
                           relief="solid", bd=1, font=("", 8, "bold"),
                           bg=WEEKEND_BG if d.weekday() >= 5 else "#dbe7f5")
            lbl.grid(row=0, column=1 + j, sticky="nsew")
        ttk.Label(self.inner, text="Часы", font=("", 9, "bold"),
                  relief="solid", width=6).grid(row=0, column=len(days) + 1,
                                               sticky="nsew")

        hours_total = 0
        for i, emp in enumerate(emps):
            row = 1 + i
            name_txt = emp.name
            if len(name_txt) > 30:
                name_txt = name_txt[:29] + "…"
            cell = tk.Label(self.inner, text=name_txt, anchor="w",
                            relief="solid", bd=1, width=28)
            cell.grid(row=row, column=0, sticky="nsew")
            eh = 0
            for j, d in enumerate(days):
                code, locked = self.data.get_cell(ym, emp.id, d.day)
                status = emp.status_on(d)
                bg = "#ffffff"
                txt = ""
                if code:
                    txt = code
                    bg = CELL_COLORS.get(code, "#ffffff")
                    eh += {"Д": 12, "В": 12, "Н": 24, "С": 6}.get(code, 0)
                elif status != STATUS_OK:
                    txt = STATUS_MARK.get(status, "")
                    bg = BLOCKED_BG
                elif d.weekday() >= 5:
                    bg = WEEKEND_BG
                lbl = tk.Label(self.inner, text=txt, width=4, relief="solid", bd=1,
                               bg=bg, font=("", 8, "bold" if locked else "normal"))
                if locked and code:
                    lbl.configure(highlightbackground=LOCKED_BORDER,
                                  highlightcolor=LOCKED_BORDER, highlightthickness=2)
                lbl.grid(row=row, column=1 + j, sticky="nsew")
                lbl.bind("<Button-1>",
                         lambda e, emp_=emp, d_=d: self._cycle(emp_, d_))
                lbl.bind("<Button-3>",
                         lambda e, emp_=emp, d_=d: self._clear_cell(emp_, d_))
                lbl.bind("<Double-Button-1>",
                         lambda e, emp_=emp, d_=d: self._toggle_lock(emp_, d_))
                self._cells[(emp.id, d.day)] = lbl
            hours_total += eh
            ttk.Label(self.inner, text=str(eh), relief="solid", width=6)\
                .grid(row=row, column=len(days) + 1, sticky="nsew")

        n_uncovered = self._count_uncovered(ym, days)
        msg = f"Всего часов за месяц: {hours_total}."
        if n_uncovered:
            msg += f"  Дней с неполным покрытием потребности: {n_uncovered}."
        self.lbl_status.config(text=msg or " ")

    def _count_uncovered(self, ym, days) -> int:
        demand = self.data.settings.demand
        bad = 0
        for d in days:
            counts = {p: {"day": 0, "night": 0} for p in demand}
            for e in self.data.employees:
                if not e.active:
                    continue
                code, _ = self.data.get_cell(ym, e.id, d.day)
                if not code or e.profession not in counts:
                    continue
                c = counts[e.profession]
                if code in ("Д", "В", "С"):
                    c["day"] += 1
                elif code == "Н":
                    c["day"] += 1
                    c["night"] += 1
            if any(counts[p]["day"] < demand[p]["day"] or
                   counts[p]["night"] < demand[p]["night"] for p in demand):
                bad += 1
        return bad

    # ------------------------------------------------------------------ действия
    def _cycle(self, emp, d: date):
        """ЛКМ: перевод ячейки к следующему допустимому типу смены."""
        ym = self.ym()
        cur, locked = self.data.get_cell(ym, emp.id, d.day)
        allowed = list(emp.allowed_shift_codes())
        if not allowed:
            show_errors(self, [f"{emp.name}: для него не задано допустимых типов смен."])
            return
        status = emp.status_on(d)
        if status != STATUS_OK:
            from app.models import STATUS_NAMES
            show_errors(self, [f"{emp.name}: {d.strftime('%d.%m')} — "
                               f"«{STATUS_NAMES.get(status)}», смена не ставится."])
            return
        try:
            idx = allowed.index(cur) if cur in allowed else -1
        except ValueError:
            idx = -1
        nxt = allowed[(idx + 1) % len(allowed)]
        warns = check_assignment(self.data, ym, emp, d, nxt)
        if warns:
            cont = self.app.confirm(
                "\n\n".join(warns) + "\n\nВсё равно применить?",
                title="Проверка допустимости")
            if not cont:
                return
        self.data.set_cell(ym, emp.id, d.day, nxt, locked=True)
        self.app.mark_dirty()
        self.refresh()

    def _clear_cell(self, emp, d: date):
        ym = self.ym()
        cur, _locked = self.data.get_cell(ym, emp.id, d.day)
        if not cur:
            return
        self.data.set_cell(ym, emp.id, d.day, None)
        self.app.mark_dirty()
        self.refresh()

    def _toggle_lock(self, emp, d: date):
        ym = self.ym()
        code, locked = self.data.get_cell(ym, emp.id, d.day)
        if not code:
            return
        self.data.set_cell(ym, emp.id, d.day, code, locked=not locked)
        self.app.mark_dirty()
        self.refresh()

    def generate(self, respect_locked: bool = False):
        try:
            ym = self.ym()
        except ValueError:
            show_errors(self, ["Некорректный год."])
            return
        if not any(e.active for e in self.data.employees):
            show_errors(self, ["Нет ни одного активного сотрудника. "
                               "Добавьте сотрудников на вкладке «Сотрудники»."])
            return
        warnings = generate_schedule(self.data, ym, respect_locked=respect_locked)
        self.app.mark_dirty()
        self.refresh()
        if warnings:
            show_warnings(self, warnings,
                          "График сформирован с предупреждениями")
        else:
            self.app.show_info("График сформирован без замечаний.")

    def clear_month(self):
        ym = self.ym()
        if not self.app.confirm(f"Очистить весь график за {ym}? "
                                "Ручные блокировки также будут сняты."):
            return
        self.data.clear_month(ym, only_unlocked=False)
        self.app.mark_dirty()
        self.refresh()
