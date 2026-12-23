# -*- coding: utf-8 -*-
"""Экспорт графика в PDF и XLSX (ТЗ v0.3, как в боевом графике)."""
from __future__ import annotations

import os
from datetime import date

from .calendar_norm import (is_pre_holiday, monthly_norm_hours,
                            night_hours_of_shift, norm_display,
                            norm_for_employee, working_days_of_month)
from .models import (APP_COPYRIGHT, Employee, ProjectData,
                     month_name_ru, month_range, render_shift,
                     template_trim_hours, display_group_name,
                     STATUS_TRIP, STATUS_NOSHOW, STATUS_VACATION, STATUS_SICK)

STATUS_MARK = {
    "vacation": "О", "sick": "бл", "trip": "К", "noshow": "X",
    "hired": "—", "fired": "ув",
}


def _is_nonwork(data, d) -> bool:
    from .calendar_norm import get_calendar
    cal = get_calendar(data, d.year)
    if cal and (d in cal.holidays or d in cal.transferred_days_off):
        return True
    return d.weekday() >= 5


def _cell_render(data: ProjectData, ym: str, emp: Employee, day: date,
                 slot: str = "main") -> str:
    code, locked = data.get_cell(ym, emp.id, day.day, slot=slot)
    if code:
        tpl = data.shift_by_code(code)
        if tpl:
            return render_shift(tpl, is_pre=is_pre_holiday(data, day))
        return code
    status = emp.status_on(day)
    return STATUS_MARK.get(status, "")


def _paired_cell(data: ProjectData, ym: str, emp: Employee, day: date) -> str:
    main = _cell_render(data, ym, emp, day, slot="main")
    sec = _cell_render(data, ym, emp, day, slot="sec")
    if main and sec:
        return f"{main}\n{sec}"
    return main or sec


def _title_lines(data: ProjectData, ym: str) -> list[str]:
    year, month = map(int, ym.split("-"))
    lines = []
    hosp = (data.settings.hospital_name or "").strip()
    if hosp:
        lines.append(hosp)
    dept = (data.settings.department_name or "").strip()
    lines.append(f"ГРАФИК учёта использования рабочего времени "
                 f"{dept}" if dept else "ГРАФИК учёта использования рабочего времени")
    lines.append(f"{month_name_ru(month).upper()} {year}")
    return lines


def _header_right(data: ProjectData) -> list[str]:
    out = []
    if data.settings.head_name:
        out.append(f"Зав. {data.settings.head_name}")
    if data.settings.senior_nurse_name:
        out.append(f"Ст/с. {data.settings.senior_nurse_name}")
    return out


def _subheader_line(data: ProjectData, ym: str) -> str:
    year, month = map(int, ym.split("-"))
    base = monthly_norm_hours(data, 1.0, ym)

    def _ru(x):
        return f"{x:g}".replace(".", ",")

    return (f"{month_name_ru(month).upper()} "
            f"1,5ст= {_ru(round(base * 1.5, 1))} ({_ru(round(base * 0.5, 1))})")


def _summary_for_emp(data: ProjectData, emp: Employee, ym: str) -> dict:
    year, month = map(int, ym.split("-"))
    days = month_range(year, month)
    ph = {d for d in days if is_pre_holiday(data, d)}
    main_h = part_h = night_h = 0.0
    for dn in range(1, len(days) + 1):
        d = days[dn - 1]
        for slot in ("main", "sec"):
            code, _ = data.get_cell(ym, emp.id, dn, slot=slot)
            if not code:
                continue
            tpl = data.shift_by_code(code)
            if tpl is None:
                continue
            h = float(tpl.hours)
            if d in ph and tpl.shortenable:
                h -= template_trim_hours(tpl)
            if slot == "sec":
                part_h += h
            else:
                main_h += h
            night_h += night_hours_of_shift(tpl)
    # acting-строка (доп. обязанности) — в «Отраб. по основной»
    for r in emp.extra_rows:
        if not r.active or r.kind not in ("acting", "acting_senior"):
            continue
        for dn in range(1, len(days) + 1):
            d = days[dn - 1]
            code, _ = data.get_cell(ym, emp.id, dn, slot=f"extra:{r.id}")
            if code:
                tpl = data.shift_by_code(code)
                if tpl:
                    h = float(tpl.hours)
                    if d in ph and tpl.shortenable:
                        h -= template_trim_hours(tpl)
                    main_h += h
                    night_h += night_hours_of_shift(tpl)
    norm_base = norm_display(data, emp, ym)
    norm_ind = norm_for_employee(data, emp, ym)
    is050 = (emp.internal_part_time and emp.secondary_rate is not None
             and abs(float(emp.secondary_rate) - 0.5) < 1e-9)
    is025 = (emp.internal_part_time and emp.secondary_rate is not None
             and abs(float(emp.secondary_rate) - 0.25) < 1e-9)
    return {
        "norm": norm_ind,
        "norm_base": norm_base,
        "norm_ind": norm_ind,
        "main_h": main_h,
        "part_h": part_h if is050 else 0.0,
        "over025": max(0.0, part_h - 0.25 * norm_ind) if is025 else 0.0,
        "night": night_h,
    }


def _legend_text(data: ProjectData) -> str:
    return ("Обозначения: 8-8 — сутки 08:00–08:00; 16-8 — 16-часовая смена "
            "16:00–08:00; 8-20 — полусутки день; 20-8 — полусутки ночь; "
            "0-8 — ночная 00:00–08:00; 8-16 — рабочий день 08:00–16:00; "
            "Д1/Д0.75/Д0.5 — дневные по ставке; С0.5/С0.25 — совместительство. "
            "К — командировка; О — отпуск; бл — больничный; X — отпросился.")


# ---------------------------------------------------------------------------
# XLSX
# ---------------------------------------------------------------------------

def export_xlsx(data: ProjectData, ym: str, path: str) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    year, month = map(int, ym.split("-"))
    days = month_range(year, month)
    rows = data.schedule_rows(ym)

    wb = Workbook()
    ws = wb.active
    ws.title = f"График {ym}"
    thin = Side(style="thin", color="999999")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center")
    header_fill = PatternFill("solid", fgColor="D9E2F3")
    weekend_fill = PatternFill("solid", fgColor="FDEBD0")

    ncols = 1 + len(days) + 5

    # Шапка: заголовок (без правых 4 колонок) + Зав./Ст.с. (в правых 4 колонках)
    titles = _title_lines(data, ym)
    for i, t in enumerate(titles):
        ws.cell(1 + i, 1, t).font = Font(bold=True, size=12 if i < 2 else 11)
        ws.merge_cells(start_row=1 + i, start_column=1,
                       end_row=1 + i, end_column=ncols - 4)
    right = _header_right(data)
    for i, t in enumerate(right):
        c = ws.cell(1 + i, ncols - 3, t)
        c.alignment = Alignment(horizontal="right")
        ws.merge_cells(start_row=1 + i, start_column=ncols - 3,
                       end_row=1 + i, end_column=ncols)

    ws.cell(4, 1, _subheader_line(data, ym)).font = Font(bold=True)
    ws.merge_cells(start_row=4, start_column=1, end_row=4, end_column=ncols)

    r = 6
    ws.cell(r, 1, "Фамилия, И.О., должность").font = Font(bold=True)
    ws.cell(r, 1).fill = header_fill
    ws.cell(r, 1).border = border
    for j, d in enumerate(days):
        c = ws.cell(r, 2 + j, d.day)
        c.font = Font(bold=True)
        c.fill = header_fill
        c.border = border
        c.alignment = center
    for k, h in enumerate(["Норма", "Отраб. по основной",
                           "совмест. 0,5", "СВЫШЕ 0,25ст", "ночные"]):
        c = ws.cell(r, 2 + len(days) + k, h)
        c.font = Font(bold=True)
        c.fill = header_fill
        c.border = border
        c.alignment = Alignment(horizontal="center", vertical="center",
                                wrap_text=True)

    cur_group = None
    prev_cat = None
    row_i = r + 1
    for rowdef in rows:
        emp: Employee = rowdef["emp"]
        cat = rowdef.get("cat", 2)
        if prev_cat is not None and cat != prev_cat:
            row_i += 1
            cur_group = None
        prev_cat = cat
        grp = rowdef.get("group", "")
        if cat == 0 and grp and grp != cur_group:
            cur_group = grp
            ws.cell(row_i, 1, display_group_name(grp)).font = Font(bold=True)
            ws.merge_cells(start_row=row_i, start_column=1,
                           end_row=row_i, end_column=ncols)
            row_i += 1
        label = rowdef["label"]
        ws.cell(row_i, 1, label).border = border
        kind = rowdef.get("kind", "main")
        slot = rowdef.get("slot")
        extra = rowdef.get("extra_row")
        for j, d in enumerate(days):
            if kind == "main" and slot == "main":
                val = _cell_render(data, ym, emp, d, slot="main")
            elif kind == "part_time":
                val = _cell_render(data, ym, emp, d, slot="sec")
            elif kind in ("external_unit", "acting") and extra is not None:
                val = _cell_render(data, ym, emp, d, slot=f"extra:{extra.id}")
            else:
                val = ""
            c = ws.cell(row_i, 2 + j, val)
            c.border = border
            c.alignment = Alignment(horizontal="center", vertical="center",
                                    wrap_text=True)
            if _is_nonwork(data, d):
                c.fill = weekend_fill
        if kind == "main" and slot == "main":
            s = _summary_for_emp(data, emp, ym)
            ws.cell(row_i, 2 + len(days), s["norm"]).border = border
            ws.cell(row_i, 2 + len(days) + 1, s["main_h"]).border = border
            ws.cell(row_i, 2 + len(days) + 2, s["part_h"]).border = border
            ws.cell(row_i, 2 + len(days) + 3, s["over025"]).border = border
            ws.cell(row_i, 2 + len(days) + 4, s["night"]).border = border
        row_i += 1

    lr = row_i + 1
    ws.cell(lr, 1, "Обозначения:").font = Font(bold=True)
    ws.cell(lr + 1, 1, _legend_text(data))
    ws.cell(lr + 4, 1, APP_COPYRIGHT)
    if data.settings.footer_text:
        ws.cell(lr + 6, 1, data.settings.footer_text).font = Font(
            bold=True, italic=True)

    ws.column_dimensions["A"].width = 42
    for j in range(len(days)):
        ws.column_dimensions[get_column_letter(2 + j)].width = 4.5
    for k in range(5):
        ws.column_dimensions[get_column_letter(2 + len(days) + k)].width = 12
    ws.freeze_panes = ws.cell(r + 1, 2)
    wb.save(path)


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------

def _find_cyrillic_font() -> str | None:
    for p in (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\tahoma.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
              "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"):
        if os.path.exists(p):
            return p
    return None


def export_pdf(data: ProjectData, ym: str, path: str) -> None:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A3, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import (LongTable, PageBreak, Paragraph,
                                    SimpleDocTemplate, Spacer, TableStyle)

    font_name = "Helvetica"
    font_bold = "Helvetica-Bold"
    ttf = _find_cyrillic_font()
    if ttf:
        try:
            pdfmetrics.registerFont(TTFont("Cyrillic", ttf))
            pdfmetrics.registerFont(TTFont("Cyrillic-Bold", ttf))
            font_name, font_bold = "Cyrillic", "Cyrillic-Bold"
        except Exception:
            pass

    year, month = map(int, ym.split("-"))
    days = month_range(year, month)
    rows = data.schedule_rows(ym)

    styles = getSampleStyleSheet()
    st_hosp = ParagraphStyle("h", parent=styles["Normal"], fontName=font_name,
                             fontSize=10, leading=13, alignment=1)
    st_title = ParagraphStyle("t", parent=styles["Normal"], fontName=font_bold,
                              fontSize=13, leading=16, alignment=1)
    st_month = ParagraphStyle("m", parent=styles["Normal"], fontName=font_bold,
                              fontSize=12, leading=15, alignment=1)
    st_small = ParagraphStyle("s", parent=styles["Normal"], fontName=font_name,
                              fontSize=8, leading=10)
    st_cell = ParagraphStyle("c", parent=st_small, alignment=1)
    st_cell_left = ParagraphStyle("cl", parent=st_small, alignment=0)

    story: list = []
    titles = _title_lines(data, ym)
    for i, t in enumerate(titles):
        if i == 0 and len(titles) == 3:
            story.append(Paragraph(t, st_hosp))
        elif i == len(titles) - 1 and len(titles) == 3:
            story.append(Paragraph(t, st_month))
        else:
            story.append(Paragraph(t, st_title))
    right = _header_right(data)
    if right:
        story.append(Paragraph("　".join(right), st_hosp))
    story.append(Paragraph(_subheader_line(data, ym), st_small))
    story.append(Spacer(1, 6))

    header = ["Фамилия, И.О., должность"] + [str(d.day) for d in days] + \
             ["Норма", "Отраб. по основной", "совмест.\n0,5",
              "СВЫШЕ\n0,25ст", "ночные"]

    pagesize = landscape(A3)
    usable = pagesize[0] - 16 * mm
    name_w = 45 * mm
    sum_w = 5 * 14 * mm
    day_w = max(4.0, (usable - name_w - sum_w) / max(len(days), 1))
    col_w = [name_w] + [day_w] * len(days) + [14 * mm] * 5

    categories: list[tuple[int, list[dict]]] = []
    cur = None
    for r in rows:
        c = r.get("cat", 2)
        if cur is None or c != cur[0]:
            cur = (c, [])
            categories.append(cur)
        cur[1].append(r)

    for idx, (cat, grp_rows) in enumerate(categories):
        rows_pdf: list[list] = [
            [Paragraph(f"<b>{h}</b>", st_cell) for h in header]]
        cur_group = None
        for rowdef in grp_rows:
            emp: Employee = rowdef["emp"]
            grp = rowdef.get("group", "")
            if cat == 0 and grp and grp != cur_group:
                cur_group = grp
                rows_pdf.append(
                    [Paragraph(f"<b>{display_group_name(grp)}</b>", st_cell_left)] +
                    [Paragraph("", st_cell)] * (len(header) - 1))
            kind = rowdef.get("kind", "main")
            slot = rowdef.get("slot")
            extra = rowdef.get("extra_row")
            line = [Paragraph(rowdef["label"], st_cell_left)]
            for d in days:
                if kind == "main" and slot == "main":
                    val = _cell_render(data, ym, emp, d, slot="main")
                elif kind == "part_time":
                    val = _cell_render(data, ym, emp, d, slot="sec")
                elif kind in ("external_unit", "acting", "acting_senior") and extra is not None:
                    val = _cell_render(data, ym, emp, d, slot=f"extra:{extra.id}")
                else:
                    val = ""
                line.append(Paragraph(val.replace("\n", "<br/>"), st_cell))
            if kind == "main" and slot == "main":
                s = _summary_for_emp(data, emp, ym)
                line += [Paragraph(f"{s['norm']:g}", st_cell),
                         Paragraph(f"{s['main_h']:g}", st_cell),
                         Paragraph(f"{s['part_h']:g}", st_cell),
                         Paragraph(f"{s['over025']:g}", st_cell),
                         Paragraph(f"{s['night']:g}", st_cell)]
            else:
                line += [Paragraph("", st_cell)] * 5
            rows_pdf.append(line)

        table = LongTable(rows_pdf, colWidths=col_w, repeatRows=1)
        style_cmds = [("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                      ("BACKGROUND", (0, 0), (-1, 0), colors.Color(0.85, 0.89, 0.96)),
                      ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]
        for j, d in enumerate(days):
            if d.weekday() >= 5:
                style_cmds.append(("BACKGROUND", (1 + j, 1), (1 + j, -1),
                                   colors.Color(0.99, 0.93, 0.85)))
        table.setStyle(TableStyle(style_cmds))
        story.append(table)
        if idx < len(categories) - 1:
            story.append(PageBreak())

    story.append(Spacer(1, 6))
    story.append(Paragraph(_legend_text(data), st_small))
    story.append(Spacer(1, 4))
    if data.settings.footer_text:
        story.append(Paragraph(f"<b>{data.settings.footer_text}</b>", st_small))
    story.append(Spacer(1, 4))
    story.append(Paragraph(APP_COPYRIGHT, st_small))

    doc = SimpleDocTemplate(path, pagesize=pagesize,
                            leftMargin=8 * mm, rightMargin=8 * mm,
                            topMargin=8 * mm, bottomMargin=8 * mm,
                            title=f"График {data.settings.department_name} "
                                  f"{month_name_ru(month)} {year}")
    doc.build(story)
