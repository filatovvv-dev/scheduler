# -*- coding: utf-8 -*-
"""Модели данных «Формирование графика работы сотрудников отделения больницы»."""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

APP_NAME = "ShiftScheduler"
APP_TITLE = "График работы отделения"
APP_VERSION = "0.3.alpha"
APP_COPYRIGHT = (
    "График работы отделения. Copyright (c) CoScore Uninc., 2026. "
    f"Версия {APP_VERSION}"
)

DEFAULT_HOSPITAL_NAME = 'ГБУЗ РК "Республиканская больница им. В.А. Баранова"'
DEFAULT_DEPARTMENT_NAME = "Нейрохирургическое отделение"

SCHEMA_VERSION = 3
NORM_REDUCING_KINDS = {"trip"}

PROFESSIONS = ("врач", "медсестра/медбрат", "санитар", "буфетчик")
PROFESSION_SHORT = {"врач": "Вр", "медсестра/медбрат": "МС",
                    "санитар": "Сн", "буфетчик": "Бф"}

RATE_CHOICES = (0.25, 0.5, 0.75, 1.0, 1.5)
SECONDARY_RATE_CHOICES = (0.25, 0.5)


def is_legacy_profession(prof: str) -> bool:
    return prof in ("врач", "медсестра/медбрат", "санитар")


SHIFT_SLOT_DAY = "day"
SHIFT_SLOT_COMBINED = "combined"
SHIFT_SLOT_DUTY = "duty"


@dataclass
class ShiftTemplate:
    id: int
    code: str
    name: str = ""
    start: str = "08:00"
    end: str = "15:42"
    hours: float = 7.2
    lunch: float = 0.0
    purpose: str = SHIFT_SLOT_DAY
    overnight: bool = False
    covers_night: bool = False
    shortenable: bool = True
    built_in: bool = False
    active: bool = True

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}

    @classmethod
    def from_dict(cls, d: dict) -> "ShiftTemplate":
        known = {k: d[k] for k in cls.__dataclass_fields__ if k in d}
        return cls(**known)

    @property
    def kind(self) -> str:
        return self.purpose

    def shifted_date(self, day: "date") -> "date":
        if not self.overnight:
            return day
        start_min = parse_hhmm(self.start)
        if start_min is not None and start_min >= 12 * 60:
            return day + timedelta(days=1)
        return day

    def shortened_hours(self, day: "date", data: "ProjectData") -> float:
        h = float(self.hours)
        if self.shortenable and is_pre_holiday_date(data, day):
            h -= template_trim_hours(self)
        return max(h, 0.0)


def default_shift_templates(start_id: int = 1) -> list["ShiftTemplate"]:
    rows = [
        ("8-8",   "Сутки",                "08:00", "08:00", 24.0, 0.0, SHIFT_SLOT_DUTY, True,  True,  False),
        ("16-8",  "16-часовая смена",     "16:00", "08:00", 16.0, 0.0, SHIFT_SLOT_DUTY, True,  True,  False),
        ("8-20",  "Полусутки день",       "08:00", "20:00", 12.0, 0.0, SHIFT_SLOT_DUTY, False, False, False),
        ("20-8",  "Полусутки ночь",       "20:00", "08:00", 12.0, 0.0, SHIFT_SLOT_DUTY, True,  True,  False),
        ("0-8",   "Ночная",               "00:00", "08:00",  8.0, 0.0, SHIFT_SLOT_DUTY, False, True,  False),
        ("8-16",  "Рабочий день 8-16",    "08:00", "16:00",  7.5, 0.5, SHIFT_SLOT_DAY,  False, False, True),
        ("Д1",    "Дневная, 1 ставка",    "08:00", "15:42",  7.2, 0.5, SHIFT_SLOT_DAY,  False, False, True),
        ("Д0.75", "Дневная, 0.75",        "08:00", "13:54",  5.4, 0.5, SHIFT_SLOT_DAY,  False, False, True),
        ("Д0.5",  "Дневная, 0.5 (прих.)", "15:42", "19:18",  3.6, 0.0, SHIFT_SLOT_DAY,  False, False, True),
        ("Д0.25", "Дневная, 0.25",        "08:00", "09:48",  1.8, 0.0, SHIFT_SLOT_DAY,  False, False, True),
        ("С0.5",  "Совм. 0.5",            "15:42", "19:18",  3.6, 0.0, SHIFT_SLOT_COMBINED, False, False, True),
        ("С0.25", "Совм. 0.25",           "15:42", "17:30",  1.8, 0.0, SHIFT_SLOT_COMBINED, False, False, True),
    ]
    return [ShiftTemplate(id=start_id + i, code=c, name=n, start=s, end=e,
                          hours=h, lunch=l, purpose=p, overnight=ov,
                          covers_night=cn, shortenable=sh,
                          built_in=True, active=True)
            for i, (c, n, s, e, h, l, p, ov, cn, sh) in enumerate(rows)]


#: Устаревшие коды смен v0.1 → актуальные (миграция графиков)
LEGACY_SHIFT_MAP = {"Д": "Д1", "В": "8-20", "Н": "8-8", "С": "Д0.5"}

MAX_SHIFT_HOURS = 24.0
MAX_WORK_DAYS_PER_48H = 2
HOURS_PER_WORKDAY = 7.2


def shift_names_map(data: "ProjectData | None" = None) -> dict[str, str]:
    out = {}
    if data is not None:
        for t in data.active_shift_templates():
            out[t.code] = t.name or t.code
    return out


def shift_hours_map(data: "ProjectData | None" = None) -> dict[str, float]:
    out = {}
    if data is not None:
        for t in data.settings.shift_templates:
            out[t.code] = float(t.hours)
    return out


STATUS_OK = "ok"
STATUS_VACATION = "vacation"
STATUS_SICK = "sick"
STATUS_TRIP = "trip"
STATUS_NOSHOW = "noshow"
STATUS_HIRED = "hired"
STATUS_FIRED = "fired"

STATUS_NAMES = {
    STATUS_OK: "",
    STATUS_VACATION: "Отпуск",
    STATUS_SICK: "Больничный",
    STATUS_TRIP: "Командировка",
    STATUS_NOSHOW: "Отпросился",
    STATUS_HIRED: "Не принят",
    STATUS_FIRED: "Уволен",
}


#: Нужен ли допуск к Н/С для дежурств. Временно отключено по решению заказчика.
DUTY_REQUIRES_NARCOTICS = False


def default_demand() -> dict:
    return {
        "врач": {"day": 2, "night": 1},
        "медсестра/медбрат": {"day": 2, "night": 1},
        "санитар": {"day": 0, "night": 0},
        "буфетчик": {"day": 0, "night": 0},
    }


@dataclass
class Position:
    id: int
    name: str
    profession: str
    is_default: bool = False
    can_do_shifts: bool = False
    is_head: bool = False
    active: bool = True
    demand_day: int = 0
    demand_night: int = 0

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}

    @classmethod
    def from_dict(cls, d: dict) -> "Position":
        known = {k: d[k] for k in cls.__dataclass_fields__ if k in d}
        return cls(**known)


DEFAULT_POSITIONS_TABLE = [
    # name, prof, is_default, can_do_shifts, is_head, demand_day, demand_night
    ("врач-нейрохирург", "врач", True, True, False, 2, 1),
    ("заведующий отделением", "врач", False, True, True, 0, 0),
    ("и.о. заведующего отделением", "врач", False, True, False, 0, 0),
    ("врач-офтальмолог (внеш. совместительство)", "врач", False, False, False, 0, 0),
    ("врач-психиатр (внеш. совместительство)", "врач", False, False, False, 0, 0),
    ("врач-нейрохирург (ЦПМУ)", "врач", False, False, False, 0, 0),
    ("врач-нейрохирург (поликлиника)", "врач", False, False, False, 0, 0),
    ("медсестра процедурной", "медсестра/медбрат", False, False, False, 1, 0),
    ("медсестра перевязочной", "медсестра/медбрат", False, False, False, 2, 0),
    ("медсестра палатная", "медсестра/медбрат", True, True, False, 2, 1),
    ("старшая медсестра", "медсестра/медбрат", False, False, False, 0, 0),
    ("и.о. старшей медсестры", "медсестра/медбрат", False, False, False, 0, 0),
    ("санитарка палатная", "санитар", True, True, False, 0, 0),
    ("санитарка процедурной", "санитар", False, False, False, 0, 0),
    ("санитарка перевязочной", "санитар", False, False, False, 0, 0),
    ("буфетчик", "буфетчик", True, False, False, 0, 0),
]


def default_positions(start_id: int = 1) -> list["Position"]:
    return [Position(id=start_id + i, name=n, profession=p,
                     is_default=dflt, can_do_shifts=shifts,
                     is_head=head, demand_day=dd, demand_night=dn,
                     active=True)
            for i, (n, p, dflt, shifts, head, dd, dn)
            in enumerate(DEFAULT_POSITIONS_TABLE)]



@dataclass
class ExtraRow:
    id: int
    position_id: int
    kind: str
    rate: float | None = None
    active: bool = True

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}

    @classmethod
    def from_dict(cls, d: dict) -> "ExtraRow":
        known = {k: d[k] for k in cls.__dataclass_fields__ if k in d}
        return cls(**known)


@dataclass
class YearCalendar:
    year: int
    holidays: list[date] = field(default_factory=list)
    pre_holiday_dates: list[date] = field(default_factory=list)
    transferred_working_days: list[date] = field(default_factory=list)
    transferred_days_off: list[date] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "year": self.year,
            "holidays": [to_iso(d) for d in self.holidays],
            "pre_holiday_dates": [to_iso(d) for d in self.pre_holiday_dates],
            "transferred_working_days": [to_iso(d) for d in self.transferred_working_days],
            "transferred_days_off": [to_iso(d) for d in self.transferred_days_off],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "YearCalendar":
        return cls(
            year=int(d.get("year", 0)),
            holidays=[from_iso(x) for x in d.get("holidays", [])],
            pre_holiday_dates=[from_iso(x) for x in d.get("pre_holiday_dates", [])],
            transferred_working_days=[from_iso(x) for x in d.get("transferred_working_days", [])],
            transferred_days_off=[from_iso(x) for x in d.get("transferred_days_off", [])],
        )


def default_production_calendar() -> dict[int, YearCalendar]:
    c2026 = YearCalendar(
        year=2026,
        holidays=[date(2026, 1, d) for d in range(1, 12)] + [
            date(2026, 2, 23), date(2026, 3, 9), date(2026, 5, 1),
            date(2026, 5, 11), date(2026, 6, 12), date(2026, 11, 4),
            date(2026, 12, 31)],
        pre_holiday_dates=[
            date(2026, 4, 30), date(2026, 5, 8), date(2026, 6, 11),
            date(2026, 11, 3)],
        transferred_days_off=[],
    )
    c2027 = YearCalendar(
        year=2027,
        holidays=[date(2027, 1, d) for d in range(1, 11)] + [
            d for d in (
                *[date(2027, 2, x) for x in range(21, 24)],
                *[date(2027, 3, x) for x in range(6, 9)],
                *[date(2027, 5, x) for x in (1, 2, 3)],
                *[date(2027, 5, x) for x in (8, 9, 10)],
                *[date(2027, 6, x) for x in (12, 13, 14)],
                *[date(2027, 11, x) for x in (4, 5, 6, 7)],
                date(2027, 12, 31),
            )
        ],
        pre_holiday_dates=[
            date(2027, 2, 20), date(2027, 4, 30),
            date(2027, 6, 11), date(2027, 11, 3)],
        transferred_working_days=[date(2027, 2, 20)],
        transferred_days_off=[],
    )
    return {2026: c2026, 2027: c2027}


RUSSIA_STANDARD_HOLIDAYS = [
    (1, 1), (1, 2), (1, 3), (1, 4), (1, 5), (1, 6), (1, 7), (1, 8),
    (2, 23), (3, 8), (5, 1), (5, 9), (6, 12), (11, 4),
]


def fill_standard_russian_holidays(cal: YearCalendar) -> None:
    hs = [date(cal.year, m, d) for m, d in RUSSIA_STANDARD_HOLIDAYS]
    merged = {d for d in cal.holidays if d.year == cal.year}
    merged.update(hs)
    cal.holidays = sorted(merged)


def to_iso(d: date) -> str:
    return d.isoformat()


def from_iso(s: str) -> date:
    if isinstance(s, date):
        return s
    return datetime.strptime(s[:10], "%Y-%m-%d").date()


def parse_hhmm(s: str) -> int | None:
    try:
        hh, mm = str(s).strip().split(":")
        h, m = int(hh), int(mm)
    except (ValueError, AttributeError):
        return None
    if not (0 <= h <= 24 and 0 <= m <= 59):
        return None
    if h == 24 and m != 0:
        return None
    return h * 60 + m


def fmt_hhmm(minutes: int) -> str:
    minutes %= 24 * 60
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def shift_time_range(tpl: "ShiftTemplate", trim_hours: float = 0.0) -> tuple[str, str]:
    start = parse_hhmm(tpl.start)
    end = parse_hhmm(tpl.end)
    if start is None or end is None:
        return tpl.start, tpl.end
    e = end - int(round(trim_hours * 60))
    if e < start:
        e = start
    return fmt_hhmm(start), fmt_hhmm(e)


def template_trim_hours(tpl: "ShiftTemplate") -> float:
    if not tpl.shortenable:
        return 0.0
    h = float(tpl.hours)
    for ref, tr in ((7.2, 1.0), (7.5, 1.0), (5.4, 0.75), (3.6, 0.5), (1.8, 0.25)):
        if abs(h - ref) < 1e-6:
            return tr
    return round(h / 7.2, 2)


def month_range(year: int, month: int) -> list[date]:
    days = [date(year, month, 1)]
    while True:
        nxt = days[-1] + timedelta(days=1)
        if nxt.month != month or nxt.year != year:
            break
        days.append(nxt)
    return days


def month_name_ru(m: int) -> str:
    names = ("Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
             "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь")
    return names[m - 1]


def periods_overlap(a1: date, a2: date, b1: date, b2: date) -> bool:
    return a1 <= b2 and b1 <= a2


def shift_covers_day(tpl: "ShiftTemplate") -> bool:
    """Покрывает ли смена дневное окно 08:00–16:00."""
    if tpl is None:
        return False
    if tpl.purpose == SHIFT_SLOT_DAY:
        return True
    s = parse_hhmm(tpl.start)
    e = parse_hhmm(tpl.end)
    if s is None or e is None:
        return False
    if tpl.overnight or e <= s:
        e += 24 * 60
    return s <= 8 * 60 and e >= 16 * 60


def _short_hhmm(hhmm: str) -> str:
    h, m = hhmm.split(":")
    h, m = int(h), int(m)
    return str(h) if m == 0 else f"{h}.{m:02d}"


def render_shift(tpl: "ShiftTemplate", is_pre: bool = False) -> str:
    start, end = shift_time_range(
        tpl, template_trim_hours(tpl) if is_pre else 0.0)
    return f"{_short_hhmm(start)}-{_short_hhmm(end)}"


def night_hours_of_shift(tpl: "ShiftTemplate") -> float:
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


@dataclass
class Period:
    id: int
    kind: str
    start: date
    end: date

    def to_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind,
                "start": to_iso(self.start), "end": to_iso(self.end)}

    @classmethod
    def from_dict(cls, d: dict) -> "Period":
        return cls(id=int(d["id"]), kind=d.get("kind", "vacation"),
                   start=from_iso(d["start"]), end=from_iso(d["end"]))


@dataclass
class Employee:
    id: int
    name: str = ""
    profession: str = "врач"
    position: str = ""
    position_id: int | None = None
    external_part_time: bool = False
    narcotics_access: bool = True
    day_only: bool = False
    no_duty: bool = False
    rate: float = 1.0
    internal_part_time: bool = False
    secondary_position_id: int | None = None
    secondary_rate: float | None = None
    can_do_shifts_override: bool | None = None
    hired_from: date | None = None
    fired_from: date | None = None
    active: bool = True
    periods: list[Period] = field(default_factory=list)
    extra_rows: list[ExtraRow] = field(default_factory=list)
    group: str = ""
    acting_position_id: int | None = None
    acting_month: str | None = None

    def to_dict(self) -> dict:
        d = {k: getattr(self, k) for k in self.__dataclass_fields__}
        d["periods"] = [p.to_dict() for p in self.periods]
        d["extra_rows"] = [r.to_dict() for r in self.extra_rows]
        d["hired_from"] = to_iso(self.hired_from) if self.hired_from else None
        d["fired_from"] = to_iso(self.fired_from) if self.fired_from else None
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Employee":
        return cls(
            id=int(d["id"]), name=d.get("name", ""),
            profession=d.get("profession", "врач"),
            position=d.get("position", ""),
            position_id=(int(d["position_id"])
                         if d.get("position_id") is not None else None),
            external_part_time=bool(d.get("external_part_time", False)),
            narcotics_access=bool(d.get("narcotics_access", True)),
            day_only=bool(d.get("day_only", False)),
            no_duty=bool(d.get("no_duty", False)),
            rate=float(d.get("rate", 1.0)),
            internal_part_time=bool(d.get("internal_part_time", False)),
            secondary_position_id=(int(d["secondary_position_id"])
                                   if d.get("secondary_position_id") is not None
                                   else None),
            secondary_rate=(float(d["secondary_rate"])
                            if d.get("secondary_rate") is not None else None),
            can_do_shifts_override=(bool(d["can_do_shifts_override"])
                                    if d.get("can_do_shifts_override") is not None
                                    else None),
            hired_from=from_iso(d["hired_from"]) if d.get("hired_from") else None,
            fired_from=from_iso(d["fired_from"]) if d.get("fired_from") else None,
            active=bool(d.get("active", True)),
            periods=[Period.from_dict(p) for p in d.get("periods", [])],
            extra_rows=[ExtraRow.from_dict(r) for r in d.get("extra_rows", [])],
            group=str(d.get("group", "") or ""),
            acting_position_id=(int(d["acting_position_id"])
                                if d.get("acting_position_id") is not None
                                else None),
            acting_month=(str(d["acting_month"])
                          if d.get("acting_month") is not None else None),
        )

    def effective_position_id(self, data: "ProjectData",
                               ym: str | None = None) -> int | None:
        if ym and self.acting_position_id is not None and self.acting_month == ym:
            return self.acting_position_id
        return self.position_id

    def effective_position_name(self, data: "ProjectData",
                                 ym: str | None = None) -> str:
        pos = data.position_by_id(self.effective_position_id(data, ym))
        if pos:
            return pos.name
        return self.position or ""

    def position_name(self, data: "ProjectData | None" = None) -> str:
        if data is not None:
            pos = data.position_by_id(self.position_id)
            if pos:
                return pos.name
        return self.position or ""

    def total_rate(self) -> float:
        r = float(self.rate or 0)
        if self.internal_part_time and self.secondary_rate:
            r += float(self.secondary_rate)
        return r

    def allowed_day_codes(self, data: ProjectData) -> tuple[str, ...]:
        codes: list[str] = []
        r = float(self.rate or 0)
        for t in data.active_shift_templates():
            if t.purpose != SHIFT_SLOT_DAY:
                continue
            if t.code == "8-16" and self.profession != "врач":
                continue
            h = float(t.hours)
            if abs(h - 5.4) < 1e-6:
                if r >= 0.75:
                    codes.append(t.code)
            elif abs(h - 3.6) < 1e-6:
                if abs(r - 0.5) < 1e-9:
                    codes.append(t.code)
            elif abs(h - 1.8) < 1e-6:
                if abs(r - 0.25) < 1e-9:
                    codes.append(t.code)
            elif h <= 6.0:
                continue
            else:
                if r >= 1.0:
                    codes.append(t.code)
        return tuple(codes)

    def combined_code(self, data: ProjectData) -> str | None:
        want = {0.5: "С0.5", 0.25: "С0.25"}.get(float(self.secondary_rate or 0))
        if want is None:
            return None
        for t in data.shift_templates():
            if t.active and t.code == want:
                return t.code
        return None

    def duty_codes(self, data: ProjectData) -> tuple[str, ...]:
        if not self.can_do_shifts(data):
            return ()
        if DUTY_REQUIRES_NARCOTICS and not self.narcotics_access:
            return ()
        eff_rate = self.total_rate() if self.internal_part_time else float(self.rate or 0)
        if eff_rate < 1.0 - 1e-9:
            return ()
        codes = []
        for t in data.active_shift_templates():
            if t.purpose != SHIFT_SLOT_DUTY:
                continue
            if self.day_only and t.covers_night:
                continue
            if self.no_duty and t.hours >= 24 - 1e-9:
                continue
            codes.append(t.code)
        return tuple(codes)

    def can_do_shifts(self, data: "ProjectData | None" = None) -> bool:
        if self.no_duty:
            return False
        if self.can_do_shifts_override is not None:
            return bool(self.can_do_shifts_override)
        if data is None:
            return False
        pos = data.position_by_id(self.position_id)
        return bool(pos and pos.can_do_shifts)

    def allowed_shift_codes(self, data: "ProjectData | None" = None) -> tuple[str, ...]:
        if data is None:
            return ()
        out: list[str] = []
        for c in (*self.allowed_day_codes(data), *self.duty_codes(data)):
            if c not in out:
                out.append(c)
        return tuple(out)

    def shift_hours(self, data: ProjectData, code: str,
                    day: date | None = None) -> float:
        tpl = data.shift_by_code(code)
        if tpl is None:
            return 0.0
        h = float(tpl.hours)
        if day is not None and tpl.shortenable and is_pre_holiday_date(data, day):
            h -= template_trim_hours(tpl)
        return max(h, 0.0)

    def can_work_on(self, day: date) -> bool:
        if not self.active:
            return False
        if self.hired_from and day < self.hired_from:
            return False
        if self.fired_from and day >= self.fired_from:
            return False
        return True

    def is_working_day_for(self, data: "ProjectData", day: date) -> bool:
        if not self.can_work_on(day):
            return False
        if self.day_only:
            cal = data.settings.production_calendar.get(day.year) \
                or data.settings.production_calendar.get(str(day.year))
            if day.weekday() >= 5:
                if not (cal and day in cal.transferred_working_days
                        and day not in cal.holidays):
                    return False
            if cal is not None and (day in cal.holidays
                                    or day in cal.transferred_days_off):
                return False
        return True

    def status_on(self, day: date) -> str:
        if self.hired_from and day < self.hired_from:
            return STATUS_HIRED
        if self.fired_from and day >= self.fired_from:
            return STATUS_FIRED
        for p in self.periods:
            if p.start <= day <= p.end:
                if p.kind == "vacation":
                    return STATUS_VACATION
                if p.kind == "sick":
                    return STATUS_SICK
                if p.kind == "trip":
                    return STATUS_TRIP
                if p.kind == "noshow":
                    return STATUS_NOSHOW
        return STATUS_OK


def is_pre_holiday_date(data: ProjectData, d: date) -> bool:
    cal = data.settings.production_calendar.get(d.year) \
        or data.settings.production_calendar.get(str(d.year))
    if cal is None:
        return False
    if d not in cal.pre_holiday_dates:
        return False
    if d in cal.holidays or d in cal.transferred_days_off:
        return False
    return True


@dataclass
class Settings:
    department_name: str = "Терапевтическое отделение"
    hospital_name: str = ""
    head_name: str = ""
    senior_nurse_name: str = ""
    footer_text: str = ""
    head_employee_id: int | None = None
    demand_migration_v: int = 2
    demand: dict = field(default_factory=default_demand)
    overwork_factor: float = 1.25
    positions: list["Position"] = field(default_factory=list)
    shift_templates: list["ShiftTemplate"] = field(default_factory=list)
    production_calendar: dict[int, "YearCalendar"] = field(default_factory=dict)

    def to_dict(self) -> dict:
        cal = {}
        for y, c in self.production_calendar.items():
            if isinstance(c, YearCalendar):
                cal[str(y)] = c.to_dict()
            elif isinstance(c, dict):
                cal[str(y)] = c
        return {
            "department_name": self.department_name,
            "hospital_name": self.hospital_name,
            "head_name": self.head_name,
            "senior_nurse_name": self.senior_nurse_name,
            "footer_text": self.footer_text,
            "head_employee_id": self.head_employee_id,
            "demand_migration_v": self.demand_migration_v,
            "demand": copy.deepcopy(self.demand),
            "overwork_factor": self.overwork_factor,
            "positions": [p.to_dict() for p in self.positions],
            "shift_templates": [t.to_dict() for t in self.shift_templates],
            "production_calendar": cal,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Settings":
        dem = default_demand()
        for prof, vals in (d.get("demand") or {}).items():
            if prof in dem and isinstance(vals, dict):
                dem[prof]["day"] = int(vals.get("day", dem[prof]["day"]))
                dem[prof]["night"] = int(vals.get("night", dem[prof]["night"]))
        cal: dict[int, YearCalendar] = {}
        for y_s, cd in (d.get("production_calendar") or {}).items():
            try:
                y = int(y_s)
            except (TypeError, ValueError):
                continue
            if isinstance(cd, YearCalendar):
                cal[y] = cd
            elif isinstance(cd, dict):
                cal[y] = YearCalendar.from_dict({**cd, "year": y})
        head_emp_raw = d.get("head_employee_id")
        head_emp = int(head_emp_raw) if head_emp_raw is not None else None
        return cls(
            department_name=d.get("department_name", cls.department_name),
            hospital_name=str(d.get("hospital_name", "") or ""),
            head_name=str(d.get("head_name", "") or ""),
            senior_nurse_name=str(d.get("senior_nurse_name", "") or ""),
            footer_text=str(d.get("footer_text", "") or ""),
            head_employee_id=head_emp,
            demand_migration_v=int(d.get("demand_migration_v", 0) or 0),
            demand=dem,
            overwork_factor=float(d.get("overwork_factor", 1.25)),
            positions=[Position.from_dict(p) for p in (d.get("positions") or [])],
            shift_templates=[ShiftTemplate.from_dict(t)
                             for t in (d.get("shift_templates") or [])],
            production_calendar=cal,
        )


@dataclass
class ProjectData:
    schema_version: int = SCHEMA_VERSION
    settings: Settings = field(default_factory=Settings)
    employees: list[Employee] = field(default_factory=list)
    schedules: dict[str, dict] = field(default_factory=dict)
    _next_id: int = 1

    def new_id(self) -> int:
        nid = self._next_id
        self._next_id += 1
        return nid

    def employee_by_id(self, emp_id: int) -> Employee | None:
        for e in self.employees:
            if e.id == emp_id:
                return e
        return None

    def position_by_id(self, pos_id: int | None) -> Position | None:
        if pos_id is None:
            return None
        for p in self.settings.positions:
            if p.id == pos_id:
                return p
        return None

    def positions_of(self, profession: str | None = None,
                     active_only: bool = True) -> list[Position]:
        out = []
        for p in self.settings.positions:
            if active_only and not p.active:
                continue
            if profession and p.profession != profession:
                continue
            out.append(p)
        return out

    def default_position(self, profession: str) -> Position | None:
        act = self.positions_of(profession)
        for p in act:
            if p.is_default:
                return p
        return act[0] if act else None

    def find_position_by_name(self, name: str) -> Position | None:
        n = (name or "").strip().lower()
        for p in self.settings.positions:
            if p.name.strip().lower() == n:
                return p
        return None

    def ensure_positions_catalog(self) -> None:
        if not self.settings.positions:
            self.settings.positions = default_positions(start_id=self.new_id())

    def ensure_shift_templates(self) -> None:
        if not self.settings.shift_templates:
            self.settings.shift_templates = default_shift_templates(
                start_id=self.new_id())

    def ensure_production_calendar(self) -> None:
        if not self.settings.production_calendar:
            self.settings.production_calendar = default_production_calendar()

    def next_spare_id(self) -> int:
        used = {p.id for p in self.settings.positions}
        used |= {t.id for t in self.settings.shift_templates}
        used |= {e.id for e in self.employees}
        for e in self.employees:
            used |= {r.id for r in e.extra_rows}
        nid = max(used, default=0) + 1
        while nid in used or nid == self._next_id:
            nid += 1
        return nid

    def shift_template_by_code(self, code: str) -> ShiftTemplate | None:
        if not code:
            return None
        for t in self.settings.shift_templates:
            if t.code == code:
                return t
        return None

    def active_shift_templates(self) -> list[ShiftTemplate]:
        return [t for t in self.settings.shift_templates if t.active]

    shift_templates = active_shift_templates

    def shift_by_code(self, code: str) -> ShiftTemplate | None:
        _aliases = {"С24": "8-8", "ПН": "20-8",
                    "ПД": "8-20", "В16": "16-8"}
        code = _aliases.get(code, code)
        t = self.shift_template_by_code(code)
        return t if t is not None and t.active else None

    def templates_for_slot(self, slot: str,
                           emp: Employee | None = None,
                           ym: str | None = None) -> list[ShiftTemplate]:
        if slot and slot.startswith("extra:"):
            return list(self.active_shift_templates())
        lead = (emp is not None and is_lead_employee(self, emp, ym))
        out = []
        for t in self.active_shift_templates():
            if slot == "sec":
                if t.purpose == SHIFT_SLOT_COMBINED:
                    if emp is not None and emp.secondary_rate is not None:
                        want = {0.5: "С0.5", 0.25: "С0.25"}.get(
                            float(emp.secondary_rate))
                        if want and t.code != want:
                            continue
                elif t.purpose == SHIFT_SLOT_DUTY:
                    if emp is None:
                        continue
                    if not emp.can_do_shifts(self):
                        continue
                    if DUTY_REQUIRES_NARCOTICS and not emp.narcotics_access:
                        continue
                    if emp.day_only and t.covers_night:
                        continue
                else:
                    continue
            else:
                if lead:
                    if t.code == "Д1" and t.purpose == SHIFT_SLOT_DAY:
                        out.append(t)
                    continue
                if t.purpose == SHIFT_SLOT_COMBINED:
                    continue
                if t.purpose == SHIFT_SLOT_DUTY:
                    if emp is not None and not emp.can_do_shifts(self):
                        continue
                    if (DUTY_REQUIRES_NARCOTICS and emp is not None
                            and not emp.narcotics_access):
                        continue
                    if emp is not None and emp.day_only and t.covers_night:
                        continue
                    if emp is not None and emp.no_duty and t.hours >= 24 - 1e-9:
                        continue
            out.append(t)
        return out

    def schedule_rows(self, ym: str | None = None) -> list[dict]:
        def _cat(e):
            if e.profession in ("санитар", "буфетчик"):
                return 3
            if e.profession == "врач":
                return 1
            if (e.group or "").strip():
                return 0
            return 2

        def _grp_key(g: str):
            s = (g or "").strip()
            m = re.match(r"^(\d+)", s)
            if m:
                return (0, int(m.group(1)), s.lower())
            return (1, 0, s.lower())

        def _sort(e):
            cat = _cat(e)
            pos = self.position_by_id(e.effective_position_id(self, ym))
            nm = (pos.name.lower() if pos else "")
            if cat == 0:
                return (0, _grp_key(e.group), e.name.lower())
            if cat == 1:
                if pos and pos.is_head:
                    k = 0
                elif "и.о." in nm and "заведующ" in nm:
                    k = 1
                else:
                    k = 2
                ext = 1 if (e.external_part_time
                            or ("внеш" in nm and "совмест" in nm)) else 0
                return (1, ext, k, e.name.lower())
            if cat == 2:
                if "старшая медсестра" in nm and "и.о." not in nm:
                    k = 0
                elif "и.о." in nm and "старшей медсестр" in nm:
                    k = 1
                else:
                    k = 2
                return (2, k, e.name.lower())
            return (3, 0, e.name.lower())

        ordered = sorted([e for e in self.employees if e.active], key=_sort)
        rows: list[dict] = []
        for e in ordered:
            cat = _cat(e)
            _pname = e.effective_position_name(self, ym)
            _label = f"{e.name} {_pname}".strip()
            rows.append({"key": f"{e.id}:main", "emp": e, "slot": "main",
                         "label": _label, "group": e.group, "kind": "main",
                         "cat": cat})
            if e.internal_part_time and e.secondary_position_id is not None:
                _sec_pos = self.position_by_id(e.secondary_position_id)
                _sec_name = _sec_pos.name if _sec_pos else ""
                if _sec_name == _pname:
                    _sec_name = f"{_sec_name} (совм.)"
                _sec_label = f"{e.name} {_sec_name}".strip()
                rows.append({
                    "key": f"{e.id}:sec", "emp": e, "slot": "sec",
                    "label": _sec_label, "group": e.group,
                    "kind": "part_time", "cat": cat,
                })
            for r in e.extra_rows:
                if not r.active:
                    continue
                if (e.internal_part_time
                        and e.secondary_position_id is not None
                        and r.kind == "external_unit"
                        and r.position_id == e.secondary_position_id):
                    continue
                pos = self.position_by_id(r.position_id)
                pname = pos.name if pos else ""
                suffix = " (и.о.)" if r.kind == "acting" else ""
                rows.append({
                    "key": f"{e.id}:extra:{r.id}",
                    "emp": e, "slot": None, "extra_row": r, "kind": r.kind,
                    "label": f"{e.name} {pname}{suffix}".strip(),
                    "group": e.group, "cat": cat,
                })
        return rows

    @staticmethod
    def migrate_v1_to_v2(raw: dict) -> tuple["ProjectData", list[str]]:
        notes: list[str] = []
        data = ProjectData()
        try:
            raw = copy.deepcopy(raw)
            s_raw = raw.get("settings") or {}
            data.settings.department_name = str(
                s_raw.get("department_name") or Settings().department_name)
            data.settings.hospital_name = ""
            dem = default_demand()
            for prof, vals in (s_raw.get("demand") or {}).items():
                if isinstance(vals, dict):
                    if prof in dem:
                        dem[prof]["day"] = int(vals.get("day", dem[prof]["day"]))
                        dem[prof]["night"] = int(
                            vals.get("night", dem[prof]["night"]))
                    else:
                        dem.setdefault(prof, {"day": 0, "night": 0})
                        dem[prof]["day"] = int(vals.get("day", 0))
                        dem[prof]["night"] = int(vals.get("night", 0))
            dem.setdefault("буфетчик", {"day": 0, "night": 0})
            data.settings.demand = dem
            factor = float(s_raw.get("overwork_factor", 1.25))
            data.settings.overwork_factor = 1.25 if factor == 1.15 else factor
            data.settings.positions = default_positions(start_id=1)
            data.settings.shift_templates = default_shift_templates(
                start_id=data.next_spare_id())
            data.settings.production_calendar = default_production_calendar()

            used_ids: set[int] = set()
            for e_raw in raw.get("employees", []):
                emp = Employee.from_dict(e_raw)
                used_ids.add(int(emp.id))
                pname = (emp.position or "").strip()
                pos = data.find_position_by_name(pname) if pname else None
                if pos is None and pname:
                    can_shifts = bool(not emp.no_duty
                                      and emp.profession in
                                      ("медсестра/медбрат", "санитар"))
                    pos = Position(id=data.next_spare_id(), name=pname,
                                   profession=emp.profession,
                                   is_default=False, can_do_shifts=can_shifts,
                                   active=True)
                    data.settings.positions.append(pos)
                    notes.append(
                        f"Должность «{pname}» не найдена в справочнике — "
                        f"добавлена автоматически (профессия «{emp.profession}», "
                        f"дежурства: {'да' if can_shifts else 'нет'}).")
                if pos is None and not pname:
                    pos = data.default_position(emp.profession)
                if pos is not None:
                    emp.position_id = pos.id
                emp.internal_part_time = False
                emp.secondary_position_id = None
                emp.secondary_rate = None
                emp.can_do_shifts_override = None
                data.employees.append(emp)

            migrated_scheds: dict[str, dict] = {}
            remap_fail = 0
            for ym, blob in (raw.get("schedules") or {}).items():
                cells_new: dict[str, dict] = {}
                for key, val in (blob or {}).get("cells", {}).items():
                    code = (val or {}).get("code")
                    if code in LEGACY_SHIFT_MAP:
                        code = LEGACY_SHIFT_MAP[code]
                    elif code and code not in LEGACY_SHIFT_MAP \
                            and data.shift_template_by_code(code) is None:
                        remap_fail += 1
                        continue
                    cells_new[str(key)] = {"code": code,
                                           "locked": bool((val or {}).get("locked"))}
                migrated_scheds[ym] = {"cells": cells_new}
            if remap_fail:
                notes.append(f"{remap_fail} ячеек со старыми кодами смен "
                             "не удалось сопоставить шаблонам — они удалены.")
            data.schedules = migrated_scheds

            mx = max(used_ids | {0}, default=0)
            nid = int(raw.get("next_id", mx + 1))
            data._next_id = max(nid, mx + 1, data.next_spare_id())
            data.schema_version = 2  # v2 — далее цепочка v2→v3
        except Exception as exc:
            raise RuntimeError(
                f"Ошибка миграции данных из версии 0.1: {exc}") from exc
        if not notes:
            notes.append("Данные успешно обновлены до версии 0.2.")
        return data, notes

    def to_dict(self) -> dict:
        return {
            "schema_version": self.schema_version,
            "settings": self.settings.to_dict(),
            "employees": [e.to_dict() for e in self.employees],
            "schedules": self.schedules,
            "next_id": self._next_id,
        }

    def to_raw_v1(self) -> dict:
        return {
            "schema_version": 1,
            "settings": {
                "department_name": self.settings.department_name,
                "demand": self.settings.demand,
                "overwork_factor": self.settings.overwork_factor,
            },
            "employees": [e.to_dict() for e in self.employees],
            "schedules": self.schedules,
            "next_id": self._next_id,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "ProjectData":
        data = cls()
        data.schema_version = int(d.get("schema_version", SCHEMA_VERSION))
        data.settings = Settings.from_dict(d.get("settings") or {})
        data.employees = [Employee.from_dict(e) for e in d.get("employees", [])]
        data.schedules = d.get("schedules") or {}
        data._next_id = int(d.get("next_id", 1))
        mx = max((e.id for e in data.employees), default=0)
        data._next_id = max(data._next_id, mx + 1)
        return data

    def month_cells(self, ym: str) -> dict[str, dict]:
        return self.schedules.setdefault(ym, {}).setdefault("cells", {})

    @staticmethod
    def _cell_key(emp_id: int, day: int, slot: str = "main") -> str:
        if slot in (None, "", "main"):
            return f"{emp_id}:{day}"
        return f"{emp_id}:{day}:{slot}"

    def get_cell(self, ym: str, emp_id: int, day: int,
                 slot: str = "main") -> tuple[str | None, bool]:
        cell = self.month_cells(ym).get(self._cell_key(emp_id, day, slot))
        if not cell or not cell.get("code"):
            return None, False
        return cell["code"], bool(cell.get("locked", False))

    def set_cell(self, ym: str, emp_id: int, day: int,
                 code: str | None, locked: bool = False,
                 slot: str = "main") -> None:
        key = self._cell_key(emp_id, day, slot)
        cells = self.month_cells(ym)
        if code is None:
            cells.pop(key, None)
        else:
            cells[key] = {"code": code, "locked": bool(locked)}

    def clear_month(self, ym: str, only_unlocked: bool = True) -> None:
        cells = self.month_cells(ym)
        if only_unlocked:
            for k in [k for k, v in cells.items() if not v.get("locked")]:
                cells.pop(k, None)
        else:
            self.schedules[ym] = {"cells": {}}

    @staticmethod
    def migrate_v2_to_v3(raw: dict) -> tuple["ProjectData", list[str]]:
        notes: list[str] = []
        data = ProjectData.from_dict(raw)
        try:
            for p in data.settings.positions:
                if ("заведующий отделением" in p.name.lower()
                        and "и.о." not in p.name.lower()):
                    p.is_head = True
            if not any("и.о." in p.name.lower() and "заведующ" in p.name.lower()
                       for p in data.settings.positions):
                data.settings.positions.append(Position(
                    id=data.next_spare_id(),
                    name="и.о. заведующего отделением",
                    profession="врач", is_default=False,
                    can_do_shifts=True, is_head=False, active=True))

            rename = {"С24": "8-8", "ПН": "20-8", "ПД": "8-20", "В16": "16-8"}
            for t in data.settings.shift_templates:
                if t.code in rename:
                    t.code = rename[t.code]
            defaults = default_shift_templates(start_id=data.next_spare_id())
            for t in defaults:
                if t.code not in {x.code for x in data.settings.shift_templates}:
                    t.id = data.next_spare_id()
                    data.settings.shift_templates.append(t)

            for ym, blob in data.schedules.items():
                for cell in (blob or {}).get("cells", {}).values():
                    code = cell.get("code")
                    if code in rename:
                        cell["code"] = rename[code]

            for e in data.employees:
                if not hasattr(e, "extra_rows"):
                    e.extra_rows = []
                if not hasattr(e, "group"):
                    e.group = ""

            for attr, default in (("head_name", ""), ("senior_nurse_name", ""),
                                  ("footer_text", ""), ("head_employee_id", None)):
                if not hasattr(data.settings, attr):
                    setattr(data.settings, attr, default)

            data.schema_version = 3
            notes.append(
                "Данные обновлены до версии 0.3: справочник шаблонов "
                "приведён к обозначениям боевого графика (8-8, 16-8, "
                "8-20, 20-8, 0-8, 8-16), добавлены статусы К/X и поле is_head.")
        except Exception as exc:
            raise RuntimeError(f"Ошибка миграции v2→v3: {exc}") from exc
        return data, notes


def is_lead_position(pos: "Position | None") -> bool:
    """Руководящая должность: зав., и.о. зав., старшая м/с, и.о. старшей."""
    if pos is None:
        return False
    if pos.is_head:
        return True
    n = pos.name.lower()
    if "и.о." in n and ("заведующ" in n or "старшей медсестр" in n):
        return True
    if "старшая медсестра" in n and "и.о." not in n:
        return True
    return False


def is_lead_employee(data: "ProjectData", emp: "Employee",
                     ym: str | None = None) -> bool:
    pos = data.position_by_id(emp.effective_position_id(data, ym))
    return is_lead_position(pos)


def display_group_name(grp: str) -> str:
    """«1» → «Пост 1», «2» → «Пост 2»; уже «Пост …» не дублируется."""
    g = (grp or "").strip()
    if not g:
        return ""
    if g.isdigit():
        return f"Пост {g}"
    if g.lower().startswith("пост"):
        return g
    m = re.match(r"^(\d+)", g)
    if m:
        return f"Пост {m.group(1)}"
    return g


def _apply_position_demand_defaults(data: ProjectData) -> None:
    """Разовые обновления настроек (версия — в demand_migration_v).
    v1: потребность по названиям должностей там, где она не задана.
    v2: санитарки и буфетчик 0/0, лимит переработки 25%.
    Значения, отличающиеся от прежних умолчаний, не меняются."""
    version = getattr(data.settings, "demand_migration_v", 0)
    if version < 1:
        defaults = {row[0]: (row[5], row[6]) for row in DEFAULT_POSITIONS_TABLE}
        for pos in data.settings.positions:
            if pos.demand_day == 0 and pos.demand_night == 0:
                dd, dn = defaults.get(pos.name, (0, 0))
                if dd or dn:
                    pos.demand_day = dd
                    pos.demand_night = dn
    if version < 2:
        for pos in data.settings.positions:
            if (pos.name in ("санитарка палатная", "буфетчик")
                    and (pos.demand_day, pos.demand_night) == (1, 0)):
                pos.demand_day = 0
        for prof in ("санитар", "буфетчик"):
            if data.settings.demand.get(prof) == {"day": 1, "night": 0}:
                data.settings.demand[prof] = {"day": 0, "night": 0}
        if abs(data.settings.overwork_factor - 1.15) < 1e-9:
            data.settings.overwork_factor = 1.25
    data.settings.demand_migration_v = 2


def default_data_path() -> str:
    appdata = os.environ.get("APPDATA")
    if appdata:
        base = os.path.join(appdata, APP_NAME)
    else:
        base = os.path.join(os.path.expanduser("~"), ".shift_scheduler")
    return os.path.join(base, "data.json")


def _add_new_default_templates(data: ProjectData) -> None:
    """Добавить новые встроенные шаблоны (Д0.25), если их ещё нет."""
    have = {t.code for t in data.settings.shift_templates}
    if "Д0.25" in have:
        return
    for t in default_shift_templates(start_id=0):
        if t.code == "Д0.25":
            t.id = data.next_spare_id()
            data.settings.shift_templates.append(t)
            break


class Storage:
    def __init__(self, path: str | None = None):
        self.path = path or default_data_path()
        self.migration_notes: list[str] = []

    def load(self) -> ProjectData:
        self.migration_notes = []
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except FileNotFoundError:
            return ProjectData()
        except (json.JSONDecodeError, ValueError, TypeError) as exc:
            raise RuntimeError(
                f"Файл данных повреждён или имеет неизвестный формат: {exc}"
            ) from exc
        version = raw.get("schema_version") if isinstance(raw, dict) else None
        try:
            iversion = int(version) if version is not None else 1
        except (TypeError, ValueError):
            iversion = 1
        if iversion < SCHEMA_VERSION:
            backup = self._backup_path(iversion)
            try:
                shutil.copyfile(self.path, backup)
            except OSError as exc:
                raise RuntimeError(
                    f"Не удалось создать резервную копию: {exc}") from exc
            try:
                if iversion == 1:
                    data, n1 = ProjectData.migrate_v1_to_v2(raw)
                    data, n2 = ProjectData.migrate_v2_to_v3(data.to_dict())
                    self.migration_notes = n1 + n2
                elif iversion == 2:
                    data, notes = ProjectData.migrate_v2_to_v3(raw)
                    self.migration_notes = notes
                else:
                    data = ProjectData.from_dict(raw)
            except Exception as exc:
                try:
                    with open(backup, "r", encoding="utf-8") as bf:
                        restored = ProjectData.from_dict(json.load(bf))
                except Exception:
                    restored = None
                msg = (f"Обновление данных до версии {SCHEMA_VERSION} "
                       f"не выполнено: {exc}\n\nРезервная копия: {backup}")
                self.migration_notes = [msg]
                if restored is not None:
                    return restored
                raise RuntimeError(msg) from exc
            _apply_position_demand_defaults(data)
            try:
                self.save(data)
            except OSError as exc:
                raise RuntimeError(
                    f"Данные смигрированы, но сохранить их не удалось: {exc}\n"
                    f"Резервная копия: {backup}") from exc
            return data
        try:
            data = ProjectData.from_dict(raw)
            _add_new_default_templates(data)
            _apply_position_demand_defaults(data)
            return data
        except (KeyError, ValueError, TypeError) as exc:
            raise RuntimeError(
                f"Файл данных повреждён или имеет неизвестный формат: {exc}"
            ) from exc

    def _backup_path(self, version: int = 1) -> str:
        directory = os.path.dirname(self.path) or "."
        base = os.path.basename(self.path)
        stem = os.path.splitext(base)[0] or "data"
        return os.path.join(directory, f"{stem}.v{version}.backup.json")

    def save(self, data: ProjectData) -> None:
        data.schema_version = SCHEMA_VERSION
        directory = os.path.dirname(self.path) or "."
        os.makedirs(directory, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=directory, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data.to_dict(), f, ensure_ascii=False, indent=1)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass