# -*- coding: utf-8 -*-
"""Проверки допустимости назначений и корректности ввода (пп. 3.1.4, 3.1.5, 3.2 ТЗ;
дельта ТЗ v0.2 — раздел 6).

Каждая функция возвращает список предупреждений/ошибок (пустой список — всё в порядке).
"""
from __future__ import annotations

from datetime import date

from .calendar_norm import combined_start_end, load_limit_hours
from .scheduler import _adjacent_code, breaks_long_rest
from .models import (
    SHIFT_SLOT_COMBINED, SHIFT_SLOT_DUTY, SHIFT_SLOT_DAY, Employee,
    ProjectData, STATUS_OK, month_range, periods_overlap, PROFESSION_SHORT,
)


def is_night_shift_code(data: ProjectData, code: str | None) -> bool:
    """Код относится к активному шаблону с ночным покрытием (дежурство)."""
    if not code:
        return False
    t = data.shift_by_code(code)
    return bool(t and t.covers_night)


def validate_employee_basic(emp: Employee,
                            data: ProjectData | None = None) -> list[str]:
    """Проверка базовой карточки сотрудника.

    Проверяются ссылка на справочник должностей, внутреннее совместительство
    и согласованность ставки с категорией должности (ТЗ v0.2, пп. 2.1–2.4, 6.2).
    """
    errors = []
    if not (emp.name or "").strip():
        errors.append("Не указано ФИО сотрудника.")
    if emp.profession not in ("врач", "медсестра/медбрат", "санитар",
                              "буфетчик"):
        errors.append("Неверная профессия сотрудника.")
    if emp.rate not in (0.25, 0.5, 0.75, 1.0, 1.5):
        errors.append("Ставка должна быть одной из: 0,25; 0,5; 0,75; 1; 1,5.")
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

        if emp.internal_part_time:
            if emp.secondary_position_id is None:
                errors.append("Внутреннее совместительство: не выбрана вторая "
                              "должность из справочника.")
            if emp.secondary_rate not in (0.25, 0.5):
                errors.append("Внутреннее совместительство допускается только "
                              "на 0,25 или 0,5 ставки.")
            elif float(emp.rate or 0) + float(emp.secondary_rate or 0) > 1.5 + 1e-9:
                errors.append("Суммарная ставка (основная + внутреннее "
                              "совместительство) превышает 1,5 — проверьте.")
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

    # 1.5 Неизвестный код смены (например, остался из схемы v1) — отдельное
    # понятное предупреждение; дальнейшие проверки режима над ним бессмысленны.
    if data.shift_by_code(code) is None:
        warns.append(f"{emp.name}: код смены «{code}» отсутствует в справочнике "
                     "шаблонов (неизвестный код).")
        return warns

    # 2. Допустимость типа смены по режиму работы
    if slot == "sec":
        main_c = _grid_from_data(data, ym, "main").get((emp.id, dnum))
        mtpl = data.shift_by_code(main_c) if main_c else None
        if not main_c:
            warns.append(f"{emp.name}: парная смена совмещения ставится "
                         "только в день, когда есть основная дневная смена.")
        elif mtpl is not None and mtpl.purpose == SHIFT_SLOT_DUTY:
            warns.append(f"{emp.name}: в день дежурства совмещение "
                         "не ставится.")
        tpl = data.shift_by_code(code)
        if tpl is None or tpl.purpose != SHIFT_SLOT_COMBINED:
            warns.append(f"{emp.name}: код «{code}» не является активным "
                         "шаблоном парной смены внутреннего совместительства "
                         "(С0.5/С0.25).")
        elif emp.secondary_rate:
            want = {0.5: "С0.5", 0.25: "С0.25"}.get(float(emp.secondary_rate))
            if want is not None and code != want:
                warns.append(f"{emp.name}: шаблон «{code}» не соответствует "
                             f"ставке совмещения {emp.secondary_rate:g} "
                             "(ожидается С0.5 при 0,5 или С0.25 при 0,25).")
    else:
        if not emp.can_work_on(day):
            warns.append(f"{emp.name}: день вне периода работы сотрудника "
                         "(приём/увольнение/неактивен).")
        elif (emp.day_only and not is_night_shift_code(data, code)
              and not emp.is_working_day_for(data, day)):
            # P0.1: «только дневная работа» — планирование только в рабочие
            # дни производственного календаря (выходные/праздники запрещены)
            warns.append(f"{emp.name}: сотрудник работает только в дневное "
                         "время — назначение недоступно в выходной/"
                         "праздничный день.")
        if code not in emp.allowed_shift_codes(data):
            reasons = []
            if emp.rate in (0.5, 0.75) and code in ("С24", "ПН", "В16"):
                reasons.append(f"при ставке {emp.rate:g} суточные дежурства недопустимы")
            if emp.day_only and code in ("ПН", "В16", "С24"):
                reasons.append("сотрудник работает только в дневное время")
            if emp.no_duty and code in ("С24",):
                reasons.append("суточные дежурства исключены для сотрудника")
            if not reasons:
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
        t = data.shift_by_code(c)
        return bool(t and t.covers_night)

    if slot == "main":
        nxt = grid_codes.get((emp.id, dnum + 1))
        prev = grid_codes.get((emp.id, dnum - 1))
        if dnum == 1:
            prev = _adjacent_code(data, ym, emp.id, 0)
        if dnum == len(month_range(day.year, day.month)):
            nxt = _adjacent_code(data, ym, emp.id, dnum + 1)
        night_now = is_night(code)
        last = len(month_range(day.year, day.month))

        def night_on(d: int) -> bool:
            return is_night(grid_codes.get((emp.id, d)) if 1 <= d <= last
                            else _adjacent_code(data, ym, emp.id, d))

        if night_now and breaks_long_rest(night_on, dnum):
            warns.append(f"{emp.name}: после двух дежурств через сутки нужно "
                         "не меньше двух свободных суток.")
        if night_now:
            if nxt:
                warns.append(f"{emp.name}: после суточного дежурства нельзя работать "
                             "на следующий день.")
            if prev and is_night(prev):
                warns.append(f"{emp.name}: два суточных дежурства подряд недопустимы.")
        elif is_night(prev) or is_night(nxt):
            warns.append(f"{emp.name}: обычную смену нельзя ставить сразу "
                         "после ночного дежурства или накануне него.")

    # 5. Нагрузка по ставке (часы за месяц)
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
    limit = load_limit_hours(data, emp, ym)
    if hours > limit:
        warns.append(f"{emp.name}: превышение допустимой месячной нагрузки "
                     f"({round(hours, 1)} ч при лимите {round(limit, 1)} ч).")
    return warns


def _day_of(ym: str, dnum: int) -> date:
    year, month = map(int, ym.split("-"))
    return date(year, month, min(max(dnum, 1), 31))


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

