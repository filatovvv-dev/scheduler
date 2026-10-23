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
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

APP_NAME = "ShiftScheduler"
APP_TITLE = "График работы отделения"
APP_VERSION = "0.1.alpha"
APP_COPYRIGHT = (
    "График работы отделения. Copyright (c) CoScore Uninc., 2026. "
    f"Версия {APP_VERSION}"
)

SCHEMA_VERSION = 1

# ---------------------------------------------------------------------------
# Справочники
# ---------------------------------------------------------------------------

PROFESSIONS = ("врач", "медсестра/медбрат", "санитар")
PROFESSION_SHORT = {"врач": "Вр", "медсестра/медбрат": "МС", "санитар": "Сн"}

RATE_CHOICES = (0.5, 0.75, 1.0, 1.5)

SHIFT_TYPES = ("Д", "В", "Н", "С")
#: Код -> человекочитаемое название смены
SHIFT_NAMES = {
    "Д": "Дневная смена (12 ч)",
    "В": "Вечерняя смена (12 ч)",
    "Н": "Дежурство суточное (24 ч)",
    "С": "Сокращённая дневная смена (6 ч)",
}
#: Код -> длительность в часах
SHIFT_HOURS = {"Д": 12, "В": 12, "Н": 24, "С": 6}

#: Ограничения по ставке: максимально допустимые типы смен
_ALLOWED_SHIFTS_BY_RATE = {
    0.5: ("Д", "В", "С"),
    0.75: ("Д", "В", "С"),
    1.0: ("Д", "В", "Н", "С"),
    1.5: ("Д", "В", "Н", "С"),
}

#: Ориентировочная месячная норма часов по ставке (5-дневная рабочая неделя)
MONTHLY_NORM_HOURS = {0.5: 80, 0.75: 120, 1.0: 160, 1.5: 240}

#: Максимальное число смен в сутки у одного сотрудника (сутки после дежурства - отдых)
MAX_WORK_DAYS_PER_48H = 2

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
    }


# ---------------------------------------------------------------------------
# Вспомогательные функции для дат
# ---------------------------------------------------------------------------

def to_iso(d: date) -> str:
    return d.isoformat()


def from_iso(s: str) -> date:
    if isinstance(s, date):
        return s
    return datetime.strptime(s[:10], "%Y-%m-%d").date()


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
    """Базовая карточка сотрудника (п. 3.1.1 ТЗ)."""
    id: int
    name: str = ""                          # ФИО
    profession: str = "врач"                # врач / медсестра/медбрат / санитар
    position: str = ""                      # должность (текст)
    external_part_time: bool = False        # внешнее совместительство
    narcotics_access: bool = False          # допуск к наркотическим/сильнодействующим
    day_only: bool = False                  # только дневная работа
    no_duty: bool = False                   # исключение суточных дежурств
    rate: float = 1.0                       # 0.5 / 0.75 / 1.0 / 1.5
    hired_from: date | None = None          # дата приёма (если не с начала работы отдела)
    fired_from: date | None = None          # дата увольнения (первый нерабочий день)
    active: bool = True                     # сотрудник учтён в графике
    periods: list[Period] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "name": self.name, "profession": self.profession,
            "position": self.position,
            "external_part_time": self.external_part_time,
            "narcotics_access": self.narcotics_access,
            "day_only": self.day_only, "no_duty": self.no_duty,
            "rate": self.rate,
            "hired_from": to_iso(self.hired_from) if self.hired_from else None,
            "fired_from": to_iso(self.fired_from) if self.fired_from else None,
            "active": self.active,
            "periods": [p.to_dict() for p in self.periods],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Employee":
        return cls(
            id=int(d["id"]), name=d.get("name", ""),
            profession=d.get("profession", "врач"),
            position=d.get("position", ""),
            external_part_time=bool(d.get("external_part_time", False)),
            narcotics_access=bool(d.get("narcotics_access", False)),
            day_only=bool(d.get("day_only", False)),
            no_duty=bool(d.get("no_duty", False)),
            rate=float(d.get("rate", 1.0)),
            hired_from=from_iso(d["hired_from"]) if d.get("hired_from") else None,
            fired_from=from_iso(d["fired_from"]) if d.get("fired_from") else None,
            active=bool(d.get("active", True)),
            periods=[Period.from_dict(p) for p in d.get("periods", [])],
        )

    # ---- вспомогательное ----------------------------------------------------
    def allowed_shift_codes(self) -> tuple[str, ...]:
        """Типы смен, допустимые для сотрудника по базовым настройкам."""
        codes = set(_ALLOWED_SHIFTS_BY_RATE.get(self.rate, ("Д", "В", "С")))
        if self.day_only or self.no_duty:
            codes.discard("Н")
        if self.day_only:
            codes.discard("В")
        return tuple(c for c in SHIFT_TYPES if c in codes)

    def can_work_on(self, day: date) -> bool:
        """Работает ли сотрудник в этот день (учёт приёма/увольнения/активности)."""
        if not self.active:
            return False
        if self.hired_from and day < self.hired_from:
            return False
        if self.fired_from and day >= self.fired_from:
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


@dataclass
class Settings:
    """Настройки формирования графика (п. 3.1.4)."""
    department_name: str = "Терапевтическое отделение"
    demand: dict = field(default_factory=default_demand)
    #: максимально допустимое пересечение месячной нормы часов (коэффициент)
    overwork_factor: float = 1.15

    def to_dict(self) -> dict:
        return {"department_name": self.department_name,
                "demand": copy.deepcopy(self.demand),
                "overwork_factor": self.overwork_factor}

    @classmethod
    def from_dict(cls, d: dict) -> "Settings":
        dem = default_demand()
        for prof, vals in (d.get("demand") or {}).items():
            if prof in dem and isinstance(vals, dict):
                dem[prof]["day"] = int(vals.get("day", dem[prof]["day"]))
                dem[prof]["night"] = int(vals.get("night", dem[prof]["night"]))
        return cls(department_name=d.get("department_name", cls.department_name),
                   demand=dem,
                   overwork_factor=float(d.get("overwork_factor", 1.15)))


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

    # ---- сериализация --------------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "schema_version": self.schema_version,
            "settings": self.settings.to_dict(),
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
        """Ячейки графика за месяц 'YYYY-MM': ключ 'empId:DD' -> {'code','locked'}."""
        return self.schedules.setdefault(ym, {}).setdefault("cells", {})

    def get_cell(self, ym: str, emp_id: int, day: int) -> tuple[str | None, bool]:
        cell = self.month_cells(ym).get(f"{emp_id}:{day}")
        if not cell or not cell.get("code"):
            return None, False
        return cell["code"], bool(cell.get("locked", False))

    def set_cell(self, ym: str, emp_id: int, day: int,
                 code: str | None, locked: bool = False) -> None:
        key = f"{emp_id}:{day}"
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

    def load(self) -> ProjectData:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            return ProjectData.from_dict(raw)
        except FileNotFoundError:
            return ProjectData()
        except (json.JSONDecodeError, KeyError, ValueError, TypeError) as exc:
            raise RuntimeError(
                f"Файл данных повреждён или имеет неизвестный формат: {exc}"
            ) from exc

    def save(self, data: ProjectData) -> None:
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
