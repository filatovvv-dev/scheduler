# -*- coding: utf-8 -*-
"""Алгоритм автоматического формирования графика (п. 3.1.4 ТЗ).

Двухпроходная эвристика в пределах месяца:

ПРОХОД 1 — суточные дежурства (Н). Для каждой профессии отбираются сотрудники,
которым разрешены суточные дежурства (ставка >= 1, не «только дневная», без
признака «исключение суточных») И которые имеют допуск к работе с
наркотическими и сильнодействующими средствами (п. 2.1 ТЗ). Дежурства
распределяются равномерно по дням с ротацией (через день), после дежурства
предоставляется день отдыха. Если suitable сотрудников нет или их недостаточно,
выдаётся понятное предупреждение, а график формируется частично.

ПРОХОД 2 — дневное покрытие (Д/В/С). Суточное дежурство засчитывается и за
дневное присутствие. Недостающие места заполняются дневными/вечерними сменами;
для ставок 0,5/0,75 при приближении к норме часов используются сокращённые
смены (С). Учитываются отпуска, больничные, даты приёма/увольнения и месячная
норма часов по ставке.

Ручные (заблокированные) ячейки сохраняются и не перезаписываются (п. 3.1.5);
недопустимые ручные назначения помечаются предупреждением.
"""
from __future__ import annotations

from .models import (
    Employee, MONTHLY_NORM_HOURS, SHIFT_HOURS, ProjectData, STATUS_NAMES,
    STATUS_OK, month_range,
)


def compute_needs(data: ProjectData, ym: str) -> dict[str, dict[str, int]]:
    """Потребность отделения (одинакова для всех дней месяца)."""
    return data.settings.demand


def generate_schedule(data: ProjectData, ym: str,
                      respect_locked: bool = True) -> list[str]:
    """Сформировать график на месяц ``ym`` ('YYYY-MM').

    :param respect_locked: сохранять ли ручные (заблокированные) назначения.
    :return: список предупреждений (непокрытые потребности и т.п.).
    """
    year, month = map(int, ym.split("-"))
    days = month_range(year, month)
    ndays = len(days)
    employees = [e for e in data.employees if e.active]
    demand = compute_needs(data, ym)
    warnings: list[str] = []

    # ---- 1. Ручные (заблокированные) ячейки --------------------------------
    cells = data.month_cells(ym)
    locked: dict[tuple[int, int], str] = {}
    if respect_locked:
        for key, val in list(cells.items()):
            try:
                eid_s, d_s = key.split(":")
            except ValueError:
                continue
            if val.get("code") and val.get("locked"):
                locked[(int(eid_s), int(d_s))] = val["code"]

    # ---- 2. Полный пересчёт месяца; ручные назначения остаются -------------
    data.clear_month(ym, only_unlocked=False)
    grid: dict[tuple[int, int], str] = dict(locked)

    hours_used: dict[int, float] = {e.id: 0.0 for e in employees}
    shifts_used: dict[int, int] = {e.id: 0 for e in employees}
    emp_by_id = {e.id: e for e in employees}

    def note(msg: str) -> None:
        warnings.append(msg)

    for (eid, dn), code in sorted(locked.items()):
        emp = emp_by_id.get(eid)
        if emp is None or not (1 <= dn <= ndays):
            continue
        hours_used[eid] += SHIFT_HOURS.get(code, 0)
        shifts_used[eid] += 1
        day = days[dn - 1]
        status = emp.status_on(day)
        if status != STATUS_OK:
            note(f"Ручная настройка: сотрудник «{emp.name}», "
                 f"{day.strftime('%d.%m')} — смена назначена в период "
                 f"«{STATUS_NAMES.get(status, status)}».")
        elif code not in emp.allowed_shift_codes():
            note(f"Ручная настройка: сотрудник «{emp.name}», "
                 f"{day.strftime('%d.%m')} — тип смены «{code}» недопустим "
                 "по режиму работы сотрудника.")

    def norm_of(emp: Employee) -> float:
        return (MONTHLY_NORM_HOURS.get(emp.rate, 160)
                * data.settings.overwork_factor)

    def load_ratio(emp: Employee) -> float:
        norm = MONTHLY_NORM_HOURS.get(emp.rate, 160)
        return hours_used[emp.id] / max(norm, 1)

    def is_eve(dnum: int) -> bool:
        """Забронирован ли день ``dnum`` как канун чьего-то дежурства.

        День d является «кануном», если для какого-либо дежурного сотрудника
        его слот ротации приходится на d+1: ((d+1-1-slot) % step)==0, т.е.
        (d - slot) % step == 0. В такие дни профессии дневные смены не
        ставятся — они нужны для бесперебойной ротации суточных дежурств.
        """
        for eid, (slot, step) in slot_info.items():
            if dnum >= 1 and (dnum - slot) % step == 0:
                return True
        return False

    def can_take(emp: Employee, dnum: int, code: str) -> bool:
        """Можно ли поставить сотруднику смену ``code`` в день ``dnum``."""
        day = days[dnum - 1]
        if not emp.can_work_on(day) or emp.status_on(day) != STATUS_OK:
            return False
        if code not in emp.allowed_shift_codes():
            return False
        if (emp.id, dnum) in grid:
            return False
        prev_code = grid.get((emp.id, dnum - 1))
        nxt_code = grid.get((emp.id, dnum + 1))
        prev_code = grid.get((emp.id, dnum - 1))
        nxt_code = grid.get((emp.id, dnum + 1))
        if code == "Н":
            # суточное дежурство: предыдущий и следующий дни должны быть
            # свободны (24 ч работы + обязательный день отдыха).
            # Исключение — «канун» собственного слота ротации: этот день
            # зарезервирован за нами и дневные смены в него не ставятся.
            if prev_code or (nxt_code and not is_eve(dnum + 1)):
                return False
        else:
            # обычную смену нельзя ставить ни до, ни после суточного дежурства
            if prev_code == "Н" or nxt_code == "Н":
                return False
            # и нельзя занимать канун предстоящего дежурства этого сотрудника
            if is_eve(dnum + 1):
                return False
        if hours_used[emp.id] + SHIFT_HOURS.get(code, 0) > norm_of(emp):
            return False
        return True

    def assign(emp: Employee, dnum: int, code: str) -> None:
        grid[(emp.id, dnum)] = code
        hours_used[emp.id] += SHIFT_HOURS[code]
        shifts_used[emp.id] += 1

    by_prof: dict[str, list[Employee]] = {}
    for e in employees:
        by_prof.setdefault(e.profession, []).append(e)

    # Слоты ротации суточных дежурств: для каждой профессии с ночной
    # потребностью n_nightcandidate-сотрудники (допуск к Н + наркотики)
    # занимают циклические слоты; день d — «слотовый» для сотрудника с
    # номером s, если (d-1-s) % (2*n_night) == 0. В слотовый день сотрудник
    # отдыхает накануне дежурства — дневные смены ему не ставятся.
    slot_info: dict[int, tuple[int, int]] = {}   # emp_id -> (slot, step)
    for prof, need in demand.items():
        n_night = int(need.get("night", 0))
        if n_night <= 0:
            continue
        pool = [e for e in by_prof.get(prof, [])
                if "Н" in e.allowed_shift_codes() and e.narcotics_access]
        step = 2 * n_night
        for i, e in enumerate(pool):
            slot_info[e.id] = (i, step)

    # ================= ПРОХОД 1: суточные дежурства (Н) =====================
    # Дежурство Н покрывает и день, и ночь. После Н обязателен день отдыха,
    # поэтому один сотрудник может вести дежурства не чаще одного раза в два
    # дня. Потребность n_night в сутки закрывается ротацией сотрудников со
    # сдвигом старта; если людей не хватает — выдаём предупреждение и
    # максимально заполняем график.
    for prof, need in demand.items():
        n_night = int(need.get("night", 0))
        if n_night <= 0:
            continue
        pool = [e for e in by_prof.get(prof, [])
                if "Н" in e.allowed_shift_codes() and e.narcotics_access]
        if not pool:
            note(f"({prof}): нет сотрудников с допуском к наркотическим "
                 "средствам и правом на суточные дежурства — ночное покрытие "
                 "обеспечить некому.")
            continue
        short_days = 0
        duty_count: dict[int, int] = {e.id: 0 for e in pool}
        # Ротация: сотрудник дежурит не чаще одного раза в 2*n_night дней,
        # старт каждого смещён на его порядковый номер — так закрываются все
        # сутки месяца. В «слотовые» дни профессии дневные смены не ставятся
        # (см. pass 2), поэтому соседние с дежурством дни остаются свободными.
        step = 2 * n_night
        slot_of = {e.id: i for i, e in enumerate(pool)}
        for dnum in range(1, ndays + 1):
            # в этот день дежурят сотрудники, чей слот приходится на канун
            ideal = [e for e in pool
                     if (dnum - slot_of[e.id]) % step == 0
                     and can_take(e, dnum, "Н")]
            ideal.sort(key=lambda e: (duty_count[e.id], load_ratio(e), e.id))
            chosen = ideal[:n_night]
            for emp in chosen:
                assign(emp, dnum, "Н")
                duty_count[emp.id] += 1
            already = len(chosen)
            if already < n_night:
                # добора нет? пробуем любого доступного (сбой графика лучше
                # пустой ночи), но это может стоить следующего дежурства
                extra = [e for e in pool if e not in chosen
                         and can_take(e, dnum, "Н")]
                extra.sort(key=lambda e: (duty_count[e.id], load_ratio(e), e.id))
                while already < n_night and extra:
                    emp = extra.pop(0)
                    assign(emp, dnum, "Н")
                    duty_count[emp.id] += 1
                    already += 1
            if already < n_night:
                short_days += 1
                note(f"{days[dnum-1].strftime('%d.%m')}: не удалось обеспечить "
                     f"ночное дежурство ({prof}): требуется {n_night}, "
                     f"назначено {already}.")
        min_pool = 2 * n_night
        if short_days and len(pool) < min_pool:
            note(f"({prof}): для круглосуточного покрытия не хватает сотрудников "
                 f"— нужно минимум {min_pool} с допуском к суточным дежурствам, "
                 f"доступно {len(pool)}.")

    # ================= ПРОХОД 2: дневное покрытие (Д/В/С) ====================
    for prof, need in demand.items():
        n_day = int(need.get("day", 0))
        if n_day <= 0:
            continue
        pool = by_prof.get(prof, [])
        for dnum in range(1, ndays + 1):
            # Н уже покрывает и дневное присутствие
            already = sum(1 for e in pool if grid.get((e.id, dnum)))

            cand = [e for e in pool
                    if can_take(e, dnum, "Д") or can_take(e, dnum, "В")
                    or can_take(e, dnum, "С")]
            cand.sort(key=lambda e: (load_ratio(e), shifts_used[e.id], e.id))
            while already < n_day and cand:
                emp = cand.pop(0)
                prev_code = grid.get((emp.id, dnum - 1))
                order = ["Д", "В", "С"]
                if prev_code == "Д":
                    order = ["В", "Д", "С"]
                elif emp.rate in (0.5, 0.75) and load_ratio(emp) > 0.7:
                    order = ["С", "Д", "В"]
                chosen = next((c for c in order if can_take(emp, dnum, c)), None)
                if chosen is None:
                    continue
                assign(emp, dnum, chosen)
                already += 1
            if already < n_day:
                note(f"{days[dnum-1].strftime('%d.%m')}: не удалось обеспечить "
                     f"дневное покрытие ({prof}): требуется {n_day}, "
                     f"назначено {already}.")

    # ================= запись результата ======================================
    for (eid, dnum), code in grid.items():
        if (eid, dnum) in locked:
            continue
        data.set_cell(ym, eid, dnum, code, locked=False)
    for (eid, dnum), code in locked.items():
        data.set_cell(ym, eid, dnum, code, locked=True)

    return warnings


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
