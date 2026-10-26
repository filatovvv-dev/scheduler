# -*- coding: utf-8 -*-
"""Вкладка «График» — просмотр, формирование, ручная корректировка (пп. 3.1.4–3.1.5)."""
from __future__ import annotations

import tkinter as tk
from datetime import date
from tkinter import ttk

from app.models import (
    LEGACY_SHIFT_HOURS, SHIFT_SLOT_DAY, SHIFT_SLOT_DUTY, STATUS_OK,
    ProjectData, month_name_ru, month_range,
)
from app.calendar_norm import (
    combined_start_end, is_pre_holiday, norm_for_employee,
    norm_summary_label, shift_display_range,
)
from app.scheduler import generate_schedule
from app.gui.common import show_errors, show_warnings
from app.validation import check_assignment

STATUS_MARK = {"vacation": "ОТ", "sick": "Б", "hired": "—", "fired": "ув"}

CELL_COLORS = {
    "Д": "#cfe6ff",   # дневная (legacy)
    "В": "#ffe9c9",   # вечерняя (legacy)
    "Н": "#d8f0cf",   # суточное дежурство (legacy)
    "С": "#ece0fa",   # сокращённая (legacy)
    # v0.2 — шаблоны
    "Д1": "#cfe6ff", "Д0.75": "#cfe6ff", "Д0.5": "#cfe6ff",
    "С0.5": "#ece0fa", "С0.25": "#ece0fa",
    "ПД": "#ffe9c9", "ПН": "#ffd6cc", "С24": "#d8f0cf", "В16": "#ffdfba",
}
DAY_COLOR, DUTY_COLOR, COMBINED_COLOR = "#cfe6ff", "#d8f0cf", "#ece0fa"
ALT_ROW_BG = "#f4f7fb"
LOCKED_BORDER = "#e07b39"
WEEKEND_BG = "#fff2dc"
BLOCKED_BG = "#f2f2f2"


class ScheduleTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=8)
        self.app = app
        self.data: ProjectData = app.data
        self._cells: dict[tuple[int, int], tk.Label] = {}
        self._pending_after: dict[str, str] = {}  # виджет -> id отложенного клика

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
        rows = self.data.schedule_rows(ym)

        # заголовок
        ttk.Label(self.inner, text="ФИО", font=("", 9, "bold"),
                  relief="solid", width=28, anchor="w").grid(row=0, column=0,
                                                             sticky="nsew")
        for j, d in enumerate(days):
            txt = str(d.day) + ("*" if not self._is_legacy_project()
                                and is_pre_holiday(self.data, d) else "")
            lbl = tk.Label(self.inner, text=txt, width=4,
                           relief="solid", bd=1, font=("", 8, "bold"),
                           bg=WEEKEND_BG if d.weekday() >= 5 else "#dbe7f5")
            lbl.grid(row=0, column=1 + j, sticky="nsew")
        ttk.Label(self.inner, text="Часы/норма", font=("", 9, "bold"),
                  relief="solid", width=11).grid(row=0, column=len(days) + 1,
                                                 sticky="nsew")

        grand_hours = 0.0
        for i, r in enumerate(rows):
            row = 1 + i
            emp, slot, label = r["emp"], r["slot"], r["label"]
            name_txt = label
            if len(name_txt) > 30:
                name_txt = name_txt[:29] + "…"
            base_bg = ALT_ROW_BG if (i % 2 == 1) else "#ffffff"
            cell = tk.Label(self.inner, text=name_txt, anchor="w",
                            relief="solid", bd=1, width=28, bg=base_bg)
            cell.grid(row=row, column=0, sticky="nsew")
            eh = 0.0
            for j, d in enumerate(days):
                code, locked = self.data.get_cell(ym, emp.id, d.day, slot=slot)
                status = emp.status_on(d)
                bg = base_bg
                txt = ""
                tip = ""
                if code:
                    txt = code
                    tpl = self.data.shift_by_code(code)
                    if tpl is not None:
                        bg = {"day": DAY_COLOR, "combined": COMBINED_COLOR,
                              "duty": DUTY_COLOR}.get(tpl.purpose, "#ffffff")
                        eh += emp.shift_hours(self.data, code, d)
                        if is_pre_holiday(self.data, d) \
                                and tpl.shortenable:
                            st, en = None, None
                            if slot == "sec":
                                # парная смена: начало = конец основной смены
                                main_c, _lk = self.data.get_cell(
                                    ym, emp.id, d.day, slot="main")
                                pair = (combined_start_end(
                                    self.data, main_c, code, d)
                                    if main_c else None)
                                if pair:
                                    st, en = pair
                            if st is None:
                                st, en = shift_display_range(self.data, tpl, d)
                            tip = f"{code}: {st}–{en} (предпраздничное сокращение)"
                            txt = code[:3] + "*"
                    else:
                        bg = CELL_COLORS.get(code, "#ffffff")
                        eh += LEGACY_SHIFT_HOURS.get(code, 0)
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
                if tip:
                    lbl.bind("<Enter>", lambda e, t=tip, w=lbl: self._tip(w, t))
                    lbl.bind("<Leave>", lambda e: self._hide_tip())
                lbl.grid(row=row, column=1 + j, sticky="nsew")
                lbl.bind("<Button-1>",
                         lambda e, w=lbl, emp_=emp, d_=d, slot_=slot:
                         self._on_single(w, emp_, d_, slot_))
                lbl.bind("<Button-3>",
                         lambda e, emp_=emp, d_=d, slot_=slot:
                         self._clear_cell(emp_, d_, slot_))
                lbl.bind("<Double-Button-1>",
                         lambda e, w=lbl, emp_=emp, d_=d, slot_=slot:
                         self._on_double(w, emp_, d_, slot_))
                self._cells[(emp.id, d.day, slot)] = lbl
            grand_hours += eh
            norm = norm_for_employee(self.data, emp, ym) if slot == "main" else 0
            if slot == "sec":
                htxt = ""
            else:
                htxt = f"{eh:g}/{norm:g}" if norm else f"{eh:g}"
            ttk.Label(self.inner, text=htxt, relief="solid", width=11)\
                .grid(row=row, column=len(days) + 1, sticky="nsew")

        n_uncovered = self._count_uncovered(ym, days)
        msg = f"Всего часов за месяц: {grand_hours:g}. {norm_summary_label(self.data, ym)}"
        if n_uncovered:
            msg += f"  Дней с неполным покрытием потребности: {n_uncovered}."
        self.lbl_status.config(text=msg or " ")

    def _is_legacy_project(self) -> bool:
        """True, если ни у одного сотрудника нет ссылки на справочник."""
        return all(e.position_id is None for e in self.data.employees)

    # ------------------------------------------------------------------ тултип
    _tipwin = None

    def _tip(self, widget, text):
        self._hide_tip()
        x = widget.winfo_rootx() + 20
        y = widget.winfo_rooty() + 16
        w = tk.Toplevel(widget)
        w.wm_overrideredirect(True)
        w.wm_geometry(f"+{x}+{y}")
        tk.Label(w, text=text, background="#ffffe0", relief="solid", bd=1,
                 font=("", 8)).pack()
        ScheduleTab._tipwin = w

    def _hide_tip(self):
        if ScheduleTab._tipwin is not None:
            try:
                ScheduleTab._tipwin.destroy()
            except tk.TclError:
                pass
            ScheduleTab._tipwin = None

    def _count_uncovered(self, ym, days) -> int:
        demand = self.data.settings.demand
        bad = 0
        legacy = self._is_legacy_project()
        for d in days:
            counts = {p: {"day": 0, "night": 0} for p in demand}
            for e in self.data.employees:
                if not e.active or e.profession not in counts:
                    continue
                c = counts[e.profession]
                code, _ = self.data.get_cell(ym, e.id, d.day, slot="main")
                if code:
                    if legacy:
                        if code in ("Д", "В", "С"):
                            c["day"] += 1
                        elif code == "Н":
                            c["day"] += 1
                            c["night"] += 1
                    else:
                        tpl = self.data.shift_by_code(code)
                        if tpl is not None:
                            if tpl.purpose in (SHIFT_SLOT_DAY, SHIFT_SLOT_DUTY):
                                c["day"] += 1
                            if tpl.covers_night:
                                c["night"] += 1
                sec, _ = self.data.get_cell(ym, e.id, d.day, slot="sec")
                if sec and not legacy:
                    tpl = self.data.shift_by_code(sec)
                    if tpl is not None and tpl.purpose == SHIFT_SLOT_DAY:
                        pass  # совмещение не увеличивает штатное покрытие
            if any(counts[p]["day"] < int(demand[p].get("day", 0)) or
                   counts[p]["night"] < int(demand[p].get("night", 0))
                   for p in demand):
                bad += 1
        return bad

    # ------------------------------------------------------------------ действия
    def _allowed_codes(self, emp, slot: str) -> list[str]:
        """Циклируемые коды для ячейки (emp, slot)."""
        if self._is_legacy_project():
            return list(emp.allowed_shift_codes(self.data))
        return [t.code for t in self.data.templates_for_slot(slot, emp)]

    def _cancel_pending(self, wid: str) -> None:
        aid = self._pending_after.pop(wid, None)
        if aid:
            try:
                self.after_cancel(aid)
            except Exception:
                pass

    def _on_single(self, widget, emp, d: date, slot: str) -> None:
        """Одиночный клик с задержкой: двойной клик отменяет его."""
        wid = str(widget)
        self._cancel_pending(wid)
        self._pending_after[wid] = self.after(
            250, lambda: self._do_cycle(wid, emp, d, slot))

    def _do_cycle(self, wid: str, emp, d: date, slot: str) -> None:
        self._pending_after.pop(wid, None)
        self._cycle(emp, d, slot)

    def _on_double(self, widget, emp, d: date, slot: str) -> None:
        self._cancel_pending(str(widget))
        self._toggle_lock(emp, d, slot)

    def _cycle(self, emp, d: date, slot: str = "main"):
        """ЛКМ: перевод ячейки к следующему допустимому типу смены."""
        ym = self.ym()
        cur, locked = self.data.get_cell(ym, emp.id, d.day, slot=slot)
        allowed = self._allowed_codes(emp, slot)
        if not allowed:
            show_errors(self, [f"{emp.name}: для этой ячейки нет допустимых "
                               "типов смен (проверьте должность, ставку и право "
                               "на дежурства)."])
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
        warns = check_assignment(self.data, ym, emp, d, nxt, slot=slot)
        if warns:
            cont = self.app.confirm(
                "\n\n".join(warns) + "\n\nВсё равно применить?",
                title="Проверка допустимости")
            if not cont:
                return
        self.data.set_cell(ym, emp.id, d.day, nxt, locked=True, slot=slot)
        self.app.mark_dirty()
        # п. 4.4: парные смены внутреннего совместительства пересогласуются
        # автоматически (заблокированные вручную ячейки 'sec' не трогаются)
        if slot == "main":
            from app.scheduler import apply_secondary_pairs
            apply_secondary_pairs(self.data, ym)
        self.refresh()

    def _clear_cell(self, emp, d: date, slot: str = "main"):
        ym = self.ym()
        cur, _locked = self.data.get_cell(ym, emp.id, d.day, slot=slot)
        if not cur:
            return
        self.data.set_cell(ym, emp.id, d.day, None, slot=slot)
        self.app.mark_dirty()
        if slot == "main":
            from app.scheduler import apply_secondary_pairs
            apply_secondary_pairs(self.data, ym)
        self.refresh()

    def _toggle_lock(self, emp, d: date, slot: str = "main"):
        ym = self.ym()
        code, locked = self.data.get_cell(ym, emp.id, d.day, slot=slot)
        if not code:
            return
        self.data.set_cell(ym, emp.id, d.day, code, locked=not locked, slot=slot)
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
