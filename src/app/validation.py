# -*- coding: utf-8 -*-
"""Проверки допустимости назначений и корректности ввода (пп. 3.1.4, 3.1.5, 3.2 ТЗ).

Каждая функция возвращает список предупреждений/ошибок (пустой список — всё в порядке).
"""
from __future__ import annotations

from datetime import date

from .models import (
    Employee, ProjectData, SHIFT_HOURS, SHIFT_NAMES, STATUS_OK,
    month_range, periods_overlap, PROFESSION_SHORT,
)


def validate_employee_basic(emp: Employee) -> list[str]:
    """Проверка базовой карточки сотрудника."""
    errors = []
    if not (emp.name or "").strip():
        errors.append("Не указано ФИО сотрудника.")
    if emp.profession not in ("врач", "медсестра/медбрат", "санитар"):
        errors.append("Неверная профессия сотрудника.")
    if emp.rate not in (0.5, 0.75, 1.0, 1.5):
        errors.append("Ставка должна быть одной из: 0,5; 0,75; 1; 1,5.")
    if emp.hired_from and emp.fired_from and emp.fired_from <= emp.hired_from:
        errors.append("Дата увольнения не может быть раньше даты приёма на работу.")
    return errors


def validate_period(emp: Employee, kind: str, start: date, end: date,
                    exclude_id: int | None = None) -> list[str]:
    """Проверка периода отпуска/больничного: корректность дат и пересечения."""
    errors = []
    if start > end:
        errors.append("Начало периода не может быть позже его окончания.")
        return errors
    for p in emp.periods:
        if p.id == exclude_id:
            continue
        if periods_overlap(start, end, p.start, p.end):
            kind_ru = "отпуска" if p.kind == "vacation" else "больничного"
            errors.append(
                f"Период пересекается с уже указанным {kind_ru} "
                f"({p.start.strftime('%d.%m.%Y')} — {p.end.strftime('%d.%m.%Y')}). "
                "Пересекающиеся периоды недопустимы."
            )
    return errors


def check_assignment(data: ProjectData, ym: str, emp: Employee, day: date,
                     code: str, grid_codes: dict[tuple[int, int], str] | None = None
                     ) -> list[str]:
    """Проверить назначение смены ``code`` сотруднику ``emp`` на день ``day``.

    :param grid_codes: текущее состояние графика месяца {(emp_id, day_num): code}.
        Если не передан — берётся из ``data``.
    Возвращает список предупреждений (пусто — назначение полностью допустимо).
    """
    warns: list[str] = []
    if grid_codes is None:
        grid_codes = _grid_from_data(data, ym)
    dnum = day.day

    # 1. Статус дня (отпуск/больничный/не принят/уволен)
    status = emp.status_on(day)
    if status != STATUS_OK:
        from .models import STATUS_NAMES
        warns.append(f"{emp.name}: нельзя ставить смену — день отмечен как "
                     f"«{STATUS_NAMES.get(status, status)}».")
        return warns

    # 2. Допустимость типа смены по режиму работы
    if code not in emp.allowed_shift_codes():
        reasons = []
        if emp.rate in (0.5, 0.75) and code == "Н":
            reasons.append(f"при ставке {emp.rate:g} суточные дежурства недопустимы")
        if emp.day_only and code in ("В", "Н"):
            reasons.append("сотрудник работает только в дневное время")
        if emp.no_duty and code == "Н":
            reasons.append("суточные дежурства исключены для сотрудника")
        warns.append(f"{emp.name}: смена «{SHIFT_NAMES.get(code, code)}» недопустима"
                     + (f" ({'; '.join(reasons)})" if reasons else "") + ".")

    # 3. Отсутствие пересечений смен: один сотрудник — одна смена в сутки
    other_same_day = [c for (eid, dn), c in grid_codes.items()
                      if eid == emp.id and dn == dnum and c and c != code]
    if other_same_day:
        warns.append(f"{emp.name}: в этот день уже назначена смена "
                     f"«{SHIFT_NAMES.get(other_same_day[0], other_same_day[0])}» "
                     "(пересечение смен).")

    # 4. Суточное дежурство: следующий день — отдых
    if code == "Н":
        nxt = grid_codes.get((emp.id, dnum + 1))
        prev = grid_codes.get((emp.id, dnum - 1))
        if nxt:
            warns.append(f"{emp.name}: после суточного дежурства нельзя работать "
                         "на следующий день.")
        if prev == "Н":
            warns.append(f"{emp.name}: два суточных дежурства подряд недопустимы.")

    # 5. Нагрузка по ставке (грубая оценка часов за месяц)
    hours = sum(SHIFT_HOURS.get(c, 0)
                for (eid, _dn), c in grid_codes.items() if eid == emp.id)
    hours = hours - _old_hours(data, ym, emp.id, dnum) + SHIFT_HOURS.get(code, 0)
    from .models import MONTHLY_NORM_HOURS
    norm = MONTHLY_NORM_HOURS.get(emp.rate, 160) * data.settings.overwork_factor
    if hours > norm:
        warns.append(f"{emp.name}: превышение допустимой месячной нагрузки "
                     f"({hours} ч при норме ~{MONTHLY_NORM_HOURS.get(emp.rate, 160)} ч "
                     f"на ставке {emp.rate:g}).")
    return warns


def _old_hours(data: ProjectData, ym: str, emp_id: int, dnum: int) -> int:
    old, _locked = data.get_cell(ym, emp_id, dnum)
    return SHIFT_HOURS.get(old, 0) if old else 0


def _grid_from_data(data: ProjectData, ym: str) -> dict[tuple[int, int], str]:
    grid: dict[tuple[int, int], str] = {}
    cells = data.month_cells(ym)
    for key, val in cells.items():
        try:
            eid_s, d_s = key.split(":")
        except ValueError:
            continue
        if val.get("code"):
            grid[(int(eid_s), int(d_s))] = val["code"]
    return grid


def coverage_report(data: ProjectData, ym: str,
                    grid: dict[tuple[int, int], str]) -> list[str]:
    """Отчёт о покрытии потребности отделения по каждому дню месяца.

    Возвращает список сообщений вида 'день N: врач(ночь) не хватает 1'.
    """
    from .models import PROFESSION_SHORT
    year, month = map(int, ym.split("-"))
    days = month_range(year, month)
    problems: list[str] = []
    emp_by_id = {e.id: e for e in data.employees}
    demand = data.settings.demand
    for day in days:
        counts: dict[str, dict[str, int]] = {
            prof: {"day": 0, "night": 0} for prof in demand}
        for (eid, dn), code in grid.items():
            if dn != day.day:
                continue
            emp = emp_by_id.get(eid)
            if not emp or emp.profession not in counts:
                continue
            c = counts[emp.profession]
            if code in ("Д", "С", "В"):
                c["day"] += 1   # Д/С покрывают день; В засчитывается как дневное присутствие
            elif code == "Н":
                c["day"] += 1
                c["night"] += 1
        for prof, need in demand.items():
            got = counts.get(prof, {"day": 0, "night": 0})
            if got["day"] < need["day"]:
                problems.append(
                    f"{day.strftime('%d.%m')}: {prof} — дневное покрытие "
                    f"{got['day']} из {need['day']}")
            if got["night"] < need["night"]:
                problems.append(
                    f"{day.strftime('%d.%m')}: {prof} — ночное покрытие "
                    f"{got['night']} из {need['night']}")
    return problems
