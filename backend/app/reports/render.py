"""Export a Report as CSV (sections one after another), Excel (summary sheet + one sheet per table) or PDF."""
import csv
import io
import re
from datetime import timezone

from app.marketdata.clock import IST
from app.reports.model import Report

MEDIA = {"csv": "text/csv; charset=utf-8",
         "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
         "pdf": "application/pdf"}


def _cell(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, (dict, list)):
        return str(v)
    return v


def _stamp(rep: Report) -> str:
    return rep.generated_at.astimezone(timezone.utc).astimezone(IST).strftime("%d %b %Y %H:%M IST")


def filename(rep: Report, fmt: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", f"{rep.key} {rep.period}".lower()).strip("-")
    return f"patwa-toli-{slug}.{fmt}"


def to_csv(rep: Report) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([rep.title])
    w.writerow(["Period", rep.period])
    w.writerow(["Generated", _stamp(rep)])
    for k, v in rep.filters.items():
        w.writerow([f"Filter: {k}", v])
    w.writerow([])
    w.writerow(["Summary"])
    for k, v in rep.summary:
        w.writerow([k, _cell(v)])
    for t in rep.tables:
        w.writerow([])
        w.writerow([t.title + (f" ({t.note})" if t.note else "")])
        w.writerow(t.columns)
        for row in t.rows:
            w.writerow([_cell(c) for c in row])
    if rep.notes:
        w.writerow([])
        w.writerow(["Notes"])
        for n in rep.notes:
            w.writerow([n])
    return ("﻿" + buf.getvalue()).encode("utf-8")   # BOM so Excel opens the rupee sign and dashes correctly


def to_xlsx(rep: Report) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    bold, head = Font(bold=True), PatternFill("solid", fgColor="E8ECF2")
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws.append([rep.title])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append(["Period", rep.period])
    ws.append(["Generated", _stamp(rep)])
    for k, v in rep.filters.items():
        ws.append([f"Filter: {k}", str(v)])
    ws.append([])
    for k, v in rep.summary:
        ws.append([k, _cell(v)])
        ws.cell(ws.max_row, 1).font = bold
    if rep.notes:
        ws.append([])
        for n in rep.notes:
            ws.append([n])
    ws.column_dimensions["A"].width = 38
    ws.column_dimensions["B"].width = 28

    used: set[str] = {"Summary"}
    for t in rep.tables:
        name = re.sub(r"[\[\]:*?/\\]", "", t.title)[:31] or "Table"
        base, i = name, 2
        while name in used:
            name = f"{base[:28]}~{i}"
            i += 1
        used.add(name)
        sh = wb.create_sheet(name)
        sh.append(t.columns)
        for c in sh[1]:
            c.font, c.fill = bold, head
            c.alignment = Alignment(wrap_text=True, vertical="top")
        for row in t.rows:
            sh.append([_cell(c) for c in row])
        sh.freeze_panes = "A2"
        if t.rows:
            sh.auto_filter.ref = sh.dimensions
        for j, col in enumerate(t.columns, 1):
            width = max([len(str(col))] + [len(str(_cell(r[j - 1]))) for r in t.rows[:300] if j - 1 < len(r)])
            sh.column_dimensions[get_column_letter(j)].width = min(max(width + 2, 8), 60)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def to_pdf(rep: Report) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

    ss = getSampleStyleSheet()
    small = ss["BodyText"].clone("small", fontSize=7, leading=8.5)
    head = small.clone("head", fontName="Helvetica-Bold")
    out = io.BytesIO()
    page = landscape(A4)
    doc = SimpleDocTemplate(out, pagesize=page, leftMargin=12 * mm, rightMargin=12 * mm, topMargin=12 * mm,
                            bottomMargin=12 * mm, title=rep.title, author="PATWA TOLI A+ ULTRA")
    width = page[0] - 24 * mm

    def esc(v) -> str:
        return str(_cell(v)).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("₹", "Rs ")

    def grid(rows, colw=None, header=True):
        tbl = LongTable(rows, colWidths=colw, repeatRows=1 if header else 0)
        style = [("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#c5ccd6")),
                 ("VALIGN", (0, 0), (-1, -1), "TOP"),
                 ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                 ("TOPPADDING", (0, 0), (-1, -1), 1.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5)]
        if header:
            style.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8ecf2")))
        tbl.setStyle(TableStyle(style))
        return tbl

    story = [Paragraph(esc(rep.title), ss["Title"]),
             Paragraph(esc(f"Period: {rep.period}  |  Generated {_stamp(rep)}  |  Paper trading only"), ss["Normal"])]
    if rep.filters:
        story.append(Paragraph(esc("Filters: " + ", ".join(f"{k}={v}" for k, v in rep.filters.items())), small))
    story.append(Spacer(1, 4 * mm))
    if rep.summary:
        cells = [[Paragraph(esc(k), head), Paragraph(esc(v), small)] for k, v in rep.summary]
        half = (len(cells) + 1) // 2
        left, right = cells[:half], cells[half:] + [["", ""]] * (half - len(cells[half:]))
        story.append(grid([a + b for a, b in zip(left, right)], [width * .28, width * .22] * 2, header=False))
        story.append(Spacer(1, 4 * mm))
    for t in rep.tables:
        story.append(Paragraph(esc(t.title + (f" ({t.note})" if t.note else "")), ss["Heading3"]))
        if not t.rows:
            story.append(Paragraph("No data for this period.", small))
            continue
        rows = [[Paragraph(esc(c), head) for c in t.columns]]
        rows += [[Paragraph(esc(c), small) for c in r] for r in t.rows[:2000]]
        story.append(grid(rows, [width / len(t.columns)] * len(t.columns)))
        if len(t.rows) > 2000:
            story.append(Paragraph(f"Showing 2,000 of {len(t.rows):,} rows; export Excel or CSV for all.", small))
        story.append(Spacer(1, 3 * mm))
    for n in rep.notes:
        story.append(Paragraph(esc(n), small))

    def footer(canvas, d):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.drawRightString(page[0] - 12 * mm, 7 * mm, f"{rep.title} - page {d.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return out.getvalue()


RENDERERS = {"csv": to_csv, "xlsx": to_xlsx, "pdf": to_pdf}
