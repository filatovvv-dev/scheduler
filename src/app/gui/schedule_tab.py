# -*- coding: utf-8 -*-
"""Вкладка «График» — просмотр, формирование, ручная корректировка (ТЗ v0.3)."""
from __future__ import annotations

import tkinter as tk
from datetime import date
from tkinter import ttk

from app.models import (
    SHIFT_SLOT_DAY, SHIFT_SLOT_DUTY, STATUS_NAMES, STATUS_OK,
    ExtraRow, ProjectData, month_name_ru, month_range,
    display_group_name, shift_covers_day,
)
from app.calendar_norm import (
    combined_start_end, is_pre_holiday, norm_for_employee,
    norm_summary_label, shift_display_range,
)
from app.scheduler import (
    acting_senior_warnings, acting_warnings, apply_secondary_pairs,
    generate_schedule, head_absent_days, senior_nurse_absent_days,
)
from app.gui.common import center_window, show_errors, show_warnings
from app.validation import check_assignment

STATUS_MARK = {"vacation": "О", "sick": "бл", "trip": "К",
               "noshow": "X", "hired": "—", "fired": "ув"}

DAY_COLOR, DUTY_COLOR, COMBINED_COLOR = "#cfe6ff", "#d8f0cf", "#ece0fa"
ALT_ROW_BG = "#f4f7fb"
LOCKED_BORDER = "#e07b39"
WEEKEND_BG = "#fff2dc"
BLOCKED_BG = "#f2f2f2"
GROUP_BG = "#e6ecf5"


def _is_nonwork(data, d) -> bool:
    from app.calendar_norm import get_calendar
    cal = get_calendar(data, d.year)
    if cal and (d in cal.holidays or d in cal.transferred_days_off):
        return True
    return d.weekday() >= 5


class ScheduleTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=8)
        self.app = app
        self.data: ProjectData = app.data
        self._cells: dict[tuple, tk.Label] = {}
        self._pending_after: dict[str, str] = {}
        self._row_keys: list[dict] = []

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
            self, wraplength=1100, foreground="#555",
            text="Клик — сменить тип смены; правый клик — снять; двойной клик — "
                 "блокировка (оранжевая рамка). Парные смены внутреннего "
                 "совместительства показываются двумя строками в ячейке.")
        hint.pack(fill="x", pady=(0, 4))

        table_wrap = ttk.Frame(self)
        table_wrap.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(table_wrap, highlightthickness=0)
        vsb = ttk.Scrollbar(table_wrap, orient="vertical", command=self.canvas.yview)
        hsb = ttk.Scrollbar(table_wrap, orient="horizontal", command=self.canvas.xview)
        self.inner = ttk.Frame(self.canvas)
        self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>",
                        lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        table_wrap.rowconfigure(0, weight=1)
        table_wrap.columnconfigure(0, weight=1)
        self.canvas.bind("<MouseWheel>", self._on_wheel)

    def _on_wheel(self, event):
        self.canvas.yview_scroll(int(-event.delta / 120), "units")

    def ym(self) -> str:
        return f"{int(self.var_year.get()):04d}-{self.cmb_month.current() + 1:02d}"

    def refresh(self):
        try:
            ym = self.ym()
        except ValueError:
            show_errors(self, ["Некорректный год."])
            return
        days = month_range(*map(int, ym.split("-")))
        rows = self.data.schedule_rows(ym)
        self._row_keys = rows

        sig = (ym,
               tuple((r["key"], r["label"], r.get("cat", 2),
                      r.get("group") or "") for r in rows))
        if sig != getattr(self, "_structure_sig", None) or not self._cells:
            self._build_grid(days, rows)
            self._structure_sig = sig
        self._update_grid(ym, days, rows)

        n_uncovered = self._count_uncovered(ym, days)
        msg = (f"Всего часов за месяц: {self._grand_hours:g}. "
               f"{norm_summary_label(self.data, ym)}")
        if n_uncovered:
            msg += f"  Дней с неполным покрытием потребности: {n_uncovered}."
        self.lbl_status.config(text=msg or " ")

    def _build_grid(self, days, rows):
        for w in self.inner.winfo_children():
            w.destroy()
        self._cells.clear()
        self._total_labels = {}
        self._day_headers = []

        ttk.Label(self.inner, text="Фамилия, И.О., должность",
                  font=("", 9, "bold"), relief="solid", width=34,
                  anchor="w").grid(row=0, column=0, sticky="nsew")
        for j, d in enumerate(days):
            txt = str(d.day) + ("*" if is_pre_holiday(self.data, d) else "")
            bg = WEEKEND_BG if _is_nonwork(self.data, d) else "#dbe7f5"
            hdr = tk.Label(self.inner, text=txt, width=6, relief="solid", bd=1,
                           font=("", 8, "bold"), bg=bg)
            hdr.grid(row=0, column=1 + j, sticky="nsew")
        ttk.Label(self.inner, text="Часы/норма", font=("", 9, "bold"),
                  relief="solid", width=12).grid(
            row=0, column=len(days) + 1, sticky="nsew")

        prev_group = None
        prev_cat = None
        row_i = 1
        for ri, r in enumerate(rows):
            cat = r.get("cat", 2)
            if prev_cat is not None and cat != prev_cat:
                tk.Frame(self.inner, height=8, bg="#dfe6f2").grid(
                    row=row_i, column=0, columnspan=len(days) + 2, sticky="ew")
                row_i += 1
                prev_group = None
            prev_cat = cat
            grp = r.get("group") or ""
            if cat == 0 and grp and grp != prev_group:
                ttk.Label(self.inner, text=display_group_name(grp),
                          font=("", 9, "bold"), relief="solid", anchor="w",
                          background=GROUP_BG).grid(
                    row=row_i, column=0, columnspan=len(days) + 2, sticky="nsew")
                row_i += 1
                prev_group = grp

            emp = r["emp"]
            extra = r.get("extra_row")
            label = r["label"]
            base_bg = ALT_ROW_BG if (ri % 2 == 1) else "#ffffff"
            short = label if len(label) <= 36 else label[:35] + "…"
            tk.Label(self.inner, text=short, anchor="w", relief="solid",
                     bd=1, width=34, bg=base_bg).grid(
                row=row_i, column=0, sticky="nsew")

            if extra is not None:
                slot = f"extra:{extra.id}"
            elif r.get("slot") == "sec":
                slot = "sec"
            else:
                slot = "main"

            for j, d in enumerate(days):
                lbl = tk.Label(self.inner, width=6, relief="solid", bd=1,
                               bg=base_bg, font=("", 7, "normal"))
                lbl.grid(row=row_i, column=1 + j, sticky="nsew")
                lbl.bind("<Button-1>",
                         lambda e, w=lbl, emp_=emp, d_=d, s_=slot:
                         self._on_single(w, emp_, d_, s_))
                lbl.bind("<Button-3>",
                         lambda e, emp_=emp, d_=d, s_=slot:
                         self._clear_cell(emp_, d_, s_))
                lbl.bind("<Double-Button-1>",
                         lambda e, w=lbl, emp_=emp, d_=d, s_=slot:
                         self._on_double(w, emp_, d_, s_))
                lbl.bind("<Enter>", lambda e, w=lbl: self._show_tip(w))
                lbl.bind("<Leave>", lambda e: self._hide_tip())
                self._cells[(emp.id, d.day, slot)] = lbl

            tot = ttk.Label(self.inner, text="", relief="solid", width=12)
            tot.grid(row=row_i, column=len(days) + 1, sticky="nsew")
            self._total_labels[r["key"]] = tot
            row_i += 1

        self.inner.bind("<MouseWheel>", self._on_wheel)
        for _w in self.inner.winfo_children():
            try:
                _w.bind("<MouseWheel>", self._on_wheel)
            except Exception:
                pass

    def _update_grid(self, ym, days, rows):
        self._grand_hours = 0.0
        for ri, r in enumerate(rows):
            emp = r["emp"]
            kind = r.get("kind", "main")
            extra = r.get("extra_row")
            if extra is not None:
                slot = f"extra:{extra.id}"
            elif r.get("slot") == "sec":
                slot = "sec"
            else:
                slot = "main"
            base_bg = ALT_ROW_BG if (ri % 2 == 1) else "#ffffff"
            eh = 0.0
            for j, d in enumerate(days):
                lbl = self._cells.get((emp.id, d.day, slot))
                if lbl is None:
                    continue
                code, locked = self.data.get_cell(ym, emp.id, d.day, slot=slot)
                status = emp.status_on(d)
                bg = base_bg
                txt = ""
                tip = ""
                if code:
                    main_tpl = self.data.shift_by_code(code)
                    txt = code
                    eh += emp.shift_hours(self.data, code, d)
                    if main_tpl is not None:
                        bg = {"day": DAY_COLOR, "combined": COMBINED_COLOR,
                              "duty": DUTY_COLOR}.get(main_tpl.purpose, "#ffffff")
                    else:
                        bg = "#f8d7da"
                        tip = f"{code}: шаблон не найден"
                elif status != STATUS_OK:
                    txt = STATUS_MARK.get(status, "")
                    bg = BLOCKED_BG
                    tip = STATUS_NAMES.get(status, "")
                elif _is_nonwork(self.data, d):
                    bg = WEEKEND_BG

                lbl.config(text=txt, bg=bg,
                           font=("", 7, "bold" if locked else "normal"))
                if locked and code:
                    lbl.configure(highlightbackground=LOCKED_BORDER,
                                  highlightthickness=2)
                else:
                    lbl.configure(highlightthickness=0)
                lbl._tip_text = tip

            if extra is None and kind == "main":
                self._grand_hours += eh
            tl = self._total_labels.get(r["key"])
            if tl is not None:
                if extra is not None:
                    tl.config(text="")
                elif kind == "part_time":
                    tl.config(text=f"{eh:g}" if eh else "")
                else:
                    norm = norm_for_employee(self.data, emp, ym)
                    tl.config(text=f"{eh:g}/{norm:g}" if norm else f"{eh:g}")

    def _show_tip(self, widget):
        tip = getattr(widget, "_tip_text", "")
        if tip:
            self._tip(widget, tip)

    def _pair_tip(self, emp, d: date, main_code: str, sec_code: str) -> str:
        main_tpl = self.data.shift_by_code(main_code)
        sec_tpl = self.data.shift_by_code(sec_code)
        parts = []
        if main_tpl:
            st, en = shift_display_range(self.data, main_tpl, d)
            parts.append(f"{main_code}: {st}–{en}")
        pair = combined_start_end(self.data, main_code, sec_code, d)
        if pair:
            parts.append(f"{sec_code}: {pair[0]}–{pair[1]}")
        elif sec_tpl:
            st, en = shift_display_range(self.data, sec_tpl, d)
            parts.append(f"{sec_code}: {st}–{en}")
        return " / ".join(parts)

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
        from app.scheduler import demand_by_position
        from app.calendar_norm import working_days_of_month
        work_days = set(working_days_of_month(self.data, ym))
        dm = demand_by_position(self.data, ym)
        if not dm:
            return 0
        pools: dict[int, list] = {}
        for e in self.data.employees:
            if not e.active:
                continue
            pid = e.effective_position_id(self.data, ym)
            if pid in dm:
                pools.setdefault(pid, []).append(e)
        bad = 0
        for d in days:
            counts = {pid: {"day": 0, "night": 0} for pid in dm}
            for e in self.data.employees:
                if not e.active:
                    continue
                pid = e.effective_position_id(self.data, ym)
                if pid not in counts:
                    continue
                c = counts[pid]
                code, _ = self.data.get_cell(ym, e.id, d.day, slot="main")
                if code:
                    tpl = self.data.shift_by_code(code)
                    if tpl is not None:
                        if shift_covers_day(tpl):
                            c["day"] += 1
                        if tpl.covers_night:
                            c["night"] += 1
            unmet = False
            for pid in dm:
                pool = pools.get(pid, [])
                available = sum(
                    1 for e in pool
                    if e.can_work_on(d)
                    and e.status_on(d) == STATUS_OK
                    and e.is_working_day_for(self.data, d))
                if available == 0:
                    continue
                if ((d in work_days
                     and counts[pid]["day"] < int(dm[pid].get("day", 0))) or
                        counts[pid]["night"] < int(dm[pid].get("night", 0))):
                    unmet = True
                    break
            if unmet:
                bad += 1
        return bad

    def _allowed_codes(self, emp, slot: str) -> list[str]:
        return [t.code for t in self.data.templates_for_slot(slot, emp, self.ym())]

    def _cancel_pending(self, wid: str) -> None:
        aid = self._pending_after.pop(wid, None)
        if aid:
            try:
                self.after_cancel(aid)
            except Exception:
                pass

    def _on_single(self, widget, emp, d: date, slot: str) -> None:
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
        ym = self.ym()
        cur, _locked = self.data.get_cell(ym, emp.id, d.day, slot=slot)
        allowed = self._allowed_codes(emp, slot)
        if not allowed:
            show_errors(self, [f"{emp.name}: нет допустимых типов смен."])
            return
        if slot == "main":
            status = emp.status_on(d)
            if status != STATUS_OK:
                show_errors(self, [f"{emp.name}: {d:%d.%m} — "
                                   f"«{STATUS_NAMES.get(status)}», смена не ставится."])
                return
        idx = allowed.index(cur) if cur in allowed else -1
        nxt = allowed[(idx + 1) % len(allowed)]
        if slot == "main":
            warns = check_assignment(self.data, ym, emp, d, nxt, slot=slot)
            if warns:
                if not self.app.confirm("\n\n".join(warns) + "\n\nВсё равно применить?"):
                    return
        self.data.set_cell(ym, emp.id, d.day, nxt, locked=True, slot=slot)
        self.app.mark_dirty()
        if slot == "main":
            apply_secondary_pairs(self.data, ym, emp_id=emp.id)
        self.refresh()

    def _clear_cell(self, emp, d: date, slot: str = "main"):
        ym = self.ym()
        cur, _locked = self.data.get_cell(ym, emp.id, d.day, slot=slot)
        if not cur:
            return
        self.data.set_cell(ym, emp.id, d.day, None, slot=slot)
        self.app.mark_dirty()
        if slot == "main":
            apply_secondary_pairs(self.data, ym, emp_id=emp.id)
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
            show_errors(self, ["Нет активных сотрудников."])
            return

        # 1) Назначить и.о. ДО генерации, чтобы lead_of сработал
        if acting_warnings(self.data, ym):
            self._ask_assign_acting(ym)
        if acting_senior_warnings(self.data, ym):
            self._ask_assign_acting_senior(ym)

        # 2) Сформировать график (уже с учётом назначенных и.о.)
        warnings = generate_schedule(self.data, ym, respect_locked=respect_locked)
        self.app.mark_dirty()
        self.refresh()

        # 3) Предупреждения по и.о. (если пользователь отказался назначать)
        warnings.extend(acting_warnings(self.data, ym))
        warnings.extend(acting_senior_warnings(self.data, ym))

        if warnings:
            show_warnings(self, warnings, "График сформирован с предупреждениями")
        else:
            self.app.show_info("График сформирован без замечаний.")

    def _ask_assign_acting(self, ym: str) -> bool:
        acting_pos = None
        for p in self.data.settings.positions:
            if "и.о." in p.name.lower() and "заведующ" in p.name.lower():
                acting_pos = p
                break
        if acting_pos is None:
            show_errors(self, ["В справочнике должностей нет "
                               "«и.о. заведующего отделением»."])
            return False
        candidates = []
        for e in self.data.employees:
            if not e.active:
                continue
            pos = self.data.position_by_id(e.position_id)
            if pos and pos.profession == "врач" and "нейрохирург" in pos.name.lower():
                candidates.append(e)
        if not candidates:
            show_errors(self, ["Нет ни одного активного врача-нейрохирурга "
                               "для назначения и.о."])
            return False
        dlg = ActingChoiceDialog(self.winfo_toplevel(), candidates)
        if dlg.result is None:
            return False
        chosen = dlg.result
        chosen.acting_position_id = acting_pos.id
        chosen.acting_month = ym
        return True

    def _ask_assign_acting_senior(self, ym: str) -> bool:
        acting_pos = None
        for p in self.data.settings.positions:
            if "и.о." in p.name.lower() and "старшей медсестр" in p.name.lower():
                acting_pos = p
                break
        if acting_pos is None:
            show_errors(self, ["В справочнике должностей нет "
                               "«и.о. старшей медсестры»."])
            return False
        candidates = [e for e in self.data.employees
                      if e.active and e.profession == "медсестра/медбрат"]
        if not candidates:
            show_errors(self, ["Нет активных медсестёр."])
            return False
        dlg = ActingChoiceDialog(self.winfo_toplevel(), candidates,
                                 "Назначить и.о. старшей медсестры")
        if dlg.result is None:
            return False
        chosen = dlg.result
        chosen.acting_position_id = acting_pos.id
        chosen.acting_month = ym
        return True

    def clear_month(self):
        ym = self.ym()
        if not self.app.confirm(f"Очистить весь график за {ym}?"):
            return
        self.data.clear_month(ym, only_unlocked=False)
        for _e in self.data.employees:
            if _e.acting_month == ym:
                _e.acting_position_id = None
                _e.acting_month = None
        self.app.mark_dirty()
        self.refresh()


class ActingChoiceDialog:
    def __init__(self, parent, candidates,
                 title="Назначить и.о. заведующего"):
        self.result = None
        dlg = tk.Toplevel(parent)
        dlg.title(title)
        dlg.transient(parent)
        dlg.grab_set()
        center_window(dlg, parent)
        if "старшей" in title:
            prompt = "Старшая медсестра отсутствует. Кого назначить и.о.?"
        else:
            prompt = "Заведующий отсутствует. Кого назначить и.о.?"
        ttk.Label(dlg, text=prompt, padding=8).pack(anchor="w")
        self.lst = tk.Listbox(dlg, height=min(12, len(candidates) + 1),
                              width=50)
        for e in candidates:
            self.lst.insert("end", e.name)
        self.lst.pack(fill="both", expand=True, padx=8, pady=4)
        if candidates:
            self.lst.selection_set(0)
        bar = ttk.Frame(dlg)
        bar.pack(fill="x", padx=8, pady=8)

        def do_ok():
            sel = self.lst.curselection()
            if not sel:
                show_errors(dlg, ["Выберите сотрудника."])
                return
            self.result = candidates[sel[0]]
            dlg.destroy()

        ttk.Button(bar, text="Назначить", command=do_ok).pack(side="right", padx=4)
        ttk.Button(bar, text="Пропустить", command=dlg.destroy).pack(side="right")
        dlg.wait_window()