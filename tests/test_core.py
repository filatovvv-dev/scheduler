# -*- coding: utf-8 -*-
"""Тесты логики Программы (модели, валидация, алгоритм, экспорт).

Запуск:  python -m pytest tests  (из корня проекта)   или
         python tests/test_core.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from app.models import (  # noqa: E402
    APP_COPYRIGHT, Employee, Period, ProjectData, Storage, default_demand,
)
from app.scheduler import employee_summary, generate_schedule  # noqa: E402
from app.validation import check_assignment, validate_period  # noqa: E402


def make_project() -> ProjectData:
    data = ProjectData()
    data.settings.department_name = "Терапевтическое отделение"

    def emp(name, prof, rate=1.0, day_only=False, no_duty=False, narc=True):
        e = Employee(id=data.new_id(), name=name, profession=prof,
                     position="тест", rate=rate, day_only=day_only,
                     no_duty=no_duty, narcotics_access=narc)
        data.employees.append(e)
        return e

    # Врачи: 5 «полных» (закрывают ночное дежурство ротацией) + 3 с ограничениями
    for n in ("Иванов И.И.", "Смирнов С.С.", "Орлов О.О.",
              "Зайцев З.З.", "Волков В.В."):
        emp(n, "врач")
    emp("Петрова П.П.", "врач", day_only=True)
    emp("Сидоров С.С.", "врач", no_duty=True)
    emp("Кузнецова К.К.", "врач", rate=0.5, narc=False)
    # Медсёстры: 9 «полных» (ночное покрытие + дневное)
    for n in ("А", "Б", "В", "Г", "Д", "Е", "Ж", "З", "И"):
        emp(f"Медсестра {n}", "медсестра/медбрат")
    # Санитары: 3 (дневное покрытие при night=0; санитар не допускается к Н)
    for n in ("Санитаров С.С.", "Фёдоров Ф.Ф.", "Григорьев Г.Г."):
        emp(n, "санитар", rate=0.75)
    return data


class TestModels(unittest.TestCase):
    def test_about_string(self):
        self.assertEqual(
            APP_COPYRIGHT,
            "График работы отделения. Copyright (c) CoScore Uninc., 2026. "
            "Версия 0.2.alpha")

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
        e = Employee(id=1, name="X", profession="врач", rate=0.5)
        self.assertNotIn("Н", e.allowed_shift_codes())
        e.day_only = True
        self.assertEqual(e.allowed_shift_codes(), ("Д", "С"))
        e2 = Employee(id=2, name="Y", profession="врач", rate=1.0, no_duty=True)
        self.assertNotIn("Н", e2.allowed_shift_codes())
        self.assertIn("В", e2.allowed_shift_codes())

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
        warns = check_assignment(data, ym, doc_day_only, date(2026, 11, 3), "Н")
        self.assertTrue(any("только" in w or "дневн" in w for w in warns))
        vac_emp = data.employees[0]
        vac_emp.periods.append(Period(id=100, kind="vacation",
                                      start=date(2026, 11, 3),
                                      end=date(2026, 11, 5)))
        warns = check_assignment(data, ym, vac_emp, date(2026, 11, 4), "Д")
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
        for dnum in range(1, 31):
            counts = {p: {"day": 0, "night": 0} for p in demand}
            for e in self.data.employees:
                code = grid.get((e.id, dnum, "main"))
                if not code:
                    continue
                c = counts[e.profession]
                if code in ("Д", "В", "С"):
                    c["day"] += 1
                elif code == "Н":
                    c["day"] += 1
                    c["night"] += 1
            for p in demand:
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
                    if e.day_only:
                        self.assertIn(code, ("Д", "С"))
                    if e.no_duty:
                        self.assertNotEqual(code, "Н")
                    if e.rate in (0.5, 0.75):
                        self.assertNotEqual(code, "Н")

    def test_no_double_shift_and_rest_after_duty(self):
        grid = self._grid()
        for (eid, dnum, _slot), code in grid.items():
            if code == "Н":
                self.assertNotIn((eid, dnum + 1, "main"), grid,
                                 "нельзя работать после суточного дежурства")
                self.assertNotIn((eid, dnum - 1, "main"), grid,
                                 "нельзя ставить дежурство впритык к работе")

    def test_locked_cells_not_overwritten(self):
        e = self.data.employees[1]     # врач «только дневная»
        self.data.set_cell(self.ym, e.id, 10, "Д", locked=True)
        generate_schedule(self.data, self.ym, respect_locked=True)
        code, locked = self.data.get_cell(self.ym, e.id, 10)
        self.assertEqual(code, "Д")
        self.assertTrue(locked)

    def test_workload_respects_rate(self):
        from app.models import LEGACY_MONTHLY_NORM_HOURS, LEGACY_SHIFT_HOURS
        grid = self._grid()
        half = [e for e in self.data.employees if e.rate == 0.5]
        for e in half:
            hours = sum(LEGACY_SHIFT_HOURS.get(grid.get((e.id, d), ""), 0)
                        for d in range(1, 31))
            self.assertLessEqual(hours,
                                 LEGACY_MONTHLY_NORM_HOURS[0.5] * 1.15 + 1e-9)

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
        e = Employee(id=data.new_id(), name="Единственный врач",
                     profession="врач", rate=1.0)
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
            self.assertTrue(any("Ноябрь" in s for s in flat))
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
