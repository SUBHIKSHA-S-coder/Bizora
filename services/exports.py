"""Phase 6 exports: CSV, Excel (.xlsx) and PDF for every report, the monthly audit pack and the GST tax invoice.

* Excel totals are live SUM formulas, so the sheet still adds up if someone edits a figure.
* PDFs use the standard Helvetica font, which has no rupee glyph, so amounts are labelled "Rs".
* Nothing here writes to the database - exports only read report results.
"""
import csv
import io
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (KeepTogether, LongTable, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle)

from . import reports as R
from .formatting import inr

NAVY = "1F3A5F"
PDF_ROW_LIMIT = 3000

# ============================================================================ helpers
QTY_WORDS = ("qty", "opening", "received", "issued", "closing", "balance", "difference", "wastage kg", "kg")


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _fmt_for(col, values):
    nums = [v for v in values if _is_num(v)]
    if not nums:
        return None
    low = col.lower()
    if "%" in col:
        return '0.00;-0.00;"-"'
    if all(float(v).is_integer() for v in nums) and "rs" not in low and "rate" not in low:
        return '#,##0;-#,##0;"-"'
    if any(w in low for w in QTY_WORDS) and "rs" not in low:
        return '#,##0.000;-#,##0.000;"-"'
    return '#,##0.00;-#,##0.00;"-"'


def _text(v):
    if v is None:
        return ""
    if _is_num(v):                                   # Indian digit grouping, as on screen: 20,26,585.40
        if float(v).is_integer() and abs(v) < 1e15:
            return inr(v)
        return inr(v, 2 if round(v, 2) == round(v, 6) else 3)
    return str(v)


def filename(key, params, ext):
    rep = R.REPORTS[key]
    tag = {"range": f"{params['start']}_to_{params['end']}", "month": params["month"], "asof": f"as_on_{params['asof']}"}.get(rep["params"],
                                                                                                                       datetime.now().strftime("%Y-%m-%d"))
    return f"{key}_{tag}.{ext}"


# ============================================================================ CSV
def to_csv(result):
    buf = io.StringIO()
    w = csv.writer(buf)
    rep = result["report"]
    w.writerow([rep["title"]])
    w.writerow([R.period_label(rep, result["params"])])
    w.writerow([])
    w.writerow(result["cols"])
    w.writerows(result["rows"])
    if result["totals"]:
        w.writerow(["Total"] + [t if t is not None else "" for t in result["totals"][1:]])
    return ("﻿" + buf.getvalue()).encode("utf-8")      # BOM so Excel opens the UTF-8 file correctly


# ============================================================================ Excel
FONT = "Arial"
HEAD_FILL = PatternFill("solid", fgColor=NAVY)
TOTAL_FILL = PatternFill("solid", fgColor="E8EEF5")
THIN = Side(style="thin", color="C9D3DF")


def _sheet_name(title, used):
    bad = '[]:*?/\\'
    base = "".join("-" if c in bad else c for c in title)[:31].strip()
    name, n = base, 2
    while name.lower() in used:
        suffix = f" ({n})"
        name = base[:31 - len(suffix)] + suffix
        n += 1
    used.add(name.lower())
    return name


def _write_report_sheet(ws, result, company, generated):
    """Writes one report. Returns {column title: absolute cell address of its total} for cross-sheet formulas."""
    rep, cols, rows = result["report"], result["cols"], result["rows"]
    ws["A1"] = rep["title"]
    ws["A1"].font = Font(name=FONT, bold=True, size=14, color=NAVY)
    ws["A2"] = f"{company}  |  {R.period_label(rep, result['params'])}  |  Generated {generated}"
    ws["A2"].font = Font(name=FONT, size=9, color="555555")
    ws["A3"] = rep["description"]
    ws["A3"].font = Font(name=FONT, size=9, italic=True, color="555555")
    hr = 5
    for j, c in enumerate(cols, 1):
        cell = ws.cell(row=hr, column=j, value=c)
        cell.font = Font(name=FONT, bold=True, color="FFFFFF", size=10)
        cell.fill = HEAD_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = Border(bottom=THIN)
    ws.row_dimensions[hr].height = 30
    fmts = [_fmt_for(c, [r[j] for r in rows]) for j, c in enumerate(cols)]
    for i, r in enumerate(rows, hr + 1):
        for j, v in enumerate(r, 1):
            cell = ws.cell(row=i, column=j, value=v)
            cell.font = Font(name=FONT, size=10, color="B00020" if v == "LOW YIELD" or v == "NOT POSTED" else "000000",
                             bold=v in ("LOW YIELD", "NOT POSTED"))
            if fmts[j - 1] and _is_num(v):
                cell.number_format = fmts[j - 1]
    last = hr + len(rows)
    total_cells = {}
    if rows:
        ws.auto_filter.ref = f"A{hr}:{get_column_letter(len(cols))}{last}"
    if result["totals"] and rows:
        tr = last + 1
        ws.cell(row=tr, column=1, value="Total").font = Font(name=FONT, bold=True)
        for j, c in enumerate(cols, 1):
            cell = ws.cell(row=tr, column=j)
            cell.fill = TOTAL_FILL
            cell.border = Border(top=Side(style="thin", color=NAVY), bottom=Side(style="double", color=NAVY))
            if c in rep["totals"] and j > 1:
                col = get_column_letter(j)
                cell.value = f"=SUM({col}{hr + 1}:{col}{last})"
                cell.font = Font(name=FONT, bold=True)
                cell.number_format = fmts[j - 1] or '#,##0.00'
                total_cells[c] = f"${col}${tr}"
    if not rows:
        ws.cell(row=hr + 1, column=1, value="No records for this period.").font = Font(name=FONT, italic=True, color="777777")
    for j, c in enumerate(cols, 1):
        width = max([len(str(c))] + [len(_text(r[j - 1])) for r in rows[:500]])
        ws.column_dimensions[get_column_letter(j)].width = min(max(width + 2, 9), 48)
    ws.freeze_panes = ws.cell(row=hr + 1, column=1)
    ws.sheet_view.showGridLines = False
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = f"{hr}:{hr}"
    return total_cells


def to_xlsx(results, company, generated_by, cover=None):
    """results: list of report results. cover: optional dict(title, period, lines=[(label, value, refs, note)]).
    refs = list of (report_key, column) whose Excel totals are summed by formula; value is used when refs is empty."""
    wb = Workbook()
    generated = f"{datetime.now():%Y-%m-%d %H:%M} by {generated_by}"
    used = set()
    first = wb.active
    sheets, totals = {}, {}
    if cover:
        first.title = _sheet_name("Summary", used)
    for k, res in enumerate(results):
        ws = first if (k == 0 and not cover) else wb.create_sheet()
        ws.title = _sheet_name(res["report"]["title"], used)
        sheets[res["report"]["key"]] = ws.title
        totals[res["report"]["key"]] = _write_report_sheet(ws, res, company, generated)
    if cover:
        ws = first
        ws["A1"] = cover["title"]
        ws["A1"].font = Font(name=FONT, bold=True, size=16, color=NAVY)
        ws["A2"] = f"{company}  |  {cover['period']}  |  Generated {generated}"
        ws["A2"].font = Font(name=FONT, size=9, color="555555")
        ws["A3"] = "Figures marked 'formula' are live links to the totals on the report sheets."
        ws["A3"].font = Font(name=FONT, size=9, italic=True, color="555555")
        for j, h in enumerate(["Check", "Figure", "Source", "Note"], 1):
            c = ws.cell(row=5, column=j, value=h)
            c.font = Font(name=FONT, bold=True, color="FFFFFF")
            c.fill = HEAD_FILL
        r = 6
        for label, value, refs, note in cover["lines"]:
            ws.cell(row=r, column=1, value=label).font = Font(name=FONT)
            parts = [f"'{sheets[k]}'!{totals[k][c]}" for k, c in refs if k in totals and c in totals[k]]
            cell = ws.cell(row=r, column=2)
            if parts and len(parts) == len(refs):
                cell.value = "=" + "+".join(parts)
                ws.cell(row=r, column=3, value="formula: " + ", ".join(sheets[k] for k, _ in refs)).font = Font(name=FONT, size=9, color="008000")
            else:
                cell.value = value
                ws.cell(row=r, column=3, value="database query").font = Font(name=FONT, size=9, color="555555")
            cell.font = Font(name=FONT, bold=True)
            if _is_num(value) or parts:
                cell.number_format = '#,##0.00;-#,##0.00;"-"' if (isinstance(value, float) or parts) else '#,##0'
            ws.cell(row=r, column=4, value=note or "").font = Font(name=FONT, size=9, color="555555")
            r += 1
        r += 1
        ws.cell(row=r, column=1, value="Sheets in this pack").font = Font(name=FONT, bold=True, color=NAVY)
        for res in results:
            r += 1
            k = res["report"]["key"]
            c = ws.cell(row=r, column=1, value=sheets[k])
            c.hyperlink = f"#'{sheets[k]}'!A1"
            c.font = Font(name=FONT, color="0563C1", underline="single")
            ws.cell(row=r, column=2, value=len(res["rows"])).font = Font(name=FONT)
            ws.cell(row=r, column=3, value="rows").font = Font(name=FONT, size=9, color="555555")
        for col, w in zip("ABCD", (46, 18, 34, 70)):
            ws.column_dimensions[col].width = w
        ws.sheet_view.showGridLines = False
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ============================================================================ PDF
_ss = getSampleStyleSheet()
ST = dict(
    title=ParagraphStyle("t", parent=_ss["Title"], fontName="Helvetica-Bold", fontSize=16, textColor=colors.HexColor("#" + NAVY), alignment=0, spaceAfter=2),
    h2=ParagraphStyle("h2", parent=_ss["Heading2"], fontName="Helvetica-Bold", fontSize=12, textColor=colors.HexColor("#" + NAVY), spaceBefore=4, spaceAfter=2),
    meta=ParagraphStyle("m", parent=_ss["Normal"], fontName="Helvetica", fontSize=8, textColor=colors.HexColor("#555555"), leading=10),
    cell=ParagraphStyle("c", parent=_ss["Normal"], fontName="Helvetica", fontSize=7, leading=8.4),
    cellr=ParagraphStyle("cr", parent=_ss["Normal"], fontName="Helvetica", fontSize=7, leading=8.4, alignment=TA_RIGHT),
    head=ParagraphStyle("h", parent=_ss["Normal"], fontName="Helvetica-Bold", fontSize=7, leading=8.4, textColor=colors.white),
    body=ParagraphStyle("b", parent=_ss["Normal"], fontName="Helvetica", fontSize=9, leading=12),
    warn=ParagraphStyle("w", parent=_ss["Normal"], fontName="Helvetica", fontSize=8.5, leading=11, textColor=colors.HexColor("#8a4b00")),
)


def _esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("₹", "Rs ")


def _pdf_table(result, width):
    cols, rows = result["cols"], result["rows"][:PDF_ROW_LIMIT]
    numeric = [any(_is_num(r[j]) for r in rows) for j in range(len(cols))]
    data = [[Paragraph(_esc(c), ST["head"]) for c in cols]]
    for r in rows:
        data.append([Paragraph(_esc(_text(v)), ST["cellr"] if numeric[j] else ST["cell"]) for j, v in enumerate(r)])
    if result["totals"]:
        data.append([Paragraph("<b>Total</b>", ST["cell"])] + [Paragraph(f"<b>{_esc(_text(t))}</b>" if t is not None else "", ST["cellr"])
                                                               for t in result["totals"][1:]])
    # column widths in proportion to content length, within limits
    lens = [min(max([len(c) * 0.8] + [len(_text(r[j])) for r in rows[:300]]), 40) + 2 for j, c in enumerate(cols)]
    scale = width / sum(lens)
    widths = [l * scale for l in lens]
    t = LongTable(data, colWidths=widths, repeatRows=1)
    style = [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#" + NAVY)), ("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#d5dce5")), ("TOPPADDING", (0, 0), (-1, -1), 2),
             ("BOTTOMPADDING", (0, 0), (-1, -1), 2), ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3)]
    for i in range(1, len(data)):
        if i % 2 == 0:
            style.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor("#f4f7fa")))
    if result["totals"]:
        style += [("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#E8EEF5")), ("LINEABOVE", (0, -1), (-1, -1), 0.8, colors.HexColor("#" + NAVY))]
    t.setStyle(TableStyle(style))
    return t


def _doc(buf, title, footer):
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=12 * mm, rightMargin=12 * mm, topMargin=12 * mm, bottomMargin=14 * mm,
                            title=title, author="BIZORA – Smart Manufacturing Management System")

    def on_page(canvas, d):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#777777"))
        canvas.drawString(12 * mm, 7 * mm, footer)
        canvas.drawRightString(landscape(A4)[0] - 12 * mm, 7 * mm, f"Page {d.page}")
        canvas.restoreState()
    return doc, on_page


def _report_flow(result, width, company):
    rep = result["report"]
    out = [Paragraph(_esc(rep["title"]), ST["h2"]),
           Paragraph(_esc(f"{company}  |  {R.period_label(rep, result['params'])}  |  {len(result['rows'])} rows"), ST["meta"]),
           Paragraph(_esc(rep["description"]), ST["meta"]), Spacer(1, 4)]
    if result["rows"]:
        out.append(_pdf_table(result, width))
        if len(result["rows"]) > PDF_ROW_LIMIT:
            out.append(Paragraph(f"Showing the first {PDF_ROW_LIMIT:,} of {len(result['rows']):,} rows - export to Excel for the full list.", ST["warn"]))
    else:
        out.append(Paragraph("No records for this period.", ST["meta"]))
    return out


def to_pdf(results, company, generated_by, cover=None):
    buf = io.BytesIO()
    footer = f"{company}  |  BIZORA Smart Manufacturing Management  |  Generated {datetime.now():%Y-%m-%d %H:%M} by {generated_by}"
    doc, on_page = _doc(buf, cover["title"] if cover else results[0]["report"]["title"], footer)
    width = doc.width
    story = []
    if cover:
        story += [Paragraph(_esc(cover["title"]), ST["title"]), Paragraph(_esc(f"{company}  |  {cover['period']}"), ST["meta"]), Spacer(1, 8)]
        data = [[Paragraph("<b>Check</b>", ST["head"]), Paragraph("<b>Figure</b>", ST["head"]), Paragraph("<b>Note</b>", ST["head"])]]
        for label, value, _, note in cover["lines"]:
            data.append([Paragraph(_esc(label), ST["cell"]), Paragraph(f"<b>{_esc(_text(value))}</b>", ST["cellr"]), Paragraph(_esc(note or ""), ST["cell"])])
        t = Table(data, colWidths=[width * .34, width * .16, width * .50], repeatRows=1)
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#" + NAVY)), ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#d5dce5")),
                               ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        story += [t, Spacer(1, 8)]
        for w in cover.get("warnings", []):
            story.append(Paragraph("Note: " + _esc(w), ST["warn"]))
        story.append(Spacer(1, 6))
        story.append(Paragraph("Contents: " + _esc(", ".join(r["report"]["title"] for r in results)), ST["meta"]))
        story.append(PageBreak())
    for i, res in enumerate(results):
        if i:
            story.append(PageBreak())
        story += _report_flow(res, width, company)
    doc.build(story, onFirstPage=on_page, onLaterPages=on_page)
    return buf.getvalue()


# ============================================================================ monthly audit pack
def audit_pack(con, month, user, fmt):
    start, end = R.month_range(month)
    p = dict(start=start, end=end, month=month, asof=end)
    s = R.audit_summary(con, start, end)
    results = [R.run(con, k, p) for k in R.PACK]
    lines = [
        ("Sales invoices (count)", s["invoices"], [], ""),
        ("Sales - taxable value", s["sales"], [("gst_summary", "Sales taxable Rs")], ""),
        ("Output GST collected (CGST+SGST+IGST)", s["output_gst"], [("gst_summary", "Output GST")], ""),
        ("Input GST on purchases (ITC eligible)", s["input_gst"], [("gst_summary", "Input GST (ITC)")], "Only suppliers with GSTIN"),
        ("Net GST payable", s["net_gst"], [("gst_summary", "Net GST payable")], "Output GST minus ITC"),
        ("Completed batches", s["batches"], [], ""),
        ("Packets expected", s["expected"], [("wastage_by_product", "Expected")], ""),
        ("Packets produced", s["output"], [("wastage_by_product", "Actual")], f"Yield {s['yield_pct']}%"),
        ("Wastage packets", s["wastage"], [("wastage_by_product", "Wastage pkts")], f"{s['wastage_kg']} kg"),
        ("Batches below 90% yield", s["low_yield"], [], "See Production batches sheet, flag LOW YIELD"),
        ("Material used above BOM standard - net (Rs)", s["net_variance"], [("bom_variance", "Excess cost Rs")], f"Gross over-issue Rs {s['excess_cost']:,.2f} less savings where less was used"),
        ("Stock-count lines / with difference", f"{s['counts']} / {s['count_diffs']}", [], f"{s['unposted']} not yet posted"),
        ("Customer outstanding at month end", s["outstanding"], [("customer_ageing", "Total outstanding")], ""),
        ("Overdue at month end", s["overdue"], [("customer_ageing", "1-30 days"), ("customer_ageing", "31-60 days"), ("customer_ageing", "61-90 days"),
                                                ("customer_ageing", "Over 90 days")], f"{s['overdue_invoices']} invoices"),
        ("Purchase lines with a real market reference", f"{s['po_lines_with_reference']} of {s['po_lines']}", [],
         "Agmarknet reference within 7 days; others left blank"),
        ("Products selling below cost", ", ".join(s["loss_makers"] or []) or "None", [], "From the cost sheet"),
    ]
    cover = dict(title=f"Monthly Audit Pack - {month}", period=f"{start} to {end}", lines=lines, warnings=s["cost_warnings"])
    company = con.execute("SELECT company_name FROM company").fetchone()[0]
    if fmt == "xlsx":
        return to_xlsx(results, company, user, cover)
    return to_pdf(results, company, user, cover)


# ============================================================================ GST tax invoice PDF
def amount_in_words(n):
    """Indian numbering in words, e.g. 1,25,430 -> One Lakh Twenty Five Thousand Four Hundred Thirty Rupees Only."""
    ones = "Zero One Two Three Four Five Six Seven Eight Nine Ten Eleven Twelve Thirteen Fourteen Fifteen Sixteen Seventeen Eighteen Nineteen".split()
    tens = "_ _ Twenty Thirty Forty Fifty Sixty Seventy Eighty Ninety".split()
    def two(x): return ones[x] if x < 20 else tens[x // 10] + ("" if x % 10 == 0 else " " + ones[x % 10])
    def three(x): return (ones[x // 100] + " Hundred" + (" " + two(x % 100) if x % 100 else "")) if x >= 100 else two(x)
    n = int(round(n)); parts = []
    for div, name in ((10000000, "Crore"), (100000, "Lakh"), (1000, "Thousand")):
        if n >= div:
            parts.append(three(n // div) + " " + name); n %= div
    if n or not parts:
        parts.append(three(n))
    return " ".join(parts) + " Rupees Only"


def invoice_pdf(con, invoice_no, user):
    inv = con.execute("SELECT i.*, c.customer_name, c.gstin AS cgstin, c.city, c.state, c.state_code, c.phone FROM invoices i "
                      "JOIN customers c USING(customer_id) WHERE invoice_no=?", (invoice_no,)).fetchone()
    if not inv:
        return None
    items = con.execute("SELECT ii.*, p.product_name FROM invoice_items ii JOIN products p USING(product_id) WHERE invoice_no=? ORDER BY ii.id",
                        (invoice_no,)).fetchall()
    co = con.execute("SELECT * FROM company").fetchone()
    disp = con.execute("SELECT * FROM dispatches WHERE invoice_no=?", (invoice_no,)).fetchone()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm, bottomMargin=14 * mm,
                            title=f"Tax Invoice {invoice_no}", author=co["company_name"])
    W = doc.width
    P = lambda t, s="cell": Paragraph(t, ST[s])
    big = ParagraphStyle("big", parent=ST["body"], fontSize=9, leading=11.5)
    story = [Table([[P(f"<font size=13><b>{_esc(co['company_name'])}</b></font><br/>{_esc(co['address'])}, {_esc(co['city'])}, {_esc(co['state'])}<br/>"
                       f"GSTIN: <b>{co['gstin']}</b> &nbsp; FSSAI: {co['fssai_license']} &nbsp; Ph: {co['phone']}", "body"),
                     P("<font size=14><b>TAX INVOICE</b></font><br/>Original for recipient", "body")]],
                   colWidths=[W * .68, W * .32],
                   style=[("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (1, 0), (1, 0), "RIGHT"),
                          ("LINEBELOW", (0, 0), (-1, 0), 1.2, colors.HexColor("#" + NAVY))]),
             Spacer(1, 6)]
    gstin = inv["cgstin"] or "Unregistered"
    left = (f"<b>Bill to / Ship to</b><br/>{_esc(inv['customer_name'])}<br/>{_esc(inv['city'] or '')}, {_esc(inv['state'] or '')} "
            f"(State code {inv['state_code']})<br/>GSTIN: {gstin}<br/>Phone: {_esc(inv['phone'] or '')}")
    right = (f"<b>Invoice No:</b> {inv['invoice_no']}<br/><b>Invoice date:</b> {inv['invoice_date']}<br/><b>Due date:</b> {inv['due_date']}<br/>"
             f"<b>Order No:</b> {inv['order_no']}<br/><b>Place of supply:</b> {_esc(inv['place_of_supply'])} ({_esc(inv['supply_type'])})")
    if disp:
        right += f"<br/><b>Dispatch:</b> {disp['dispatch_no']} &nbsp; Vehicle {_esc(disp['vehicle_no'] or '-')}"
    story += [Table([[Paragraph(left, big), Paragraph(right, big)]], colWidths=[W * .5, W * .5],
                    style=[("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#c9d3df")), ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#c9d3df")),
                           ("VALIGN", (0, 0), (-1, -1), "TOP")]), Spacer(1, 8)]
    inter = (inv["igst"] or 0) > 0
    head = ["#", "Product", "HSN", "Qty (pkts)", "Rate Rs", "Disc %", "Taxable Rs", "GST %"] + (["IGST Rs"] if inter else ["CGST Rs", "SGST Rs"]) + ["Total Rs"]
    data = [[P(f"<b>{h}</b>", "head") for h in head]]
    for n, it in enumerate(items, 1):
        tax = [it["igst"]] if inter else [it["cgst"], it["sgst"]]
        data.append([P(str(n)), P(_esc(it["product_name"])), P(it["hsn_code"] or "")] +
                    [P(_text(v), "cellr") for v in [it["qty_packets"], it["rate"], it["discount_pct"], it["taxable_value"], it["gst_rate"], *tax, it["line_total"]]])
    tot_tax = [inv["igst"]] if inter else [inv["cgst"], inv["sgst"]]
    data.append([P(""), P("<b>Total</b>"), P(""), P(f"<b>{sum(i['qty_packets'] for i in items):,}</b>", "cellr"), P(""), P(""),
                 P(f"<b>{_text(inv['taxable_value'])}</b>", "cellr"), P("")] + [P(f"<b>{_text(v)}</b>", "cellr") for v in tot_tax] +
                [P(f"<b>{_text(sum(i['line_total'] for i in items))}</b>", "cellr")])
    fr = [.04, .25, .08, .08, .08, .06, .11, .06] + ([.12] if inter else [.08, .08]) + [.12]
    s = sum(fr)
    t = Table(data, colWidths=[W * f / s for f in fr], repeatRows=1)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#" + NAVY)), ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#c9d3df")),
                           ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#E8EEF5")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story += [t, Spacer(1, 6)]
    summary = [["Taxable value", inv["taxable_value"]]]
    summary += [["IGST", inv["igst"]]] if inter else [["CGST", inv["cgst"]], ["SGST", inv["sgst"]]]
    summary += [["Round off", inv["round_off"]], ["Invoice total (Rs)", inv["invoice_total"]]]
    st = Table([[P(_esc(a)), P(f"<b>{_text(b)}</b>" if a.startswith("Invoice") else _text(b), "cellr")] for a, b in summary],
               colWidths=[W * .22, W * .16], hAlign="RIGHT")
    st.setStyle(TableStyle([("LINEABOVE", (0, -1), (-1, -1), 0.8, colors.HexColor("#" + NAVY)), ("FONTSIZE", (0, 0), (-1, -1), 9)]))
    story += [st, Spacer(1, 4), Paragraph(f"<b>Amount in words:</b> {amount_in_words(inv['invoice_total'])}", ST["body"]), Spacer(1, 4),
              Paragraph(f"<b>Payment status:</b> {_esc(inv['payment_status'])} &nbsp; Balance due Rs {_text(inv['balance_due'])}", ST["body"]),
              Spacer(1, 16),
              KeepTogether(Table([[P("Goods once sold are subject to the terms agreed. Interest may be charged on payments after the due date.<br/>"
                                     "This is a computer-generated invoice.", "meta"),
                                   P(f"For <b>{_esc(co['company_name'])}</b><br/><br/><br/>Authorised signatory", "body")]],
                                 colWidths=[W * .6, W * .4], style=[("ALIGN", (1, 0), (1, 0), "RIGHT"), ("VALIGN", (0, 0), (-1, -1), "BOTTOM")]))]

    def foot(canvas, d):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#777777"))
        canvas.drawString(14 * mm, 7 * mm, f"{invoice_no}  |  printed {datetime.now():%Y-%m-%d %H:%M} by {user}")
        canvas.drawRightString(A4[0] - 14 * mm, 7 * mm, f"Page {d.page}")
        canvas.restoreState()
    doc.build(story, onFirstPage=foot, onLaterPages=foot)
    return buf.getvalue()
