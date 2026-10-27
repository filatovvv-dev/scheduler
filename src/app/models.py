# -*- coding: utf-8 -*-
"""Модели данных Программы «Формирование графика работы сотрудников отделения больницы».

Хранилище — локальный JSON-файл (по умолчанию %APPDATA%/ShiftScheduler/data.json
или ~/.shift_scheduler/data.json). Данные сериализуются атомарно
(запись во временный файл + os.replace), поэтому при аварийном завершении
работы уже сохранённые данные не теряются.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

APP_NAME = "ShiftScheduler"
APP_TITLE = "График работы отделения"
APP_VERSION = "0.2.alpha"
APP_COPYRIGHT = (
    "График работы отделения. Copyright (c) CoScore Uninc., 2026. "
    f"Версия {APP_VERSION}"
)

#: Название больницы по умолчанию (подставляется мастером настройки;
#: в пустом проекте используется значение ниже)
DEFAULT_HOSPITAL_NAME = 'ГБУЗ РК "Республиканская больница им. В.А. Баранова"'
DEFAULT_DEPARTMENT_NAME = "Нейрохирургическое отделение"

SCHEMA_VERSION = 2

# ---------------------------------------------------------------------------
# Справочники
# ---------------------------------------------------------------------------

#: Профессии — неизменяемые константы (ТЗ v0.2, п. 2.1)
PROFESSIONS = ("врач", "медсестра/медбрат", "санитар", "буфетчик")
PROFESSION_SHORT = {"врач": "Вр", "медсестра/медбрат": "МС",
                    "санитар": "Сн", "буфетчик": "Бф"}

RATE_CHOICES = (0.5, 0.75, 1.0, 1.5)
SECONDARY_RATE_CHOICES = (0.25, 0.5)


def is_legacy_profession(prof: str) -> bool:
    """Профессия из списка v0.1 (без «буфетчика»).

    Используется только миграцией v1→v2 (ТЗ v0.2, п. 2.6) для распознавания
    старых проектов; в текущем режиме работы программы не применяется.
    """
    return prof in ("врач", "медсестра/медбрат", "санитар")


# ---------------------------------------------------------------------------
# Шаблоны смен (ТЗ v0.2, п. 4.1)
# ---------------------------------------------------------------------------

#: slot_template: 'day' — дневные (основные), 'combined' — парные совмещения,
#'duty' — дежурства
SHIFT_SLOT_DAY = "day"
SHIFT_SLOT_COMBINED = "combined"
SHIFT_SLOT_DUTY = "duty"


@dataclass
class ShiftTemplate:
    id: int
    code: str                       # 1–4 символа, уникален
    name: str = ""
    start: str = "08:00"            # 'ЧЧ:ММ'
    end: str = "15:42"              # 'ЧЧ:ММ'; для ночных — конец следующего дня
    hours: float = 7.2              # рабочие часы (без обеда)
    lunch: float = 0.0              # обед, ч (0 — без обеда)
    purpose: str = SHIFT_SLOT_DAY   # 'day' | 'combined' | 'duty'
    overnight: bool = False         # смена захватывает следующий день
    covers_night: bool = False      # засчитывается в ночное покрытие
    shortenable: bool = True        # сокращается в предпраздничные дни
    built_in: bool = False          # предустановленный (нельзя удалить)
    active: bool = True

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}

    @classmethod
    def from_dict(cls, d: dict) -> "ShiftTemplate":
        known = {k: d[k] for k in cls.__dataclass_fields__ if k in d}
        return cls(**known)

    @property
    def kind(self) -> str:
        """'day' | 'combined' | 'duty' — категория шаблона."""
        return self.purpose

    def shifted_date(self, day: "date") -> "date":
        """Дата смены с учётом переноса ночной смены на следующий день
        (ТЗ v0.2, п. 4.3): overnight-шаблоны, начинающиеся после полудня
        (например ПН 20:00–08:00), относятся к следующему календарному дню."""
        if not self.overnight:
            return day
        start_min = parse_hhmm(self.start)
        if start_min is not None and start_min >= 12 * 60:
            return day + timedelta(days=1)
        return day

    def shortened_hours(self, day: "date", data: "ProjectData") -> float:
        """Часы шаблона в день ``day`` с предпраздничным сокращаемых смен
        (ТЗ v0.2, п. 4.2)."""
        h = float(self.hours)
        if self.shortenable and is_pre_holiday_date(data, day):
            h -= template_trim_hours(self)
        return max(h, 0.0)


def default_shift_templates(start_id: int = 1) -> list["ShiftTemplate"]:
    """Предустановленные шаблоны смен (ТЗ v0.2, таблица п. 4.1)."""
    rows = [
        # код, название, начало, конец, ч, обед, назначение, overnight,
        # covers_night, shortenable
        ("Д1", "Дневная, 1 ставка", "08:00", "15:42", 7.2, 0.5,
         SHIFT_SLOT_DAY, False, False, True),
        ("Д0.75", "Дневная, 0.75", "08:00", "13:54", 5.4, 0.5,
         SHIFT_SLOT_DAY, False, False, True),
        ("Д0.5", "Дневная, 0.5 (приходящий)", "15:42", "19:18", 3.6, 0.0,
         SHIFT_SLOT_DAY, False, False, True),
        ("С0.5", "Совм. 0.5", "15:42", "19:18", 3.6, 0.0,
         SHIFT_SLOT_COMBINED, False, False, True),
        ("С0.25", "Совм. 0.25", "15:42", "17:30", 1.8, 0.0,
         SHIFT_SLOT_COMBINED, False, False, True),
        ("ПД", "Полусутки день", "08:00", "20:00", 12.0, 0.0,
         SHIFT_SLOT_DUTY, False, False, False),
        ("ПН", "Полусутки ночь", "20:00", "08:00", 12.0, 0.0,
         SHIFT_SLOT_DUTY, True, True, False),
        ("С24", "Сутки", "08:00", "08:00", 24.0, 0.0,
         SHIFT_SLOT_DUTY, True, True, False),
        ("В16", "16 часов", "08:00", "24:00", 16.0, 0.0,
         SHIFT_SLOT_DUTY, True, False, False),
    ]
    return [ShiftTemplate(id=start_id + i, code=c, name=n, start=s, end=e,
                          hours=h, lunch=l, purpose=p, overnight=ov,
                          covers_night=cn, shortenable=sh,
                          built_in=True, active=True)
            for i, (c, n, s, e, h, l, p, ov, cn, sh) in enumerate(rows)]


#: Устаревшие коды смен v0.1 -> коды шаблонов v0.2 (используются только
#: миграцией графиков ProjectData.migrate_v1_to_v2, ТЗ v0.2 п. 2.6)
LEGACY_SHIFT_MAP = {"Д": "Д1", "В": "ПД", "Н": "С24", "С": "Д0.5"}

#: Максимально допустимые суммарные часы одной смены (для ручной проверки)
MAX_SHIFT_HOURS = 24.0

#: Максимальное число смен в сутки у одного сотрудника (сутки после дежурства - отдых)
MAX_WORK_DAYS_PER_48H = 2

#: Часов в рабочий день при 36-часовой неделе (полная ставка) — ТЗ v0.2, п. 3
HOURS_PER_WORKDAY = 7.2


def shift_names_map(data: "ProjectData | None" = None) -> dict[str, str]:
    """Легенда обозначений смен для экспорта/подсказок: активные шаблоны v0.2
    (код → название)."""
    out = {}
    if data is not None:
        for t in data.active_shift_templates():
            out[t.code] = t.name or t.code
    return out


def shift_hours_map(data: "ProjectData | None" = None) -> dict[str, float]:
    """Часы по коду смены (активные шаблоны v0.2)."""
    out = {}
    if data is not None:
        for t in data.settings.shift_templates:
            out[t.code] = float(t.hours)
    return out

STATUS_OK = "ok"
STATUS_VACATION = "vacation"   # отпуск
STATUS_SICK = "sick"           # больничный
STATUS_HIRED = "hired"         # не принят (ранее даты приёма)
STATUS_FIRED = "fired"         # уволен (начиная с даты увольнения)

STATUS_NAMES = {
    STATUS_OK: "",
    STATUS_VACATION: "Отпуск",
    STATUS_SICK: "Больничный",
    STATUS_HIRED: "Не принят",
    STATUS_FIRED: "Уволен",
}


def default_demand() -> dict:
    """Разумные значения по умолчанию: минимальное количество сотрудников
    категории в сутки (днём и ночью)."""
    return {
        "врач": {"day": 2, "night": 1},
        "медсестра/медбрат": {"day": 2, "night": 1},
        "санитар": {"day": 1, "night": 0},
        "буфетчик": {"day": 1, "night": 0},
    }


# ---------------------------------------------------------------------------
# Справочник должностей (ТЗ v0.2, п. 2.2)
# ---------------------------------------------------------------------------

@dataclass
class Position:
    id: int
    name: str                       # уникально в справочнике
    profession: str                 # одна из четырёх профессий
    is_default: bool = False        # должность по умолчанию для своей профессии
    can_do_shifts: bool = False     # разрешены ли суточные дежурства
    active: bool = True

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}

    @classmethod
    def from_dict(cls, d: dict) -> "Position":
        known = {k: d[k] for k in cls.__dataclass_fields__ if k in d}
        return cls(**known)


#: Предустановленный справочник должностей нейрохирургического отделения:
#: (название, профессия, по умолчанию, дежурства)
DEFAULT_POSITIONS_TABLE = [
    ("врач-нейрохирург", "врач", True, True),
    ("заведующий отделением", "врач", False, True),
    ("врач-офтальмолог (внеш. совместительство)", "врач", False, False),
    ("врач-психиатр (внеш. совместительство)", "врач", False, False),
    ("медсестра процедурной", "медсестра/медбрат", False, False),
    ("медсестра перевязочной", "медсестра/медбрат", False, False),
    ("медсестра палатная", "медсестра/медбрат", True, True),
    ("старшая медсестра", "медсестра/медбрат", False, False),
    ("санитарка палатная", "санитар", True, True),
    ("санитарка процедурной", "санитар", False, False),
    ("санитарка перевязочной", "санитар", False, False),
    ("буфетчик", "буфетчик", True, False),
]


def default_positions(start_id: int = 1) -> list["Position"]:
    """Предустановленный справочник должностей (заполняется мастером)."""
    return [Position(id=start_id + i, name=n, profession=p,
                     is_default=dflt, can_do_shifts=shifts, active=True)
            for i, (n, p, dflt, shifts) in enumerate(DEFAULT_POSITIONS_TABLE)]


# ---------------------------------------------------------------------------
# Производственный календарь (ТЗ v0.2, п. 2.3)
# ---------------------------------------------------------------------------

@dataclass
class YearCalendar:
    year: int
    holidays: list[date] = field(default_factory=list)                  # нерабочие праздничные
    pre_holiday_dates: list[date] = field(default_factory=list)         # рабочие предпраздничные
    transferred_working_days: list[date] = field(default_factory=list)  # рабочие сб/вс
    transferred_days_off: list[date] = field(default_factory=list)      # нерабочие будни (перенос)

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


def _jan_holidays(year: int) -> list[date]:
    return [date(year, 1, d) for d in range(1, 9)]   # 1–8 января


def default_production_calendar() -> dict[int, YearCalendar]:
    """Стандартные календари 2026 и 2027 с учётом переносов выходных.

    Для остальных лет — пустой; пользователь заполняет на вкладке «Настройки».

    2026. Переносы: 03.01 -> 09.01, 04.01 -> 31.12.
    Выходные с учётом переносов: 01–11.01, 23.02, 09.03 (перенос с 08.03),
    01.05, 11.05 (перенос с 09.05), 12.06, 04.11, 31.12.
    Предпраздничные (сокращённые рабочие дни): 30.04, 08.05, 11.06, 03.11.

    2027. Переносы: 02.01 -> 05.11, 03.01 -> 31.12, 20.02 -> 22.02
    (20.02 — рабочая суббота).
    Выходные с учётом переносов: 01–10.01, 21–23.02, 06–08.03, 01–03.05,
    08–10.05, 12–14.06, 04–07.11, 31.12.
    Предпраздничные (сокращённые рабочие дни): 20.02, 30.04, 11.06, 03.11.
    """
    c2026 = YearCalendar(
        year=2026,
        # нерабочие праздничные (с учётом переносов; 23.02 — понедельник)
        holidays=[date(2026, 1, d) for d in range(1, 12)] + [
            date(2026, 2, 23), date(2026, 3, 9), date(2026, 5, 1),
            date(2026, 5, 11), date(2026, 6, 12), date(2026, 11, 4),
            date(2026, 12, 31)],
        pre_holiday_dates=[
            date(2026, 4, 30), date(2026, 5, 8), date(2026, 6, 11),
            date(2026, 11, 3)],
        # все перенесённые выходные уже включены в holidays — отдельный
        # список очищен (dead entries убраны)
        transferred_days_off=[],
    )
    c2027 = YearCalendar(
        year=2027,
        # выходные с учётом переносов по списку заказчика:
        # 01-10.01, 21-23.02, 06-08.03, 01-03.05, 08-10.05,
        # 12-14.06, 04-07.11, 31.12
        holidays=[date(2027, 1, d) for d in range(1, 11)] + [
            d for d in (
                *[date(2027, 2, x) for x in range(21, 24)],      # 21–23.02
                *[date(2027, 3, x) for x in range(6, 9)],        # 06–08.03
                *[date(2027, 5, x) for x in (1, 2, 3)],          # 01–03.05
                *[date(2027, 5, x) for x in (8, 9, 10)],         # 08–10.05
                *[date(2027, 6, x) for x in (12, 13, 14)],       # 12–14.06
                *[date(2027, 11, x) for x in (4, 5, 6, 7)],      # 04–07.11
                date(2027, 12, 31),                              # 31.12
            )
        ],
        pre_holiday_dates=[
            date(2027, 2, 20),                            # раб. суббота, -1 ч
            date(2027, 4, 30), date(2027, 6, 11),
            date(2027, 11, 3)],
        transferred_working_days=[date(2027, 2, 20)],     # суббота работает
        transferred_days_off=[],                          # всё уже в holidays
    )
    return {2026: c2026, 2027: c2027}


#: Стандартные праздники РФ (кнопка «Заполнить стандартными праздниками РФ»)
RUSSIA_STANDARD_HOLIDAYS = [
    (1, 1), (1, 2), (1, 3), (1, 4), (1, 5), (1, 6), (1, 7), (1, 8),
    (2, 23), (3, 8), (5, 1), (5, 9), (6, 12), (11, 4),
]


def fill_standard_russian_holidays(cal: YearCalendar) -> None:
    """Заполнить cal.holidays стандартными праздничными днями РФ."""
    hs = [date(cal.year, m, d) for m, d in RUSSIA_STANDARD_HOLIDAYS]
    merged = {d for d in cal.holidays if d.year == cal.year}
    merged.update(hs)
    cal.holidays = sorted(merged)


# ---------------------------------------------------------------------------
# Вспомогательные функции для дат
# ---------------------------------------------------------------------------

def to_iso(d: date) -> str:
    return d.isoformat()


def from_iso(s: str) -> date:
    if isinstance(s, date):
        return s
    return datetime.strptime(s[:10], "%Y-%m-%d").date()


# ---------------------------------------------------------------------------
# Время смен (ТЗ v0.2, пп. 4.1–4.2)
# ---------------------------------------------------------------------------

def parse_hhmm(s: str) -> int | None:
    """'ЧЧ:ММ' -> минуты от начала суток; '24:00' допустимо."""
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
    """Отображаемые (начало, конец) шаблона с учётом предпраздничного
    сокращения: начало фиксировано, конец сдвигается раньше (п. 4.2)."""
    start = parse_hhmm(tpl.start)
    end = parse_hhmm(tpl.end)
    if start is None or end is None:
        return tpl.start, tpl.end
    e = end - int(round(trim_hours * 60))
    if e < start:                     # защита от некорректных данных
        e = start
    return fmt_hhmm(start), fmt_hhmm(e)


def template_trim_hours(tpl: "ShiftTemplate") -> float:
    """Величина предпраздничного сокращения шаблона в ЧАСАХ (п. 4.2):
    1.0 ч при ставке 1.0, 0.75 — при 0.75, 0.5 — при 0.5, 0.25 — при 0.25;
    для произвольных шаблонов — пропорционально hours/7.2.
    Дежурства (shortenable=False) не сокращаются — 0."""
    if not tpl.shortenable:
        return 0.0
    h = float(tpl.hours)
    for ref, tr in ((7.2, 1.0), (5.4, 0.75), (3.6, 0.5), (1.8, 0.25)):
        if abs(h - ref) < 1e-6:
            return tr
    return round(h / 7.2, 2)


def month_range(year: int, month: int) -> list[date]:
    """Все календарные дни указанного месяца."""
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


# ---------------------------------------------------------------------------
# Классы данных
# ---------------------------------------------------------------------------

@dataclass
class Period:
    """Период отпуска или больничного (включительно)."""
    id: int
    kind: str                 # 'vacation' | 'sick'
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
    """Карточка сотрудника (ТЗ v0.1 п. 3.1.1 + дельта ТЗ v0.2 п. 2.5)."""
    id: int
    name: str = ""                          # ФИО
    profession: str = "врач"                # врач / медсестра/медбрат / санитар / буфетчик
    position: str = ""                      # должность (текст; legacy v1)
    position_id: int | None = None          # ссылка на справочник Position (v2)
    external_part_time: bool = False        # внешнее совместительство
    narcotics_access: bool = True           # допуск к наркотическим/сильнодействующим
    day_only: bool = False                  # только дневная работа
    no_duty: bool = False                   # исключение суточных дежурств
    rate: float = 1.0                       # 0.5 / 0.75 / 1.0 / 1.5 (основная)
    internal_part_time: bool = False        # внутреннее совместительство
    secondary_position_id: int | None = None
    secondary_rate: float | None = None     # 0.25 или 0.5
    can_do_shifts_override: bool | None = None  # None = наследовать от должности
    hired_from: date | None = None          # дата приёма (если не с начала работы отдела)
    fired_from: date | None = None          # дата увольнения (первый нерабочий день)
    active: bool = True                     # сотрудник учтён в графике
    periods: list[Period] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = {k: getattr(self, k) for k in self.__dataclass_fields__}
        d["periods"] = [p.to_dict() for p in self.periods]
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
        )

    # ---- вспомогательное ----------------------------------------------------
    def position_name(self, data: "ProjectData | None" = None) -> str:
        """Название должности из справочника (v2); если должность не найдена —
        старая текстовая строка ``position`` (сохраняется миграцией v1→v2)."""
        if data is not None:
            pos = data.position_by_id(self.position_id)
            if pos:
                return pos.name
        return self.position or ""

    def total_rate(self) -> float:
        """Суммарная ставка: основная + внутреннее совместительство."""
        r = float(self.rate or 0)
        if self.internal_part_time and self.secondary_rate:
            r += float(self.secondary_rate)
        return r

    def allowed_day_codes(self, data: ProjectData) -> tuple[str, ...]:
        """Коды дневных шаблонов смен, доступных как основная смена (ТЗ v0.2,
        п. 4.1): активные дневные шаблоны, подобранные под ставку.

        Подбор по длительности: шаблон ~7,2 ч доступен при ставке 1.0/1.5,
        ~5,4 ч — при 0.75, ~3,6 ч — при 0.5; более длинные дневные шаблоны
        доступны при любой полной ставке. Пользовательские дневные шаблоны
        без привязки к стандартной длительности считаются общими.
        """
        codes: list[str] = []
        r = float(self.rate or 0)
        for t in data.active_shift_templates():
            if t.purpose != SHIFT_SLOT_DAY:
                continue
            h = float(t.hours)
            if abs(h - 5.4) < 1e-6:
                if r >= 0.75:
                    codes.append(t.code)
            elif abs(h - 3.6) < 1e-6:
                if abs(r - 0.5) < 1e-9:
                    codes.append(t.code)
            elif h <= 6.0:
                continue          # короткие «приходящие» — только для 0.5
            else:
                if r >= 1.0:
                    codes.append(t.code)
        return tuple(codes)

    def combined_code(self, data: ProjectData) -> str | None:
        """Парный шаблон совмещения для secondary_rate (С0.5 / С0.25)."""
        want = {0.5: "С0.5", 0.25: "С0.25"}.get(float(self.secondary_rate or 0))
        if want is None:
            return None
        for t in data.shift_templates():
            if t.active and t.code == want:
                return t.code
        return None

    def duty_codes(self, data: ProjectData) -> tuple[str, ...]:
        """Коды дежурств, доступные сотруднику: право по должности/override
        (п. 2.5), допуск к наркотическим средствам, ограничения режима работы
        (day_only, no_duty)."""
        if not self.can_do_shifts(data):
            return ()
        if not self.narcotics_access:
            return ()
        # ТЗ: ставки 0,5 и 0,75 работают только в дневные смены —
        # дежурства (в т.ч. ПД/ПН) им не назначаются
        if float(self.rate or 0) < 1.0 - 1e-9:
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
        """Право на дежурства: override важнее должности; no_duty запрещает всё."""
        if self.no_duty:
            return False
        if self.can_do_shifts_override is not None:
            return bool(self.can_do_shifts_override)
        if data is None:
            return False
        pos = data.position_by_id(self.position_id)
        return bool(pos and pos.can_do_shifts)

    def allowed_shift_codes(self, data: "ProjectData | None" = None) -> tuple[str, ...]:
        """Все коды смен, допустимые сотруднику (дневные + дежурства), без дублей."""
        if data is None:
            return ()
        out: list[str] = []
        for c in (*self.allowed_day_codes(data), *self.duty_codes(data)):
            if c not in out:
                out.append(c)
        return tuple(out)

    def shift_hours(self, data: ProjectData, code: str,
                    day: date | None = None) -> float:
        """Часы смены по шаблону; на предпраздничном рабочем дне сокращаемые
        шаблоны уменьшаются на величину своей ставки (ТЗ v0.2, п. 4.2)."""
        tpl = data.shift_by_code(code)
        if tpl is None:
            return 0.0
        h = float(tpl.hours)
        if day is not None and tpl.shortenable and is_pre_holiday_date(data, day):
            h -= template_trim_hours(tpl)
        return max(h, 0.0)

    def can_work_on(self, day: date) -> bool:
        """Работает ли сотрудник в этот день (учёт приёма/увольнения/активности)."""
        if not self.active:
            return False
        if self.hired_from and day < self.hired_from:
            return False
        if self.fired_from and day >= self.fired_from:
            return False
        return True

    def is_working_day_for(self, data: "ProjectData", day: date) -> bool:
        """Доступен ли день для планирования смен сотрудника.

        Дополнительно к can_work_on: сотрудники «только дневная работа» не
        планируются в выходные и праздничные дни производственного календаря
        (ТЗ v0.2; замечание P0.1 smoke-теста). Предпраздничные рабочие дни
        разрешены — смена в них сокращается (п. 4.2). Ночные дежурства
        круглосуточного покрытия на «только дневную» не распространяются.
        """
        if not self.can_work_on(day):
            return False
        if self.day_only:
            cal = data.settings.production_calendar.get(day.year) \
                or data.settings.production_calendar.get(str(day.year))
            if day.weekday() >= 5:
                # рабочая перенесённая суббота/воскресенье — всё же рабочий день
                if not (cal and day in cal.transferred_working_days
                        and day not in cal.holidays):
                    return False
            if cal is not None and (day in cal.holidays
                                    or day in cal.transferred_days_off):
                return False
        return True

    def status_on(self, day: date) -> str:
        """Статус дня: отпуск/больничный/не принят/уволен/рабочий."""
        if self.hired_from and day < self.hired_from:
            return STATUS_HIRED
        if self.fired_from and day >= self.fired_from:
            return STATUS_FIRED
        for p in self.periods:
            if p.start <= day <= p.end:
                return STATUS_VACATION if p.kind == "vacation" else STATUS_SICK
        return STATUS_OK


def is_pre_holiday_date(data: ProjectData, d: date) -> bool:
    """Предпраздничный рабочий день по производственному календарю года."""
    cal = data.settings.production_calendar.get(d.year)
    if cal is None:
        return False
    if d not in cal.pre_holiday_dates:
        return False
    # должен попадать в рабочие дни (не праздник, не перенесённый выходной)
    if d in cal.holidays or d in cal.transferred_days_off:
        return False
    return True


@dataclass
class Settings:
    """Настройки формирования графика (п. 3.1.4 ТЗ v0.1 + п. 2.4 ТЗ v0.2)."""
    department_name: str = "Терапевтическое отделение"
    #: название больницы для шапки экспорта (v0.2)
    hospital_name: str = ""
    demand: dict = field(default_factory=default_demand)
    #: максимально допустимое пересечение месячной нормы часов (коэффициент)
    overwork_factor: float = 1.15
    #: справочник должностей (редактируется пользователем)
    positions: list["Position"] = field(default_factory=list)
    #: редактируемый справочник шаблонов смен
    shift_templates: list["ShiftTemplate"] = field(default_factory=list)
    #: производственный календарь по годам
    production_calendar: dict[int, "YearCalendar"] = field(default_factory=dict)

    def to_dict(self) -> dict:
        cal = {}
        for y, c in self.production_calendar.items():
            if isinstance(c, YearCalendar):
                cal[str(y)] = c.to_dict()
            elif isinstance(c, dict):
                cal[str(y)] = c
        return {"department_name": self.department_name,
                "hospital_name": self.hospital_name,
                "demand": copy.deepcopy(self.demand),
                "overwork_factor": self.overwork_factor,
                "positions": [p.to_dict() for p in self.positions],
                "shift_templates": [t.to_dict() for t in self.shift_templates],
                "production_calendar": cal}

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
        return cls(department_name=d.get("department_name", cls.department_name),
                   hospital_name=str(d.get("hospital_name", "") or ""),
                   demand=dem,
                   overwork_factor=float(d.get("overwork_factor", 1.15)),
                   positions=[Position.from_dict(p)
                              for p in (d.get("positions") or [])],
                   shift_templates=[ShiftTemplate.from_dict(t)
                                    for t in (d.get("shift_templates") or [])],
                   production_calendar=cal)


@dataclass
class ProjectData:
    """Корневой документ: сотрудники + настройки + отформатированный график."""
    schema_version: int = SCHEMA_VERSION
    settings: Settings = field(default_factory=Settings)
    employees: list[Employee] = field(default_factory=list)
    #: график: {"YYYY-MM": {"cells": {"emp_id:DD": {"code": "Д", "locked": false}}}}
    schedules: dict[str, dict] = field(default_factory=dict)
    _next_id: int = 1

    # ---- идентификаторы ------------------------------------------------------
    def new_id(self) -> int:
        nid = self._next_id
        self._next_id += 1
        return nid

    def employee_by_id(self, emp_id: int) -> Employee | None:
        for e in self.employees:
            if e.id == emp_id:
                return e
        return None

    # ---- справочники (ТЗ v0.2) ----------------------------------------------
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
        """Должность по умолчанию для профессии (is_default), иначе первая активная."""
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
        """Если справочник должностей пуст — заполнить предустановленным."""
        if not self.settings.positions:
            self.settings.positions = default_positions(start_id=self.new_id())

    def ensure_shift_templates(self) -> None:
        """Если справочник шаблонов смен пуст — заполнить предустановленным."""
        if not self.settings.shift_templates:
            self.settings.shift_templates = default_shift_templates(
                start_id=self.new_id())

    def ensure_production_calendar(self) -> None:
        """Если производственный календарь пуст — заполнить 2026/2027."""
        if not self.settings.production_calendar:
            self.settings.production_calendar = default_production_calendar()

    def next_spare_id(self) -> int:
        """Свободный id для элементов вне основного счётчика записей."""
        used = {p.id for p in self.settings.positions}
        used |= {t.id for t in self.settings.shift_templates}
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

    #: алиасы, используемые модулями расчёта/GUI
    shift_templates = active_shift_templates

    def shift_by_code(self, code: str) -> ShiftTemplate | None:
        """Активный шаблон по коду (или None)."""
        t = self.shift_template_by_code(code)
        return t if t is not None and t.active else None

    def templates_for_slot(self, slot: str,
                           emp: Employee | None = None) -> list[ShiftTemplate]:
        """Допустимые шаблоны для слота ячейки ('main'/'sec') сотрудника."""
        out = []
        for t in self.active_shift_templates():
            if slot == "sec":
                if t.purpose != SHIFT_SLOT_COMBINED:
                    continue
                if emp is not None and emp.secondary_rate is not None:
                    want = {0.5: "С0.5", 0.25: "С0.25"}.get(float(emp.secondary_rate))
                    if want and t.code != want:
                        continue
            else:
                if t.purpose == SHIFT_SLOT_COMBINED:
                    continue
                if t.purpose == SHIFT_SLOT_DUTY:
                    if emp is not None and not emp.can_do_shifts(self):
                        continue
                    if emp is not None and not emp.narcotics_access:
                        continue
                    if emp is not None and emp.day_only and t.covers_night:
                        continue
                    if emp is not None and emp.no_duty and t.hours >= 24 - 1e-9:
                        continue
            out.append(t)
        return out

    # ---- строки графика (ТЗ v0.2, п. 4.3) ------------------------------------
    def schedule_rows(self, ym: str | None = None) -> list[dict]:
        """Строки таблицы графика для активных сотрудников.

        Каждая строка: {"key": f"{emp_id}:{slot}", "emp": Employee,
        "slot": 'main'|'sec', "label": подпись}
        • без внутр. совместительства или при праве на дежурства — одна
          объединённая строка;
        • с внутр. совместительством без права на дежурства — две строки.
        """
        rows: list[dict] = []
        for e in self.employees:
            if not e.active:
                continue
            split = (e.internal_part_time and e.secondary_position_id is not None
                     and not e.can_do_shifts(self))
            if split:
                rows.append({"key": f"{e.id}:main", "emp": e, "slot": "main",
                             "label": f"{e.name} (осн.)"})
                rows.append({"key": f"{e.id}:sec", "emp": e, "slot": "sec",
                             "label": f"{e.name} (совм.)"})
            else:
                rows.append({"key": f"{e.id}:main", "emp": e, "slot": "main",
                             "label": e.name})
        return rows

    # ---- миграция схемы v1 -> v2 (ТЗ v0.2, п. 2.6) --------------------------
    @staticmethod
    def migrate_v1_to_v2(raw: dict) -> tuple["ProjectData", list[str]]:
        """Мигрировать словарь данных схемы v1 в схему v2.

        Возвращает (данные, список сообщений). Вызывается из Storage.load;
        резервное копирование и откат при ошибке выполняются там же.
        """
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
            # п. 2.6.6: demand["буфетчик"] по умолчанию
            dem.setdefault("буфетчик", {"day": 1, "night": 0})
            data.settings.demand = dem
            data.settings.overwork_factor = float(
                s_raw.get("overwork_factor", 1.15))
            # п. 2.6.2: предустановленные справочники и календарь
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
                    # п. 2.6.3: создать новую должность для неизвестного имени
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
                    # пустая строка должности — должность по умолчанию профессии
                    pos = data.default_position(emp.profession)
                if pos is not None:
                    emp.position_id = pos.id
                # п. 2.6.4
                emp.internal_part_time = False
                emp.secondary_position_id = None
                emp.secondary_rate = None
                emp.can_do_shifts_override = None
                # перенос старых графиков: коды смен v0.1 -> шаблоны v0.2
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
            data.schema_version = SCHEMA_VERSION
        except Exception as exc:      # noqa: BLE001 — любой сбой = откат
            raise RuntimeError(
                f"Ошибка миграции данных из версии 0.1: {exc}") from exc
        if not notes:
            notes.append("Данные успешно обновлены до версии 0.2 "
                         "(справочники должностей и шаблонов смен заполнены "
                         "предустановленными значениями, добавлен производственный "
                         "календарь 2026/2027).")
        return data, notes

    # ---- сериализация --------------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "schema_version": self.schema_version,
            "settings": self.settings.to_dict(),
            "employees": [e.to_dict() for e in self.employees],
            "schedules": self.schedules,
            "next_id": self._next_id,
        }

    def to_raw_v1(self) -> dict:
        """Словарь в формате схемы v1 (для тестов миграции и ручного
        отката). Старые сотрудники сохраняются с текстовым ``position``."""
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

    # ---- график ---------------------------------------------------------------
    def month_cells(self, ym: str) -> dict[str, dict]:
        """Ячейки графика за месяц 'YYYY-MM'.

        Ключи (ТЗ v0.2, п. 4.3): 'empId:DD' — слот 'main';
        'empId:DD:sec' — слот внутреннего совместительства.
        """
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


# ---------------------------------------------------------------------------
# Хранилище
# ---------------------------------------------------------------------------

def default_data_path() -> str:
    """Путь к файлу данных по умолчанию (локальное хранилище)."""
    appdata = os.environ.get("APPDATA")
    if appdata:
        base = os.path.join(appdata, APP_NAME)
    else:
        base = os.path.join(os.path.expanduser("~"), ".shift_scheduler")
    return os.path.join(base, "data.json")


class Storage:
    """Загрузка/сохранение ProjectData в JSON-файл с атомарной записью."""

    def __init__(self, path: str | None = None):
        self.path = path or default_data_path()
        #: сообщения о миграции схемы v1 -> v2 (для показа пользователю)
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
            # --- миграция v1 -> v2 с резервным копированием и откатом (п. 2.6)
            backup = self._backup_path()
            try:
                shutil.copyfile(self.path, backup)
            except OSError as exc:
                raise RuntimeError(
                    f"Не удалось создать резервную копию перед обновлением "
                    f"данных: {exc}") from exc
            try:
                data, notes = ProjectData.migrate_v1_to_v2(raw)
            except Exception as exc:
                # откат: исходный файл не тронут (копия уже сделана),
                # данные остаются в формате v1
                try:
                    with open(backup, "r", encoding="utf-8") as bf:
                        restored = ProjectData.from_dict(json.load(bf))
                except Exception:      # noqa: BLE001
                    restored = None
                msg = (f"Обновление данных до версии 0.2 не выполнено: {exc}\n\n"
                       f"Резервная копия сохранена: {backup}")
                if restored is not None:
                    msg += "\nПрограмма продолжит работу со старой версией данных."
                self.migration_notes = [msg]
                if restored is not None:
                    return restored
                raise RuntimeError(msg) from exc
            self.migration_notes = notes
            try:
                self.save(data)       # п. 2.6.7: schema_version=2; сохранить
            except OSError as exc:
                raise RuntimeError(
                    f"Данные смигрированы, но сохранить их не удалось: {exc}\n"
                    f"Резервная копия: {backup}") from exc
            return data
        try:
            return ProjectData.from_dict(raw)
        except (KeyError, ValueError, TypeError) as exc:
            raise RuntimeError(
                f"Файл данных повреждён или имеет неизвестный формат: {exc}"
            ) from exc

    def _backup_path(self) -> str:
        directory = os.path.dirname(self.path) or "."
        base = os.path.basename(self.path)
        stem = os.path.splitext(base)[0] or "data"
        return os.path.join(directory, f"{stem}.v1.backup.json")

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
            os.replace(tmp, self.path)      # атомарная замена
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
