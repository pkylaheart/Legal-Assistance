"""Staff reports (Module 8): build the rows once, then write them as a PDF or an Excel file.

Only the fields staff already see in the portal are included (no phone numbers, addresses or ID photos).
"""
import io
from xml.sax.saxutils import escape

from django.db.models import Avg, Count
from django.utils import timezone

from .models import Feedback, LegalRequest

REPORTS = [("requests", "Requests"), ("appointments", "Appointments"), ("feedback", "Feedback")]
MAX_ROWS = 5000   # a report never holds more than this many rows; the page says so when it cuts one short


def _name(user):
    return user.get_full_name() or user.username if user else ""


def _range(qs, field, f):  # field is a date column
    if f.get("date_from"):
        qs = qs.filter(**{f"{field}__gte": f["date_from"]})
    if f.get("date_to"):
        qs = qs.filter(**{f"{field}__lte": f["date_to"]})
    return qs


def _counts(qs, field, labels=None):
    rows = qs.order_by().values_list(field).annotate(n=Count("pk")).order_by("-n")
    labels = labels or {}
    return [(labels.get(k, k) or "Not set", n) for k, n in rows]


def describe(report, f):
    """One plain line saying which filters were used (printed on the PDF and the Excel sheet)."""
    parts = []
    if f.get("date_from") or f.get("date_to"):
        a = f"{f['date_from']:%b %d, %Y}" if f.get("date_from") else "the start"
        b = f"{f['date_to']:%b %d, %Y}" if f.get("date_to") else "today"
        parts.append(f"{'Appointment date' if report == 'appointments' else 'Date'}: {a} to {b}")
    if f.get("status"):
        parts.append(f"Status: {f['status']}")
    if f.get("kind") and report == "requests":
        parts.append(f"Type: {dict(LegalRequest.KIND_CHOICES)[f['kind']]}")
    if f.get("area") and report == "requests":
        parts.append(f"Practice area: {f['area']}")
    if f.get("rating") and report == "feedback":
        parts.append(f"Rating: {f['rating']} of 5")
    return " · ".join(parts) or "No filters (all records)"


def build(report, f, limit=MAX_ROWS):
    """Return {title, headers, rows, summary, total, truncated}. summary = [(heading, [(label, count), ...]), ...]"""
    if report == "appointments":
        qs = _range(LegalRequest.objects.filter(kind="book"), "appointment_date", f).select_related("user")
        if f.get("status"):
            qs = qs.filter(status=f["status"])
        qs = qs.order_by("-appointment_date", "appointment_time", "pk")
        summary = [("By status", _counts(qs, "status")), ("By meeting type", _counts(qs, "mode"))]
        headers = ["Reference", "Citizen", "Date", "Time", "Meeting type", "Status", "Practice area"]
        total = qs.count()
        rows = [[r.reference, _name(r.user), f"{r.appointment_date:%Y-%m-%d}" if r.appointment_date else "", r.appointment_time,
                 r.mode, r.status, r.practice_area] for r in qs[:limit]]
        title = "Appointments report"
    elif report == "feedback":
        qs = Feedback.objects.all()
        if f.get("date_from"):
            qs = qs.filter(created_at__date__gte=f["date_from"])
        if f.get("date_to"):
            qs = qs.filter(created_at__date__lte=f["date_to"])
        if f.get("rating"):
            qs = qs.filter(rating=int(f["rating"]))
        qs = qs.select_related("request__user").order_by("-created_at", "-pk")
        avg = qs.aggregate(a=Avg("rating"))["a"]
        per = dict(qs.order_by().values_list("rating").annotate(n=Count("pk")))
        summary = [("By rating", [(f"{n} of 5", per.get(n, 0)) for n in (5, 4, 3, 2, 1)]),
                   ("Average rating", [("Average (out of 5)", f"{avg:.1f}" if avg is not None else "No ratings")])]
        headers = ["Reference", "Citizen", "Rating", "Comment", "Date"]
        total = qs.count()
        rows = [[x.request.reference, _name(x.request.user), f"{x.rating} of 5", x.comment,
                 f"{timezone.localtime(x.created_at):%Y-%m-%d}"] for x in qs[:limit]]
        title = "Feedback report"
    else:
        qs = LegalRequest.objects.select_related("user", "assigned_to")
        if f.get("date_from"):
            qs = qs.filter(created_at__date__gte=f["date_from"])
        if f.get("date_to"):
            qs = qs.filter(created_at__date__lte=f["date_to"])
        for key, field in (("status", "status"), ("kind", "kind"), ("area", "practice_area")):
            if f.get(key):
                qs = qs.filter(**{field: f[key]})
        qs = qs.order_by("-created_at", "-pk")
        summary = [("By status", _counts(qs, "status")), ("By type", _counts(qs, "kind", dict(LegalRequest.KIND_CHOICES))),
                   ("By practice area", _counts(qs, "practice_area"))]
        headers = ["Reference", "Citizen", "Type", "Practice area", "Status", "Assigned to", "Submitted"]
        total = qs.count()
        kinds = dict(LegalRequest.KIND_CHOICES)
        rows = [[r.reference, _name(r.user), kinds.get(r.kind, r.kind), r.practice_area, r.status,
                 _name(r.assigned_to), f"{timezone.localtime(r.created_at):%Y-%m-%d}"] for r in qs[:limit]]
        title = "Requests report"
    return {"title": title, "headers": headers, "rows": rows, "summary": summary, "total": total, "truncated": total > limit, "limit": limit}


# ---------- files ----------

def _safe_cell(value):
    """Stop spreadsheet formulas: text that starts with = + - @ is written as plain text."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def to_xlsx(data, filters_text, who):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    wb = Workbook()
    ws = wb.active
    ws.title = "Report"
    ws.append([data["title"]])
    ws.append([_safe_cell(filters_text)])
    ws.append([f"Made by {_safe_cell(who)} on {timezone.localtime():%b %d, %Y %I:%M %p}" + (f" · first {data['limit']} of {data['total']} rows" if data["truncated"] else "")])
    ws.append([])
    ws.append(data["headers"])
    head_row = ws.max_row
    for row in data["rows"]:
        ws.append([_safe_cell(c) for c in row])
    ws["A1"].font = Font(bold=True, size=14)
    for cell in ws[head_row]:
        cell.font = Font(bold=True)
    ws.freeze_panes = ws.cell(row=head_row + 1, column=1)
    for i, h in enumerate(data["headers"], start=1):
        longest = max([len(str(h))] + [len(str(r[i - 1])) for r in data["rows"][:200]])
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = min(max(12, longest + 2), 60)
    for row in ws.iter_rows(min_row=head_row + 1):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    sm = wb.create_sheet("Summary")
    sm.append([data["title"] + " · summary"])
    sm["A1"].font = Font(bold=True, size=14)
    for heading, items in data["summary"]:
        sm.append([])
        sm.append([heading])
        sm.cell(row=sm.max_row, column=1).font = Font(bold=True)
        for label, n in items:
            sm.append([_safe_cell(label), n])
    sm.column_dimensions["A"].width = 36
    sm.column_dimensions["B"].width = 14
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def to_pdf(data, filters_text, who):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    purple, lavender, line = colors.HexColor("#2e0a45"), colors.HexColor("#f4effa"), colors.HexColor("#e7e0f0")
    base = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=base["Title"], textColor=purple, fontSize=18, alignment=0, spaceAfter=4)
    h2 = ParagraphStyle("h2", parent=base["Heading3"], textColor=purple, spaceBefore=10, spaceAfter=4)
    small = ParagraphStyle("small", parent=base["Normal"], fontSize=9, textColor=colors.HexColor("#5d5470"))
    cell = ParagraphStyle("cell", parent=base["Normal"], fontSize=8, leading=10)
    head = ParagraphStyle("head", parent=cell, textColor=colors.white, fontName="Helvetica-Bold")

    def p(text, style=cell):
        return Paragraph(escape(str(text)), style)

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=14 * mm, rightMargin=14 * mm, topMargin=14 * mm, bottomMargin=14 * mm,
                            title=data["title"], author="Atty. Shine Legal Assistance")
    story = [p(data["title"], h1), p(filters_text, small),
             p(f"Made by {who} on {timezone.localtime():%b %d, %Y %I:%M %p}" + (f" · first {data['limit']} of {data['total']} rows" if data["truncated"] else f" · {data['total']} row(s)"), small)]
    for heading, items in data["summary"]:
        story.append(p(heading, h2))
        t = Table([[p(a), p(b)] for a, b in items] or [[p("Nothing to show"), p("")]], colWidths=[70 * mm, 25 * mm], hAlign="LEFT")
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), .4, line), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        story.append(t)
    story += [Spacer(1, 8), p("Records", h2)]
    width = landscape(A4)[0] - 28 * mm
    weights = [1.2 if h in ("Reference", "Date", "Time", "Rating") else (3 if h == "Comment" else 1.6) for h in data["headers"]]
    cols = [width * w / sum(weights) for w in weights]
    table = Table([[p(h, head) for h in data["headers"]]] + [[p(c) for c in row] for row in data["rows"]] or [[p("No records")]],
                  colWidths=cols, repeatRows=1)
    table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), purple), ("GRID", (0, 0), (-1, -1), .4, line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, lavender])]))
    story.append(table)

    def footer(canvas, d):
        canvas.saveState()
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.HexColor("#5d5470"))
        canvas.drawString(14 * mm, 8 * mm, "Atty. Shine Legal Assistance · Staff report · Confidential")
        canvas.drawRightString(landscape(A4)[0] - 14 * mm, 8 * mm, f"Page {d.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
