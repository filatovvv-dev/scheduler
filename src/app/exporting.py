# -*- coding: utf-8 -*-
"""Экспорт графика в PDF и XLSX (п. 3.1.6 ТЗ).

Экспортируемый документ содержит:
* заголовок с названием отделения и месяцем;
* таблицу графика (сотрудники × дни месяца, типы смен/отметки);
* сводку по нагрузке (смены/часы) для каждого сотрудника;
* легенду типов смен.
"""
from __future__ import annotations

import os
from datetime import date

from .models import (
    APP_COPYRIGHT, Employee, ProjectData, SHIFT_HOURS, SHIFT_NAMES,
    STATUS_OK, month_name_ru, month_range,
)
from .scheduler import employee_summary

#: отметки вместо кодов смен для нерабочих периодов
STATUS_MARK = {
    "vacation": "ОТ",
    "sick": "Б",
    "hired": "—",
    "fired": "ув",
}


def _month_cells_grid(data: ProjectData, ym: str) -> tuple[list[Employee], list[date]]:
    year, month = map(int, ym.split("-"))
    days = month_range(year, month)
    emps = [e for e in data.employees if e.active]
    return emps, days


def _cell_value(data: ProjectData, ym: str, emp: Employee, day: date) -> str:
    code, locked = data.get_cell(ym, emp.id, day.day)
    if code:
        # ручные корректировки помечаем звёздочкой в PDF/XLSX
        return code + ("*" if locked else "")
    status = emp.status_on(day)
    if status == STATUS_OK:
        return ""
    return STATUS_MARK.get(status, "")


# ---------------------------------------------------------------------------
# XLSX
# ---------------------------------------------------------------------------

def export_xlsx(data: ProjectData, ym: str, path: str) -> None:
    """Сохранить график в файл XLSX."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    emps, days = _month_cells_grid(data, ym)
    year, month = map(int, ym.split("-"))

    wb = Workbook()
    ws = wb.active
    ws.title = f"График {ym}"

    thin = Side(style="thin", color="999999")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center")
    header_fill = PatternFill("solid", fgColor="D9E2F3")
    weekend_fill = PatternFill("solid", fgColor="FDEBD0")
    locked_fill = PatternFill("solid", fgColor="E2EFDA")

    ncols = 4 + len(days) + 2   # ФИО, проф, должность, ставка + дни + смены/часы

    # Заголовок
    ws.cell(1, 1, f"График работы сотрудников — {data.settings.department_name}")
    ws.cell(1, 1).font = Font(bold=True, size=14)
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ncols)
    ws.cell(2, 1, f"{month_name_ru(month)} {year}")
    ws.cell(2, 1).font = Font(bold=True, size=12)
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=ncols)

    # Шапка таблицы
    r = 4
    heads = ["ФИО", "Профессия", "Должность", "Ставка"]
    for i, h in enumerate(heads, start=1):
        c = ws.cell(r, i, h)
        c.font = Font(bold=True)
        c.fill = header_fill
        c.border = border
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for j, d in enumerate(days):
        c = ws.cell(r, 5 + j, d.day)
        c.font = Font(bold=True)
        c.fill = header_fill
        c.border = border
        c.alignment = center
        ws.cell(r + 1, 5 + j, "В" if d.weekday() >= 5 else "").alignment = center
    for k, h in enumerate(["Смен", "Часов"]):
        c = ws.cell(r, 5 + len(days) + k, h)
        c.font = Font(bold=True)
        c.fill = header_fill
        c.border = border
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    # Строки сотрудников
    summary = {s["id"]: s for s in employee_summary(data, ym)}
    for i, emp in enumerate(emps):
        row = r + 1 + i
        vals = [emp.name, emp.profession, emp.position, f"{emp.rate:g}"]
        for k, v in enumerate(vals, start=1):
            c = ws.cell(row, k, v)
            c.border = border
        for j, d in enumerate(days):
            c = ws.cell(row, 5 + j, _cell_value(data, ym, emp, d))
            c.border = border
            c.alignment = center
            if d.weekday() >= 5:
                c.fill = weekend_fill
            code, locked = data.get_cell(ym, emp.id, d.day)
            if code and locked:
                c.fill = locked_fill
        s = summary.get(emp.id, {"shifts": 0, "hours": 0})
        ws.cell(row, 5 + len(days), s["shifts"]).border = border
        ws.cell(row, 5 + len(days) + 1, s["hours"]).border = border

    # Легенда и примечания
    lr = r + 1 + len(emps) + 1
    ws.cell(lr, 1, "Обозначения:").font = Font(bold=True)
    legend = "; ".join(f"{k} — {v}" for k, v in SHIFT_NAMES.items())
    ws.cell(lr + 1, 1, legend)
    ws.cell(lr + 2, 1, "ОТ — отпуск; Б — больничный; ув — уволен; * — ручная корректировка.")
    ws.cell(lr + 4, 1, APP_COPYRIGHT)

    # Ширины колонок
    ws.column_dimensions["A"].width = 28
    ws.column_dimensions["B"].width = 16
    ws.column_dimensions["C"].width = 20
    ws.column_dimensions["D"].width = 8
    for j in range(len(days)):
        ws.column_dimensions[get_column_letter(5 + j)].width = 4.5
    ws.freeze_panes = ws.cell(r + 1, 5)

    wb.save(path)


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------

def _find_cyrillic_font() -> str | None:
    """Найти TTF-шрифт с кириллицей (Windows: Arial/Tahoma/Calibri, Linux: DejaVu)."""
    candidates = [
        r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\tahoma.ttf",
        r"C:\Windows\Fonts\calibri.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    for p in candidates:
        if os.path.exists(p):
            return p
    return None


def export_pdf(data: ProjectData, ym: str, path: str) -> None:
    """Сохранить график в файл PDF (альбомная ориентация A4/A3 по необходимости)."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A3, A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import (
        LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle,
    )

    font_name = "Helvetica"
    font_bold = "Helvetica-Bold"
    ttf = _find_cyrillic_font()
    if ttf:
        try:
            pdfmetrics.registerFont(TTFont("Cyrillic", ttf))
            bold_path = ttf.replace("Regular", "Bold").replace("-Regular", "-Bold")
            if os.path.exists(bold_path):
                pdfmetrics.registerFont(TTFont("Cyrillic-Bold", bold_path))
                font_bold = "Cyrillic-Bold"
            else:
                font_bold = "Cyrillic"
            font_name = "Cyrillic"
        except Exception:
            pass

    emps, days = _month_cells_grid(data, ym)
    year, month = map(int, ym.split("-"))

    styles = getSampleStyleSheet()
    st_title = ParagraphStyle("t", parent=styles["Normal"], fontName=font_bold,
                              fontSize=14, leading=17)
    st_month = ParagraphStyle("m", parent=styles["Normal"], fontName=font_bold,
                              fontSize=12, leading=15)
    st_small = ParagraphStyle("s", parent=styles["Normal"], fontName=font_name,
                              fontSize=8, leading=10)
    st_cell = ParagraphStyle("c", parent=st_small, alignment=1)

    story = [
        Paragraph(f"График работы сотрудников — {data.settings.department_name}",
                  st_title),
        Paragraph(f"{month_name_ru(month)} {year}", st_month),
        Spacer(1, 6),
    ]

    # Таблица: ФИО + дни + смены + часы
    header = ["ФИО"] + [str(d.day) for d in days] + ["См", "Ч"]
    rows: list[list] = [[Paragraph(f"<b>{h}</b>", st_cell) for h in header]]
    summary = {s["id"]: s for s in employee_summary(data, ym)}
    for emp in emps:
        line = [Paragraph(emp.name or f"#{emp.id}", st_small)]
        for d in days:
            line.append(Paragraph(_cell_value(data, ym, emp, d), st_cell))
        s = summary.get(emp.id, {"shifts": 0, "hours": 0})
        line.append(Paragraph(str(s["shifts"]), st_cell))
        line.append(Paragraph(str(s["hours"]), st_cell))
        rows.append(line)

    pagesize = landscape(A3) if len(days) >= 29 else landscape(A4)
    usable = (pagesize[0] - 16 * mm)   # ширина без полей
    name_w = 45 * mm
    sum_w = 16 * mm
    day_w = max(4.5, (usable - name_w - sum_w) / max(len(days), 1))
    col_w = [name_w] + [day_w] * len(days) + [8 * mm, 8 * mm]
    ncol = len(header)
    table = LongTable(rows, colWidths=col_w[:ncol], repeatRows=1)

    style_cmds = [
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("BACKGROUND", (0, 0), (-1, 0), colors.Color(0.85, 0.89, 0.96)),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]
    # подсветка выходных
    for j, d in enumerate(days):
        if d.weekday() >= 5:
            style_cmds.append(("BACKGROUND", (1 + j, 1), (1 + j, -1),
                               colors.Color(0.99, 0.93, 0.85)))
    table.setStyle(TableStyle(style_cmds))
    story.append(table)
    story.append(Spacer(1, 8))

    legend = ("Обозначения: " + "; ".join(f"{k} — {v}" for k, v in SHIFT_NAMES.items()) +
              ". ОТ — отпуск; Б — больничный; ув — уволен; «*» — ручная корректировка.")
    story.append(Paragraph(legend, st_small))
    story.append(Spacer(1, 4))
    story.append(Paragraph(APP_COPYRIGHT, st_small))

    pagesize = landscape(A3) if len(days) > 31 else landscape(A4)
    doc = SimpleDocTemplate(path, pagesize=pagesize,
                            leftMargin=8 * mm, rightMargin=8 * mm,
                            topMargin=8 * mm, bottomMargin=8 * mm,
                            title=f"График {data.settings.department_name} {month_name_ru(month)} {year}")
    doc.build(story)
