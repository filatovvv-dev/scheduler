# -*- coding: utf-8 -*-
"""Алгоритм автоматического формирования графика (ТЗ v0.1 п. 3.1.4 +
дельта ТЗ v0.2, раздел 5).

Двухпроходная эвристика в пределах месяца:

ПРОХОД 1 — ночные дежурства (С24/ПН и т.п.). Право на дежурства определяется
должностью сотрудника (Position.can_do_shifts) с возможностью индивидуального
переопределения (Employee.can_do_shifts_override), признаком «исключение
суточных» и допуском к наркотическим средствам (ТЗ v0.2, п. 5.2). Дежурства
распределяются равномерно по дням с ротацией; после суточного дежурства
предоставляется день отдыха. Нехватка людей честно отмечается предупреждением.

ПРОХОД 2 — дневное покрытие шаблонами смен (Д1, Д0.75, Д0.5 и др., п. 4.1).
Дежурство засчитывается и за дневное присутствие. Учитываются отпуска,
больничные, даты приёма/увольнения и месячная норма часов по производственному
календарю (п. 3.3): rate × (раб.дни × 7,2 − предпраздничные).

ПРОХОД 3 (v0.2, пп. 4.4, 5.3) — внутреннее совместительство: сотрудникам со
ставкой 1.0 + 0.5/0.25 в дни основной дневной смены в слот «sec» ставится
парная смена С0.5/С0.25 (в отпуске/больничном — обе ячейки пусты).

Ручные (заблокированные) ячейки сохраняются и не перезаписываются (п. 3.1.5);
недопустимые ручные назначения помечаются предупреждением.

Legacy-режим (проекты без справочника должностей, v0.1): используются старые
коды Д/В/Н/С и константные нормы часов — для совместимости прежних тестов.
"""
from __future__ import annotations

from .calendar_norm import monthly_norm_hours
from .models import (
    LEGACY_MONTHLY_NORM_HOURS, LEGACY_SHIFT_HOURS, SHIFT_SLOT_COMBINED,
    SHIFT_SLOT_DUTY, Employee, ProjectData, STATUS_NAMES, STATUS_OK,
    month_range,
)

#: максимальное число последовательных рабочих дней (ТЗ v0.2, п. 5.7)
MAX_CONSECUTIVE_WORK_DAYS = 6


def compute_needs(data: ProjectData, ym: str) -> dict[str, dict[str, int]]:
    """Потребность отделения (одинакова для всех дней месяца).

    Legacy-проекты (v0.1) используют три прежние профессии — потребность по
    «буфетчику» игнорируется, если штат таких сотрудников не содержит
    (иначе генератор честно предупредит о пустой должности в старом проекте).
    """
    demand = data.settings.demand
    if _is_legacy_cached(data):
        profs = {e.profession for e in data.employees if e.active}
        demand = {p: v for p, v in demand.items() if p in profs}
    return demand


def _project_is_legacy(data: ProjectData) -> bool:
    """True, если ни один активный сотрудник не ссылается на справочник
    должностей (проект в формате v0.1)."""
    emps = [e for e in data.employees if e.active]
    if not emps:
        return True
    return all(e.is_legacy_mode(data) for e in emps)


def _is_legacy_cached(data: ProjectData) -> bool:
    """Кэш результата _project_is_legacy на уровне объекта данных (P2):
    сбрасывается при изменении состава сотрудников или их свойств."""
    emps = tuple(data.employees)
    key = (id(data), len(emps), sum(1 for e in emps if e.active),
           hash(tuple((e.position_id, e.profession) for e in emps)))
    cache = getattr(data, "_legacy_cache", None)
    if cache and cache[0] == key:
        return cache[1]
    val = _project_is_legacy(data)
    try:
        data._legacy_cache = (key, val)
    except Exception:  # noqa: BLE001
        pass
    return val


def _norm_base_for(data: ProjectData, emp: Employee, ym: str,
                   legacy: bool) -> float:
    """Месячная норма часов (без коэффициента переработки)."""
    if legacy:
        return LEGACY_MONTHLY_NORM_HOURS.get(emp.rate, 160)
    return monthly_norm_hours(data, emp.total_rate(), ym)


def secondary_pair_codes(data: ProjectData) -> tuple[str, ...]:
    """Активные парные шаблоны совмещения (С0.5/С0.25)."""
    out = []
    for t in data.settings.shift_templates:
        if t.active and t.purpose == SHIFT_SLOT_COMBINED:
            out.append(t.code)
    return tuple(out)


def is_day_code_v2(data: ProjectData, code: str) -> bool:
    """Код — обычная дневная смена (не дежурство) в схеме v2."""
    tpl = data.shift_template_by_code(code)
    return tpl is not None and tpl.purpose != SHIFT_SLOT_DUTY


def apply_secondary_pairs(data: ProjectData, ym: str) -> list[str]:
    """Расставить парные смены внутреннего совместительства (пп. 4.4, 5.3)
    по уже сохранённому месячному графику (используется GUI после ручной
    корректировки основной смены и мастером при необходимости).

    Правила:
    • парная смена ставится только в день обычной дневной основной смены;
    • в день дежурства (ПД/ПН/С24/В16) совмещение не ставится и старое
      снимается;
    • отпуск/больничный/выходной сотрудника снимают обе смены;
    • заблокированные вручную ячейки 'sec' не трогаются;
    • часы считаются с предпраздничным сокращением, контроль —
      норма × overwork_factor.
    Возвращает список предупреждений.
    """
    warnings: list[str] = []
    if _is_legacy_cached(data):
        return warnings
    year, month = map(int, ym.split("-"))
    days_ = month_range(year, month)
    ndays = len(days_)
    pairs = secondary_pair_codes(data)
    employees = [e for e in data.employees if e.active]
    for emp in employees:
        split_rows = (emp.internal_part_time
                      and emp.secondary_position_id is not None
                      and emp.secondary_rate)
        norm_max = (_norm_base_for(data, emp, ym, False)
                    * data.settings.overwork_factor)
        for dnum in range(1, ndays + 1):
            day = days_[dnum - 1]
            main_code, _ml = data.get_cell(ym, emp.id, dnum, slot="main")
            sec_code, sec_locked = data.get_cell(ym, emp.id, dnum, slot="sec")
            ok_day = (emp.can_work_on(day)
                      and emp.status_on(day) == STATUS_OK)
            # суммарные часы месяца (оба слота)
            def month_hours() -> float:
                tot = 0.0
                for dn in range(1, ndays + 1):
                    dd = days_[dn - 1]
                    mc, _ = data.get_cell(ym, emp.id, dn, slot="main")
                    sc, _ = data.get_cell(ym, emp.id, dn, slot="sec")
                    if mc:
                        tot += emp.shift_hours(data, mc, dd)
                    if sc:
                        tot += emp.shift_hours(data, sc, dd)
                return tot
            want_sec: str | None = None
            if split_rows and ok_day and main_code:
                tpl = data.shift_template_by_code(main_code)
                if tpl is not None and tpl.purpose != SHIFT_SLOT_DUTY \
                        and is_day_code_v2(data, main_code):
                    want_sec = emp.combined_code(data)
                    if want_sec is None:
                        warnings.append(
                            f"{emp.name}: {day:%d.%m} — внутреннее "
                            "совместительство: нет активного шаблона парной "
                            "смены (С0.5/С0.25).")
            if sec_code and sec_locked:
                continue          # ручная блокировка парной ячейки
            if sec_code and sec_code != want_sec:
                data.set_cell(ym, emp.id, dnum, None, slot="sec")
            if want_sec and sec_code is None:
                stpl = data.shift_template_by_code(want_sec)
                if stpl is None:
                    continue
                # соседние дни: отдых после дежурств обязателен (оба слота)
                blocked = False
                for nd in (dnum - 1, dnum + 1):
                    if not (1 <= nd <= ndays):
                        continue
                    for s in ("main", "sec"):
                        c, _l = data.get_cell(ym, emp.id, nd, slot=s)
                        tn = data.shift_template_by_code(c) if c else None
                        if tn is not None and tn.covers_night:
                            blocked = True
                if blocked:
                    warnings.append(
                        f"{emp.name}: {day:%d.%m} — совмещение "
                        f"{want_sec} не поставлено: день отдыха после "
                        "дежурства.")
                    continue
                if month_hours() + emp.shift_hours(data, want_sec, day) \
                        > norm_max + 1e-9:
                    warnings.append(
                        f"{emp.name}: {day:%d.%m} — совмещение "
                        f"{emp.secondary_rate:g} не поместилось в норму.")
                    continue
                data.set_cell(ym, emp.id, dnum, want_sec, slot="sec")
    return warnings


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
    legacy = _is_legacy_cached(data)

    # ---- 1. Ручные (заблокированные) ячейки --------------------------------
    cells = data.month_cells(ym)
    locked: dict[tuple[int, int, str], str] = {}
    if respect_locked:
        for key, val in list(cells.items()):
            parts = key.split(":")
            if len(parts) < 2:
                continue
            slot = parts[2] if len(parts) > 2 else "main"
            try:
                eid, dnum = int(parts[0]), int(parts[1])
            except ValueError:
                continue
            if val.get("code") and val.get("locked"):
                locked[(eid, dnum, slot)] = val["code"]

    # ---- 2. Полный пересчёт месяца; ручные назначения остаются -------------
    data.clear_month(ym, only_unlocked=False)
    grid: dict[tuple[int, int, str], str] = dict(locked)

    hours_used: dict[int, float] = {e.id: 0.0 for e in employees}
    shifts_used: dict[int, int] = {e.id: 0 for e in employees}
    emp_by_id = {e.id: e for e in employees}

    def note(msg: str) -> None:
        warnings.append(msg)

    def code_hours(emp: Employee, code: str, dnum: int) -> float:
        """Часы смены кода в день dnum (с предпраздничным сокращением)."""
        return emp.shift_hours(data, code, days[dnum - 1])

    def occupied(emp_id: int, dnum: int) -> list[str]:
        """Коды смен сотрудника в день (оба слота)."""
        out = []
        for slot in ("main", "sec"):
            c = grid.get((emp_id, dnum, slot))
            if c:
                out.append(c)
        return out

    def is_night_code(code: str | None) -> bool:
        """Ночное/суточное покрытие (нельзя ставить рядом обычную смену)."""
        if not code:
            return False
        if legacy:
            return code == "Н"
        tpl = data.shift_by_code(code)
        return bool(tpl and tpl.covers_night)

    for (eid, dn, slot), code in sorted(locked.items()):
        emp = emp_by_id.get(eid)
        if emp is None or not (1 <= dn <= ndays):
            continue
        hours_used[eid] += code_hours(emp, code, dn)
        shifts_used[eid] += 1
        day = days[dn - 1]
        status = emp.status_on(day)
        if status != STATUS_OK:
            note(f"Ручная настройка: сотрудник «{emp.name}», "
                 f"{day.strftime('%d.%m')} — смена назначена в период "
                 f"«{STATUS_NAMES.get(status, status)}».")
        elif slot == "main" and code not in emp.allowed_shift_codes(data):
            note(f"Ручная настройка: сотрудник «{emp.name}», "
                 f"{day.strftime('%d.%m')} — тип смены «{code}» недопустим "
                 "по режиму работы сотрудника.")

    def norm_base(emp: Employee) -> float:
        """Месячная норма часов (без коэффициента переработки)."""
        if legacy:
            return LEGACY_MONTHLY_NORM_HOURS.get(emp.rate, 160)
        return monthly_norm_hours(data, emp.total_rate(), ym)

    def norm_of(emp: Employee) -> float:
        """Допустимый максимум часов за месяц (норма × overwork_factor)."""
        return norm_base(emp) * data.settings.overwork_factor

    def load_ratio(emp: Employee) -> float:
        return hours_used[emp.id] / max(norm_base(emp), 1)

    def is_slot_day(emp_id: int, dnum: int) -> bool:
        """День ``dnum`` — слот ротации (день дежурства) данного сотрудника."""
        info = slot_info.get(emp_id)
        if info is None:
            return False
        slot, step = info
        return dnum >= 1 and (dnum - 1 - slot) % step == 0

    def duty_code_for(emp: Employee) -> str | None:
        """Основной код дежурства сотрудника (сутки предпочтительны)."""
        codes = emp.duty_codes(data)
        if not codes:
            return None
        if legacy:
            return "Н" if "Н" in codes else None
        for prefer in ("С24", "ПН", "ПД", "В16"):
            if prefer in codes:
                return prefer
        return codes[0]

    def rest_ok(emp_id: int, dnum: int, new_codes: tuple[str, ...],
                exclude_slot: str | None = None) -> bool:
        """Проверка дней отдыха вокруг дежурств с учётом обоих слотов.

        Правило: после суточного/ночного дежурства (в любом слоте, включая
        парное совмещение в тот же день) следующий день полностью свободен;
        перед дежурством — тоже. ``exclude_slot`` — слот проверяемой новой
        смены (его ещё нет в сетке).
        """
        night_prev = any(is_night_code(grid.get((emp_id, dnum - 1, s)))
                         for s in ("main", "sec"))
        night_next = any(is_night_code(grid.get((emp_id, dnum + 1, s)))
                         for s in ("main", "sec"))
        if night_prev or night_next:
            return False
        if any(is_night_code(c) for c in new_codes):
            # само дежурство: соседние дни должны быть полностью свободны
            for nd in (dnum - 1, dnum + 1):
                for s in ("main", "sec"):
                    if s == exclude_slot and nd == dnum:
                        continue
                    if grid.get((emp_id, nd, s)):
                        return False
        return True

    def can_take(emp: Employee, dnum: int, code: str,
                 slot: str = "main") -> bool:
        """Можно ли поставить сотруднику смену ``code`` в день ``dnum``."""
        day = days[dnum - 1]
        if not emp.can_work_on(day) or emp.status_on(day) != STATUS_OK:
            return False
        # «только дневная работа» — не планируется в выходные/праздники (P0.1);
        # дежурства с ночным покрытием это ограничение не снимают
        if not is_night_code(code) and not emp.is_working_day_for(data, day):
            return False
        if (emp.id, dnum, slot) in grid:
            return False
        prev_main = grid.get((emp.id, dnum - 1, "main"))
        nxt_main = grid.get((emp.id, dnum + 1, "main"))
        if slot == "sec":
            # парная смена совмещения — только в день обычной дневной смены
            main_c = grid.get((emp.id, dnum, "main"))
            if not main_c:
                return False
            mtpl = None if legacy else data.shift_by_code(main_c)
            if mtpl is not None and mtpl.purpose == SHIFT_SLOT_DUTY:
                return False
            if legacy:
                return False
            stpl = data.shift_by_code(code)
            if stpl is None:
                return False
            if hours_used[emp.id] + code_hours(emp, code, dnum) > norm_of(emp):
                return False
            # отдых до/после дежурств — с учётом обоих слотов
            if not rest_ok(emp.id, dnum, (code,), exclude_slot="sec"):
                return False
            return True
        if code not in emp.allowed_shift_codes(data):
            return False
        # сотрудники «только дневная работа» работают исключительно в
        # рабочие дни производственного календаря (не в выходные,
        # праздники и перенесённые выходные; предпраздничные — разрешены)
        if not legacy and emp.day_only and not is_night_code(code):
            cal = data.settings.production_calendar.get(day.year)
            if day.weekday() >= 5:
                return False
            if cal is not None:
                if day in cal.holidays or day in cal.transferred_days_off:
                    return False
            elif day.weekday() >= 5:
                return False
        night = is_night_code(code)
        if night:
            # суточное дежурство: предыдущий и следующий дни должны быть
            # свободны в обоих слотах (24 ч работы + обязательный отдых)
            if not rest_ok(emp.id, dnum, (code,), exclude_slot=slot):
                return False
            if occupied(emp.id, dnum):
                return False
        else:
            # обычную смену нельзя ставить ни до, ни после ночного дежурства
            # (проверка — по обоим слотам)
            if not rest_ok(emp.id, dnum, (code,), exclude_slot=slot):
                return False
            # и нельзя занимать канун собственного предстоящего дежурства:
            # этот день зарезервирован за ротацией данного сотрудника
            if is_slot_day(emp.id, dnum + 1):
                return False
        if hours_used[emp.id] + code_hours(emp, code, dnum) > norm_of(emp):
            return False
        return True

    def assign(emp: Employee, dnum: int, code: str,
               slot: str = "main") -> None:
        grid[(emp.id, dnum, slot)] = code
        hours_used[emp.id] += code_hours(emp, code, dnum)
        shifts_used[emp.id] += 1

    by_prof: dict[str, list[Employee]] = {}
    for e in employees:
        by_prof.setdefault(e.profession, []).append(e)

    def duty_pool(prof: str) -> list[Employee]:
        """Кандидаты на ночные дежурства профессии: право по должности
        (или override), допуск к наркотическим средствам."""
        pool = []
        for e in by_prof.get(prof, []):
            if not e.narcotics_access:
                continue
            if duty_code_for(e) is None:
                continue
            pool.append(e)
        return pool

    # Слоты ротации дежурств: кандидаты профессии занимают циклические слоты;
    # день d — «слотовый» (день дежурства) для сотрудника с номером s, если
    # (d-1-s) % step == 0. Шаг ротации = len(pool): при len(pool) >= 2*n_night
    # это даёт равномерное распределение без наложений слотов и обязательных
    # дней отдыха. Накануне своего слотового дня сотрудник дневные смены не
    # получает (см. can_take/is_slot_day).
    slot_info: dict[int, tuple[int, int]] = {}   # emp_id -> (slot, step)
    for prof, need in demand.items():
        n_night = int(need.get("night", 0))
        if n_night <= 0:
            continue
        pool = duty_pool(prof)
        if not pool:
            continue
        step = len(pool)
        for i, e in enumerate(pool):
            slot_info[e.id] = (i, step)

    def chosen_code_is_day(code: str) -> bool:
        """Код — обычная дневная смена (не дежурство)."""
        return bool(code) and not is_night_code(code)

    def add_secondary_pair(emp: Employee, dnum: int) -> None:
        """Поставить парную смену внутреннего совместительства в slot='sec'."""
        if legacy or not (emp.internal_part_time
                          and emp.secondary_position_id is not None
                          and emp.secondary_rate):
            return
        main_c = grid.get((emp.id, dnum, "main"))
        if not main_c or is_night_code(main_c):
            return
        sec = emp.combined_code(data)
        if sec is None:
            return
        if can_take(emp, dnum, sec, slot="sec"):
            assign(emp, dnum, sec, slot="sec")

    # ================= ПРОХОД 1: ночные дежурства ============================
    # Дежурство покрывает и день, и ночь. После суточного дежурства обязателен
    # день отдыха, поэтому один сотрудник может дежурить не чаще раза в два
    # дня. Потребность n_night закрывается ротацией со сдвигом старта; если
    # людей не хватает — выдаём предупреждение и максимально заполняем график.
    # Н ставится ТОЛЬКО в слотовые дни ротации (догон вне слота ломает
    # ротацию), непокрытая ночь честно отмечается предупреждением.
    for prof, need in demand.items():
        n_night = int(need.get("night", 0))
        if n_night <= 0:
            continue
        pool = duty_pool(prof)
        if not pool:
            note(f"({prof}): нет сотрудников с правом на суточные дежурства "
                 "(по должности) и допуском к наркотическим средствам — "
                 "ночное покрытие обеспечить некому.")
            continue
        short_days = 0
        step = len(pool)
        slot_of = {e.id: i for i, e in enumerate(pool)}
        for dnum in range(1, ndays + 1):
            assigned = 0
            for emp in pool:
                if assigned >= n_night:
                    break
                if (dnum - 1 - slot_of[emp.id]) % step != 0:
                    continue
                dcode = duty_code_for(emp)
                if dcode and can_take(emp, dnum, dcode):
                    assign(emp, dnum, dcode)
                    assigned += 1
            if assigned < n_night:
                short_days += 1
                note(f"{days[dnum-1].strftime('%d.%m')}: не удалось обеспечить "
                     f"ночное дежурство ({prof}): требуется {n_night}, "
                     f"назначено {assigned}.")
        min_pool = 2 * n_night
        if short_days and len(pool) < min_pool:
            note(f"({prof}): для круглосуточного покрытия не хватает сотрудников "
                 f"— нужно минимум {min_pool} с правом на суточные дежурства, "
                 f"доступно {len(pool)}.")

    # ================= ПРОХОД 2: дневное покрытие ============================
    for prof, need in demand.items():
        n_day = int(need.get("day", 0))
        if n_day <= 0:
            continue
        pool = by_prof.get(prof, [])
        for dnum in range(1, ndays + 1):
            # ночное дежурство уже покрывает и дневное присутствие
            already = sum(1 for e in pool if grid.get((e.id, dnum, "main")))
            options: dict[int, list[str]] = {}
            cand = []
            for e in pool:
                opts = [c for c in e.allowed_day_codes(data)
                        if can_take(e, dnum, c)]
                if opts:
                    options[e.id] = opts
                    cand.append(e)
            cand.sort(key=lambda e: (load_ratio(e), shifts_used[e.id], e.id))
            while already < n_day and cand:
                emp = cand.pop(0)
                opts = options.get(emp.id, [])
                if legacy:
                    order = ["Д", "В", "С"]
                    if grid.get((emp.id, dnum - 1, "main")) == "Д":
                        order = ["В", "Д", "С"]
                    elif emp.rate in (0.5, 0.75) and load_ratio(emp) > 0.7:
                        order = ["С", "Д", "В"]
                    order = [c for c in order if c in opts] or opts
                else:
                    order = sorted(
                        opts,
                        key=lambda c: -(data.shift_by_code(c).hours
                                        if data.shift_by_code(c) else 0))
                    if load_ratio(emp) > 0.7 and emp.rate in (0.5, 0.75):
                        order = sorted(
                            opts,
                            key=lambda c: (data.shift_by_code(c).hours
                                           if data.shift_by_code(c) else 0))
                chosen = next((c for c in order if can_take(emp, dnum, c)), None)
                if chosen is None:
                    continue
                assign(emp, dnum, chosen)
                already += 1
                # --- парная смена внутреннего совместительства (пп. 4.4, 5.3):
                # назначаем сразу в том же дне, пока часы основной смены
                # учтены в норме; иначе Pass 3 блокируется «съеденной» нормой
                if not legacy and chosen_code_is_day(chosen):
                    add_secondary_pair(emp, dnum)
            if already < n_day:
                note(f"{days[dnum-1].strftime('%d.%m')}: не удалось обеспечить "
                     f"дневное покрытие ({prof}): требуется {n_day}, "
                     f"назначено {already}.")

    # ============ ПРОХОД 3: внутреннее совместительство (пп. 4.4, 5.3) =======
    if not legacy:
        for emp in employees:
            if not (emp.internal_part_time
                    and emp.secondary_position_id is not None
                    and emp.secondary_rate):
                continue
            sec = emp.combined_code(data)
            if sec is None:
                note(f"{emp.name}: внутреннее совместительство на "
                     f"{emp.secondary_rate:g} ставки — нет подходящего "
                     "активного шаблона парной смены (С0.5/С0.25).")
                continue
            for dnum in range(1, ndays + 1):
                main_c = grid.get((emp.id, dnum, "main"))
                if not main_c:
                    continue      # отпуск/больничный/выходной — совмещения нет
                if is_night_code(main_c):
                    continue      # в день дежурства совмещение не ставим
                if can_take(emp, dnum, sec, slot="sec"):
                    assign(emp, dnum, sec, slot="sec")

    # ===== предупреждения о длинных последовательностях смен (п. 5.7) ========
    if not legacy:
        for emp in employees:
            run_len = 0
            for dnum in range(1, ndays + 1):
                if occupied(emp.id, dnum):
                    run_len += 1
                    if run_len == MAX_CONSECUTIVE_WORK_DAYS + 1:
                        note(f"{emp.name}: более {MAX_CONSECUTIVE_WORK_DAYS} "
                             "последовательных рабочих дней — проверьте график.")
                else:
                    run_len = 0

    # ================= запись результата ======================================
    for (eid, dnum, slot), code in grid.items():
        if (eid, dnum, slot) in locked:
            continue
        data.set_cell(ym, eid, dnum, code, locked=False, slot=slot)
    for (eid, dnum, slot), code in locked.items():
        data.set_cell(ym, eid, dnum, code, locked=True, slot=slot)

    return warnings


def employee_summary(data: ProjectData, ym: str) -> list[dict]:
    """Сводка нагрузки по сотрудникам за месяц (для экспорта и сводного листа).

    Учитывает оба слота (основная работа + внутреннее совместительство);
    часы считаются по шаблонам с предпраздничным сокращением (п. 4.2),
    норма — по производственному календарю (п. 3.3).
    """
    year, month = map(int, ym.split("-"))
    days = month_range(year, month)
    ndays = len(days)
    legacy = _is_legacy_cached(data)
    result = []
    for e in data.employees:
        if not e.active:
            continue
        counts: dict[str, int] = {}
        hours = 0.0
        for dnum in range(1, ndays + 1):
            for slot in ("main", "sec"):
                code, _locked = data.get_cell(ym, e.id, dnum, slot=slot)
                if not code:
                    continue
                counts[code] = counts.get(code, 0) + 1
                if legacy:
                    hours += LEGACY_SHIFT_HOURS.get(code, 0)
                else:
                    hours += e.shift_hours(data, code, days[dnum - 1])
        total_shifts = sum(counts.values())
        if legacy:
            norm = LEGACY_MONTHLY_NORM_HOURS.get(e.rate, 160)
        else:
            norm = monthly_norm_hours(data, e.total_rate(), ym)
        pos_name = e.position_name(data)
        if (not legacy and e.internal_part_time
                and e.secondary_position_id is not None):
            sec_pos = data.position_by_id(e.secondary_position_id)
            if sec_pos:
                pos_name = f"{pos_name} + {sec_pos.name}"
        result.append({
            "id": e.id, "name": e.name, "profession": e.profession,
            "position": pos_name, "rate": e.rate,
            "total_rate": e.total_rate(),
            "shifts": total_shifts, "hours": round(hours, 2),
            "counts": counts,
            "norm_hours": norm,
        })
    return result
