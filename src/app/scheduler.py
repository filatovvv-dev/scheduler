# -*- coding: utf-8 -*-
"""Алгоритм автоматического формирования графика (п. 3.1.4 ТЗ).

Подход — последовательное заполнение по дням с эвристическим выбором кандидатов:

* для каждого дня месяца и каждой профессии определяются потребности:
  «дневная» (Д/В) и «ночная» (суточное дежурство Н);
* учитываются базовые ограничения сотрудника: ставка, «только дневная»,
  «исключение суточных дежурств»;
* ночные суточные дежурства планируются на день d и засчитываются в покрытие
  как дня d (вечер/ночь); дневное покрытие формируется сменами Д/В;
* сотрудник не может работать в отпуске/больничном, до приёма на работу и
  после увольнения; после суточного дежурства — выходной;
* нагрузка распределяется равномерно: чем меньше смен/часов у сотрудника
  за месяц относительно его ставки, тем выше его приоритет;
* уже заполненные вручную (заблокированные) ячейки не перезаписываются.

Если полностью покрыть потребность невозможно (мало сотрудников, слишком
жёсткие ограничения), формируется частичный график + список причин.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from .models import (
    Employee, MONTHLY_NORM_HOURS, SHIFT_HOURS, ProjectData, STATUS_OK,
    month_range,
)


@dataclass
class DayNeed:
    """Потребность смены в дне: сколько человек нужно."""
    day_need: dict[str, int] = field(default_factory=dict)     # prof -> кол-во Д/В
    night_need: dict[str, int] = field(default_factory=dict)   # prof -> кол-во Н


def compute_needs(data: ProjectData, ym: str) -> dict[int, DayNeed]:
    """Потребности на каждый день месяца (одинаковы для всех дней)."""
    demand = data.settings.demand
    need = DayNeed(day_need={p: int(v["day"]) for p, v in demand.items()},
                   night_need={p: int(v["night"]) for p, v in demand.items()})
    year, month = map(int, ym.split("-"))
    return {d.day: need for d in month_range(year, month)}


def _working_days_left(emp: Employee, days: list[date], from_idx: int) -> int:
    n = 0
    for d in days[from_idx:]:
        if emp.can_work_on(d) and emp.status_on(d) == STATUS_OK:
            n += 1
    return max(n, 1)


def generate_schedule(data: ProjectData, ym: str,
                      respect_locked: bool = True) -> list[str]:
    """Сформировать график на месяц ``ym`` ('YYYY-MM').

    :param respect_locked: сохранять ли ручные (заблокированные) назначения.
    :return: список предупреждений (непокрытые потребности и т.п.).
    """
    year, month = map(int, ym.split("-"))
    days = month_range(year, month)
    employees = [e for e in data.employees if e.active]

    # 1. Собираем заблокированные (ручные) ячейки — они сохраняются всегда
    cells = data.month_cells(ym)
    locked: dict[tuple[int, int], str] = {}
    for key, val in list(cells.items()):
        try:
            eid_s, d_s = key.split(":")
        except ValueError:
            continue
        if val.get("code") and val.get("locked"):
            locked[(int(eid_s), int(d_s))] = val["code"]

    # 2. Полностью пересчитываем месяц, затем накладываем ручные назначения
    data.clear_month(ym, only_unlocked=False)
    grid: dict[tuple[int, int], str] = {}
    for (eid, dn), code in locked.items():
        grid[(eid, dn)] = code
        data.set_cell(ym, eid, dn, code, locked=True)

    needs = compute_needs(data, ym)
    hours_used: dict[int, float] = {e.id: 0.0 for e in employees}
    shifts_used: dict[int, int] = {e.id: 0 for e in employees}
    last_night: dict[int, int] = {}      # emp_id -> день после Н (нужен отдых)
    pending_warnings: list[str] = []

    # Планируем ночные суточные дежурства ЗАРАНЕЕ на весь месяц (шаг 2),
    # чтобы корректно учитывать запрет работы на следующий день после дежурства.
    night_plan: dict[tuple[int, int], str] = {}
    by_prof_all: dict[str, list[Employee]] = {}
    for e in employees:
        by_prof_all.setdefault(e.profession, []).append(e)

    def _avail(emp: Employee, dnum: int, code: str) -> bool:
        day = days[dnum - 1]
        if not emp.can_work_on(day) or emp.status_on(day) != STATUS_OK:
            return False
        if code not in emp.allowed_shift_codes():
            return False
        if (emp.id, dnum) in grid or (emp.id, dnum) in night_plan:
            return False
        if (emp.id, dnum - 1) in night_plan or \
                (emp.id, dnum + 1) in night_plan:
            return False          # до/после дежурства — отдых
        prev_code = grid.get((emp.id, dnum - 1))
        if code == "Н" and prev_code == "Н":
            return False
        norm = MONTHLY_NORM_HOURS.get(emp.rate, 160) * data.settings.overwork_factor
        used = hours_used.get(emp.id, 0) + SHIFT_HOURS.get(code, 0)
        planned = sum(SHIFT_HOURS.get(c, 0)
                      for (eid, _dn), c in night_plan.items() if eid == emp.id)
        if used + planned > norm:
            return False
        return True

    def _load_metric(emp: Employee) -> float:
        norm = MONTHLY_NORM_HOURS.get(emp.rate, 160)
        planned = sum(SHIFT_HOURS.get(c, 0)
                      for (eid, _dn), c in night_plan.items() if eid == emp.id)
        return (hours_used.get(emp.id, 0) + planned) / max(norm, 1)

    for prof, need in needs.items():
        pass  # потребности одинаковы по дням; см. ниже

    for dnum in range(1, len(days) + 1):
        need = needs[dnum]
        for prof, n_night in need.night_need.items():
            if n_night <= 0:
                continue
            pool = by_prof_all.get(prof, [])
            already = sum(1 for e in pool if grid.get((e.id, dnum)) == "Н"
                          or night_plan.get((e.id, dnum)) == "Н")
            cand = sorted([e for e in pool if _avail(e, dnum, "Н")],
                          key=lambda e: (_load_metric(e), shifts_used.get(e.id, 0),
                                         e.id))
            while already < n_night and cand:
                emp = cand.pop(0)
                night_plan[(emp.id, dnum)] = "Н"
                shifts_used[emp.id] = shifts_used.get(emp.id, 0) + 1
                hours_used[emp.id] = hours_used.get(emp.id, 0) + SHIFT_HOURS["Н"]
                already += 1

    # восстанавливаем учёт заблокированных (ручных) ячеек;
    # если ручное назначение само нарушает ограничения — предупреждаем,
    # но не перезаписываем его (п. 3.1.5 ТЗ)
    for (eid, dn), code in sorted(locked.items()):
        emp = data.employee_by_id(eid)
        if emp is None or dn < 1 or dn > len(days):
            continue
        hours_used[eid] = hours_used.get(eid, 0) + SHIFT_HOURS.get(code, 0)
        shifts_used[eid] = shifts_used.get(eid, 0) + 1
        if code == "Н":
            last_night[eid] = dn + 1
        status = emp.status_on(days[dn - 1])
        if status != STATUS_OK:
            from .models import STATUS_NAMES
            warnings_note = (f"Ручная настройка: сотрудник «{emp.name}», "
                             f"{days[dn - 1].strftime('%d.%m')} — смена назначена "
                             f"в период «{STATUS_NAMES.get(status, status)}».")
            pending_warnings.append(warning_note)
        elif code not in emp.allowed_shift_codes():
            pending_warnings.append(
                f"Ручная настройка: сотрудник «{emp.name}», "
                f"{days[dn - 1].strftime('%d.%m')} — тип смены «{code}» "
                "недопустим по режиму работы сотрудника.")

    warnings: list[str] = list(pending_warnings)

    def available(emp: Employee, dnum: int, code: str) -> bool:
        day = days[dnum - 1]
        if not emp.can_work_on(day) or emp.status_on(day) != STATUS_OK:
            return False
        if code not in emp.allowed_shift_codes():
            return False
        if (emp.id, dnum) in grid:
            return False                                  # одна смена в сутки
        if code == "Н" and (last_night.get(emp.id) or 0) >= dnum:
            return False                                  # отдых после дежурства
        # два рабочих дня подряд с 12-часовыми сменами допускаем,
        # но дежурство накануне — нет
        prev_code = grid.get((emp.id, dnum - 1))
        if code == "Н" and prev_code == "Н":
            return False
        nxt_code = grid.get((emp.id, dnum + 1))
        if code == "Н" and nxt_code:
            return False
        # ограничение нагрузки по ставке
        norm = MONTHLY_NORM_HOURS.get(emp.rate, 160) * data.settings.overwork_factor
        if hours_used.get(emp.id, 0) + SHIFT_HOURS.get(code, 0) > norm:
            return False
        return True

    def priority(emp: Employee, code: str) -> tuple:
        """Меньше значение — выше приоритет. Равномерная нагрузка относительно ставки."""
        norm = MONTHLY_NORM_HOURS.get(emp.rate, 160)
        load = hours_used.get(emp.id, 0) / norm
        return (load, shifts_used.get(emp.id, 0), emp.id)

    by_prof: dict[str, list[Employee]] = {}
    for e in employees:
        by_prof.setdefault(e.profession, []).append(e)

    for idx, day in enumerate(days):
        dnum = day.day
        need = needs[dnum]
        for prof in need.day_need:
            pool = by_prof.get(prof, [])
            # --- сначала планируем суточные дежурства (они покрывают и день, и ночь)
            n_night = need.night_need.get(prof, 0)
            # уже стоят Н в этот день?
            already_n = sum(1 for e in pool if grid.get((e.id, dnum)) == "Н")
            candidates = sorted([e for e in pool if available(e, dnum, "Н")],
                                key=lambda e: priority(e, "Н"))
            while already_n < n_night and candidates:
                emp = candidates.pop(0)
                _assign(grid, hours_used, shifts_used, last_night,
                        emp, dnum, "Н", locked)
                already_n += 1
                # после Н нельзя следующий день — это учтёт available()
            # --- затем дневное покрытие (Д или В чередуются)
            n_day = need.day_need.get(prof, 0)
            already_d = sum(1 for e in pool
                            if grid.get((e.id, dnum)) in ("Д", "В", "С", "Н"))
            cand_day = sorted([e for e in pool
                               if available(e, dnum, "Д") or available(e, dnum, "В")],
                              key=lambda e: min(priority(e, "Д"), priority(e, "В")))
            while already_d < n_day and cand_day:
                emp = cand_day.pop(0)
                # чередуем Д/В по последнему дню сотрудника
                prev = grid.get((emp.id, dnum - 1))
                code = "В" if prev == "Д" and available(emp, dnum, "В") else "Д"
                if not available(emp, dnum, code):
                    alt = "В" if code == "Д" else "Д"
                    if available(emp, dnum, alt):
                        code = alt
                    else:
                        continue
                _assign(grid, hours_used, shifts_used, last_night,
                        emp, dnum, code, locked)
                already_d += 1
            # --- фиксируем непокрытие
            if already_n < n_night:
                warnings.append(
                    f"{day.strftime('%d.%m')}: не удалось обеспечить ночное дежурство "
                    f"({prof}): требуется {n_night}, назначено {already_n}.")
            if already_d < n_day:
                warnings.append(
                    f"{day.strftime('%d.%m')}: не удалось обеспечить дневное покрытие "
                    f"({prof}): требуется {n_day}, назначено {already_d}.")

    # записываем сетку обратно в данные (заблокированные не трогаем)
    for (eid, dnum), code in grid.items():
        if (eid, dnum) in locked:
            continue
        data.set_cell(ym, eid, dnum, code, locked=False)

    return warnings


def _assign(grid, hours_used, shifts_used, last_night,
            emp: Employee, dnum: int, code: str,
            locked: dict[tuple[int, int], str]) -> None:
    grid[(emp.id, dnum)] = code
    hours_used[emp.id] = hours_used.get(emp.id, 0) + SHIFT_HOURS.get(code, 0)
    shifts_used[emp.id] = shifts_used.get(emp.id, 0) + 1
    if code == "Н":
        last_night[emp.id] = dnum + 1
        # день после дежурства должен быть свободен (ручные — не трогаем)
        nxt = (emp.id, dnum + 1)
        if nxt not in locked:
            grid.pop(nxt, None)


def employee_summary(data: ProjectData, ym: str) -> list[dict]:
    """Сводка нагрузки по сотрудникам за месяц (для экспорта и сводного листа)."""
    year, month = map(int, ym.split("-"))
    ndays = len(month_range(year, month))
    result = []
    for e in data.employees:
        if not e.active:
            continue
        counts = {"Д": 0, "В": 0, "Н": 0, "С": 0}
        hours = 0
        for dnum in range(1, ndays + 1):
            code, _locked = data.get_cell(ym, e.id, dnum)
            if code:
                counts[code] = counts.get(code, 0) + 1
                hours += SHIFT_HOURS.get(code, 0)
        total_shifts = sum(counts.values())
        result.append({
            "id": e.id, "name": e.name, "profession": e.profession,
            "position": e.position, "rate": e.rate,
            "shifts": total_shifts, "hours": hours,
            "counts": counts,
            "norm_hours": MONTHLY_NORM_HOURS.get(e.rate, 160),
        })
    return result
