# -*- coding: utf-8 -*-
"""Общие виджеты и утилиты интерфейса."""
from __future__ import annotations

import tkinter as tk
from datetime import date, datetime
from tkinter import messagebox, ttk

from app.models import RATE_CHOICES


def parse_date_ru(s: str) -> date | None:
    """Разобрать дату из строки 'ДД.ММ.ГГГГ' (допускается ДД.ММ.ГГ или ISO)."""
    s = (s or "").strip()
    if not s:
        return None
    for fmt in ("%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Некорректная дата «{s}». Используйте формат ДД.ММ.ГГГГ.")


def fmt_date(d: date | None) -> str:
    return d.strftime("%d.%m.%Y") if d else ""


def ask_date(parent, title, prompt, initial=""):
    """Простой диалог ввода даты. Возвращает date или None (отмена)."""
    dlg = tk.Toplevel(parent)
    dlg.title(title)
    dlg.transient(parent)
    dlg.grab_set()
    dlg.resizable(False, False)
    frm = ttk.Frame(dlg, padding=12)
    frm.pack(fill="both", expand=True)
    ttk.Label(frm, text=prompt).pack(anchor="w")
    var = tk.StringVar(value=initial)
    entry = ttk.Entry(frm, textvariable=var, width=16)
    entry.pack(fill="x", pady=6)
    entry.focus_set()
    result: dict = {}

    def ok(event=None):
        try:
            d = parse_date_ru(var.get())
            if d is None:
                raise ValueError("Дата не может быть пустой.")
            result["d"] = d
            dlg.destroy()
        except ValueError as exc:
            messagebox.showerror("Ошибка ввода", str(exc), parent=dlg)

    btns = ttk.Frame(frm)
    btns.pack(fill="x", pady=(4, 0))
    ttk.Button(btns, text="ОК", command=ok).pack(side="right", padx=4)
    ttk.Button(btns, text="Отмена", command=dlg.destroy).pack(side="right")
    entry.bind("<Return>", ok)
    dlg.wait_window()
    return result.get("d")


class RateCombo(ttk.Combobox):
    def __init__(self, master, rate: float = 1.0, **kw):
        super().__init__(master, values=[f"{r:g}" for r in RATE_CHOICES],
                         state="readonly", width=7, **kw)
        self.set(f"{rate:g}")

    def get_rate(self) -> float:
        return float(self.get().replace(",", "."))


def show_errors(parent, errors: list[str], title="Ошибка"):
    if errors:
        messagebox.showerror(title, "\n\n".join(errors), parent=parent)


def show_warnings(parent, warnings: list[str], title="Предупреждение"):
    if warnings:
        messagebox.showwarning(
            title, "\n".join(warnings[:30]) +
            ("\n…" if len(warnings) > 30 else ""), parent=parent)
