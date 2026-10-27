# -*- coding: utf-8 -*-
"""Главное окно Программы: вкладки, меню, «О программе», импорт/экспорт данных."""
from __future__ import annotations

import shutil
import sys
import tkinter as tk
from datetime import date
from tkinter import filedialog, messagebox, ttk

from app.models import (
    APP_COPYRIGHT, APP_TITLE, APP_VERSION, ProjectData, Storage,
    default_data_path,
)
from app.gui.employees_tab import EmployeesTab
from app.gui.monthly_tab import MonthlyTab
from app.gui.schedule_tab import ScheduleTab
from app.gui.settings_tab import SettingsTab
from app.gui.export_tab import ExportTab
from app.gui.setup_wizard import SetupWizard


class MainWindow(tk.Tk):
    def __init__(self, data_path: str | None = None):
        super().__init__()
        self.title(f"{APP_TITLE} — v{APP_VERSION}")
        self.geometry("1200x760")
        self.minsize(1000, 640)

        self.storage = Storage(data_path or default_data_path())
        try:
            self.data = self.storage.load()
        except RuntimeError as exc:
            if not messagebox.askretrycancel(
                    "Ошибка загрузки данных",
                    f"{exc}\n\nПовторить попытку? (Отмена — начать с пустых данных)"):
                self.data = ProjectData()
        self._dirty = False

        # отчёт о миграции v1→v2 (если файл данных был в старой схеме)
        if getattr(self.storage, "migration_notes", None):
            messagebox.showinfo(
                "Обновление данных",
                "\n\n".join(self.storage.migration_notes), parent=self)

        self._build_menu()
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=6, pady=6)
        self.tab_employees = EmployeesTab(nb, self)
        self.tab_monthly = MonthlyTab(nb, self)
        self.tab_settings = SettingsTab(nb, self)
        self.tab_schedule = ScheduleTab(nb, self)
        self.tab_export = ExportTab(nb, self)
        nb.add(self.tab_employees, text="  Сотрудники  ")
        nb.add(self.tab_monthly, text="  Ежемесячные настройки  ")
        nb.add(self.tab_settings, text="  Настройки графика  ")
        nb.add(self.tab_schedule, text="  График  ")
        nb.add(self.tab_export, text="  Экспорт  ")
        self.notebook = nb
        nb.bind("<<NotebookTabChanged>>", lambda e: self.refresh_all())

        self.status = ttk.Label(self, relief="sunken", anchor="w",
                                foreground="#555")
        self.status.pack(fill="x", side="bottom")
        self._set_status()

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        # мастер первоначальной настройки при первом запуске (ТЗ v0.2, п. 6.1)
        if self._is_first_run():
            self.after(300, lambda: self.run_setup_wizard(first_run=True))
        # периодическое автосохранение — защита от потери данных
        self.after(60_000, self._autosave_tick)
        self.refresh_all()

    # ------------------------------------------------------------------ menu
    def _build_menu(self):
        menubar = tk.Menu(self)
        m_file = tk.Menu(menubar, tearoff=0)
        m_file.add_command(label="Сохранить", accelerator="Ctrl+S",
                           command=self.save_now)
        m_file.add_separator()
        m_file.add_command(label="Резервная копия…",
                           command=self.backup_to)
        m_file.add_command(label="Восстановить из копии…",
                           command=self.restore_from)
        m_file.add_separator()
        m_file.add_command(label="Мастер настройки…",
                           command=self.run_setup_wizard)
        m_file.add_separator()
        m_file.add_command(label="Выход", command=self.on_close)
        menubar.add_cascade(label="Файл", menu=m_file)

        m_help = tk.Menu(menubar, tearoff=0)
        m_help.add_command(label="Краткая инструкция",
                           command=self.show_manual)
        m_help.add_command(label="О программе", command=self.show_about)
        menubar.add_cascade(label="Справка", menu=m_help)
        self.config(menu=menubar)
        self.bind_all("<Control-s>", lambda e: self.save_now())

    # ------------------------------------------------------------- helpers API
    def mark_dirty(self):
        self._dirty = True
        self._set_status()

    def confirm(self, text: str, title: str = "Подтверждение") -> bool:
        return messagebox.askyesno(title, text, parent=self)

    def show_info(self, text: str, title: str = "Готово"):
        messagebox.showinfo(title, text, parent=self)

    def refresh_all(self):
        self.tab_employees.refresh()
        self.tab_monthly.refresh_employees()
        self.tab_settings.refresh()
        self.tab_schedule.refresh()
        self.tab_export.refresh()
        self._set_status()

    def _set_status(self):
        dep = self.data.settings.department_name
        n_emp = sum(1 for e in self.data.employees if e.active)
        state = "есть несохранённые изменения" if self._dirty else "сохранено"
        self.status.config(
            text=f"Отделение: {dep} · Сотрудников активно: {n_emp} · "
                 f"{state} · Файл: {self.storage.path}")

    # ---------------------------------------------------------------- actions
    def _is_first_run(self) -> bool:
        """Пустая больница и нет сотрудников — программа запускается впервые."""
        return (not (self.data.settings.hospital_name or "").strip()
                and not self.data.employees)

    def run_setup_wizard(self, first_run: bool = False):
        wiz = SetupWizard(self, self.data, reconfigure=not first_run)
        self.wait_window(wiz)
        if wiz.applied:
            self.mark_dirty()
            self.save_now(silent=True)
            self.refresh_all()

    # ---------------------------------------------------------------- actions
    def save_now(self, silent: bool = False) -> bool:
        try:
            self.storage.save(self.data)
            self._dirty = False
            self._set_status()
            if not silent:
                self._set_status()
            return True
        except (OSError, TypeError, ValueError) as exc:
            messagebox.showerror("Ошибка сохранения",
                                 f"Не удалось сохранить данные: {exc}", parent=self)
            return False

    def _autosave_tick(self):
        if self._dirty:
            self.save_now(silent=True)
        self.after(60_000, self._autosave_tick)

    def backup_to(self):
        path = filedialog.asksaveasfilename(
            parent=self, title="Резервная копия данных",
            defaultextension=".json", initialfile="shift_backup.json",
            filetypes=[("JSON", "*.json")])
        if not path:
            return
        try:
            self.storage.save(self.data)
            shutil.copyfile(self.storage.path, path)
            self.show_info(f"Резервная копия создана:\n{path}")
        except OSError as exc:
            messagebox.showerror("Ошибка", f"Не удалось создать копию: {exc}",
                                 parent=self)

    def restore_from(self):
        path = filedialog.askopenfilename(
            parent=self, title="Восстановление из резервной копии",
            filetypes=[("JSON", "*.json"), ("Все файлы", "*.*")])
        if not path:
            return
        if not self.confirm(
                "Текущие данные будут заменены данными из выбранного файла.\n"
                "Продолжить?"):
            return
        try:
            loaded = Storage(path).load()
        except RuntimeError as exc:
            messagebox.showerror("Ошибка", str(exc), parent=self)
            return
        self.data = loaded
        # обновляем ссылки вкладок
        for tab in (self.tab_employees, self.tab_monthly, self.tab_settings,
                    self.tab_schedule, self.tab_export):
            tab.data = self.data
        self._dirty = False
        self.save_now(silent=True)
        self.refresh_all()
        self.show_info("Данные восстановлены из копии.")

    def on_close(self):
        if self._dirty:
            res = messagebox.askyesnocancel(
                "Сохранить изменения?",
                "Есть несохранённые изменения.\nСохранить перед выходом?",
                parent=self)
            if res is None:
                return
            if res:
                if not self.save_now(silent=True):
                    return
        self.destroy()

    # ------------------------------------------------------------- dialogs
    def show_about(self):
        dlg = tk.Toplevel(self)
        dlg.title("О программе")
        dlg.transient(self)
        dlg.grab_set()
        dlg.resizable(False, False)
        frm = ttk.Frame(dlg, padding=20)
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, text=APP_TITLE, font=("", 15, "bold")).pack(pady=(0, 8))
        ttk.Label(frm, justify="center", text=(
            "Программа для формирования графика работы\n"
            "сотрудников отделения больницы.\n\n"
            + APP_COPYRIGHT)).pack()
        ttk.Button(frm, text="Закрыть", command=dlg.destroy).pack(pady=14)

    def show_manual(self):
        dlg = tk.Toplevel(self)
        dlg.title("Краткая инструкция пользователя")
        dlg.transient(self)
        dlg.geometry("700x560")
        txt = tk.Text(dlg, wrap="word", padx=12, pady=10, font=("Segoe UI", 10))
        sb = ttk.Scrollbar(dlg, command=txt.yview)
        txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        txt.pack(fill="both", expand=True)
        txt.insert("1.0", MANUAL_TEXT)
        txt.configure(state="disabled")


MANUAL_TEXT = """\
КРАТКАЯ ИНСТРУКЦИЯ ПОЛЬЗОВАТЕЛЯ (версия 0.2)
============================================

0. Первый запуск — «Мастер первоначальной настройки»
   • Шаг 1: название больницы и отделения.
   • Шаг 2: справочник должностей (можно использовать предустановленный
     список нейрохирургического отделения или редактировать свой).
   • Шаг 3: производственный календарь (просмотр; редактирование — на
     вкладке «Настройки»). ВНИМАНИЕ: сверяйте праздники с официальным
     календарём РФ.
   • Кнопка «Начать работу». Повторно мастер доступен через
     «Файл → Мастер настройки…».

1. Вкладка «Сотрудники»
   • «Добавить…» — ФИО, профессия (врач / медсестра/медбрат / санитар /
     буфетчик), должность из справочника, ставка (0,5; 0,75; 1; 1,5),
     внешнее совместительство, допуск к наркотическим средствам, признаки
     «только дневная работа» и «исключение суточных дежурств».
   • Внутреннее совместительство: отметка «да», вторая должность из
     справочника и ставка 0,25 или 0,5. Суммарная ставка не более 1,
     для врачей — до 1,5.
   • Двойной щелчок по строке списка открывает карточку сотрудника.
   • Право на суточные дежурства наследуется от должности (можно
     переопределить: разрешить/запретить). Ставки 0,5 и 0,75 работают
     только в дневные смены.

2. Вкладка «Ежемесячные настройки»
   • Периоды отпуска/больничного; пересекающиеся периоды запрещены.
   • Быстрые внутримесячные изменения: увольнение с даты, приём нового
     сотрудника, выход на больничный / с больничного.

3. Вкладка «Настройки»
   • Название больницы и отделения, минимальное число сотрудников каждой
     профессии в сутки (день/ночь).
   • Производственный календарь по годам: нерабочие праздники,
     предпраздничные дни, переносы выходных. Кнопка «Заполнить
     стандартными праздниками РФ» заполняет типовые даты — проверьте их
     для конкретного года!
   • Справочник должностей: добавление новой, деактивация
     («выведена из эксплуатации» — старые сотрудники остаются).

4. Вкладка «График»
   • Выберите месяц и нажмите «Сформировать график». Используются шаблоны
     смен: Д1, Д0.75, Д0.5 (дневные), С0.5, С0.25 (совмещение),
     ПД, ПН, С24, В16 (дежурства).
   • Предпраздничные дни помечены «*» — дневные и парные смены в них
     сокращаются на 1 час (при наведении — фактическое время).
   • Сотрудники с внутренним совместительством занимают две строки:
     основная работа и совмещение (парные дневные смены С0.5/С0.25).
   • Ручная корректировка: клик по ячейке — следующий допустимый тип
     смены, правый клик — снять, двойной клик — блокировка (оранжевая
     рамка). «Переформировать с учётом корректировок» сохраняет
     заблокированные ячейки.
   • Внизу — всего часов за месяц, норма времени по производственному
     календарю (с точностью до 0,01 ч); в строке сотрудника —
     «часы/норма».

5. Вкладка «Экспорт»
   • «Сохранить как PDF…» / «Сохранить как XLSX…» — таблица графика
     (включая строки совмещения), сводка по нагрузке, легенда.
     «*» — ручная корректировка, «†» — предпраздничное сокращение.

Обозначения: ОТ — отпуск, Б — больничный, ув — уволен.
Программа предупреждает о нарушении ограничений (ночные/выходные после
дежурства, суммарная ставка > 1,5, переработка сверх нормы и т.п.).

Данные автоматически сохраняются в файл (см. строку состояния); делайте
резервные копии через меню «Файл → Резервная копия…».
"""


def run(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    data_path = argv[0] if argv and not argv[0].startswith("-") else None
    app = MainWindow(data_path)
    app.mainloop()


if __name__ == "__main__":
    run()
