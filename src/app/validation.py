# -*- coding: utf-8 -*-
"""Проверки допустимости назначений и корректности ввода (пп. 3.1.4, 3.1.5, 3.2 ТЗ;
дельта ТЗ v0.2 — раздел 6).

Каждая функция возвращает список предупреждений/ошибок (пустой список — всё в порядке).
"""
from __future__ import annotations

from datetime import date

from .calendar_norm import combined_start_end, monthly_norm_hours
from .models import (
    LEGACY_MONTHLY_NORM_HOURS, LEGACY_SHIFT_HOURS, SHIFT_SLOT_DUTY,
    Employee, ProjectData, STATUS_OK, month_range, periods_overlap,
    PROFESSION_SHORT,
)


def validate_employee_basic(emp: Employee,
                            data: ProjectData | None = None) -> list[str]:
    """Проверка базовой карточки сотрудника.

    Если передан ``data`` (проект v0.2), проверяются ссылка на справочник
    должностей, внутреннее совместительство и согласованность ставки с
    категорией должности (ТЗ v0.2, пп. 2.1–2.4, 6.2).
    """
    errors = []
    if not (emp.name or "").strip():
        errors.append("Не указано ФИО сотрудника.")
    if emp.profession not in ("врач", "медсестра/медбрат", "санитар",
                              "буфетчик"):
        errors.append("Неверная профессия сотрудника.")
    if emp.rate not in (0.5, 0.75, 1.0, 1.5):
        errors.append("Ставка должна быть одной из: 0,5; 0,75; 1; 1,5.")
    if emp.hired_from and emp.fired_from and emp.fired_from <= emp.hired_from:
        errors.append("Дата увольнения не может быть раньше даты приёма на работу.")
    if data is not None:
        pos = data.position_by_id(emp.position_id)
        if pos is None:
            errors.append("Должность сотрудника не выбрана из справочника "
                          "(обязательно для версии 0.2).")
        else:
            if not pos.active:
                errors.append(f"Должность «{pos.name}» выведена из эксплуатации — "
                              "выберите другую.")
            if pos.profession != emp.profession:
                errors.append(
                    f"Профессия «{emp.profession}» не соответствует категории "
                    f"должности «{pos.name}» ({pos.profession}).")
            if emp.rate == 1.5 and pos.category != "врач":
                errors.append("Ставка 1,5 допустима только для врачей "
                              "(категория должности «врач»).")
        if emp.internal_part_time:
            if emp.secondary_position_id is None:
                errors.append("Внутреннее совместительство: не выбрана вторая "
                              "должность из справочника.")
            if emp.secondary_rate not in (0.25, 0.5):
                errors.append("Внутреннее совместительство допускается только "
                              "на 0,25 или 0,5 ставки.")
            elif float(emp.rate or 0) + float(emp.secondary_rate or 0) > 1.0 + 1e-9:
                errors.append("Суммарная ставка (основная + внутреннее "
                              "совместительство) не может превышать 1.")
            sec_pos = data.position_by_id(emp.secondary_position_id)
            if sec_pos is not None and not sec_pos.active:
                errors.append(f"Вторая должность «{sec_pos.name}» выведена из "
                              "эксплуатации — выберите другую.")
        elif emp.secondary_position_id is not None or emp.secondary_rate is not None:
            errors.append("Вторая должность/ставка заданы без признака "
                          "внутреннего совместительства.")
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
                     code: str, grid_codes: dict[tuple[int, int], str] | None = None,
                     slot: str = "main") -> list[str]:
    """Проверить назначение смены ``code`` сотруднику ``emp`` на день ``day``.

    :param grid_codes: текущее состояние графика месяца {(emp_id, day_num): code}.
        Если не передан — берётся из ``data``.
    :param slot: 'main' — основная работа, 'sec' — парная смена внутреннего
        совместительства (ТЗ v0.2, п. 6.1).
    Возвращает список предупреждений (пусто — назначение полностью допустимо).
    """
    warns: list[str] = []
    legacy = emp.is_legacy_mode(data)
    if grid_codes is None:
        grid_codes = _grid_from_data(data, ym, "main")
    dnum = day.day

    # 1. Статус дня (отпуск/больничный/не принят/уволен)
    status = emp.status_on(day)
    if status != STATUS_OK:
        from .models import STATUS_NAMES
        warns.append(f"{emp.name}: нельзя ставить смену — день отмечен как "
                     f"«{STATUS_NAMES.get(status, status)}».")
        return warns

    # 2. Допустимость типа смены по режиму работы
    if slot == "sec":
        if legacy:
            warns.append(f"{emp.name}: парные смены внутреннего совместительства "
                         "доступны только в проектах версии 0.2.")
        else:
            main_c = _grid_from_data(data, ym, "main").get((emp.id, dnum))
            mtpl = data.shift_by_code(main_c) if main_c else None
            if not main_c:
                warns.append(f"{emp.name}: парная смена совмещения ставится "
                             "только в день, когда есть основная дневная смена.")
            elif mtpl is not None and mtpl.purpose == SHIFT_SLOT_DUTY:
                warns.append(f"{emp.name}: в день дежурства совмещение "
                             "не ставится.")
            tpl = data.shift_by_code(code)
            if tpl is None or tpl.purpose != SHIFT_SLOT_DAY:
                warns.append(f"{emp.name}: код «{code}» не является активным "
                             "дневным шаблоном смен.")
            elif emp.secondary_rate and abs(tpl.hours -
                                            emp.secondary_rate * 7.2) > 0.01:
                warns.append(f"{emp.name}: шаблон «{code}» не соответствует "
                             f"ставке совмещения {emp.secondary_rate:g} "
                             "(ожидается С0.5 при 0,5 или С0.25 при 0,25).")
    else:
        if code not in emp.allowed_shift_codes(data):
            reasons = []
            if not legacy and emp.rate in (0.5, 0.75) \
                    and code in ("С24", "ПН", "В16"):
                reasons.append(f"при ставке {emp.rate:g} суточные дежурства недопустимы")
            if legacy and emp.rate in (0.5, 0.75) and code == "Н":
                reasons.append(f"при ставке {emp.rate:g} суточные дежурства недопустимы")
            if emp.day_only and code in ("ПН", "В16", "С24", "В", "Н"):
                reasons.append("сотрудник работает только в дневное время")
            if emp.no_duty and code in ("Н", "С24"):
                reasons.append("суточные дежурства исключены для сотрудника")
            if not legacy and code not in emp.allowed_shift_codes(data) \
                    and not reasons:
                reasons.append("смена не подходит к режиму работы/ставке сотрудника")
            warns.append(f"{emp.name}: смена «{code}» недопустима"
                         + (f" ({'; '.join(reasons)})" if reasons else "") + ".")

    # 3. Отсутствие пересечений смен: один сотрудник — одна смена в сутки
    other_same_day = [c for (eid, dn), c in grid_codes.items()
                      if eid == emp.id and dn == dnum and c and c != code]
    if other_same_day and slot == "main":
        warns.append(f"{emp.name}: в этот день уже назначена смена "
                     f"«{other_same_day[0]}» (пересечение смен).")

    # 4. Суточное дежурство: следующий день — отдых
    def is_night(c: str | None) -> bool:
        if not c:
            return False
        if legacy:
            return c == "Н"
        t = data.shift_by_code(c)
        return bool(t and t.covers_night)

    if slot == "main":
        nxt = grid_codes.get((emp.id, dnum + 1))
        prev = grid_codes.get((emp.id, dnum - 1))
        night_now = (is_night(code) if not legacy else code == "Н")
        if night_now:
            if nxt:
                warns.append(f"{emp.name}: после суточного дежурства нельзя работать "
                             "на следующий день.")
            if prev and (prev == "Н" if legacy else is_night(prev)):
                warns.append(f"{emp.name}: два суточных дежурства подряд недопустимы.")
        elif is_night(prev) or is_night(nxt):
            warns.append(f"{emp.name}: обычную смену нельзя ставить сразу "
                         "после ночного дежурства или накануне него.")

    # 5. Нагрузка по ставке (часы за месяц)
    if legacy:
        hours = sum(LEGACY_SHIFT_HOURS.get(c, 0)
                    for (eid, _dn), c in grid_codes.items() if eid == emp.id)
        hours = (hours - _old_hours(data, ym, emp.id, dnum)
                 + LEGACY_SHIFT_HOURS.get(code, 0))
        norm = (LEGACY_MONTHLY_NORM_HOURS.get(emp.rate, 160)
                * data.settings.overwork_factor)
        if hours > norm:
            warns.append(f"{emp.name}: превышение допустимой месячной нагрузки "
                         f"({hours} ч при норме ~"
                         f"{LEGACY_MONTHLY_NORM_HOURS.get(emp.rate, 160)} ч "
                         f"на ставке {emp.rate:g}).")
    else:
        all_main = _grid_from_data(data, ym, "main")
        all_sec = _grid_from_data(data, ym, "sec")
        hours = 0.0
        for (eid, dn), c in all_main.items():
            if eid == emp.id:
                hours += emp.shift_hours(data, c, _day_of(ym, dn))
        for (eid, dn), c in all_sec.items():
            if eid == emp.id:
                hours += emp.shift_hours(data, c, _day_of(ym, dn))
        old_main, _ = data.get_cell(ym, emp.id, dnum, slot="main")
        old_sec, _ = data.get_cell(ym, emp.id, dnum, slot="sec")
        cur_h = emp.shift_hours(data, code, day)
        if slot == "main" and old_main:
            hours -= emp.shift_hours(data, old_main, day)
        if slot == "sec" and old_sec:
            hours -= emp.shift_hours(data, old_sec, day)
        hours += cur_h
        norm = monthly_norm_hours(data, emp.total_rate(), ym)
        limit = norm * data.settings.overwork_factor
        if hours > limit:
            warns.append(f"{emp.name}: превышение допустимой месячной нагрузки "
                         f"({round(hours, 1)} ч при норме {norm} ч "
                         f"на суммарной ставке {emp.total_rate():g}; "
                         "учтено предпраздничное сокращение).")
    return warns


def _day_of(ym: str, dnum: int) -> date:
    year, month = map(int, ym.split("-"))
    return date(year, month, min(max(dnum, 1), 31))


def _old_hours(data: ProjectData, ym: str, emp_id: int, dnum: int) -> int:
    old, _locked = data.get_cell(ym, emp_id, dnum)
    return LEGACY_SHIFT_HOURS.get(old, 0) if old else 0


def _grid_from_data(data: ProjectData, ym: str,
                    slot: str = "main") -> dict[tuple[int, int], str]:
    grid: dict[tuple[int, int], str] = {}
    cells = data.month_cells(ym)
    for key, val in cells.items():
        parts = key.split(":")
        if len(parts) < 2:
            continue
        cur_slot = parts[2] if len(parts) > 2 else "main"
        if cur_slot != slot:
            continue
        try:
            eid_s, d_s = parts[0], parts[1]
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
    year, month = map(int, ym.split("-"))
    days = month_range(year, month)
    problems: list[str] = []
    emp_by_id = {e.id: e for e in data.employees}
    demand = data.settings.demand

    def covers(code: str, kind: str) -> bool:
        if not code:
            return False
        if data.schema_version < 2 or any(
                e.is_legacy_mode(data) for e in emp_by_id.values()):
            # legacy-коды
            if kind == "day":
                return code in ("Д", "С", "В", "Н")
            return code == "Н"
        tpl = data.shift_by_code(code)
        if tpl is None:
            return False
        if kind == "day":
            return True   # любая смена покрывает дневное присутствие
        return tpl.covers_night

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
            if covers(code, "day"):
                c["day"] += 1
            if covers(code, "night"):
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

