# -*- coding: utf-8 -*-
"""Производственный календарь и расчёт нормы часов (ТЗ v0.3)."""
from __future__ import annotations

import calendar as _cal
from datetime import date, timedelta

from .models import (Employee, YearCalendar, fmt_hhmm,
                     is_pre_holiday_date, parse_hhmm, shift_time_range,
                     template_trim_hours,
                     month_range, STATUS_VACATION, STATUS_SICK, STATUS_TRIP)

HOURS_PER_WORKDAY = 7.2
PRE_HOLIDAY_TRIM_HOURS = 1.0
MAX_TOTAL_RATE = 1.5  # 1,0 + совместительство 0,5


def get_calendar(data, year: int) -> YearCalendar | None:
    cal = data.settings.production_calendar.get(year) \
        or data.settings.production_calendar.get(str(year))
    return cal if isinstance(cal, YearCalendar) else None


def is_pre_holiday(data, d: date) -> bool:
    return is_pre_holiday_date(data, d)


def shift_display_range(data, tpl, day: date) -> tuple[str, str]:
    trim = template_trim_hours(tpl) if is_pre_holiday(data, day) else 0.0
    return shift_time_range(tpl, trim)


def combined_start_end(data, main_code: str, sec_code: str, day: date):
    """Начало парной смены = конец основной (с учётом предпраздн. сокращения)."""
    main = data.shift_by_code(main_code)
    sec = data.shift_by_code(sec_code)
    if main is None or sec is None:
        return None
    _, main_end = shift_display_range(data, main, day)
    start_min = parse_hhmm(main_end)
    if start_min is None:
        return None
    dur = float(sec.hours)
    if is_pre_holiday(data, day) and sec.shortenable:
        dur -= template_trim_hours(sec)
    end_min = start_min + int(round(dur * 60))
    return fmt_hhmm(start_min), fmt_hhmm(end_min % (24 * 60))


def working_days_of_month(data, ym: str) -> list[date]:
    year, month = map(int, ym.split("-"))
    cal = get_calendar(data, year)
    holidays = set(cal.holidays) if cal else set()
    days_off = set(cal.transferred_days_off) if cal else set()
    work_sat = set(cal.transferred_working_days) if cal else set()
    result: list[date] = []
    for dnum in range(1, _cal.monthrange(year, month)[1] + 1):
        d = date(year, month, dnum)
        if d in holidays:
            continue
        if d in work_sat:
            result.append(d)
        elif d.weekday() < 5 and d not in days_off:
            result.append(d)
    return result


def pre_holiday_working_days_of_month(data, ym: str) -> list[date]:
    year, month = map(int, ym.split("-"))
    cal = get_calendar(data, year)
    if not cal:
        return []
    wd = set(working_days_of_month(data, ym))
    return [d for d in cal.pre_holiday_dates
            if d.year == year and d.month == month and d in wd]


def monthly_norm_hours(data, rate: float, ym: str,
                       reduction_days=()) -> float:
    """норма = rate × (раб.дни × 7.2 − предпраздн.раб.дни)
    минус rate × (7.2 − 1.0 на предпраздничном) за каждый рабочий день
    отсутствия (reduction_days: отпуск, больничный, командировка;
    X норму не уменьшает)."""
    wd = set(working_days_of_month(data, ym))
    ph = set(pre_holiday_working_days_of_month(data, ym))
    base = len(wd) * HOURS_PER_WORKDAY - len(ph) * PRE_HOLIDAY_TRIM_HOURS
    for d in reduction_days:
        if d in wd:
            base -= HOURS_PER_WORKDAY - (
                PRE_HOLIDAY_TRIM_HOURS if d in ph else 0.0)
    return round(rate * max(base, 0.0), 2)


def absence_reduction_days(emp: Employee, ym: str) -> list[date]:
    """Дни отпуска, больничного и командировки (уменьшают норму)."""
    year, month = map(int, ym.split("-"))
    return [d for d in month_range(year, month)
            if emp.status_on(d) in (STATUS_VACATION, STATUS_SICK, STATUS_TRIP)]


def load_limit_hours(data, emp: Employee, ym: str) -> float:
    """Потолок часов за месяц, общий для всех: норма на 1,5 ставки
    (за вычетом О/бл/К) × overwork_factor, по умолчанию 1,875 нормы."""
    return monthly_norm_hours(
        data, MAX_TOTAL_RATE, ym, absence_reduction_days(emp, ym)
    ) * data.settings.overwork_factor


def employee_total_rate(emp: Employee) -> float:
    r = float(emp.rate or 0)
    if emp.internal_part_time and emp.secondary_rate:
        r += float(emp.secondary_rate)
    return r


def norm_for_employee(data, emp: Employee, ym: str) -> float:
    """Норма по ОСНОВНОЙ ставке за вычетом О/бл/К."""
    return monthly_norm_hours(
        data, emp.rate, ym, absence_reduction_days(emp, ym))


def total_norm_for_employee(data, emp: Employee, ym: str) -> float:
    """Норма по суммарной ставке за вычетом О/бл/К (база лимита нагрузки)."""
    return monthly_norm_hours(
        data, emp.total_rate(), ym, absence_reduction_days(emp, ym))


def norm_display(data, emp: Employee, ym: str) -> float:
    """Базовая норма (справочно, без trip)."""
    return monthly_norm_hours(data, emp.rate, ym)


def norm_summary_label(data, ym: str) -> str:
    wd = len(working_days_of_month(data, ym))
    ph = len(pre_holiday_working_days_of_month(data, ym))
    return (f"Норма за месяц: {monthly_norm_hours(data, 1.0, ym)} ч "
            f"({wd} раб. дней, из них {ph} предпраздничных)")


def night_hours_of_shift(tpl) -> float:
    """Часы в интервале 22:00–06:00."""
    s = parse_hhmm(tpl.start)
    e = parse_hhmm(tpl.end)
    if s is None or e is None:
        return 0.0
    if tpl.overnight or e <= s:
        e += 24 * 60
    total = 0
    for shift in (-1440, 0, 1440):
        ns, ne = 22 * 60 + shift, 30 * 60 + shift
        total += max(0, min(e, ne) - max(s, ns))
    return round(total / 60.0, 2)