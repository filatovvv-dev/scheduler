# -*- coding: utf-8 -*-
"""Тесты логики Программы (модели, валидация, алгоритм, экспорт).

Запуск:  python -m pytest tests  (из корня проекта)   или
         python tests/test_core.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from app.calendar_norm import (  # noqa: E402
    combined_start_end, load_limit_hours, monthly_norm_hours,
    norm_for_employee,
    shift_display_range, total_norm_for_employee, working_days_of_month,
)
from app.models import (  # noqa: E402
    APP_COPYRIGHT, Employee, Period, Position, ProjectData, Storage,
    default_demand, to_iso,
)
from app.scheduler import employee_summary, generate_schedule  # noqa: E402
from app.validation import check_assignment, validate_period  # noqa: E402


def make_project() -> ProjectData:
    """Проект в схеме v2: справочники + штат с разными ограничениями."""
    data = ProjectData()
    data.settings.department_name = "Терапевтическое отделение"
    data.ensure_positions_catalog()
    data.ensure_shift_templates()
    data.ensure_production_calendar()

    def emp(name, pos_name, rate=1.0, **kw):
        pos = data.find_position_by_name(pos_name)
        assert pos is not None, pos_name
        e = Employee(id=data.new_id(), name=name, profession=pos.profession,
                     position_id=pos.id, rate=rate, **kw)
        data.employees.append(e)
        return e

    # Врачи-нейрохирурги: 8 «полных» (ночное+дневное покрытие, п. 5.2) + ограничения
    for n in ("Иванов И.И.", "Смирнов С.С.", "Орлов О.О.",
              "Зайцев З.З.", "Волков В.В.",
              "Морозов М.М.", "Новиков Н.Н.", "Попов П.П."):
        emp(n, "врач-нейрохирург")
    emp("Петрова П.П.", "врач-офтальмолог (внеш. совместительство)",
        day_only=True)
    emp("Сидоров С.С.", "заведующий отделением", no_duty=True)
    emp("Кузнецова К.К.", "врач-психиатр (внеш. совместительство)",
        rate=0.5, narcotics_access=False)
    # Медсёстры палатные: 9 (ночное покрытие + дневное)
    for n in ("А", "Б", "В", "Г", "Д", "Е", "Ж", "З", "И"):
        emp(f"Медсестра {n}", "медсестра палатная")
    # Санитарки палатные: 3 (дневное покрытие при night=0; ставка 0.75)
    for n in ("Санитаров С.С.", "Фёдоров Ф.Ф.", "Григорьев Г.Г."):
        emp(n, "санитарка палатная", rate=0.75)
    # Буфетчики: два сотрудника для покрытия demand day=1 (ночь не требуется)
    emp("Буфетчинова Б.Б.", "буфетчик")
    emp("Буфетчиков Б.Б.", "буфетчик")
    return data

class TestModels(unittest.TestCase):
    def test_about_string(self):
        self.assertEqual(
            APP_COPYRIGHT,
            "График работы отделения. Copyright (c) CoScore Uninc., 2026. "
            "Версия 0.3.alpha")

    def test_roundtrip_storage(self):
        data = make_project()
        e = data.employees[0]
        e.periods.append(Period(id=data.new_id(), kind="vacation",
                                start=date(2026, 11, 5), end=date(2026, 11, 15)))
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "data.json")
            Storage(path).save(data)
            loaded = Storage(path).load()
        self.assertEqual(len(loaded.employees), len(data.employees))
        self.assertEqual(loaded.employees[0].periods[0].start, date(2026, 11, 5))
        self.assertEqual(loaded.settings.demand, default_demand())

    def test_roundtrip_with_dates(self):
        """Регрессия P0.1: hired_from/fired_from (date) должны корректно
        сериализоваться в JSON и загружаться обратно."""
        data = make_project()
        e = data.employees[0]
        e.hired_from = date(2026, 11, 1)
        e.fired_from = date(2026, 11, 20)
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "data.json")
            Storage(path).save(data)
            loaded = Storage(path).load()
        self.assertEqual(loaded.employees[0].hired_from, date(2026, 11, 1))
        self.assertEqual(loaded.employees[0].fired_from, date(2026, 11, 20))

    def test_allowed_shifts_by_mode(self):
        data = make_project()
        # ставка 0.5: доступны только короткие дневные шаблоны, дежурств нет
        e = Employee(id=1, name="X", profession="врач", rate=0.5,
                     position_id=data.find_position_by_name(
                         "врач-нейрохирург").id)
        codes = e.allowed_shift_codes(data)
        self.assertNotIn("С24", codes)
        self.assertIn("Д0.5", codes)
        e.day_only = True
        self.assertEqual(set(codes), {"Д0.5"})
        # no_duty — дежурства запрещены, но длинные дневные доступны
        e2 = Employee(id=2, name="Y", profession="врач", rate=1.0, no_duty=True,
                      position_id=data.find_position_by_name(
                          "заведующий отделением").id)
        c2 = e2.allowed_shift_codes(data)
        self.assertNotIn("С24", c2)
        self.assertNotIn("ПН", c2)
        self.assertIn("Д1", c2)

    def test_day_only_excludes_night_duties(self):
        """day_only снимает шаблоны с ночным покрытием
        (8-8, 20-8, 16-8, 0-8); дневные дежурства (8-20) остаются."""
        data = make_project()
        pos = data.find_position_by_name("врач-нейрохирург")
        e = Employee(id=3, name="DD", profession=pos.profession,
                     position_id=pos.id, rate=1.0)
        base = set(e.duty_codes(data))
        self.assertIn("8-8", base)
        self.assertIn("20-8", base)
        e.day_only = True
        dc = set(e.duty_codes(data))
        self.assertNotIn("8-8", dc)
        self.assertNotIn("20-8", dc)
        self.assertIn("8-20", dc)
        self.assertNotIn("16-8", dc)

    def test_status_on(self):
        e = Employee(id=1, name="X", profession="врач",
                    hired_from=date(2026, 11, 10), fired_from=date(2026, 11, 20))
        e.periods.append(Period(id=9, kind="sick",
                                start=date(2026, 11, 12), end=date(2026, 11, 14)))
        self.assertEqual(e.status_on(date(2026, 11, 9)), "hired")
        self.assertEqual(e.status_on(date(2026, 11, 13)), "sick")
        self.assertEqual(e.status_on(date(2026, 11, 17)), "ok")
        self.assertEqual(e.status_on(date(2026, 11, 20)), "fired")


class TestValidation(unittest.TestCase):
    def test_period_overlap_rejected(self):
        e = Employee(id=1, name="X", profession="врач")
        e.periods.append(Period(id=1, kind="vacation",
                                start=date(2026, 11, 1), end=date(2026, 11, 10)))
        errs = validate_period(e, "vacation", date(2026, 11, 5), date(2026, 11, 7))
        self.assertTrue(errs)
        errs = validate_period(e, "sick", date(2026, 11, 11), date(2026, 11, 12))
        self.assertFalse(errs)
        errs = validate_period(e, "sick", date(2026, 11, 12), date(2026, 11, 1))
        self.assertTrue(errs)  # начало позже конца

    def test_check_assignment_warnings(self):
        data = make_project()
        ym = "2026-11"
        doc_day_only = next(e for e in data.employees if e.day_only)
        # «Н» — старый код v1: неизвестен в справочнике шаблонов + предупреждение
        # про только дневное время
        warns = check_assignment(data, ym, doc_day_only, date(2026, 11, 3), "Н")
        self.assertTrue(any("только" in w or "дневн" in w or "неизвестн" in w.lower()
                            for w in warns))
        vac_emp = data.employees[0]
        vac_emp.periods.append(Period(id=100, kind="vacation",
                                      start=date(2026, 11, 3),
                                      end=date(2026, 11, 5)))
        warns = check_assignment(data, ym, vac_emp, date(2026, 11, 4), "Д1")
        self.assertTrue(any("Отпуск" in w for w in warns))


class TestScheduler(unittest.TestCase):
    def setUp(self):
        self.data = make_project()
        self.ym = "2026-11"
        self.warnings = generate_schedule(self.data, self.ym)

    def _grid(self):
        grid = {}
        cells = self.data.month_cells(self.ym)
        for k, v in cells.items():
            parts = k.split(":")
            eid_s, d_s = parts[0], parts[1]
            slot = parts[2] if len(parts) > 2 else "main"
            if v.get("code"):
                grid[(int(eid_s), int(d_s), slot)] = v["code"]
        return grid

    def test_coverage_full(self):
        """Со штатом из ТЗ-подобных ограничений покрытие полное, предупреждений нет."""
        self.assertEqual([w for w in self.warnings if "не удалось" in w], [])
        grid = self._grid()
        # legacy-проект: потребность проверяется только по профессиям штата
        demand = {p: v for p, v in self.data.settings.demand.items()
                  if any(e.profession == p for e in self.data.employees)}
        work = {d.day for d in working_days_of_month(self.data, self.ym)}
        for dnum in range(1, 31):
            counts = {p: {"day": 0, "night": 0} for p in demand}
            for e in self.data.employees:
                code = grid.get((e.id, dnum, "main"))
                if not code:
                    continue
                c = counts[e.profession]
                tpl = self.data.shift_by_code(code)
                if tpl is None:
                    continue
                if tpl.purpose in ("day", "duty"):
                    c["day"] += 1
                if tpl.covers_night:
                    c["day"] += 1
                    c["night"] += 1
            for p in demand:
                if dnum in work:   # в выходные дневные не работают
                    self.assertGreaterEqual(counts[p]["day"], demand[p]["day"],
                                            f"день {dnum}, {p} день")
                self.assertGreaterEqual(counts[p]["night"], demand[p]["night"],
                                        f"день {dnum}, {p} ночь")

    def test_no_shifts_in_vacation(self):
        e = self.data.employees[0]
        e.periods.append(Period(id=55, kind="vacation",
                                start=date(2026, 11, 5), end=date(2026, 11, 12)))
        generate_schedule(self.data, self.ym)
        grid = self._grid()
        for dnum in range(5, 13):
            self.assertIsNone(grid.get((e.id, dnum, "main")))

    def test_day_only_never_night(self):
        grid = self._grid()
        for e in self.data.employees:
            for (eid, dnum, _slot), code in grid.items():
                if eid == e.id:
                    tpl = self.data.shift_by_code(code)
                    self.assertIsNotNone(tpl, f"неизвестный код {code}")
                    if e.day_only or e.no_duty:
                        self.assertFalse(tpl.covers_night and
                                         float(tpl.hours) >= 24 - 1e-9)
                    if e.rate in (0.5, 0.75):
                        # ТЗ: неполная ставка — только дневные смены,
                        # никаких дежурств (включая ПН/ПД/В16)
                        duty = {c.code for c in
                                self.data.settings.shift_templates
                                if c.purpose == "duty"}
                        self.assertNotIn(code, duty,
                                         f"дежурство {code} при ставке {e.rate}")

    def test_no_double_shift_and_rest_after_duty(self):
        grid = self._grid()
        duty_codes = {c.code for c in self.data.settings.shift_templates
                      if c.covers_night}
        for (eid, dnum, _slot), code in grid.items():
            if code in duty_codes:
                self.assertNotIn((eid, dnum + 1, "main"), grid,
                                 "нельзя работать после суточного дежурства")
                self.assertNotIn((eid, dnum - 1, "main"), grid,
                                 "нельзя ставить дежурство впритык к работе")

    def test_locked_cells_not_overwritten(self):
        e = self.data.employees[1]     # врач «только дневная»
        self.data.set_cell(self.ym, e.id, 10, "Д1", locked=True)
        generate_schedule(self.data, self.ym, respect_locked=True)
        code, locked = self.data.get_cell(self.ym, e.id, 10)
        self.assertEqual(code, "Д1")
        self.assertTrue(locked)

    def test_workload_respects_rate(self):
        from app.calendar_norm import monthly_norm_hours
        grid = self._grid()
        half = [e for e in self.data.employees if e.rate == 0.5]
        self.assertTrue(half, "в тестовом штате есть сотрудник на 0.5")
        for e in half:
            hours = sum(e.shift_hours(self.data, grid[(e.id, d, s)],
                                      date(2026, 11, d))
                        for (eid, d, s) in grid if eid == e.id)
            self.assertLessEqual(hours,
                                 monthly_norm_hours(self.data, e.total_rate(),
                                                    self.ym) * 1.25 + 1e-6)

    def test_midmonth_firing(self):
        e = self.data.employees[0]
        e.fired_from = date(2026, 11, 15)
        generate_schedule(self.data, self.ym)
        grid = self._grid()
        for dnum in range(15, 31):
            self.assertIsNone(grid.get((e.id, dnum, "main")))

    def test_summary(self):
        summ = employee_summary(self.data, self.ym)
        self.assertEqual(len(summ), len(self.data.employees))
        total_hours = sum(s["hours"] for s in summ)
        self.assertGreater(total_hours, 0)

    def test_short_staff_reports_problem(self):
        """Граничный случай: один врач на всю потребность — программа честно предупредит."""
        data = ProjectData()
        data.ensure_positions_catalog()
        data.ensure_shift_templates()
        data.ensure_production_calendar()
        pos = data.find_position_by_name("врач-нейрохирург")
        e = Employee(id=data.new_id(), name="Единственный врач",
                     profession=pos.profession, position_id=pos.id, rate=1.0)
        data.employees.append(e)
        warnings = generate_schedule(data, "2026-11")
        self.assertTrue(any("не удалось обеспечить" in w for w in warnings))


class TestExport(unittest.TestCase):
    def setUp(self):
        self.data = make_project()
        self.ym = "2026-11"
        generate_schedule(self.data, self.ym)

    def test_xlsx(self):
        from app.exporting import export_xlsx
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "g.xlsx")
            export_xlsx(self.data, self.ym, path)
            self.assertGreater(os.path.getsize(path), 1000)
            from openpyxl import load_workbook
            wb = load_workbook(path)
            ws = wb.active
            text_rows = [[c.value for c in row] for row in ws.iter_rows()]
            flat = [str(v) for row in text_rows for v in row if v is not None]
            self.assertTrue(any("Терапевтическое" in s for s in flat))
            self.assertTrue(any("НОЯБРЬ" in s for s in flat))
            self.assertTrue(any("Copyright (c) CoScore" in s for s in flat))

    def test_pdf(self):
        from app.exporting import export_pdf
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "g.pdf")
            export_pdf(self.data, self.ym, path)
            size = os.path.getsize(path)
            self.assertGreater(size, 1500)
            with open(path, "rb") as f:
                head = f.read(5)
            self.assertEqual(head, b"%PDF-")


# ============================================================================
# Тесты дельты v0.2 (ТЗ v0.2, раздел 8: обязательные тесты 8.1–8.10)
# ============================================================================

def make_project_v2() -> ProjectData:
    """Проект в схеме v2 со справочниками и предустановленными должностями."""
    data = ProjectData()
    data.settings.hospital_name = 'ГБУЗ РК "Республиканская больница им. В.А. Баранова"'
    data.settings.department_name = "Нейрохирургическое отделение"
    data.ensure_positions_catalog()
    data.ensure_shift_templates()
    data.ensure_production_calendar()

    def emp(name, pos_name, rate=1.0, **kw):
        pos = data.find_position_by_name(pos_name)
        assert pos is not None, pos_name
        e = Employee(id=data.new_id(), name=name, profession=pos.profession,
                     position_id=pos.id, rate=rate, **kw)
        data.employees.append(e)
        return e

    # врачи-нейрохирурги с правом дежурств (в т.ч. допуск к Н/С24): 8 —
    # покрытие ночного+дневного спроса без переработок (п. 5.2)
    for n in ("Иванов И.И.", "Смирнов С.С.", "Орлов О.О.",
              "Зайцев З.З.", "Волков В.В.",
              "Морозов М.М.", "Новиков Н.Н.", "Попов П.П."):
        emp(n, "врач-нейрохирург")
    # палатные медсёстры (can_do_shifts=true): 9
    for n in "АБВГДЕЖЗИ":
        emp(f"Медсестра {n}", "медсестра палатная")
    # процедурные медсёстры (can_do_shifts=false) — под внутреннее совмещение
    emp("Процедурная П.П.", "медсестра процедурной", day_only=True)
    emp("Перевязочная Р.Р.", "медсестра перевязочной", day_only=True)
    # палатные санитарки
    for n in ("С1", "С2", "С3"):
        emp(f"Санитарка {n}", "санитарка палатная", rate=0.75)
    # буфетчики: два сотрудника для покрытия demand day=1 (ночь не требуется)
    emp("Буфетчинова Б.Б.", "буфетчик")
    emp("Буфетчиков Б.Б.", "буфетчик")
    return data

class TestMigrationV1ToV2(unittest.TestCase):
    """Тест 8.1: миграция схемы v1 -> v2."""

    def _raw_v1(self) -> dict:
        data = ProjectData()
        data.settings.department_name = "Старое отделение"
        names = [("А А А", "врач", "главный врач"),
                 ("Б Б Б", "врач", "терапевт"),          # нет в справочнике
                 ("В В В", "медсестра/медбрат", "медсестра палатная"),
                 ("Г Г Г", "медсестра/медбрат", ""),     # пусто -> по профессии
                 ("Д Д Д", "санитар", "санитар")]
        for name, prof, pos in names:
            data.employees.append(Employee(
                id=data.new_id(), name=name, profession=prof,
                position=pos, rate=1.0))
        raw = data.to_dict()
        raw["schema_version"] = 1
        return raw

    def test_migration(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "data.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self._raw_v1(), f, ensure_ascii=False)
            storage = Storage(path)
            data = storage.load()
            # резервная копия создана
            self.assertTrue(os.path.exists(storage._backup_path()))
            # схема обновлена и сохранена
            with open(path, encoding="utf-8") as f:
                self.assertEqual(json.load(f)["schema_version"], 3)
            self.assertEqual(len(data.employees), 5)
            # все сотрудники получили position_id из справочника
            for e in data.employees:
                pos = data.position_by_id(e.position_id)
                self.assertIsNotNone(pos, f"{e.name}: position_id не назначен")
                self.assertEqual(pos.profession, e.profession)
            # «главный врач» не был в справочнике — создан новый
            self.assertIsNotNone(data.find_position_by_name("главный врач"))
            # существующие имена сопоставлены со справочником
            ev = next(e for e in data.employees if e.name == "В В В")
            self.assertEqual(data.position_by_id(ev.position_id).name,
                             "медсестра палатная")
            # поля совместительства сброшены
            for e in data.employees:
                self.assertFalse(e.internal_part_time)
                self.assertIsNone(e.secondary_position_id)
                self.assertIsNone(e.secondary_rate)
                self.assertIsNone(e.can_do_shifts_override)
            # demand содержит буфетчика
            self.assertIn("буфетчик", data.settings.demand)
            self.assertEqual(data.settings.demand["буфетчик"]["day"], 0)
            # department_name сохранён, hospital_name пуст
            self.assertEqual(data.settings.department_name, "Старое отделение")
            self.assertEqual(data.settings.hospital_name, "")
            # справочник должностей заполнен (>=12 предустановленных)
            self.assertGreaterEqual(len(data.settings.positions), 12)
            self.assertTrue(storage.migration_notes)


class TestNormAndCalendar(unittest.TestCase):
    """Тест 8.2: норма часов по производственному календарю (п. 3.3)."""

    def setUp(self):
        self.data = make_project_v2()

    def test_norm_november_2026(self):
        # ноябрь 2026 с учётом переносов и праздника 04.11:
        # 20 рабочих дней, 1 предпраздничный (03.11) → 20*7.2-1 = 143.0
        self.assertAlmostEqual(monthly_norm_hours(self.data, 1.0, "2026-11"),
                               143.0, places=2)

    def test_norm_april_2026(self):
        self.assertAlmostEqual(monthly_norm_hours(self.data, 1.0, "2026-04"),
                               157.4, places=2)
        self.assertAlmostEqual(monthly_norm_hours(self.data, 0.5, "2026-04"),
                               78.7, places=2)

    def test_norm_february_2027(self):
        # февраль 2027: 20.02 — рабочая суббота (предпраздничная),
        # 21–23.02 — выходные → 19 раб. дней, 1 предпраздничный
        # → 19*7.2-1 = 135.8
        self.assertAlmostEqual(monthly_norm_hours(self.data, 1.0, "2027-02"),
                               135.8, places=2)

    def test_norm_with_internal_part_time(self):
        # норма считается от суммарной ставки (п. 3.3)
        self.assertAlmostEqual(
            monthly_norm_hours(self.data, 1.0 + 0.5, "2026-11"),
            round(1.5 * 143.0, 2), places=2)


class TestPreHolidayShortening(unittest.TestCase):
    """Тест 8.3: предпраздничное сокращение смен (п. 4.2)."""

    def setUp(self):
        self.data = make_project_v2()
        self.day = date(2026, 4, 30)   # предпраздничный рабочий день

    def test_d1_shortened(self):
        tpl = self.data.shift_by_code("Д1")
        rng = shift_display_range(self.data, tpl, self.day)
        self.assertEqual(rng, ("08:00", "14:42"))
        self.assertAlmostEqual(tpl.shortened_hours(self.day, self.data),
                               6.2, places=2)

    def test_d05_solo_shortened(self):
        tpl = self.data.shift_by_code("Д0.5")
        rng = shift_display_range(self.data, tpl, self.day)
        self.assertEqual(rng, ("15:42", "18:48"))

    def test_s24_not_shortened(self):
        tpl = self.data.shift_by_code("С24")
        rng = shift_display_range(self.data, tpl, self.day)
        self.assertEqual(rng, ("08:00", "08:00"))
        self.assertAlmostEqual(tpl.hours, 24.0, places=2)

    def test_internal_pair_on_pre_holiday(self):
        rng = combined_start_end(self.data, "Д1", "С0.5", self.day)
        self.assertEqual(rng, ("14:42", "17:48"))


class TestInternalPartTimeGeneration(unittest.TestCase):
    """Тесты 8.4–8.7: внутреннее совместительство и право на дежурства."""

    YM = "2026-11"

    def _grid(self, data):
        grid = {}
        for key, val in data.month_cells(self.YM).items():
            parts = key.split(":")
            slot = parts[2] if len(parts) > 2 else "main"
            if val.get("code"):
                grid[(int(parts[0]), int(parts[1]), slot)] = val["code"]
        return grid

    def test_internal_part_time_paired_shifts(self):
        """8.4: после generate в main стоит Д*, в sec — С0.5; отпуск снимает обе."""
        data = make_project_v2()
        ms_proc = data.find_position_by_name("медсестра процедурной")
        ms_palat = data.find_position_by_name("медсестра палатная")
        # основной делаем должность БЕЗ права дежурств — тогда по п. 4.3
        # строки графика делятся на «(осн.)» / «(совм.)»
        e = Employee(id=data.new_id(), name="Совместитель К.К.",
                     profession="медсестра/медбрат", position_id=ms_proc.id,
                     rate=1.0, internal_part_time=True,
                     secondary_position_id=ms_palat.id, secondary_rate=0.5)
        data.employees.append(e)
        warnings = generate_schedule(data, self.YM)
        self.assertEqual([w for w in warnings if "не удалось" in w], [])
        grid = self._grid(data)
        main_days = sorted(d for (eid, d, s), c in grid.items()
                           if eid == e.id and s == "main" and c == "Д1")
        sec_days = sorted(d for (eid, d, s), c in grid.items()
                          if eid == e.id and s == "sec"
                          and c in ("С0.5", "С0.25"))
        self.assertTrue(main_days, "нет основных дневных смен")
        self.assertEqual(main_days, sec_days,
                         "парные смены совмещения должны повторять основную")
        # отпуск снимает обе смены
        e.periods.append(Period(id=data.new_id(), kind="vacation",
                                start=date(2026, 11, 10),
                                end=date(2026, 11, 16)))
        generate_schedule(data, self.YM)
        grid = self._grid(data)
        for dnum in range(10, 17):
            self.assertNotIn((e.id, dnum, "main"), grid)
            self.assertNotIn((e.id, dnum, "sec"), grid)

    def test_ward_nurse_combined_single_row(self):
        """8.5: палатная м/с с внутр. совм. — одна строка, Д1 и С24, норма 1.5*21*7.2."""
        from app.calendar_norm import norm_for_employee
        data = make_project_v2()
        ms_palat = data.find_position_by_name("медсестра палатная")
        e = Employee(id=data.new_id(), name="Палатная Совмещённая",
                     profession="медсестра/медбрат", position_id=ms_palat.id,
                     rate=1.0, internal_part_time=True,
                     secondary_position_id=ms_palat.id, secondary_rate=0.5)
        data.employees.append(e)
        rows = [r for r in data.schedule_rows(self.YM) if r["emp"].id == e.id]
        self.assertEqual(len(rows), 2, "основная строка + строка совмещения")
        self.assertEqual({r["slot"] for r in rows}, {"main", "sec"})
        codes = e.allowed_shift_codes(data)
        self.assertIn("Д1", codes)
        self.assertIn("8-8", codes)
        self.assertAlmostEqual(norm_for_employee(data, e, self.YM),
                               round(1.0 * 143.0, 2), places=2)

    def test_ward_nurse_without_part_time_no_s24_from_generation(self):
        """8.6: палатная м/с без внутр. совм. — С24 не появляется при ставке < 1."""
        data = make_project_v2()
        ms_palat = data.find_position_by_name("медсестра палатная")
        e = Employee(id=data.new_id(), name="Палатная Половинная",
                     profession="медсестра/медбрат", position_id=ms_palat.id,
                     rate=0.5)
        data.employees.append(e)
        generate_schedule(data, self.YM)
        grid = self._grid(data)
        self.assertNotIn("С24", [c for (eid, _d, _s), c in grid.items()
                                 if eid == e.id])

    def test_can_do_shifts_override(self):
        """8.7: can_do_shifts=false -> С24 нет; override=True -> есть; None -> наследует."""
        data = make_project_v2()
        ms_proc = data.find_position_by_name("медсестра процедурной")
        self.assertFalse(ms_proc.can_do_shifts)
        e = Employee(id=data.new_id(), name="Процедурная М.М.",
                     profession="медсестра/медбрат", position_id=ms_proc.id,
                     rate=1.0)
        data.employees.append(e)
        self.assertNotIn("8-8", e.duty_codes(data))       # наследует false
        e.can_do_shifts_override = True
        self.assertIn("8-8", e.duty_codes(data))          # разрешено override
        e.can_do_shifts_override = False
        self.assertNotIn("С24", e.duty_codes(data))       # запрещено явно
        e.can_do_shifts_override = None
        self.assertNotIn("С24", e.duty_codes(data))       # снова по должности


class TestExportV2(unittest.TestCase):
    """Тест 8.9: экспорт — hospital_name, две строки совместителя, норма."""

    def test_export_contains_new_elements(self):
        from app.exporting import export_xlsx
        data = make_project_v2()
        ms_proc = data.find_position_by_name("медсестра процедурной")
        ms_palat = data.find_position_by_name("медсестра палатная")
        # основной — должность без права дежурств → две строки (осн.)/(совм.)
        e = Employee(id=data.new_id(), name="Совместитель Т.Т.",
                     profession="медсестра/медбрат", position_id=ms_proc.id,
                     rate=1.0, internal_part_time=True,
                     secondary_position_id=ms_palat.id, secondary_rate=0.5)
        data.employees.append(e)
        ym = "2026-11"
        generate_schedule(data, ym)
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "g.xlsx")
            export_xlsx(data, ym, path)
            from openpyxl import load_workbook
            ws = load_workbook(path).active
            flat = [str(c.value) for row in ws.iter_rows()
                    for c in row if c.value is not None]
            joined = "\n".join(flat)
            self.assertIn("Республиканская больница им. В.А. Баранова", joined)
            self.assertIn("Нейрохирургическое отделение", joined)
            rows_tt = [s for s in flat if "Совместитель Т.Т." in s]
            self.assertEqual(len(rows_tt), 2,
                             "две строки: основная + совмещение")
            self.assertIn("НОЯБРЬ", joined)
            # сводка «часы / норма»
            self.assertTrue(any("/" in s and "ч" in s.lower() for s in flat))


class TestLegacyDayOnlyRegression(unittest.TestCase):
    """P0.1 (legacy-страховка): дневной сотрудник не работает в выходные/праздники."""

    def test_day_only_no_weekends_or_holidays(self):
        data = make_project_v2()
        # единственный day_only сотрудник (процедурная м/с) — проверим его сетку
        e = next(emp for emp in data.employees if emp.day_only)
        ym = "2026-11"
        generate_schedule(data, ym)
        for key, val in data.month_cells(ym).items():
            parts = key.split(":")
            slot = parts[2] if len(parts) > 2 else "main"
            if int(parts[0]) != e.id or slot != "main" or not val.get("code"):
                continue
            d = date(2026, 11, int(parts[1]))
            self.assertLess(d.weekday(), 5, f"выходной {d}: смена назначена")
            cal = data.settings.production_calendar.get(2026)
            self.assertNotIn(d, cal.holidays, f"праздник {d}: смена назначена")
            self.assertNotIn(d, cal.transferred_days_off)


class TestStage1Rules(unittest.TestCase):
    """Этап 1: утверждённые правила назначения смен (январь 2027)."""

    YM = "2027-01"

    def setUp(self):
        self.data = make_project()
        self.doctors = [e for e in self.data.employees if e.profession == "врач"]
        self.head = next(e for e in self.data.employees if "Сидоров" in e.name)

    def _emp(self, name):
        return next(e for e in self.data.employees if e.name == name)

    def _code(self, e, day, ym=None):
        return self.data.get_cell(ym or self.YM, e.id, day)[0]

    def _night(self, code):
        t = self.data.shift_by_code(code) if code else None
        return bool(t and t.covers_night)

    def _period(self, e, kind, first, last):
        e.periods.append(Period(id=self.data.new_id(), kind=kind,
                                start=date(2027, 1, first),
                                end=date(2027, 1, last)))

    def _night_doctors(self, day):
        return [e for e in self.doctors if self._night(self._code(e, day))]

    def test_absence_reduces_norm_noshow_does_not(self):
        e = self._emp("Медсестра А")
        full = monthly_norm_hours(self.data, 1.0, self.YM)
        for kind, reduced in (("vacation", True), ("sick", True),
                              ("trip", True), ("noshow", False)):
            e.periods.clear()
            self._period(e, kind, 11, 15)   # 5 рабочих дней
            want = full - (36.0 if reduced else 0.0)
            self.assertAlmostEqual(norm_for_employee(self.data, e, self.YM),
                                   want, msg=kind)
            self.assertAlmostEqual(
                total_norm_for_employee(self.data, e, self.YM), want, msg=kind)

    def test_load_limit_is_common_for_all_rates(self):
        full = monthly_norm_hours(self.data, 1.0, self.YM)   # 108 ч
        e = self._emp("Медсестра А")
        for rate in (0.5, 1.0, 1.5):
            e.rate = rate
            self.assertAlmostEqual(load_limit_hours(self.data, e, self.YM),
                                   1.875 * full)
        self._period(e, "vacation", 11, 15)                  # минус 36 ч
        self.assertAlmostEqual(load_limit_hours(self.data, e, self.YM),
                               1.875 * (full - 36.0))

    def _nights(self, e, last=31):
        return [d for d in range(1, last + 1) if self._night(self._code(e, d))]

    def _split_posts(self):
        nurses = [e for e in self.data.employees
                  if e.name.startswith("Медсестра")]
        for i, e in enumerate(nurses):
            e.group = "1" if i < 5 else "2"
        return nurses

    def test_long_rest_after_two_duties(self):
        generate_schedule(self.data, self.YM)
        for e in self.data.employees:
            n = set(self._nights(e))
            for d in n:
                self.assertFalse({d + 2, d + 4} <= n, f"{e.name}: {sorted(n)}")

    def test_duties_are_spread_evenly(self):
        generate_schedule(self.data, self.YM)
        for group in ([e for e in self.doctors
                       if e.can_do_shifts(self.data) and not e.day_only
                       and e is not self.head
                       and e.position_id == self.doctors[0].position_id],
                      self._split_posts()):
            counts = [len(self._nights(e)) for e in group]
            self.assertLessEqual(max(counts) - min(counts), 1, counts)
        off = set(range(1, 32)) - {
            d.day for d in working_days_of_month(self.data, self.YM)}
        weekend = [len(off & set(self._nights(e)))
                   for e in self.data.employees
                   if e.name.startswith("Медсестра")]
        self.assertLessEqual(max(weekend) - min(weekend), 2, weekend)

    def test_each_post_has_a_night_nurse(self):
        nurses = self._split_posts()
        warnings = generate_schedule(self.data, self.YM)
        for d in range(1, 32):
            posts = {e.group for e in nurses if self._night(self._code(e, d))}
            self.assertEqual(posts, {"1", "2"}, f"{d}.01")
        self.assertFalse([w for w in warnings if "не с поста" in w])

    def test_manual_check_warns_about_short_rest(self):
        e = self.doctors[0]
        for d in (10, 12):
            self.data.set_cell(self.YM, e.id, d, "16-8", locked=True)
        warns = check_assignment(self.data, self.YM, e, date(2027, 1, 14),
                                 "16-8")
        self.assertTrue(any("двух дежурств" in w for w in warns))

    def test_locked_night_counts_toward_demand(self):
        e = self._emp("Морозов М.М.")
        self.data.set_cell(self.YM, e.id, 1, "16-8", locked=True)
        generate_schedule(self.data, self.YM)
        self.assertEqual(self._night_doctors(1), [e])

    def test_rest_across_month_boundary(self):
        e = self.doctors[0]
        self.data.set_cell("2026-12", e.id, 31, "8-8", locked=True)
        generate_schedule(self.data, self.YM)
        self.assertFalse(self._night(self._code(e, 1)))
        warns = check_assignment(self.data, self.YM, e, date(2027, 1, 1), "16-8")
        self.assertTrue(any("подряд" in w for w in warns))

    def test_head_never_gets_duty(self):
        for e in self.doctors:
            if e is not self.head:
                self._period(e, "sick", 12, 12)
        warnings = generate_schedule(self.data, self.YM)
        self.assertFalse(self._night(self._code(self.head, 12)))
        self.assertTrue(any(w.startswith("12.01") and "назначено 0" in w
                            for w in warnings))

    def test_fallback_keeps_hard_rules(self):
        pos = self.data.find_position_by_name("медсестра палатная")
        pos.demand_night = 4
        generate_schedule(self.data, self.YM)
        last = 31
        for e in self.data.employees:
            for d in range(1, last + 1):
                if not self._night(self._code(e, d)):
                    continue
                self.assertFalse(e.day_only or e.no_duty, e.name)
                self.assertNotEqual(e, self.head)
                if d < last:
                    self.assertFalse(self._night(self._code(e, d + 1)),
                                     f"{e.name}: две ночи подряд с {d}")

    def test_overwork_is_reported_when_night_forces_it(self):
        pos = self.data.find_position_by_name("медсестра палатная")
        pos.demand_night = 4
        warnings = generate_schedule(self.data, self.YM)
        for e in (x for x in self.data.employees if x.position_id == pos.id):
            hours = sum(e.shift_hours(self.data, c, date(2027, 1, d))
                        for d in range(1, 32) if (c := self._code(e, d)))
            if hours > 1.875 * monthly_norm_hours(self.data, 1.0, self.YM) + 1e-6:
                self.assertTrue(any(e.name in w and "лимит" in w
                                    for w in warnings), e.name)

    def test_day_only_does_not_count_as_night(self):
        for e in self.doctors:
            e.day_only = True
        warnings = generate_schedule(self.data, self.YM)
        self.assertTrue(any("ночное дежурство" in w and "назначено 0" in w
                            for w in warnings))

    def test_no_day_shifts_on_days_off(self):
        generate_schedule(self.data, self.YM)
        work = {d.day for d in working_days_of_month(self.data, self.YM)}
        for e in self.data.employees:
            for d in set(range(1, 32)) - work:
                code = self._code(e, d)
                if code:
                    self.assertEqual(
                        self.data.shift_by_code(code).purpose, "duty",
                        f"{e.name}: {d}.01 — дневная смена в выходной")

    def test_narcotics_access_not_required(self):
        e = self.doctors[0]
        e.narcotics_access = False
        self.assertIn("16-8", e.duty_codes(self.data))

    def test_old_settings_are_upgraded_once(self):
        s = self.data.settings
        s.demand_migration_v = 1
        s.overwork_factor = 1.15
        buf = self.data.find_position_by_name("буфетчик")
        buf.demand_day = 1
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "data.json")
            Storage(path).save(self.data)
            loaded = Storage(path).load()
            self.assertEqual(loaded.settings.overwork_factor, 1.25)
            new_buf = loaded.find_position_by_name("буфетчик")
            self.assertEqual(new_buf.demand_day, 0)
            new_buf.demand_day = 1          # пользователь вернул сам
            Storage(path).save(loaded)
            again = Storage(path).load()
        self.assertEqual(again.find_position_by_name("буфетчик").demand_day, 1)


# Тест 8.8 (двойной клик открывает карточку) покрывается GUI smoke-тестом:
# эмуляция <Double-Button-1> требует запущенного Tk-приложения.


if __name__ == "__main__":
    unittest.main(verbosity=2)
