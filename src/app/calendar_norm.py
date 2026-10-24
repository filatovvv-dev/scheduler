# -*- coding: utf-8 -*-
"""Производственный календарь и расчёт нормы часов (ТЗ v0.2, раздел 3).

Норма часов строится на базе 36-часовой рабочей недели: 7,2 ч в рабочий день;
предпраздничные рабочие дни сокращаются на 1 ч.
"""
from __future__ import annotations

import calendar as _cal
from datetime import date

from .models import (Employee, YearCalendar, fmt_hhmm, is_pre_holiday_date,
                     parse_hhmm, shift_time_range, template_trim_hours)

#: часов в рабочий день при 36-часовой неделе (полная ставка)
HOURS_PER_WORKDAY = 7.2
#: сокращение предпраздничного рабочего дня (при полной ставке) — 1 ч
PRE_HOLIDAY_TRIM_HOURS = 1.0


def get_calendar(data, year: int) -> YearCalendar | None:
    """Календарь за год из настроек (или None, если год не заполнен)."""
    cal = data.settings.production_calendar.get(year) \
        or data.settings.production_calendar.get(str(year))
    if isinstance(cal, YearCalendar):
        return cal
    return None


def is_pre_holiday(data, d: date) -> bool:
    """Является ли день предпраздничным РАБОЧИМ днём (по календарю года)."""
    return is_pre_holiday_date(data, d)


def shift_display_range(data, tpl, day: date) -> tuple[str, str]:
    """Отображаемое время смены шаблона tpl в день day с учётом
    предпраздничного сокращения (ТЗ v0.2, п. 4.2)."""
    trim = template_trim_hours(tpl) if is_pre_holiday(data, day) else 0.0
    return shift_time_range(tpl, trim)


def combined_start_end(data, main_code: str, sec_code: str,
                       day: date) -> tuple[str, str] | None:
    """Время парной смены совмещения в указанный день (пп. 4.2, 4.4):
    начало = конец основной смены (с учётом предпраздничного сокращения),
    конец = начало + сокращённая длительность совмещения."""
    main = data.shift_by_code(main_code)
    sec = data.shift_by_code(sec_code)
    if main is None or sec is None:
        return None
    _, main_end = shift_display_range(data, main, day)
    start_min = parse_hhmm(main_end)
    if start_min is None:
        return None
    ph = is_pre_holiday(data, day)
    dur = float(sec.hours)
    if ph and sec.shortenable:
        dur -= template_trim_hours(sec)
    end_min = start_min + int(round(dur * 60))
    return fmt_hhmm(start_min), fmt_hhmm(end_min % (24 * 60))


def working_days_of_month(data, ym: str) -> list[date]:
    """Рабочие дни месяца по производственному календарю (п. 3.1 ТЗ v0.2):

    будни (пн–пт), не являющиеся праздниками и перенесёнными выходными,
    плюс перенесённые рабочие субботы/воскресенья (если не праздник).
    """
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
    """Предпраздничные дни, попадающие в рабочие дни месяца (п. 3.2)."""
    year, month = map(int, ym.split("-"))
    cal = get_calendar(data, year)
    if not cal:
        return []
    wd = set(working_days_of_month(data, ym))
    return [d for d in cal.pre_holiday_dates
            if d.year == year and d.month == month and d in wd]


def is_pre_holiday(data, d: date) -> bool:
    """Является ли день предпраздничным РАБОЧИМ днём (по календарю года)."""
    return d in pre_holiday_working_days_of_month(data, f"{d.year:04d}-{d.month:02d}")


def monthly_norm_hours(data, rate: float, ym: str) -> float:
    """Норма часов за месяц: rate × (раб.дни × 7,2 − предпраздничные) (п. 3.3)."""
    wd = len(working_days_of_month(data, ym))
    ph = len(pre_holiday_working_days_of_month(data, ym))
    return round(rate * (wd * HOURS_PER_WORKDAY - ph * PRE_HOLIDAY_TRIM_HOURS), 2)


def employee_total_rate(emp: Employee) -> float:
    """Суммарная ставка сотрудника с учётом внутреннего совместительства."""
    r = float(emp.rate or 0)
    if emp.internal_part_time and emp.secondary_rate:
        r += float(emp.secondary_rate)
    return r


def norm_for_employee(data, emp: Employee, ym: str) -> float:
    """Месячная норма часов сотрудника (основная ставка + совмещение)."""
    return monthly_norm_hours(data, employee_total_rate(emp), ym)


def norm_summary_label(data, ym: str) -> str:
    """Подпись под таблицей графика (п. 3.4): 'Норма за месяц: X ч
    (N раб. дней, из них P предпраздничных)' — для полной ставки."""
    wd = len(working_days_of_month(data, ym))
    ph = len(pre_holiday_working_days_of_month(data, ym))
    return (f"Норма за месяц: {monthly_norm_hours(data, 1.0, ym)} ч "
            f"({wd} раб. дней, из них {ph} предпраздничных)")
