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

from .calendar_norm import is_pre_holiday, monthly_norm_hours
from .models import (
    APP_COPYRIGHT, Employee, ProjectData, STATUS_OK,
    month_name_ru, month_range, shift_names_map,
)
from .scheduler import employee_summary

#: отметки вместо кодов смен для нерабочих периодов
STATUS_MARK = {
    "vacation": "ОТ",
    "sick": "Б",
    "hired": "—",
    "fired": "ув",
}


def _month_rows(data: ProjectData, ym: str) -> tuple[list[dict], list[date]]:
    """Строки таблицы графика (сотрудник × слот, ТЗ v0.2 п. 4.3) и дни месяца."""
    year, month = map(int, ym.split("-"))
    days = month_range(year, month)
    return data.schedule_rows(ym), days


def _cell_value(data: ProjectData, ym: str, emp: Employee, day: date,
                slot: str = "main") -> str:
    code, locked = data.get_cell(ym, emp.id, day.day, slot=slot)
    if code:
        parts = []
        if locked:
            parts.append("*")           # ручная корректировка
        if slot == "main" and is_pre_holiday(data, day):
            parts.append("†")           # предпраздничное сокращение (п. 4.2)
        return code + "".join(parts)
    if slot != "main":
        return ""
    status = emp.status_on(day)
    if status == STATUS_OK:
        return ""
    return STATUS_MARK.get(status, "")


def _title_lines(data: ProjectData, ym: str) -> list[str]:
    """Строки заголовка: больница (если заполнена) над отделением (п. 6.6)."""
    year, month = map(int, ym.split("-"))
    lines = []
    hosp = (data.settings.hospital_name or "").strip()
    if hosp:
        lines.append(hosp)
    dept = (data.settings.department_name or "").strip()
    lines.append(f"График работы сотрудников — {dept}" if dept
                 else "График работы сотрудников")
    lines.append(f"{month_name_ru(month)} {year}")
    return lines


def _legend_text(data: ProjectData) -> str:
    names = shift_names_map(data)
    legend = "; ".join(f"{k} — {v}" for k, v in names.items())
    return (f"Обозначения: {legend}. ОТ — отпуск; Б — больничный; "
            "ув — уволен; «*» — ручная корректировка; «†» — предпраздничное "
            "сокращение времени смены.")


# ---------------------------------------------------------------------------
# XLSX
# ---------------------------------------------------------------------------

def export_xlsx(data: ProjectData, ym: str, path: str) -> None:
    """Сохранить график в файл XLSX."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    rows, days = _month_rows(data, ym)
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
    alt_fill = PatternFill("solid", fgColor="F5F7FB")

    ncols = 4 + len(days) + 3   # ФИО, проф, должность, ставка + дни + смены/часы/норма

    # Заголовок: больница (если заполнена) над отделением (п. 6.6)
    titles = _title_lines(data, ym)
    if len(titles) == 3:
        fonts = [Font(bold=True, size=12),   # больница
                 Font(bold=True, size=14),   # отделение
                 Font(bold=True, size=12)]   # месяц
    else:
        fonts = [Font(bold=True, size=14),   # отделение
                 Font(bold=True, size=12)]   # месяц
    for i, t in enumerate(titles):
        c = ws.cell(1 + i, 1, t)
        c.font = fonts[i]
        ws.merge_cells(start_row=1 + i, start_column=1,
                       end_row=1 + i, end_column=ncols)
    base = len(titles)

    # Шапка таблицы
    r = base + 2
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
    for k, h in enumerate(["Смен", "Часов", "Норма"]):
        c = ws.cell(r, 5 + len(days) + k, h)
        c.font = Font(bold=True)
        c.fill = header_fill
        c.border = border
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    # Строки графика: сотрудник × слот; сводка — на уровне сотрудника
    summary = {s["id"]: s for s in employee_summary(data, ym)}
    for ri, rowdef in enumerate(rows):
        emp: Employee = rowdef["emp"]
        slot = rowdef["slot"]
        label = rowdef["label"]
        row = r + 1 + ri
        pos_name = emp.position_name(data)
        if slot == "sec":
            sp = data.position_by_id(emp.secondary_position_id)
            pos_name = sp.name if sp else ""
        vals = [label, emp.profession if slot == "main" else "",
                pos_name,
                f"{emp.rate:g}" if slot == "main" else
                (f"{emp.secondary_rate:g}" if emp.secondary_rate else "")]
        for k, v in enumerate(vals, start=1):
            c = ws.cell(row, k, v)
            c.border = border
            if ri % 2:
                c.fill = alt_fill
        for j, d in enumerate(days):
            c = ws.cell(row, 5 + j, _cell_value(data, ym, emp, d, slot))
            c.border = border
            c.alignment = center
            if ri % 2:
                c.fill = alt_fill
            if d.weekday() >= 5 and slot == "main":
                c.fill = weekend_fill
            code, locked = data.get_cell(ym, emp.id, d.day, slot=slot)
            if code and locked:
                c.fill = locked_fill
        s = summary.get(emp.id, {"shifts": 0, "hours": 0})
        first_row_of_emp = slot == "main"
        ws.cell(row, 5 + len(days),
                s["shifts"] if first_row_of_emp else "").border = border
        hrs = ws.cell(row, 5 + len(days) + 1,
                      s["hours"] if first_row_of_emp else "")
        hrs.border = border
        nrm = ws.cell(row, 5 + len(days) + 2,
                      s.get("norm_hours", "") if first_row_of_emp else "")
        nrm.border = border

    # Сводка месяца: «часы / норма» по производственному календарю (п. 3.4)
    total_hours = sum(s["hours"] for s in summary.values())
    # lr — первая ПУСТАЯ строка после таблицы; lr-1 — тоже пустая (после
    # последней строки таблицы). Обе безопасны для записи сводки.
    lr = r + 1 + len(rows) + 1
    try:
        from .calendar_norm import norm_summary_label, monthly_norm_hours
        ws.cell(lr - 1, 1,
                f"Часы / норма (1,0 ставка): {total_hours:g} / "
                f"{monthly_norm_hours(data, 1.0, ym):g} ч")
        ws.cell(lr, 1,
                f"Всего часов: {total_hours:g} ч; "
                + norm_summary_label(data, ym))
    except Exception:
        pass
    ws.cell(lr + 1, 1, "Обозначения:").font = Font(bold=True)
    ws.cell(lr + 2, 1, _legend_text(data))
    ws.cell(lr + 5, 1, APP_COPYRIGHT)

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

    rows, days = _month_rows(data, ym)
    year, month = map(int, ym.split("-"))

    styles = getSampleStyleSheet()
    st_title = ParagraphStyle("t", parent=styles["Normal"], fontName=font_bold,
                              fontSize=14, leading=17)
    st_hosp = ParagraphStyle("h", parent=styles["Normal"], fontName=font_name,
                             fontSize=10, leading=13)
    st_month = ParagraphStyle("m", parent=styles["Normal"], fontName=font_bold,
                              fontSize=12, leading=15)
    st_small = ParagraphStyle("s", parent=styles["Normal"], fontName=font_name,
                              fontSize=8, leading=10)
    st_cell = ParagraphStyle("c", parent=st_small, alignment=1)

    titles = _title_lines(data, ym)
    story: list = []
    for i, t in enumerate(titles):
        if len(titles) == 3 and i == 0:
            story.append(Paragraph(t, st_hosp))
        elif i == len(titles) - 1:
            story.append(Paragraph(t, st_month))
        else:
            story.append(Paragraph(t, st_title))
    story.append(Spacer(1, 6))

    # Таблица: ФИО/строка + дни + смены + часы + норма
    header = ["ФИО"] + [str(d.day) for d in days] + ["См", "Ч", "Н"]
    rows_pdf: list[list] = [[Paragraph(f"<b>{h}</b>", st_cell) for h in header]]
    summary = {s["id"]: s for s in employee_summary(data, ym)}
    for rowdef in rows:
        emp: Employee = rowdef["emp"]
        slot = rowdef["slot"]
        line = [Paragraph(rowdef["label"] or f"#{emp.id}", st_small)]
        for d in days:
            line.append(Paragraph(_cell_value(data, ym, emp, d, slot), st_cell))
        s = summary.get(emp.id, {"shifts": 0, "hours": 0})
        if slot == "main":
            line.append(Paragraph(str(s["shifts"]), st_cell))
            line.append(Paragraph(str(s["hours"]), st_cell))
            line.append(Paragraph(str(s.get("norm_hours", "")), st_cell))
        else:
            line.extend([Paragraph("", st_cell)] * 3)
        rows_pdf.append(line)

    pagesize = landscape(A3) if len(days) >= 29 else landscape(A4)
    usable = (pagesize[0] - 16 * mm)   # ширина без полей
    name_w = 45 * mm
    sum_w = 8 * mm + 10 * mm + 10 * mm   # 28 мм — реальная сумма служебных колонок
    day_w = max(4.5, (usable - name_w - sum_w) / max(len(days), 1))
    col_w = [name_w] + [day_w] * len(days) + [8 * mm, 10 * mm, 10 * mm]
    ncol = len(header)
    table = LongTable(rows_pdf, colWidths=col_w[:ncol], repeatRows=1)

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
    total_hours = sum(s["hours"] for s in summary.values())
    story.append(Paragraph(
        f"Часы / норма (1,0 ставка): {total_hours:g} / "
        f"{monthly_norm_hours(data, 1.0, ym):g} ч", st_small))
    story.append(Spacer(1, 4))
    story.append(Paragraph(_legend_text(data), st_small))
    story.append(Spacer(1, 4))
    story.append(Paragraph(APP_COPYRIGHT, st_small))

    pagesize = landscape(A3) if len(days) > 31 else landscape(A4)
    doc = SimpleDocTemplate(path, pagesize=pagesize,
                            leftMargin=8 * mm, rightMargin=8 * mm,
                            topMargin=8 * mm, bottomMargin=8 * mm,
                            title=f"График {data.settings.department_name} {month_name_ru(month)} {year}")
    doc.build(story)
