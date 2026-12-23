# -*- coding: utf-8 -*-
"""Алгоритм автоматического формирования графика (ТЗ v0.3)."""
from __future__ import annotations

from datetime import date, timedelta

from .calendar_norm import (
    load_limit_hours, total_norm_for_employee, working_days_of_month,
)
from .models import (
    DUTY_REQUIRES_NARCOTICS, SHIFT_SLOT_COMBINED, SHIFT_SLOT_DAY,
    SHIFT_SLOT_DUTY, Employee, ProjectData, STATUS_NAMES,
    STATUS_OK, month_range, STATUS_VACATION, STATUS_SICK, STATUS_TRIP,
    is_lead_employee, shift_covers_day, display_group_name,
)

MAX_CONSECUTIVE_WORK_DAYS = 6
USUAL_MAX_DUTIES = 6   # обычно не больше стольких дежурств в месяц


def breaks_long_rest(is_night, dnum: int) -> bool:
    """Ритм «дежурство/отдых/дежурство/отдых/отдых»: после пары дежурств
    через сутки нужно минимум двое свободных суток.
    ``is_night(d)`` — есть ли дежурство в день d; проверяется день dnum."""
    return any(is_night(dnum + a) and is_night(dnum + b)
               for a, b in ((-4, -2), (-2, 2), (2, 4)))


def post_names(data: ProjectData, pos_id: int, ym: str) -> list[str]:
    """Посты (группы), на которых есть сотрудники этой должности."""
    return sorted({display_group_name(e.group) for e in data.employees
                   if e.active and (e.group or "").strip()
                   and e.effective_position_id(data, ym) == pos_id})


def compute_needs(data: ProjectData, ym: str) -> dict[str, dict[str, int]]:
    return data.settings.demand


def demand_by_position(data: ProjectData, ym: str) -> dict[int, dict[str, int]]:
    """Потребность по должностям (Position.demand_day/night).
    Требуемое число ограничивается сверху доступными сотрудниками:
    day  ≤ число активных на должности.
    Ночная потребность не урезается: нехватка закрывается заменой или
    попадает в предупреждения. Ночью нужен минимум один человек на пост.
    Должности без активных сотрудников не попадают в потребность."""
    active_count: dict[int, int] = {}
    for e in data.employees:
        if not e.active:
            continue
        pid = e.effective_position_id(data, ym)
        if pid is None:
            continue
        active_count[pid] = active_count.get(pid, 0) + 1
    out: dict[int, dict[str, int]] = {}
    for pos in data.settings.positions:
        if not pos.active:
            continue
        if active_count.get(pos.id, 0) == 0:
            continue
        dd = int(getattr(pos, "demand_day", 0) or 0)
        dn = int(getattr(pos, "demand_night", 0) or 0)
        if dd > 0:
            dd = min(dd, active_count[pos.id])
        if dn > 0:
            dn = max(dn, len(post_names(data, pos.id, ym)))
        if dd > 0 or dn > 0:
            out[pos.id] = {"day": dd, "night": dn}
    return out


def _adjacent_code(data: ProjectData, ym: str, emp_id: int, dnum: int,
                   slot: str = "main") -> str | None:
    """Код смены для дня за пределами месяца ym (стык месяцев).
    dnum = 0 — последний день прошлого месяца."""
    year, month = map(int, ym.split("-"))
    d = date(year, month, 1) + timedelta(days=dnum - 1)
    cells = (data.schedules.get(f"{d.year:04d}-{d.month:02d}") or {})
    key = data._cell_key(emp_id, d.day, slot)
    return (cells.get("cells", {}).get(key) or {}).get("code")


def secondary_pair_codes(data: ProjectData) -> tuple[str, ...]:
    out = []
    for t in data.settings.shift_templates:
        if t.active and t.purpose == SHIFT_SLOT_COMBINED:
            out.append(t.code)
    return tuple(out)


def is_day_code_v2(data: ProjectData, code: str) -> bool:
    tpl = data.shift_template_by_code(code)
    return tpl is not None and tpl.purpose != SHIFT_SLOT_DUTY


def apply_secondary_pairs(data: ProjectData, ym: str,
                          emp_id: int | None = None) -> list[str]:
    warnings: list[str] = []
    year, month = map(int, ym.split("-"))
    days_ = month_range(year, month)
    ndays = len(days_)
    employees = [e for e in data.employees if e.active]
    if emp_id is not None:
        employees = [e for e in employees if e.id == emp_id]
    for emp in employees:
        split_rows = (emp.internal_part_time
                      and emp.secondary_position_id is not None
                      and emp.secondary_rate)
        norm_max = load_limit_hours(data, emp, ym)
        # часы за месяц — один раз (O(дни))
        hours_used = 0.0
        for dn in range(1, ndays + 1):
            dd = days_[dn - 1]
            mc, _ = data.get_cell(ym, emp.id, dn, slot="main")
            sc, _ = data.get_cell(ym, emp.id, dn, slot="sec")
            if mc:
                hours_used += emp.shift_hours(data, mc, dd)
            if sc:
                hours_used += emp.shift_hours(data, sc, dd)

        for dnum in range(1, ndays + 1):
            day = days_[dnum - 1]
            main_code, _ml = data.get_cell(ym, emp.id, dnum, slot="main")
            sec_code, sec_locked = data.get_cell(ym, emp.id, dnum, slot="sec")
            ok_day = (emp.can_work_on(day)
                      and emp.status_on(day) == STATUS_OK)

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
                continue
            if sec_code and sec_code != want_sec:
                data.set_cell(ym, emp.id, dnum, None, slot="sec")
                hours_used -= emp.shift_hours(data, sec_code, day)
                sec_code = None
            if want_sec and sec_code is None:
                stpl = data.shift_template_by_code(want_sec)
                if stpl is None:
                    continue
                blocked = False
                for nd in (dnum - 1, dnum + 1):
                    for s in ("main", "sec"):
                        if 1 <= nd <= ndays:
                            c, _l = data.get_cell(ym, emp.id, nd, slot=s)
                        else:
                            c = _adjacent_code(data, ym, emp.id, nd, s)
                        tn = data.shift_template_by_code(c) if c else None
                        if tn is not None and tn.covers_night:
                            blocked = True
                if blocked:
                    warnings.append(
                        f"{emp.name}: {day:%d.%m} — совмещение "
                        f"{want_sec} не поставлено: день отдыха после дежурства.")
                    continue
                if hours_used + emp.shift_hours(data, want_sec, day) \
                        > norm_max + 1e-9:
                    warnings.append(
                        f"{emp.name}: {day:%d.%m} — совмещение "
                        f"{emp.secondary_rate:g} не поместилось в лимит нагрузки.")
                    continue
                data.set_cell(ym, emp.id, dnum, want_sec, slot="sec")
                hours_used += emp.shift_hours(data, want_sec, day)
    return warnings


def generate_schedule(data: ProjectData, ym: str,
                      respect_locked: bool = True) -> list[str]:
    migrate_acting_extra_rows(data)
    restore_expired_acting(data, ym)
    year, month = map(int, ym.split("-"))
    days = month_range(year, month)
    ndays = len(days)
    employees = [e for e in data.employees if e.active]
    demand = compute_needs(data, ym)
    warnings: list[str] = []
    lead_of = {e.id: is_lead_employee(data, e, ym) for e in employees}

    cells = data.month_cells(ym)
    locked: dict[tuple[int, int, str], str] = {}
    if respect_locked:
        for key, val in list(cells.items()):
            parts = key.split(":", 2)
            if len(parts) < 2:
                continue
            slot = parts[2] if len(parts) > 2 else "main"
            try:
                eid, dnum = int(parts[0]), int(parts[1])
            except ValueError:
                continue
            if val.get("code") and val.get("locked"):
                locked[(eid, dnum, slot)] = val["code"]

    data.clear_month(ym, only_unlocked=False)
    grid: dict[tuple[int, int, str], str] = dict(locked)

    hours_used: dict[int, float] = {e.id: 0.0 for e in employees}
    shifts_used: dict[int, int] = {e.id: 0 for e in employees}
    emp_by_id = {e.id: e for e in employees}

    def note(msg: str) -> None:
        warnings.append(msg)

    def code_hours(emp: Employee, code: str, dnum: int) -> float:
        return emp.shift_hours(data, code, days[dnum - 1])

    def occupied(emp_id: int, dnum: int) -> list[str]:
        out = []
        emp = emp_by_id.get(emp_id)
        if emp is None:
            return out
        for slot in ("main", "sec"):
            c = grid.get((emp_id, dnum, slot))
            if c:
                out.append(c)
        for r in emp.extra_rows:
            c = grid.get((emp_id, dnum, f"extra:{r.id}"))
            if c:
                out.append(c)
        return out

    def is_night_code(code: str | None) -> bool:
        if not code:
            return False
        tpl = data.shift_by_code(code)
        return bool(tpl and tpl.covers_night)

    def norm_base(emp: Employee) -> float:
        return total_norm_for_employee(data, emp, ym)

    def norm_of(emp: Employee) -> float:
        return load_limit_hours(data, emp, ym)

    def load_ratio(emp: Employee) -> float:
        return hours_used[emp.id] / max(norm_base(emp), 1)

    def night_on(emp_id: int, dnum: int) -> bool:
        return any(is_night_code(code_at(emp_id, dnum, s))
                   for s in ("main", "sec"))

    def code_at(emp_id: int, dnum: int, slot: str) -> str | None:
        if 1 <= dnum <= ndays:
            return grid.get((emp_id, dnum, slot))
        return _adjacent_code(data, ym, emp_id, dnum, slot)

    def rest_ok(emp_id: int, dnum: int, new_codes: tuple[str, ...],
                exclude_slot: str | None = None) -> bool:
        night_prev = any(is_night_code(code_at(emp_id, dnum - 1, s))
                         for s in ("main", "sec"))
        night_next = any(is_night_code(code_at(emp_id, dnum + 1, s))
                         for s in ("main", "sec"))
        if night_prev or night_next:
            return False
        if any(is_night_code(c) for c in new_codes):
            for nd in (dnum - 1, dnum + 1):
                for s in ("main", "sec"):
                    if s == exclude_slot and nd == dnum:
                        continue
                    if code_at(emp_id, nd, s):
                        return False
        return True

    def can_take(emp: Employee, dnum: int, code: str,
                 slot: str = "main") -> bool:
        day = days[dnum - 1]
        if code in ("К", "X"):
            return False
        if slot == "main" and lead_of.get(emp.id) and code != "Д1":
            return False
        if not emp.can_work_on(day) or emp.status_on(day) != STATUS_OK:
            return False
        if not is_night_code(code) and not emp.is_working_day_for(data, day):
            return False
        # в выходные и праздники дневные смены не ставятся
        tpl = data.shift_by_code(code)
        if tpl is not None and tpl.purpose == SHIFT_SLOT_DAY \
                and day not in work_days_set:
            return False
        if (emp.id, dnum, slot) in grid:
            return False
        if slot == "sec":
            main_c = grid.get((emp.id, dnum, "main"))
            if not main_c:
                return False
            mtpl = data.shift_by_code(main_c)
            if mtpl is not None and mtpl.purpose == SHIFT_SLOT_DUTY:
                return False
            stpl = data.shift_by_code(code)
            if stpl is None:
                return False
            if hours_used[emp.id] + code_hours(emp, code, dnum) > norm_of(emp):
                return False
            if not rest_ok(emp.id, dnum, (code,), exclude_slot="sec"):
                return False
            return True
        if code not in emp.allowed_shift_codes(data):
            return False
        night = is_night_code(code)
        if night:
            if not rest_ok(emp.id, dnum, (code,), exclude_slot=slot):
                return False
            if occupied(emp.id, dnum):
                return False
        else:
            if not rest_ok(emp.id, dnum, (code,), exclude_slot=slot):
                return False
            # второй свободный день после пары дежурств через сутки
            if night_on(emp.id, dnum - 2) and night_on(emp.id, dnum - 4):
                return False
        if hours_used[emp.id] + code_hours(emp, code, dnum) > norm_of(emp):
            return False
        return True

    def assign(emp: Employee, dnum: int, code: str,
               slot: str = "main") -> None:
        grid[(emp.id, dnum, slot)] = code
        hours_used[emp.id] += code_hours(emp, code, dnum)
        shifts_used[emp.id] += 1

    work_days_set = set(working_days_of_month(data, ym))
    by_prof: dict[str, list[Employee]] = {}
    for e in employees:
        by_prof.setdefault(e.profession, []).append(e)
    by_pos: dict[int, list[Employee]] = {}
    for e in employees:
        _pid = e.effective_position_id(data, ym)
        if _pid is not None:
            by_pos.setdefault(_pid, []).append(e)

    def duty_pool(pos_id: int) -> list[Employee]:
        pool = []
        for e in by_pos.get(pos_id, []):
            if lead_of.get(e.id):
                continue
            if not any(is_night_code(c) for c in e.duty_codes(data)):
                continue
            if not any(e.can_work_on(d) and e.status_on(d) == STATUS_OK
                       for d in days):
                continue
            pool.append(e)
        return pool

    demand_pos = demand_by_position(data, ym)
    def chosen_code_is_day(code: str) -> bool:
        return bool(code) and not is_night_code(code)

    def add_secondary_pair(emp: Employee, dnum: int) -> None:
        if not (emp.internal_part_time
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
                 f"{day:%d.%m} — смена назначена в период "
                 f"«{STATUS_NAMES.get(status, status)}».")
        elif slot == "main" and code not in emp.allowed_shift_codes(data):
            note(f"Ручная настройка: сотрудник «{emp.name}», "
                 f"{day:%d.%m} — тип смены «{code}» недопустим "
                 "по режиму работы сотрудника.")

    # ================= ПРОХОД 1: ночные дежурства ============================
    night_positions = {pid for pid, n in demand_pos.items() if n.get("night")}
    off_days = {n for n in range(1, ndays + 1)
                if days[n - 1] not in work_days_set}
    duties: dict[int, list[int]] = {e.id: [] for e in employees}
    for (eid, dn, slot), code in locked.items():
        if eid in duties and is_night_code(code):
            duties[eid].append(dn)

    def pick_night(prof: str, pos_id: int, dnum: int, post: str | None):
        """Выбрать, кто дежурит в ночь dnum.

        Никогда не нарушаются: приём/увольнение, О/бл/К/X, занятая или
        заблокированная ячейка, руководители, «только дневная», право на
        дежурства (включая «исключить суточные»), две ночи подряд.
        Уступки — от самой тяжёлой к самой лёгкой: отдых до/после ночи,
        лимит нагрузки, ставка < 1, чужая должность, тип смены, длительный
        отдых, чужой пост, больше обычного числа дежурств. Среди равных —
        меньше загрузка (с учётом выходных дежурств), меньше дежурств,
        дольше отдыхал.
        """
        day = days[dnum - 1]
        order = (("16-8", "20-8", "8-8", "0-8") if prof == "врач"
                 else ("8-8", "16-8", "20-8", "0-8"))
        codes = [c for c in order
                 if (t := data.shift_template_by_code(c)) is not None
                 and t.active and t.purpose == SHIFT_SLOT_DUTY
                 and t.covers_night]
        best = None
        for e in employees:
            if e.profession != prof or lead_of.get(e.id) or e.day_only:
                continue
            if not e.can_do_shifts(data):
                continue
            if DUTY_REQUIRES_NARCOTICS and not e.narcotics_access:
                continue
            if not e.can_work_on(day) or e.status_on(day) != STATUS_OK:
                continue
            if occupied(e.id, dnum):
                continue
            if night_on(e.id, dnum - 1) or night_on(e.id, dnum + 1):
                continue
            no_rest = any(code_at(e.id, nd, s)
                          for nd in (dnum - 1, dnum + 1)
                          for s in ("main", "sec"))
            short_rest = breaks_long_rest(
                lambda d, eid=e.id: night_on(eid, d), dnum)
            other_post = (post is not None
                          and display_group_name(e.group) != post)
            count = len(duties[e.id])
            gap = dnum - max((d for d in duties[e.id] if d < dnum),
                             default=-ndays)
            weekends = (sum(d in off_days for d in duties[e.id])
                        if dnum in off_days else 0)
            for rank, code in enumerate(codes):
                broken = (
                    no_rest,
                    hours_used[e.id] + code_hours(e, code, dnum)
                    > norm_of(e) + 1e-9,
                    e.total_rate() < 1.0 - 1e-9,
                    e.effective_position_id(data, ym) != pos_id,
                    rank > 0,
                    short_rest,
                    count >= USUAL_MAX_DUTIES,
                )
                # свой пост важнее, чем «не больше 6»; выходные дежурства
                # слегка повышают загрузку: равное общее число важнее
                key = (*broken[:-1], other_post, broken[-1],
                       load_ratio(e) + 0.05 * weekends, count, -gap, e.id)
                if best is None or key < best[0]:
                    best = (key, e, code, broken, other_post)
        if best is None:
            return None
        # тип смены и число дежурств — допустимые отклонения, о них не пишем
        reasons = ("нет отдыха до/после ночи", "превышен лимит переработки",
                   "ставка меньше 1", "другая должность", None,
                   "короткий отдых после двух дежурств", None)
        text = [r for r, b in zip(reasons, best[3]) if b and r]
        if best[4]:
            text.append(f"не с поста «{post}»")
        return best[1], best[2], text

    short_days: dict[int, int] = {}
    # по дням, а не по должностям: так нагрузка распределяется ровнее
    for dnum in range(1, ndays + 1):
        for pos_id in sorted(night_positions):
            n_night = int(demand_pos[pos_id]["night"])
            _ppos = data.position_by_id(pos_id)
            pname = _ppos.name if _ppos else f"#{pos_id}"
            prof = _ppos.profession if _ppos else ""
            # заблокированные вручную ночные смены уже закрывают потребность
            manned = []
            for e in employees:
                if not is_night_code(locked.get((e.id, dnum, "main"))):
                    continue
                epid = e.effective_position_id(data, ym)
                if epid == pos_id or (e.profession == prof
                                      and epid not in night_positions):
                    manned.append(e)
            covered = {display_group_name(e.group) for e in manned}
            posts = [p for p in post_names(data, pos_id, ym)
                     if p not in covered]
            assigned = len(manned)
            while assigned < n_night or posts:
                post = posts.pop(0) if posts else None
                found = pick_night(prof, pos_id, dnum, post)
                if found is None:
                    break
                cand, code, text = found
                assign(cand, dnum, code)
                duties[cand.id].append(dnum)
                assigned += 1
                if text:
                    note(f"{days[dnum-1]:%d.%m}: ночное дежурство ({pname}) "
                         f"закрыто с отступлением от правил: {cand.name} "
                         f"({code}) — {', '.join(text)}.")
            if assigned < n_night:
                short_days[pos_id] = short_days.get(pos_id, 0) + 1
                note(f"{days[dnum-1]:%d.%m}: не удалось обеспечить "
                     f"ночное дежурство ({pname}): требуется {n_night}, "
                     f"назначено {assigned}.")
    for pos_id in short_days:
        n_night = int(demand_pos[pos_id]["night"])
        pool = duty_pool(pos_id)
        if len(pool) < 2 * n_night:
            note(f"({data.position_by_id(pos_id).name}): для круглосуточного "
                 f"покрытия не хватает сотрудников — нужно минимум "
                 f"{2 * n_night} с правом на суточные дежурства, доступно "
                 f"{len(pool)}.")
    # ============ ПРОХОД 1.5: руководящие — Д1 в рабочие дни =================
    lead_ids = {e.id for e in employees if lead_of.get(e.id)}
    if lead_ids:
        for emp in employees:
            if emp.id not in lead_ids:
                continue
            for dnum in range(1, ndays + 1):
                day = days[dnum - 1]
                if day not in work_days_set:
                    continue
                if not emp.can_work_on(day) or emp.status_on(day) != STATUS_OK:
                    continue
                if can_take(emp, dnum, "Д1"):
                    assign(emp, dnum, "Д1")
                    add_secondary_pair(emp, dnum)

    # ================= ПРОХОД 2: дневное покрытие ============================
    for pos_id, need in demand_pos.items():
        n_day = int(need.get("day", 0))
        if n_day <= 0:
            continue
        raw_pool = [e for e in by_pos.get(pos_id, []) if not lead_of.get(e.id)]
        pool = [e for e in raw_pool
                if not (e.internal_part_time
                        and e.total_rate() > 1.0 + 1e-9
                        and not e.can_do_shifts(data))]
        if not pool:
            continue
        _ppos = data.position_by_id(pos_id)
        pname = _ppos.name if _ppos else f"#{pos_id}"
        for dnum in range(1, ndays + 1):
            day = days[dnum - 1]
            if day not in work_days_set:
                continue
            available_this_day = sum(
                1 for e in pool
                if e.can_work_on(day)
                and e.status_on(day) == STATUS_OK
                and e.is_working_day_for(data, day))
            if available_this_day == 0:
                continue
            def _covers_day_code(c):
                if not c:
                    return False
                t = data.shift_by_code(c)
                return bool(t and shift_covers_day(t))
            already = sum(1 for e in pool
                          if _covers_day_code(grid.get((e.id, dnum, "main"))))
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
                if chosen_code_is_day(chosen):
                    add_secondary_pair(emp, dnum)
            if already < n_day:
                note(f"{days[dnum-1].strftime('%d.%m')}: не удалось обеспечить "
                     f"дневное покрытие ({pname}): требуется {n_day}, "
                     f"назначено {already}.")

    # ===== ПРОХОД 2.5: ежедневные сотрудники с внутр. совместительством ======
    for emp in employees:
        if lead_of.get(emp.id):
            continue
        if not emp.internal_part_time:
            continue
        if emp.total_rate() <= 1.0 + 1e-9:
            continue
        if emp.can_do_shifts(data):
            continue
        _epos = data.position_by_id(emp.effective_position_id(data, ym))
        if _epos is None or _epos.can_do_shifts:
            continue
        for dnum in range(1, ndays + 1):
            day = days[dnum - 1]
            if day not in work_days_set:
                continue
            if not emp.can_work_on(day) or emp.status_on(day) != STATUS_OK:
                continue
            if grid.get((emp.id, dnum, "main")):
                continue
            opts = emp.allowed_day_codes(data)
            if not opts:
                continue
            if "Д1" in opts:
                code = "Д1"
            else:
                code = max(opts, key=lambda c: (data.shift_by_code(c).hours
                                                if data.shift_by_code(c) else 0))
            if can_take(emp, dnum, code):
                assign(emp, dnum, code)
                add_secondary_pair(emp, dnum)

    # ============ ПРОХОД 3: внутреннее совместительство ======================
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
                continue
            if is_night_code(main_c):
                continue
            if can_take(emp, dnum, sec, slot="sec"):
                assign(emp, dnum, sec, slot="sec")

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

    for (eid, dnum, slot), code in grid.items():
        if (eid, dnum, slot) in locked:
            continue
        data.set_cell(ym, eid, dnum, code, locked=False, slot=slot)
    for (eid, dnum, slot), code in locked.items():
        data.set_cell(ym, eid, dnum, code, locked=True, slot=slot)

    return warnings


def employee_summary(data: ProjectData, ym: str) -> list[dict]:
    year, month = map(int, ym.split("-"))
    days = month_range(year, month)
    ndays = len(days)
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
                hours += e.shift_hours(data, code, days[dnum - 1])
        total_shifts = sum(counts.values())
        norm = total_norm_for_employee(data, e, ym)
        pos_name = e.position_name(data)
        if (e.internal_part_time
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


def head_absent_days(data: ProjectData, ym: str) -> list[date]:
    head = None
    if data.settings.head_employee_id:
        head = data.employee_by_id(data.settings.head_employee_id)
    if head is None:
        for e in data.employees:
            pos = data.position_by_id(e.position_id)
            if pos and pos.is_head:
                head = e
                break
    if head is None:
        return []
    year, month = map(int, ym.split("-"))
    out = []
    for day in month_range(year, month):
        if head.status_on(day) in (STATUS_VACATION, STATUS_SICK, STATUS_TRIP):
            out.append(day)
    return out


def senior_nurse_absent_days(data: ProjectData, ym: str) -> list:
    """Дни отсутствия старшей медсестры (по должности)."""
    senior = None
    for e in data.employees:
        if not e.active:
            continue
        pos = data.position_by_id(e.position_id)
        if pos and "старшая медсестра" in pos.name.lower():
            senior = e
            break
    if senior is None:
        return []
    year, month = map(int, ym.split("-"))
    out = []
    for day in month_range(year, month):
        if senior.status_on(day) in (STATUS_VACATION, STATUS_SICK, STATUS_TRIP):
            out.append(day)
    return out


def acting_senior_warnings(data: ProjectData, ym: str) -> list[str]:
    """Предупреждение: старшая медсестра отсутствует, и.о. не назначен."""
    warns: list[str] = []
    absent = senior_nurse_absent_days(data, ym)
    if not absent:
        return warns
    if _has_acting_role(data, ym, "старшей медсестр"):
        return warns
    for day in absent:
        warns.append(f"{day:%d.%m}: старшая медсестра отсутствует, "
                     "и.о. не назначен.")
    return warns


def acting_warnings(data: ProjectData, ym: str) -> list[str]:
    """Предупреждение: зав. отсутствует, и.о. не назначен."""
    warns: list[str] = []
    absent = head_absent_days(data, ym)
    if not absent:
        return warns
    if _has_acting_role(data, ym, "заведующ"):
        return warns
    for day in absent:
        warns.append(f"{day:%d.%m}: заведующий отсутствует, и.о. не назначен.")
    return warns


def _has_acting_role(data: ProjectData, ym: str, keyword: str) -> bool:
    for e in data.employees:
        if not e.active:
            continue
        if e.acting_month != ym or e.acting_position_id is None:
            continue
        pos = data.position_by_id(e.acting_position_id)
        if pos and keyword in pos.name.lower():
            return True
    return False


def migrate_acting_extra_rows(data: ProjectData) -> None:
    """Сконвертировать устаревшие ExtraRow kind='acting'/'acting_senior'
    в поля Employee (acting_position_id / acting_month)."""
    for emp in data.employees:
        keep = []
        for r in emp.extra_rows:
            if r.kind in ("acting", "acting_senior"):
                months = set()
                for ym, blob in data.schedules.items():
                    for key in (blob or {}).get("cells", {}):
                        if key.startswith(f"{emp.id}:") and key.endswith(f":extra:{r.id}"):
                            months.add(ym)
                if emp.acting_position_id is None:
                    emp.acting_position_id = r.position_id
                    emp.acting_month = next(iter(months)) if months else None
                for ym in months:
                    for d in range(1, 32):
                        data.set_cell(ym, emp.id, d, None, slot=f"extra:{r.id}")
            else:
                keep.append(r)
        emp.extra_rows = keep


def restore_expired_acting(data: ProjectData, ym: str) -> None:
    """Снять и.о. у сотрудников, у которых acting_month != ym."""
    for emp in data.employees:
        if (emp.acting_position_id is not None
                and emp.acting_month is not None
                and emp.acting_month != ym):
            emp.acting_position_id = None
            emp.acting_month = None
