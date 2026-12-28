# ======================================================================
# SECTION 1: REPORT THEME (PdfReportBuilder / ExcelReportBuilder)
# ======================================================================

from app.models.final_measurement import FinalMeasurement
import os
from datetime import datetime
from typing import Any, Dict, Optional, Sequence
from starlette.concurrency import run_in_threadpool

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import inch, cm
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.pdfgen import canvas as pdfcanvas
from reportlab.platypus import (
    SimpleDocTemplate,
    Table,
    TableStyle,
    Paragraph,
    Spacer,
    Image,
)

from app.utils.pdf_fonts import (
    contains_devanagari,
    draw_pdf_footer_text,
    make_pdf_paragraph,
    style_for_pdf_text,
)

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter


# ─────────────────────────── COLOR PALETTE ──────────────────────────────────
NAVY_BLUE = colors.HexColor("#0B2B5C")
SLATE_GRAY = colors.HexColor("#475569")
LIGHT_GRAY = colors.HexColor("#F8F9FA")
TOTAL_ROW_BG = colors.HexColor("#EEF2F6")
BORDER_GRAY = colors.HexColor("#E2E8F0")
GREEN = colors.HexColor("#27AE60")
RED = colors.HexColor("#E74C3C")
ORANGE = colors.HexColor("#F39C12")

NAVY_HEX = "0B2B5C"
LIGHT_GRAY_HEX = "F8F9FA"
BORDER_GRAY_HEX = "E2E8F0"
GREEN_HEX = "27AE60"
RED_HEX = "E74C3C"
ORANGE_HEX = "F39C12"

LOGO_PATH = "static/logo.png"


# ═══════════════════════════ PDF HELPERS ═════════════════════════════════════
class PdfReportBuilder:
    """
    Usage:
        b = PdfReportBuilder("EQUIPMENT MANAGEMENT REPORT", landscape_mode=True)
        b.add_info_table([
            ("Report Date", "2026-07-28", "Report Type", "Audit Summary"),
        ])
        b.add_summary_box("2. SUMMARY", [
            "<b>Total Logs:</b> 128 | <b>Period:</b> 2026-07-01 to 2026-07-28",
        ])
        b.add_section_table("3. LOG DETAILS", headers, rows, col_widths)
        pdf_bytes_io = b.build()  # BytesIO, ready for StreamingResponse
    """

    def __init__(
        self,
        title: str,
        landscape_mode: bool = False,
        subtitle: Optional[str] = None,
        company_name: Optional[str] = None,
        logo_path: Optional[str] = None,
        center_header: bool = True,
        logo_max_width: float = 1.20 * inch,
        logo_max_height: float = 0.50 * inch,
    ):
        import io

        self.stream = io.BytesIO()
        self.company_name = company_name
        self.logo_path = logo_path
        self.center_header = center_header
        self.logo_max_width = logo_max_width
        self.logo_max_height = logo_max_height
        pagesize = landscape(A4) if landscape_mode else A4
        self.doc = SimpleDocTemplate(
            self.stream,
            pagesize=pagesize,
            rightMargin=cm,
            leftMargin=cm,
            topMargin=cm,
            bottomMargin=cm,
        )
        self.page_width = pagesize[0]
        self.usable_width = self.page_width - 2 * cm
        self._section_no = 0
        self.elements = []

        styles = getSampleStyleSheet()
        self.title_style = ParagraphStyle(
            "RptTitle",
            parent=styles["Heading1"],
            fontSize=16,
            leading=20,
            textColor=NAVY_BLUE,
            alignment=TA_LEFT,
            spaceAfter=6,
            fontName="Helvetica-Bold",
        )
        self.title_right_style = ParagraphStyle(
            "RptTitleRight",
            parent=self.title_style,
            alignment=TA_RIGHT,
            spaceAfter=0,
        )
        self.title_center_style = ParagraphStyle(
            "RptTitleCenter",
            parent=self.title_style,
            fontSize=14.5,
            leading=17,
            alignment=TA_CENTER,
            spaceBefore=0,
            spaceAfter=0,
        )
        self.subtitle_style = ParagraphStyle(
            "RptSubtitle",
            fontSize=8.5,
            leading=12,
            textColor=SLATE_GRAY,
            fontName="Helvetica",
            spaceBefore=4,
            spaceAfter=4,
        )
        self.subtitle_center_style = ParagraphStyle(
            "RptSubtitleCenter",
            parent=self.subtitle_style,
            alignment=TA_CENTER,
        )
        self.heading2_style = ParagraphStyle(
            "RptH2",
            parent=styles["Heading2"],
            fontSize=11,
            leading=14,
            textColor=NAVY_BLUE,
            spaceBefore=8,
            spaceAfter=6,
            fontName="Helvetica-Bold",
            keepWithNext=True,
        )
        self.normal_style = ParagraphStyle(
            "RptNormal",
            fontSize=9,
            textColor=colors.black,
            fontName="Helvetica",
            leading=12,
        )
        self.bold_style = ParagraphStyle(
            "RptBold",
            fontSize=9,
            textColor=colors.black,
            fontName="Helvetica-Bold",
            leading=12,
        )
        self.small_style = ParagraphStyle(
            "RptSmall",
            fontSize=8,
            textColor=colors.black,
            fontName="Helvetica",
            leading=10.5,
        )
        self.small_bold_style = ParagraphStyle(
            "RptSmallBold",
            fontSize=8,
            textColor=colors.black,
            fontName="Helvetica-Bold",
            leading=10.5,
        )
        self.table_header_style = ParagraphStyle(
            "RptTableHeader",
            fontSize=8.5,
            textColor=colors.white,
            fontName="Helvetica-Bold",
            leading=10.5,
        )
        self._aligned_style_cache = {}

        self._add_header(title, subtitle)

    def _get_aligned_style(self, base_style: ParagraphStyle, align: str) -> ParagraphStyle:
        align_upper = (align or "LEFT").upper()
        if align_upper == "LEFT":
            return base_style
        key = (base_style.name, align_upper)
        if key not in self._aligned_style_cache:
            align_map = {"CENTER": TA_CENTER, "RIGHT": TA_RIGHT, "LEFT": TA_LEFT}
            self._aligned_style_cache[key] = ParagraphStyle(
                f"{base_style.name}_{align_upper}",
                parent=base_style,
                alignment=align_map.get(align_upper, TA_LEFT),
            )
        return self._aligned_style_cache[key]

    # ---------------------------------------------------------------
    def _load_logo_flowable(self, resolved_logo: str) -> Optional[Image]:
        if not os.path.exists(resolved_logo):
            return None
        try:
            import io
            from PIL import Image as PILImage

            with PILImage.open(resolved_logo) as pil_im:
                rgba = pil_im.convert("RGBA")
                bg = PILImage.new("RGBA", rgba.size, (255, 255, 255, 255))
                flat = PILImage.alpha_composite(bg, rgba).convert("RGB")
                gray = flat.convert("L")
                mask = gray.point(lambda p: 255 if p < 240 else 0)
                bbox = mask.getbbox()
                if bbox:
                    flat = flat.crop(bbox)
                buf = io.BytesIO()
                flat.save(buf, format="PNG")
                buf.seek(0)
                return Image(
                    buf,
                    width=self.logo_max_width,
                    height=self.logo_max_height,
                    kind="proportional",
                )
        except Exception:
            try:
                return Image(
                    resolved_logo,
                    width=self.logo_max_width,
                    height=self.logo_max_height,
                    kind="proportional",
                )
            except Exception:
                return None

    def _add_header(self, title: str, subtitle: Optional[str]):
        from xml.sax.saxutils import escape

        resolved_logo = self.logo_path if (self.logo_path and os.path.exists(self.logo_path)) else LOGO_PATH
        logo_img = self._load_logo_flowable(resolved_logo)
        if logo_img is None:
            brand = escape(self.company_name or "INFRA PILOT")
            brand_style = ParagraphStyle(
                "RptBrandFallback",
                parent=self.title_style,
                fontSize=11,
                leading=14,
                spaceAfter=0,
            )
            logo_img = make_pdf_paragraph(f"<b>{brand}</b>", brand_style, escape_html=False)

        if self.center_header:
            title_para = make_pdf_paragraph(f"<b>{title}</b>", self.title_center_style, escape_html=False)
            side_w = max(self.logo_max_width + 0.15 * inch, 1.45 * inch)
            center_w = self.usable_width - 2 * side_w
            header_table = Table(
                [[logo_img, title_para, ""]],
                colWidths=[side_w, center_w, side_w],
            )
            header_table.setStyle(
                TableStyle(
                    [
                        ("ALIGN", (0, 0), (0, 0), "LEFT"),
                        ("ALIGN", (1, 0), (1, 0), "CENTER"),
                        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                        ("LEFTPADDING", (0, 0), (-1, -1), 0),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                        ("TOPPADDING", (0, 0), (-1, -1), 4),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                        ("LINEBELOW", (0, 0), (-1, -1), 1.5, NAVY_BLUE),
                    ]
                )
            )
            self.elements.append(header_table)
            if subtitle:
                self.elements.append(make_pdf_paragraph(subtitle, self.subtitle_center_style, escape_html=False))
        else:
            title_para = make_pdf_paragraph(f"<b>{title}</b>", self.title_right_style, escape_html=False)
            header_data = [[logo_img, title_para]]
            header_table = Table(
                header_data, colWidths=[2.3 * inch, self.usable_width - 2.3 * inch]
            )
            header_table.setStyle(
                TableStyle(
                    [
                        ("ALIGN", (0, 0), (0, 0), "LEFT"),
                        ("ALIGN", (1, 0), (1, 0), "RIGHT"),
                        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                        ("LINEBELOW", (0, 0), (-1, -1), 1.5, NAVY_BLUE),
                    ]
                )
            )
            self.elements.append(header_table)
            if subtitle:
                self.elements.append(make_pdf_paragraph(subtitle, self.subtitle_style, escape_html=False))
        self.elements.append(Spacer(1, 0.14 * inch))

    def _next_no(self) -> int:
        self._section_no += 1
        return self._section_no

    # ---------------------------------------------------------------
    def add_info_table(
        self, rows: Sequence[tuple], heading: str = "REPORT INFORMATION"
    ):
        """rows: list of 4-tuples (label, value, label, value)."""
        no = self._next_no()
        data = []
        for label1, value1, label2, value2 in rows:
            v1 = (
                value1
                if isinstance(value1, Paragraph)
                else (
                    make_pdf_paragraph(value1, self.normal_style, escape_html=True)
                    if contains_devanagari(value1)
                    else str(value1)
                )
            )
            v2 = (
                value2
                if isinstance(value2, Paragraph)
                else (
                    make_pdf_paragraph(value2, self.normal_style, escape_html=True)
                    if contains_devanagari(value2)
                    else str(value2)
                )
            )
            data.append(
                [
                    make_pdf_paragraph(f"<b>{label1}</b>", self.bold_style, escape_html=False),
                    v1,
                    make_pdf_paragraph(f"<b>{label2}</b>", self.bold_style, escape_html=False),
                    v2,
                ]
            )
        col_w = self.usable_width / 6
        table = Table(
            data,
            colWidths=[col_w * 1.15, col_w * 1.85, col_w * 1.15, col_w * 1.85],
        )
        table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (0, -1), LIGHT_GRAY),
                    ("BACKGROUND", (2, 0), (2, -1), LIGHT_GRAY),
                    ("GRID", (0, 0), (-1, -1), 0.5, BORDER_GRAY),
                    ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
                    ("FONTSIZE", (0, 0), (-1, -1), 9),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 6),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                ]
            )
        )
        self.elements.append(
            make_pdf_paragraph(f"{no}. {heading}", self.heading2_style, escape_html=False)
        )
        self.elements.append(table)
        self.elements.append(Spacer(1, 0.16 * inch))
        return self

    def add_summary_box(self, heading: str, lines: Sequence[str]):
        """lines: list of HTML strings (already containing <b> tags as needed)."""
        no = self._next_no()
        data = [
            [
                make_pdf_paragraph(
                    line,
                    self.bold_style if i == 0 else self.normal_style,
                    escape_html=False,
                )
            ]
            for i, line in enumerate(lines)
        ]
        box = Table(data, colWidths=[self.usable_width])
        box.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), LIGHT_GRAY),
                    ("BOX", (0, 0), (-1, -1), 1, NAVY_BLUE),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                    ("LEFTPADDING", (0, 0), (-1, -1), 8),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ]
            )
        )
        self.elements.append(
            make_pdf_paragraph(f"{no}. {heading}", self.heading2_style, escape_html=False)
        )
        self.elements.append(box)
        self.elements.append(Spacer(1, 0.16 * inch))
        return self

    def add_section_table(
        self,
        heading: str,
        headers: Sequence[str],
        rows: Sequence[Sequence],
        col_widths: Optional[Sequence[float]] = None,
        empty_text: str = "No records found.",
        total_row: Optional[Sequence] = None,
        col_alignments: Optional[Sequence[str]] = None,
    ):
        no = self._next_no()
        self.elements.append(
            make_pdf_paragraph(f"{no}. {heading}", self.heading2_style, escape_html=False)
        )
        if not rows:
            self.elements.append(
                make_pdf_paragraph(empty_text, self.normal_style, escape_html=False)
            )
            self.elements.append(Spacer(1, 0.16 * inch))
            return self

        if col_widths is None:
            col_widths = [self.usable_width / len(headers)] * len(headers)

        alignments = [
            (col_alignments[idx].upper() if col_alignments and idx < len(col_alignments) else "LEFT")
            for idx in range(len(headers))
        ]

        header_row = [
            make_pdf_paragraph(
                f"<b>{h}</b>",
                self._get_aligned_style(self.table_header_style, alignments[idx]),
                escape_html=False,
            )
            for idx, h in enumerate(headers)
        ]
        data_rows = [
            [
                v
                if isinstance(v, Paragraph)
                else make_pdf_paragraph(
                    str(v),
                    self._get_aligned_style(
                        self.small_style,
                        alignments[idx] if idx < len(alignments) else "LEFT",
                    ),
                    escape_html=False,
                )
                for idx, v in enumerate(row)
            ]
            for row in rows
        ]
        table_data = [header_row] + data_rows

        style_cmds = [
            ("BACKGROUND", (0, 0), (-1, 0), NAVY_BLUE),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("GRID", (0, 0), (-1, -1), 0.5, BORDER_GRAY),
            (
                "ROWBACKGROUNDS",
                (0, 1),
                (-1, len(data_rows)),
                [colors.white, LIGHT_GRAY],
            ),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]
        for idx, align in enumerate(alignments):
            if align in ("LEFT", "CENTER", "RIGHT"):
                style_cmds.append(("ALIGN", (idx, 0), (idx, -1), align))

        if total_row is not None:
            total_row_p = [
                v
                if isinstance(v, Paragraph)
                else make_pdf_paragraph(
                    f"<b>{v}</b>",
                    self._get_aligned_style(
                        self.small_bold_style,
                        alignments[idx] if idx < len(alignments) else "LEFT",
                    ),
                    escape_html=False,
                )
                for idx, v in enumerate(total_row)
            ]
            table_data.append(total_row_p)
            total_idx = len(table_data) - 1
            style_cmds.append(
                ("BACKGROUND", (0, total_idx), (-1, total_idx), TOTAL_ROW_BG)
            )
            style_cmds.append(
                ("LINEABOVE", (0, total_idx), (-1, total_idx), 1.2, NAVY_BLUE)
            )
            style_cmds.append(
                ("LINEBELOW", (0, total_idx), (-1, total_idx), 1.0, NAVY_BLUE)
            )

        table = Table(table_data, colWidths=col_widths, repeatRows=1)
        table.setStyle(TableStyle(style_cmds))
        self.elements.append(table)
        self.elements.append(Spacer(1, 0.16 * inch))
        return self

    def add_paragraph(self, text: str, bold: bool = False):
        self.elements.append(
            make_pdf_paragraph(
                text,
                self.bold_style if bold else self.normal_style,
                escape_html=False,
            )
        )
        return self

    def add_spacer(self, height: float = 0.15):
        self.elements.append(Spacer(1, height * inch))
        return self

    # ---------------------------------------------------------------
    def build(
        self,
        footer_note: str = "Generated by InfraPilot Construction Management System",
    ):
        page_w = self.page_width

        def add_footer(canvas, page_num: int):
            canvas.saveState()
            canvas.setFont("Helvetica", 8)
            canvas.setStrokeColor(NAVY_BLUE)
            canvas.setLineWidth(1)
            canvas.line(cm, 1.5 * cm, page_w - cm, 1.5 * cm)

            canvas.drawString(cm, 1.2 * cm, "Prepared By: ______________")
            canvas.drawString(
                page_w / 2 - 1.5 * cm, 1.2 * cm, "Reviewed By: ______________"
            )
            canvas.drawString(page_w - 5 * cm, 1.2 * cm, "Approved By: ______________")

            draw_pdf_footer_text(
                canvas,
                cm,
                0.8 * cm,
                footer_note,
                max_width=max(page_w - 7 * cm, 120),
            )
            canvas.drawRightString(page_w - cm, 0.8 * cm, f"Page {page_num}")
            canvas.restoreState()

        class _LastPageFooterCanvas(pdfcanvas.Canvas):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self._saved_page_states = []

            def showPage(self):
                self._saved_page_states.append(dict(self.__dict__))
                self._startPage()

            def save(self):
                total_pages = len(self._saved_page_states)
                for idx, state in enumerate(self._saved_page_states, start=1):
                    self.__dict__.update(state)
                    if idx == total_pages:
                        add_footer(self, idx)
                    super().showPage()
                super().save()

        self.doc.build(self.elements, canvasmaker=_LastPageFooterCanvas)
        self.stream.seek(0)
        return self.stream


# ═══════════════════════════ EXCEL HELPERS ═══════════════════════════════════
class ExcelReportBuilder:
    """
    Usage:
        b = ExcelReportBuilder("Audit Summary Report", project_line="All Projects")
        b.add_summary_sheet([("Total Logs", 128), ("Period", "Jul 2026")])
        b.add_data_sheet("Logs", headers, rows, currency_cols=[5])
        xlsx_bytes_io = b.build()
    """

    def __init__(self, title: str, project_line: Optional[str] = None):
        self.title = title
        self.project_line = project_line
        self.wb = Workbook()
        self.wb.remove(self.wb.active)

        self.header_font = Font(name="Arial", bold=True, color="FFFFFF", size=10)
        self.header_fill = PatternFill("solid", fgColor=NAVY_HEX)
        self.title_font = Font(name="Arial", bold=True, size=14, color=NAVY_HEX)
        self.subtitle_font = Font(name="Arial", italic=True, size=9, color="6B7280")
        self.label_font = Font(name="Arial", bold=True, size=10, color=NAVY_HEX)
        self.cell_font = Font(name="Arial", size=10)
        thin = Side(style="thin", color=BORDER_GRAY_HEX)
        self.border = Border(left=thin, right=thin, top=thin, bottom=thin)
        self.center = Alignment(horizontal="center", vertical="center")
        self.accent_fill = PatternFill("solid", fgColor=LIGHT_GRAY_HEX)
        self.currency_fmt = '"Rs." #,##0.00'

        self._summary_rows = []

    def add_summary_row(self, label: str, value, is_currency: bool = False):
        self._summary_rows.append((label, value, is_currency))
        return self

    def build_summary_sheet(self):
        ws = self.wb.create_sheet("Summary", 0)
        ws.merge_cells("A1:B1")
        ws["A1"] = self.title.upper()
        ws["A1"].font = self.title_font
        row = 2
        if self.project_line:
            ws.merge_cells(f"A{row}:B{row}")
            ws[f"A{row}"] = self.project_line
            ws[f"A{row}"].font = self.subtitle_font
            row += 1
        ws.merge_cells(f"A{row}:B{row}")
        ws[f"A{row}"] = f"Generated: {datetime.now().strftime('%d %b %Y %H:%M')}"
        ws[f"A{row}"].font = self.subtitle_font
        row += 2

        for label, value, is_currency in self._summary_rows:
            label_cell = ws.cell(row=row, column=1, value=label)
            label_cell.font = self.label_font
            label_cell.fill = self.accent_fill
            value_cell = ws.cell(row=row, column=2, value=value)
            value_cell.font = self.cell_font
            if is_currency:
                value_cell.number_format = self.currency_fmt
            row += 1

        row += 2
        ws.cell(row=row, column=1, value="Prepared By: ______________").font = (
            self.cell_font
        )
        row += 1
        ws.cell(row=row, column=1, value="Reviewed By: ______________").font = (
            self.cell_font
        )
        row += 1
        ws.cell(row=row, column=1, value="Approved By: ______________").font = (
            self.cell_font
        )

        ws.column_dimensions["A"].width = 38
        ws.column_dimensions["B"].width = 24
        return self

    def add_data_sheet(
        self,
        sheet_name: str,
        headers: Sequence[str],
        rows: Sequence[Sequence],
        currency_cols: Optional[Sequence[int]] = None,
        title: Optional[str] = None,
    ):
        currency_cols = currency_cols or []
        ws = self.wb.create_sheet(sheet_name[:31])  # Excel sheet name limit
        start_row = 1

        if title:
            ws.merge_cells(
                start_row=1, start_column=1, end_row=1, end_column=max(len(headers), 1)
            )
            ws.cell(row=1, column=1, value=title).font = self.title_font
            start_row = 3

        for col, header in enumerate(headers, 1):
            cell = ws.cell(row=start_row, column=col, value=header)
            cell.font = self.header_font
            cell.fill = self.header_fill
            cell.alignment = self.center
            cell.border = self.border

        for r, row_values in enumerate(rows, start_row + 1):
            fill = self.accent_fill if (r - start_row) % 2 == 0 else None
            for col, val in enumerate(row_values, 1):
                cell = ws.cell(row=r, column=col, value=val)
                cell.font = self.cell_font
                cell.alignment = self.center
                cell.border = self.border
                if fill:
                    cell.fill = fill
                if col in currency_cols:
                    cell.number_format = self.currency_fmt

        for col, header in enumerate(headers, 1):
            max_len = len(str(header))
            for row_values in rows:
                val = row_values[col - 1]
                max_len = max(max_len, len(str(val)))
            ws.column_dimensions[get_column_letter(col)].width = min(
                max(max_len + 4, 12), 40
            )

        ws.freeze_panes = f"A{start_row + 1}"
        return self

    def build(self):
        import io

        if "Summary" not in self.wb.sheetnames:
            self.build_summary_sheet()
        output = io.BytesIO()
        self.wb.save(output)
        output.seek(0)
        return output


# ======================================================================
# SECTION 2: REPORT API ENDPOINTS
# ======================================================================

from collections import defaultdict
from calendar import monthrange
from datetime import date, datetime, timedelta
from typing import Optional
import io

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select, func, case, extract
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.core.dependencies import require_roles
from app.core.enums import (
    InvoiceStatus,
    IssueStatus,
    IssuePriority,
    LabourStatus,
    ProjectStatus,
    TaskStatus,
)
from app.db.session import get_db_session
from app.models import project as m
from app.models.accountant import FixedAsset
from app.models.expense import Expense
from app.models.invoice import Invoice, Transaction
from app.models.master_data import LabourType, MaterialMaster
from app.models.material import Material
from app.models.user import User, UserRole, UserAttendance, ActivityLog
from app.utils.common import assert_project_access
from app.utils.helpers import NotFoundError
from app.schemas.report import ProjectFinancialHealthReportDTO


from app.core.dependencies import require_feature

REPORT_READ_ROLES = [role.value for role in UserRole]

router = APIRouter(
    prefix="/reports",
    tags=["Reports"],
    dependencies=[Depends(require_feature("advanced_reports", "Reports & Analytics"))],
)


async def _resolve_company_branding(
    db: AsyncSession, company_id: Optional[int]
) -> tuple[Optional[str], Optional[str]]:
    """Return (company_name, logo_path) from CompanySettings or Company."""
    if not company_id:
        return None, None
    from app.models.company import Company
    from app.models.settings import CompanySettings

    company_name = None
    logo_path = None
    comp_settings = await db.scalar(
        select(CompanySettings).where(CompanySettings.company_id == company_id)
    )
    if comp_settings:
        company_name = comp_settings.company_name
        raw_logo = comp_settings.company_logo
        if isinstance(raw_logo, str) and raw_logo.strip():
            candidate = raw_logo.lstrip("/")
            if os.path.exists(candidate):
                logo_path = candidate
    if not company_name:
        comp_obj = await db.get(Company, company_id)
        if comp_obj:
            company_name = comp_obj.name
    return company_name, logo_path


# ===================== PROJECT REPORTS =====================


@router.get("/projects/excel")
async def export_projects_excel(
    project_id: Optional[int] = Query(
        None,
        description="Project ID to filter. If none, exports all projects.",
    ),
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    from app.api.project import get_reports_service

    service = get_reports_service()

    # ======================================================
    # Single Project Report (Same Logic as PDF)
    # ======================================================
    if project_id:
        return await service.export_excel(
            db=db,
            project_id=project_id,
            current_user=current_user,
        )

    # ======================================================
    # Company Portfolio Report
    # ======================================================
    if current_user.company_id is None:
        raise HTTPException(
            status_code=403,
            detail="Super Admin cannot export company portfolio directly",
        )

    projects = (
        (
            await db.execute(
                select(m.Project)
                .where(m.Project.company_id == current_user.company_id)
                .order_by(m.Project.id.desc())
            )
        )
        .scalars()
        .all()
    )

    total_projects = len(projects)
    ongoing = sum(
        1 for p in projects if str(getattr(p.status, "value", p.status)) == "Ongoing"
    )
    completed = sum(
        1 for p in projects if str(getattr(p.status, "value", p.status)) == "Completed"
    )

    eb = ExcelReportBuilder("Company Portfolio Overview")
    eb.add_summary_row("Total Projects", total_projects)
    eb.add_summary_row("Ongoing", ongoing)
    eb.add_summary_row("Completed", completed)
    eb.build_summary_sheet()

    headers = ["Business ID", "Project Name", "Status", "Start Date", "End Date"]
    rows = [
        [
            p.business_id,
            (
                p.project_name[:30] + "..."
                if p.project_name and len(p.project_name) > 30
                else (p.project_name or "N/A")
            ),
            (p.status.value if hasattr(p.status, "value") else str(p.status)),
            str(p.start_date) if p.start_date else "N/A",
            str(p.end_date) if p.end_date else "N/A",
        ]
        for p in projects
    ]
    eb.add_data_sheet("Portfolio", headers, rows, title="Company Portfolio")

    stream = await run_in_threadpool(eb.build)

    return StreamingResponse(
        stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": ("attachment; filename=all_projects_report.xlsx")
        },
    )


# =====================================================================


@router.get("/projects/pdf")
async def export_projects_pdf(
    project_id: Optional[int] = Query(
        None, description="Project ID to filter. If none, exports all projects."
    ),
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    from app.api.project import get_reports_service

    service = get_reports_service()

    if project_id:
        return await service.export_pdf(db, project_id, current_user)

    # Export ALL projects
    if current_user.company_id is None:
        raise HTTPException(
            status_code=403,
            detail="Super Admin cannot export company portfolio directly",
        )
    projects_query = (
        select(m.Project)
        .where(m.Project.company_id == current_user.company_id)
        .order_by(m.Project.id.desc())
    )
    projects = (await db.execute(projects_query)).scalars().all()

    total_projects = len(projects)
    ongoing = sum(
        1 for p in projects if str(getattr(p.status, "value", p.status)) == "Ongoing"
    )
    completed = sum(
        1 for p in projects if str(getattr(p.status, "value", p.status)) == "Completed"
    )

    b = PdfReportBuilder("COMPANY PORTFOLIO OVERVIEW")
    b.add_info_table(
        [
            ("Generated On", str(date.today()), "Report Type", "Company Portfolio"),
        ]
    )
    b.add_summary_box(
        "SUMMARY",
        [
            f"<b>Total Projects:</b> {total_projects} | "
            f"<b>Ongoing:</b> {ongoing} | <b>Completed:</b> {completed}",
        ],
    )

    headers = ["ID", "Name", "Status", "Start Date", "End Date"]
    rows = [
        [
            p.business_id,
            (
                p.project_name[:30] + "..."
                if p.project_name and len(p.project_name) > 30
                else (p.project_name or "N/A")
            ),
            str(getattr(p.status, "value", p.status)),
            str(p.start_date) if p.start_date else "N/A",
            str(p.end_date) if p.end_date else "N/A",
        ]
        for p in projects
    ]
    b.add_section_table("PROJECT LIST", headers, rows)

    stream = await run_in_threadpool(b.build)

    return StreamingResponse(
        stream,
        media_type="application/pdf",
        headers={
            "Content-Disposition": "attachment; filename=all_projects_portfolio.pdf"
        },
    )


# ===================== AUDIT REPORTS =====================


@router.get("/audit/excel")
async def export_audit_excel(
    start_date: Optional[date] = Query(None, description="Start date"),
    end_date: Optional[date] = Query(None, description="End date"),
    user_id: Optional[int] = Query(None, description="Filter by user ID"),
    module: Optional[str] = Query(None, description="Filter by entity/module"),
    action: Optional[str] = Query(
        None, description="Filter by action (CREATE, UPDATE, DELETE)"
    ),
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    query = select(ActivityLog, User).outerjoin(
        User, ActivityLog.performed_by == User.id
    )

    if start_date:
        query = query.where(ActivityLog.created_at >= start_date)
    if end_date:
        query = query.where(ActivityLog.created_at <= end_date + timedelta(days=1))
    if user_id:
        query = query.where(ActivityLog.performed_by == user_id)
    if module:
        query = query.where(ActivityLog.entity == module)
    if action:
        query = query.where(ActivityLog.action == action)

    query = query.order_by(ActivityLog.created_at.desc())
    result = await db.execute(query)
    logs = result.all()

    eb = ExcelReportBuilder("System Audit Summary Report")
    eb.add_summary_row("Total Logs", len(logs))
    if start_date or end_date:
        eb.add_summary_row("Period", f"{start_date or 'Start'} to {end_date or 'End'}")
    if module:
        eb.add_summary_row("Module", module)
    if action:
        eb.add_summary_row("Action", action)
    eb.build_summary_sheet()

    headers = ["Timestamp", "User Name", "Module", "Action", "Entity ID", "Details"]
    rows = []
    for log, user in logs:
        details_str = str(log.details) if log.details else ""
        user_name = user.full_name if user else "System/Unknown"
        rows.append(
            [
                str(log.created_at),
                user_name,
                log.entity,
                log.action,
                log.entity_id or "",
                details_str,
            ]
        )
    eb.add_data_sheet("Audit Log", headers, rows, title="Audit Log")

    stream = await run_in_threadpool(eb.build)

    return StreamingResponse(
        stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": "attachment; filename=audit_summary_report.xlsx"
        },
    )



# =====================================================================
# PROCUREMENT EFFICIENCY REPORT
# =====================================================================
@router.get("/procurement-efficiency")
async def procurement_efficiency_report(
    project_id: int = Query(..., description="Project ID (required)"),
    supplier_id: Optional[int] = Query(None, description="Filter by supplier ID"),
    status: Optional[str] = Query(None, description="VendorBill status filter"),
    payment_status: Optional[str] = Query(None, description="PAID|PARTIAL|UNPAID"),
    date_from: Optional[date] = Query(None, description="Start date filter"),
    date_to: Optional[date] = Query(None, description="End date filter"),
    search: Optional[str] = Query(None, description="Search term for bill number or supplier name"),
    format: str = Query("json", description="Response format: json|pdf|csv"),
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    """Generate Procurement Efficiency Report.

    The underlying aggregation is performed in ReportService. The endpoint
    supports three response formats, all sharing the same data.
    """
    filters: Dict[str, Any] = {
        "project_id": project_id,
        "supplier_id": supplier_id,
        "status": status,
        "payment_status": payment_status,
        "date_from": date_from.isoformat() if date_from else None,
        "date_to": date_to.isoformat() if date_to else None,
        "search": search,
    }
    filters = {k: v for k, v in filters.items() if v is not None}
    from app.services.report_service import ReportService
    try:
        report_dto = await ReportService.get_procurement_efficiency_report(db, filters)
    except Exception as e:
        if str(e) == "Report data missing":
            raise HTTPException(status_code=404, detail="Project not found")
        raise
    if format.lower() == "json":
        return report_dto
    if format.lower() == "pdf":
        b = PdfReportBuilder("Procurement Efficiency Report")
        b.add_info_table([
            (
                "Project", report_dto.summary.project_name,
                "Budget", str(report_dto.summary.budget_amount)
            ),
            (
                "Total Spend", str(report_dto.summary.total_spend),
                "Budget Utilisation", report_dto.summary.budget_vs_actual
            ),
        ])
        b.add_section_table(
            "Totals",
            ["Metric", "Amount"],
            [
                ["Total Spend", str(report_dto.procurement.total_spend)],
                ["Total Paid", str(report_dto.procurement.total_paid)],
                ["Total Pending", str(report_dto.procurement.total_pending)],
                ["Materials Qty", str(report_dto.procurement.materials_procured.total_quantity)],
                ["Materials Value", str(report_dto.procurement.materials_procured.total_value)],
            ]
        )
        supplier_headers = ["Supplier", "Bills", "Spend", "Paid", "Pending", "Avg Days"]
        supplier_rows = [
            [
                s.supplier_name,
                str(s.bill_count),
                str(s.total_spend),
                str(s.paid_amount),
                str(s.pending_amount),
                str(s.avg_payment_days),
            ]
            for s in report_dto.suppliers
        ]
        b.add_section_table("Supplier Performance", supplier_headers, supplier_rows)
        po = report_dto.purchase_orders
        b.add_section_table(
            "Outstanding Purchase Orders",
            ["Count", "Value"],
            [[str(po.outstanding_count), str(po.outstanding_value)]],
        )
        stream = b.build()
        return StreamingResponse(
            stream,
            media_type="application/pdf",
            headers={"Content-Disposition": "attachment; filename=procurement_efficiency.pdf"},
        )
    if format.lower() == "csv":
        from app.utils.csv_report_builder import CsvReportBuilder
        csv_builder = CsvReportBuilder(
            filename="procurement_efficiency.csv",
            headers=["Project Summary", "", "", "", "", "", ""]
        )
        csv_builder.add_row(["Project ID", str(report_dto.summary.project_id)])
        csv_builder.add_row(["Project Name", report_dto.summary.project_name])
        csv_builder.add_row(["Budget Amount", str(report_dto.summary.budget_amount)])
        csv_builder.add_row(["Total Spend", str(report_dto.summary.total_spend)])
        csv_builder.add_row(["Budget Vs Actual", report_dto.summary.budget_vs_actual])
        csv_builder.add_row([])
        csv_builder.add_row(["Procurement Totals", "", "", "", "", "", ""])
        csv_builder.add_row(["Total Spend", str(report_dto.procurement.total_spend)])
        csv_builder.add_row(["Total Paid", str(report_dto.procurement.total_paid)])
        csv_builder.add_row(["Total Pending", str(report_dto.procurement.total_pending)])
        csv_builder.add_row(["Materials Qty", str(report_dto.procurement.materials_procured.total_quantity)])
        csv_builder.add_row(["Materials Value", str(report_dto.procurement.materials_procured.total_value)])
        csv_builder.add_row([])
        csv_builder.add_row(["Outstanding Purchase Orders", "", "", "", "", "", ""])
        csv_builder.add_row(["Count", str(report_dto.purchase_orders.outstanding_count)])
        csv_builder.add_row(["Value", str(report_dto.purchase_orders.outstanding_value)])
        csv_builder.add_row([])
        csv_builder.add_row(["Supplier Performance", "", "", "", "", "", ""])
        csv_builder.add_row([
            "Supplier ID",
            "Supplier Name",
            "Bill Count",
            "Total Spend",
            "Paid Amount",
            "Pending Amount",
            "Avg Payment Days",
        ])
        for s in report_dto.suppliers:
            csv_builder.add_row([
                s.supplier_id,
                s.supplier_name,
                s.bill_count,
                str(s.total_spend),
                str(s.paid_amount),
                str(s.pending_amount),
                s.avg_payment_days,
            ])
        csv_builder.add_row([])
        csv_builder.add_row(["Filters Applied", "", "", "", "", "", ""])
        f = report_dto.filters_applied
        csv_builder.add_row(["Project ID", str(f.project_id)])
        if f.supplier_id: csv_builder.add_row(["Supplier ID", str(f.supplier_id)])
        if f.status: csv_builder.add_row(["Status", f.status])
        if f.date_from: csv_builder.add_row(["Date From", f.date_from])
        if f.date_to: csv_builder.add_row(["Date To", f.date_to])
        if f.search: csv_builder.add_row(["Search", f.search])
        if f.payment_status: csv_builder.add_row(["Payment Status", f.payment_status])
        return csv_builder.build()
    raise HTTPException(status_code=400, detail="Invalid format. Supported: json, pdf, csv")


# =====================================================================
# PROJECT FINANCIAL HEALTH REPORT
# =====================================================================
def _status_color_hex(status: str) -> str:
    s = (status or "").upper()
    if s in ("HEALTHY", "PAID"):
        return GREEN_HEX
    if s in ("MODERATE", "SUBMITTED"):
        return ORANGE_HEX
    if s in ("CRITICAL", "OVER_BUDGET", "REJECTED"):
        return RED_HEX
    if s == "APPROVED":
        return NAVY_HEX
    return "475569"


def _build_financial_health_pdf(
    report_dto: ProjectFinancialHealthReportDTO,
    project_business_id: Optional[str] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    company_name: Optional[str] = None,
    logo_path: Optional[str] = None,
):
    from xml.sax.saxutils import escape

    def esc(val: object, max_len: int = 120) -> str:
        if val is None or val == "":
            return "-"
        s = str(val).strip()
        if not s:
            return "-"
        if max_len and len(s) > max_len:
            s = s[: max_len - 3] + "..."
        return escape(s)

    summary = report_dto.summary
    billing = report_dto.billing_overview
    expenses = report_dto.expenses_overview
    pending = report_dto.pending_payments

    if date_from and date_to:
        period_label = f"{date_from.strftime('%d %b %Y')} to {date_to.strftime('%d %b %Y')}"
    elif date_from:
        period_label = f"From {date_from.strftime('%d %b %Y')}"
    elif date_to:
        period_label = f"Up to {date_to.strftime('%d %b %Y')}"
    else:
        period_label = "All Time"

    proj_ref = f"{project_business_id} (ID: {summary.project_id})" if project_business_id else str(summary.project_id)
    generated_label = date.today().strftime("%d %b %Y")

    b = PdfReportBuilder(
        title="PROJECT FINANCIAL HEALTH REPORT",
        subtitle=(
            f"<b>Project:</b> {esc(summary.project_name)} ({esc(proj_ref)})"
            f"  |  <b>Period:</b> {esc(period_label)}"
            f"  |  <b>Generated:</b> {generated_label}"
        ),
        company_name=company_name,
        logo_path=logo_path,
        center_header=True,
        logo_max_width=1.20 * inch,
        logo_max_height=0.50 * inch,
    )
    w = b.usable_width

    status_hex = _status_color_hex(summary.financial_health_status)
    score_hex = (
        GREEN_HEX if summary.health_score >= 75 else (ORANGE_HEX if summary.health_score >= 50 else RED_HEX)
    )
    profit_hex = GREEN_HEX if summary.net_profit >= 0 else RED_HEX
    cashflow_hex = GREEN_HEX if pending.net_cashflow_position >= 0 else RED_HEX
    util_hex = (
        RED_HEX
        if summary.budget_utilization_percent > 100
        else (ORANGE_HEX if summary.budget_utilization_percent > 80 else NAVY_HEX)
    )

    val_right_bold = b._get_aligned_style(b.small_bold_style, "RIGHT")

    # 1. PROJECT & HEALTH SUMMARY
    b.add_info_table(
        [
            (
                "Project Name",
                Paragraph(esc(summary.project_name), b.normal_style),
                "Project Code / ID",
                Paragraph(esc(proj_ref), b.normal_style),
            ),
            (
                "Report Period",
                Paragraph(esc(period_label), b.normal_style),
                "Generated On",
                Paragraph(generated_label, b.normal_style),
            ),
            (
                "Budget Amount",
                Paragraph(f"<b>Rs. {summary.budget_amount:,.2f}</b>", b.normal_style),
                "Financial Status",
                Paragraph(
                    f'<font color="#{status_hex}"><b>{esc(summary.financial_health_status)}</b></font>',
                    b.normal_style,
                ),
            ),
            (
                "Health Score",
                Paragraph(
                    f'<font color="#{score_hex}"><b>{summary.health_score} / 100</b></font>',
                    b.normal_style,
                ),
                "Profit Margin",
                Paragraph(
                    f'<font color="#{profit_hex}"><b>{summary.profit_margin_percent:.2f}%</b></font>',
                    b.normal_style,
                ),
            ),
        ],
        heading="PROJECT & HEALTH SUMMARY",
    )

    # 2. EXECUTIVE FINANCIAL OVERVIEW
    b.add_section_table(
        "EXECUTIVE FINANCIAL OVERVIEW",
        ["Financial Metric", "Amount / Value"],
        [
            ["Approved Project Budget", f"Rs. {summary.budget_amount:,.2f}"],
            ["Total Revenue (Certified RA Bills)", f"Rs. {summary.total_revenue:,.2f}"],
            ["Total Project Expenses", f"Rs. {summary.total_expenses:,.2f}"],
            [
                "Net Profit / (Loss)",
                Paragraph(
                    f'<font color="#{profit_hex}"><b>Rs. {summary.net_profit:,.2f}</b></font>',
                    val_right_bold,
                ),
            ],
            [
                "Profit Margin",
                Paragraph(
                    f'<font color="#{profit_hex}"><b>{summary.profit_margin_percent:.2f}%</b></font>',
                    val_right_bold,
                ),
            ],
            [
                "Budget Utilization",
                Paragraph(
                    f'<font color="#{util_hex}"><b>{summary.budget_utilization_percent:.2f}%</b></font>',
                    val_right_bold,
                ),
            ],
            [
                "Overall Health Rating",
                Paragraph(
                    f'<font color="#{status_hex}"><b>{summary.health_score} / 100 ({esc(summary.financial_health_status)})</b></font>',
                    val_right_bold,
                ),
            ],
        ],
        col_widths=[w * 0.65, w * 0.35],
        col_alignments=["LEFT", "RIGHT"],
    )

    # 3. CASHFLOW & PENDING PAYMENTS
    b.add_section_table(
        "CASHFLOW & PENDING PAYMENTS",
        ["Cashflow Component", "Pending Bills", "Amount"],
        [
            [
                "Client Receivables (Certified & Unpaid)",
                str(pending.receivables.pending_bills_count),
                f"Rs. {pending.receivables.total_receivable:,.2f}",
            ],
            [
                "Vendor Payables (Unpaid Vendor Bills)",
                str(pending.payables.pending_vendor_bills_count),
                f"Rs. {pending.payables.vendor_payables:,.2f}",
            ],
        ],
        col_widths=[w * 0.48, w * 0.20, w * 0.32],
        col_alignments=["LEFT", "CENTER", "RIGHT"],
        total_row=[
            "Net Cashflow Position (Receivables - Payables)",
            "-",
            Paragraph(
                f'<font color="#{cashflow_hex}"><b>Rs. {pending.net_cashflow_position:,.2f}</b></font>',
                val_right_bold,
            ),
        ],
    )

    # 4. BILLING OVERVIEW
    b.add_section_table(
        "BILLING OVERVIEW",
        ["Billing Metric", "Value"],
        [
            ["Total RA Bills Count", str(billing.ra_bills_count)],
            ["Total Billed Amount", f"Rs. {billing.total_billed:,.2f}"],
            ["Total Certified (Approved + Paid)", f"Rs. {billing.total_certified:,.2f}"],
            ["Total Received from Client (Paid)", f"Rs. {billing.total_received:,.2f}"],
        ],
        col_widths=[w * 0.65, w * 0.35],
        col_alignments=["LEFT", "RIGHT"],
        total_row=["Pending from Client", f"Rs. {billing.total_pending_client:,.2f}"],
    )

    # 5. BILLING STATUS BREAKDOWN
    status_rows = []
    total_status_count = 0
    total_status_amount = 0.0
    for status_name, metric in billing.status_breakdown.items():
        total_status_count += metric.count
        total_status_amount += float(metric.amount or 0)
        s_hex = _status_color_hex(status_name)
        status_rows.append(
            [
                Paragraph(f'<font color="#{s_hex}"><b>{esc(status_name)}</b></font>', b.small_style),
                str(metric.count),
                f"Rs. {metric.amount:,.2f}",
            ]
        )
    b.add_section_table(
        "BILLING STATUS BREAKDOWN",
        ["Bill Status", "Bill Count", "Total Amount"],
        status_rows,
        col_widths=[w * 0.45, w * 0.20, w * 0.35],
        col_alignments=["LEFT", "CENTER", "RIGHT"],
        total_row=["Total", str(total_status_count), f"Rs. {total_status_amount:,.2f}"],
    )

    # 6. EXPENSES OVERVIEW
    b.add_section_table(
        "EXPENSES OVERVIEW",
        ["Expense Source", "Spend Amount"],
        [
            ["Vendor Bills Spend (Excl. Rejected)", f"Rs. {expenses.vendor_bills_spend:,.2f}"],
            ["Direct Site Expenses Spend", f"Rs. {expenses.direct_expenses_spend:,.2f}"],
        ],
        col_widths=[w * 0.65, w * 0.35],
        col_alignments=["LEFT", "RIGHT"],
        total_row=["Total Project Expenses", f"Rs. {expenses.total_expenses:,.2f}"],
    )

    # 7. DIRECT EXPENSES BY CATEGORY
    cat_rows = [
        [esc(c.category), f"Rs. {c.amount:,.2f}", f"{c.percentage:.2f}%"]
        for c in expenses.by_category
    ]
    cat_total = (
        [
            "Total Direct Expenses",
            f"Rs. {expenses.direct_expenses_spend:,.2f}",
            f"{sum(c.percentage for c in expenses.by_category):.2f}%",
        ]
        if cat_rows
        else None
    )
    b.add_section_table(
        "DIRECT EXPENSES BY CATEGORY",
        ["Category", "Amount", "% Share"],
        cat_rows,
        col_widths=[w * 0.48, w * 0.32, w * 0.20],
        col_alignments=["LEFT", "RIGHT", "RIGHT"],
        empty_text="No direct expenses recorded for the selected period.",
        total_row=cat_total,
    )

    # 8. RECENT RA BILLS
    recent_b_rows = [
        [
            esc(bill.bill_number, 30),
            esc(bill.work_description, 120),
            esc(bill.bill_date, 20),
            f"Rs. {bill.total_amount:,.2f}",
            Paragraph(
                f'<font color="#{_status_color_hex(bill.status)}"><b>{esc(bill.status, 20)}</b></font>',
                b._get_aligned_style(b.small_style, "CENTER"),
            ),
        ]
        for bill in billing.recent_bills
    ]
    b.add_section_table(
        "RECENT RA BILLS",
        ["Bill #", "Work Description", "Bill Date", "Amount", "Status"],
        recent_b_rows,
        col_widths=[w * 0.14, w * 0.36, w * 0.14, w * 0.22, w * 0.14],
        col_alignments=["LEFT", "LEFT", "CENTER", "RIGHT", "CENTER"],
        empty_text="No RA bills found for the selected period.",
    )

    # 9. RECENT DIRECT EXPENSES
    recent_e_rows = [
        [
            esc(exp.category, 40),
            esc(exp.description, 120),
            esc(exp.expense_date, 20),
            esc(exp.payment_mode, 25),
            f"Rs. {exp.amount:,.2f}",
        ]
        for exp in expenses.recent_expenses
    ]
    b.add_section_table(
        "RECENT DIRECT EXPENSES",
        ["Category", "Description", "Date", "Mode", "Amount"],
        recent_e_rows,
        col_widths=[w * 0.18, w * 0.32, w * 0.14, w * 0.14, w * 0.22],
        col_alignments=["LEFT", "LEFT", "CENTER", "CENTER", "RIGHT"],
        empty_text="No direct expenses found for the selected period.",
    )

    return b.build()


@router.get(
    "/project-financial-health",
    response_model=ProjectFinancialHealthReportDTO,
    responses={
        200: {
            "content": {
                "application/json": {},
                "application/pdf": {},
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": {},
                "text/csv": {},
            }
        }
    },
)
@router.get(
    "/financial-health",
    response_model=ProjectFinancialHealthReportDTO,
    include_in_schema=False,
)
async def project_financial_health_report(
    project_id: int = Query(..., description="Project ID (required)"),
    date_from: Optional[date] = Query(None, description="Start date filter"),
    date_to: Optional[date] = Query(None, description="End date filter"),
    format: str = Query("json", description="Export format: json, pdf, excel, xlsx, csv"),
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    """Generate comprehensive Project Financial Health Report.

    Query parameters:
    - project_id: int (REQUIRED)
    - date_from: Optional[date]
    - date_to: Optional[date]
    - format: str (default 'json', supports 'json', 'pdf', 'excel', 'xlsx', 'csv')
    """
    # 1. Date range validation
    if date_from and date_to and date_from > date_to:
        raise HTTPException(
            status_code=400,
            detail="date_from cannot be after date_to",
        )

    # 2. Format validation
    fmt = format.lower().strip()
    if fmt not in ("json", "pdf", "excel", "xlsx", "csv"):
        raise HTTPException(
            status_code=400,
            detail="Invalid format. Supported: json, pdf, excel, xlsx, csv",
        )

    # 3. Project lookup & Tenant Isolation / Project Access Check
    project = await db.get(m.Project, project_id)
    if not project:
        raise NotFoundError("Project not found")

    await assert_project_access(db, project_id=project_id, current_user=current_user)

    # 4. Generate report via ReportService
    from app.services.report_service import ReportService

    filters = {
        "project_id": project_id,
        "date_from": date_from,
        "date_to": date_to,
    }
    report_dto = await ReportService.get_project_financial_health_report(db, filters)

    # 5. Format responses
    if fmt == "json":
        return report_dto

    if fmt == "pdf":
        company_name, logo_path = await _resolve_company_branding(
            db, getattr(project, "company_id", None)
        )

        stream = await run_in_threadpool(
            _build_financial_health_pdf,
            report_dto,
            getattr(project, "business_id", None),
            date_from,
            date_to,
            company_name,
            logo_path,
        )
        return StreamingResponse(
            stream,
            media_type="application/pdf",
            headers={"Content-Disposition": f"attachment; filename=financial_health_{project_id}.pdf"},
        )

    if fmt in ("excel", "xlsx"):
        eb = ExcelReportBuilder(
            title="Project Financial Health Report",
            project_line=f"Project: {report_dto.summary.project_name} (ID: {project_id})",
        )
        eb.add_summary_row("Project ID", report_dto.summary.project_id)
        eb.add_summary_row("Project Name", report_dto.summary.project_name)
        eb.add_summary_row("Budget Amount", float(report_dto.summary.budget_amount), is_currency=True)
        eb.add_summary_row("Total Revenue (Certified)", float(report_dto.summary.total_revenue), is_currency=True)
        eb.add_summary_row("Total Expenses", float(report_dto.summary.total_expenses), is_currency=True)
        eb.add_summary_row("Net Profit", float(report_dto.summary.net_profit), is_currency=True)
        eb.add_summary_row("Profit Margin (%)", f"{report_dto.summary.profit_margin_percent:.2f}%")
        eb.add_summary_row("Budget Utilization (%)", f"{report_dto.summary.budget_utilization_percent:.2f}%")
        eb.add_summary_row("Financial Health Status", report_dto.summary.financial_health_status)
        eb.add_summary_row("Health Score (0-100)", report_dto.summary.health_score)
        eb.build_summary_sheet()

        # Sheet: Billing
        billing_headers = ["Metric / Bill Number", "Description / Status", "Date", "Amount (Rs.)", "Count / Status"]
        billing_rows = [
            ["Total Billed", "All RA Bills", "", float(report_dto.billing_overview.total_billed), report_dto.billing_overview.ra_bills_count],
            ["Total Certified", "Approved + Paid", "", float(report_dto.billing_overview.total_certified), ""],
            ["Total Received", "Paid", "", float(report_dto.billing_overview.total_received), ""],
            ["Pending from Client", "Certified - Received", "", float(report_dto.billing_overview.total_pending_client), ""],
        ]
        for s_name, s_metric in report_dto.billing_overview.status_breakdown.items():
            billing_rows.append([f"Status: {s_name}", "", "", float(s_metric.amount), s_metric.count])
        for b in report_dto.billing_overview.recent_bills:
            billing_rows.append([b.bill_number, b.work_description, b.bill_date, float(b.total_amount), b.status])
        eb.add_data_sheet("Billing", billing_headers, billing_rows, currency_cols=[4], title="Billing Overview & Recent Bills")

        # Sheet: Expenses
        exp_headers = ["Category / Source", "Description", "Date", "Payment Mode", "Amount (Rs.)", "% Share"]
        exp_rows = [
            ["Vendor Bills Spend", "Total Vendor Bills Spend (Excl. Rejected)", "", "", float(report_dto.expenses_overview.vendor_bills_spend), ""],
            ["Direct Expenses Spend", "Total Direct Expenses Spend", "", "", float(report_dto.expenses_overview.direct_expenses_spend), ""],
            ["Total Expenses", "Vendor Spend + Direct Expenses", "", "", float(report_dto.expenses_overview.total_expenses), "100.00%"],
        ]
        for c in report_dto.expenses_overview.by_category:
            exp_rows.append([c.category, "Category Total", "", "", float(c.amount), f"{c.percentage:.2f}%"])
        for e in report_dto.expenses_overview.recent_expenses:
            exp_rows.append([e.category, e.description, e.expense_date, e.payment_mode, float(e.amount), ""])
        eb.add_data_sheet("Expenses", exp_headers, exp_rows, currency_cols=[5], title="Expenses Overview & Recent Expenses")

        # Sheet: Cashflow
        cf_headers = ["Component", "Type", "Pending Bills Count", "Amount (Rs.)"]
        cf_rows = [
            ["Client Receivables", "Asset", report_dto.pending_payments.receivables.pending_bills_count, float(report_dto.pending_payments.receivables.total_receivable)],
            ["Vendor Payables", "Liability", report_dto.pending_payments.payables.pending_vendor_bills_count, float(report_dto.pending_payments.payables.vendor_payables)],
            ["Net Cashflow Position", "Net (Receivables - Payables)", "", float(report_dto.pending_payments.net_cashflow_position)],
        ]
        eb.add_data_sheet("Cashflow", cf_headers, cf_rows, currency_cols=[4], title="Pending Payments & Cashflow Position")

        stream = await run_in_threadpool(eb.build)
        return StreamingResponse(
            stream,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=financial_health_{project_id}.xlsx"},
        )

    if fmt == "csv":
        from app.utils.csv_report_builder import CsvReportBuilder

        csv_builder = CsvReportBuilder(
            filename=f"financial_health_{project_id}.csv",
            headers=["Section", "Metric", "Value", "Notes"],
        )
        csv_builder.add_row(["Summary", "Project ID", str(report_dto.summary.project_id), ""])
        csv_builder.add_row(["Summary", "Project Name", report_dto.summary.project_name, ""])
        csv_builder.add_row(["Summary", "Budget Amount", str(report_dto.summary.budget_amount), ""])
        csv_builder.add_row(["Summary", "Total Revenue", str(report_dto.summary.total_revenue), "Certified RABills"])
        csv_builder.add_row(["Summary", "Total Expenses", str(report_dto.summary.total_expenses), "Vendor + Direct Expenses"])
        csv_builder.add_row(["Summary", "Net Profit", str(report_dto.summary.net_profit), "Revenue - Expenses"])
        csv_builder.add_row(["Summary", "Profit Margin (%)", str(report_dto.summary.profit_margin_percent), ""])
        csv_builder.add_row(["Summary", "Budget Utilization (%)", str(report_dto.summary.budget_utilization_percent), ""])
        csv_builder.add_row(["Summary", "Financial Health Status", report_dto.summary.financial_health_status, ""])
        csv_builder.add_row(["Summary", "Health Score", str(report_dto.summary.health_score), "0-100 scale"])

        csv_builder.add_row([])
        csv_builder.add_row(["Billing", "Total Billed", str(report_dto.billing_overview.total_billed), ""])
        csv_builder.add_row(["Billing", "Total Certified", str(report_dto.billing_overview.total_certified), ""])
        csv_builder.add_row(["Billing", "Total Received", str(report_dto.billing_overview.total_received), ""])
        csv_builder.add_row(["Billing", "Pending from Client", str(report_dto.billing_overview.total_pending_client), ""])
        csv_builder.add_row(["Billing", "RA Bills Count", str(report_dto.billing_overview.ra_bills_count), ""])
        for s_name, s_met in report_dto.billing_overview.status_breakdown.items():
            csv_builder.add_row(["Billing Status", s_name, str(s_met.amount), f"Count: {s_met.count}"])

        csv_builder.add_row([])
        csv_builder.add_row(["Expenses", "Vendor Bills Spend", str(report_dto.expenses_overview.vendor_bills_spend), ""])
        csv_builder.add_row(["Expenses", "Direct Expenses Spend", str(report_dto.expenses_overview.direct_expenses_spend), ""])
        csv_builder.add_row(["Expenses", "Total Expenses", str(report_dto.expenses_overview.total_expenses), ""])
        for c in report_dto.expenses_overview.by_category:
            csv_builder.add_row(["Expense Category", c.category, str(c.amount), f"{c.percentage:.2f}%"])

        csv_builder.add_row([])
        csv_builder.add_row(["Cashflow", "Client Receivables", str(report_dto.pending_payments.receivables.total_receivable), f"Pending bills: {report_dto.pending_payments.receivables.pending_bills_count}"])
        csv_builder.add_row(["Cashflow", "Vendor Payables", str(report_dto.pending_payments.payables.vendor_payables), f"Pending bills: {report_dto.pending_payments.payables.pending_vendor_bills_count}"])
        csv_builder.add_row(["Cashflow", "Net Cashflow Position", str(report_dto.pending_payments.net_cashflow_position), ""])

        return csv_builder.build()


@router.get("/audit/pdf")
async def export_audit_pdf(
    start_date: Optional[date] = Query(None, description="Start date"),
    end_date: Optional[date] = Query(None, description="End date"),
    user_id: Optional[int] = Query(None, description="Filter by user ID"),
    module: Optional[str] = Query(None, description="Filter by entity/module"),
    action: Optional[str] = Query(
        None, description="Filter by action (CREATE, UPDATE, DELETE)"
    ),
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    query = select(ActivityLog, User).outerjoin(
        User, ActivityLog.performed_by == User.id
    )

    if start_date:
        query = query.where(ActivityLog.created_at >= start_date)
    if end_date:
        query = query.where(ActivityLog.created_at <= end_date + timedelta(days=1))
    if user_id:
        query = query.where(ActivityLog.performed_by == user_id)
    if module:
        query = query.where(ActivityLog.entity == module)
    if action:
        query = query.where(ActivityLog.action == action)

    query = query.order_by(ActivityLog.created_at.desc()).limit(
        1000
    )  # Limit PDF to 1000 rows for performance
    result = await db.execute(query)
    logs = result.all()

    filter_bits = [f"Generated: {date.today()}"]
    if start_date or end_date:
        filter_bits.append(f"Period: {start_date or 'Start'} to {end_date or 'End'}")
    if module:
        filter_bits.append(f"Module: {module}")
    if action:
        filter_bits.append(f"Action: {action}")

    b = PdfReportBuilder("SYSTEM AUDIT SUMMARY", landscape_mode=True)
    b.add_info_table(
        [
            ("Generated", str(date.today()), "Total Logs", f"{len(logs)} (Max 1000)"),
        ]
    )
    b.add_summary_box("FILTERS APPLIED", [" | ".join(filter_bits)])

    headers = ["Date/Time", "User", "Module", "Action", "Details"]
    rows = []
    for log, user in logs:
        details_str = (
            str(log.details)[:50] + "..."
            if log.details and len(str(log.details)) > 50
            else (str(log.details) if log.details else "N/A")
        )
        user_name = user.full_name if user else "System"
        rows.append(
            [
                log.created_at.strftime("%Y-%m-%d %H:%M"),
                user_name,
                log.entity or "N/A",
                log.action or "N/A",
                details_str,
            ]
        )
    b.add_section_table("AUDIT LOG DETAILS", headers, rows, [100, 100, 100, 100, 300])

    stream = b.build()

    return StreamingResponse(
        stream,
        media_type="application/pdf",
        headers={
            "Content-Disposition": "attachment; filename=audit_summary_report.pdf"
        },
    )


# ===================== ASSET REPORTS =====================


@router.get("/assets/excel")
async def export_assets_excel(
    project_id: Optional[int] = Query(
        None, description="Filter by allocated project ID"
    ),
    start_date: Optional[date] = Query(None, description="Purchase start date"),
    end_date: Optional[date] = Query(None, description="Purchase end date"),
    min_value: Optional[float] = Query(None, description="Minimum current value"),
    max_value: Optional[float] = Query(None, description="Maximum current value"),
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    query = select(FixedAsset, m.Project).outerjoin(
        m.Project, FixedAsset.project_id == m.Project.id
    )

    if project_id:
        query = query.where(FixedAsset.project_id == project_id)
    if start_date:
        query = query.where(FixedAsset.purchase_date >= start_date)
    if end_date:
        query = query.where(FixedAsset.purchase_date <= end_date)
    if min_value is not None:
        query = query.where(FixedAsset.current_value >= min_value)
    if max_value is not None:
        query = query.where(FixedAsset.current_value <= max_value)

    result = await db.execute(query)
    assets = result.all()

    headers = [
        "Asset ID",
        "Asset Name",
        "Allocated Project",
        "Purchase Date",
        "Purchase Value",
        "Depreciation Rate (%)",
        "Accumulated Depreciation",
        "Current Net Book Value",
    ]

    rows = []
    total_purchase = 0.0
    total_current = 0.0
    for asset, project in assets:
        proj_name = project.project_name if project else "Unallocated"
        purch_val = float(asset.purchase_value or 0)
        curr_val = float(asset.current_value or 0)
        depr_acc = purch_val - curr_val
        total_purchase += purch_val
        total_current += curr_val

        rows.append(
            [
                asset.id,
                asset.name,
                proj_name,
                str(asset.purchase_date) if asset.purchase_date else "N/A",
                purch_val,
                float(asset.depreciation_rate or 0),
                depr_acc,
                curr_val,
            ]
        )

    eb = ExcelReportBuilder("Fixed Asset Register")
    eb.add_summary_row("Total Assets", len(rows))
    eb.add_summary_row(
        "Total Original Value", round(total_purchase, 2), is_currency=True
    )
    eb.add_summary_row(
        "Total Current Net Book Value", round(total_current, 2), is_currency=True
    )
    eb.build_summary_sheet()
    eb.add_data_sheet("Fixed Asset Register", headers, rows, currency_cols=[5, 7, 8])

    stream = await run_in_threadpool(eb.build)

    return StreamingResponse(
        stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": "attachment; filename=fixed_asset_register.xlsx"
        },
    )


@router.get("/assets/pdf")
async def export_assets_pdf(
    project_id: Optional[int] = Query(
        None, description="Filter by allocated project ID"
    ),
    start_date: Optional[date] = Query(None, description="Purchase start date"),
    end_date: Optional[date] = Query(None, description="Purchase end date"),
    min_value: Optional[float] = Query(None, description="Minimum current value"),
    max_value: Optional[float] = Query(None, description="Maximum current value"),
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    query = select(FixedAsset, m.Project).outerjoin(
        m.Project, FixedAsset.project_id == m.Project.id
    )

    if project_id:
        query = query.where(FixedAsset.project_id == project_id)
    if start_date:
        query = query.where(FixedAsset.purchase_date >= start_date)
    if end_date:
        query = query.where(FixedAsset.purchase_date <= end_date)
    if min_value is not None:
        query = query.where(FixedAsset.current_value >= min_value)
    if max_value is not None:
        query = query.where(FixedAsset.current_value <= max_value)

    result = await db.execute(query)
    assets = result.all()

    total_assets = len(assets)
    total_purchase = sum(float(a.FixedAsset.purchase_value or 0) for a in assets)
    total_current = sum(float(a.FixedAsset.current_value or 0) for a in assets)
    total_depr = total_purchase - total_current

    b = PdfReportBuilder("Fixed Asset & Depreciation Report", landscape_mode=True)
    filters_applied = (
        "Yes"
        if (project_id or start_date or end_date or min_value or max_value)
        else "No"
    )
    b.add_info_table(
        [("Generated", str(date.today()), "Filters Applied", filters_applied)]
    )
    b.add_summary_box(
        "SUMMARY",
        [
            f"<b>Total Assets:</b> {total_assets}",
            f"Total Original Value: Rs. {total_purchase:,.2f}",
            f"Total Accumulated Depreciation: Rs. {total_depr:,.2f}",
            f"Total Current Net Book Value: Rs. {total_current:,.2f}",
        ],
    )

    headers = [
        "ID",
        "Name",
        "Project",
        "Purchase Date",
        "Orig Value",
        "Depr",
        "Net Book Value",
    ]
    rows = []
    for asset, project in assets:
        proj_name = (
            project.project_name[:20] + "..."
            if project and len(project.project_name) > 20
            else (project.project_name if project else "Unallocated")
        )
        purch_val = float(asset.purchase_value or 0)
        curr_val = float(asset.current_value or 0)
        depr_acc = purch_val - curr_val

        rows.append(
            [
                str(asset.id),
                asset.name[:25] + "..." if len(asset.name) > 25 else asset.name,
                proj_name,
                str(asset.purchase_date) if asset.purchase_date else "N/A",
                f"Rs. {purch_val:,.2f}",
                f"Rs. {depr_acc:,.2f}",
                f"Rs. {curr_val:,.2f}",
            ]
        )

    b.add_section_table("ASSET DETAILS", headers, rows)

    stream = b.build()

    return StreamingResponse(
        stream,
        media_type="application/pdf",
        headers={
            "Content-Disposition": "attachment; filename=fixed_asset_depreciation_report.pdf"
        },
    )


# ===================== ISSUE REPORTS =====================


def _resolve_issue_enum_filter(raw_value: Optional[str], enum_cls):
    """Normalize issue status/priority query filters across enum names and values."""
    if raw_value is None:
        return None
    cleaned = raw_value.strip()
    if not cleaned:
        return None
    upper = cleaned.upper()
    if enum_cls is IssueStatus and upper == "RESOLVED":
        return IssueStatus.CLOSED
    for member in enum_cls:
        if member.name.upper() == upper or str(member.value).upper() == upper:
            return member
    allowed = [str(m.value) for m in enum_cls]
    raise HTTPException(
        status_code=400,
        detail=f"Invalid filter value '{raw_value}'. Allowed values: {', '.join(allowed)}.",
    )


def _compute_issue_summary_counts(issues) -> tuple[int, int, int]:
    """Compute (open_count, resolved_count, high_priority_count) case-insensitively."""
    open_count = 0
    resolved_count = 0
    high_priority_count = 0
    for row in issues:
        issue = row.Issue if hasattr(row, "Issue") else row[0]
        status_val = str(getattr(issue.status, "value", issue.status) or "").upper()
        if status_val in ("OPEN", "IN_PROGRESS"):
            open_count += 1
        elif status_val in ("RESOLVED", "CLOSED"):
            resolved_count += 1

        priority_val = str(getattr(issue.priority, "value", issue.priority) or "").upper()
        if priority_val in ("HIGH", "CRITICAL"):
            high_priority_count += 1
    return open_count, resolved_count, high_priority_count


async def _fetch_filtered_issues(
    db: AsyncSession,
    *,
    current_user: User,
    project_id: Optional[int],
    status: Optional[str],
    priority: Optional[str],
    start_date: Optional[date],
    end_date: Optional[date],
    limit: Optional[int] = None,
):
    """Fetch company-scoped issues with normalized status/priority filters."""
    if project_id:
        await assert_project_access(db, project_id=project_id, current_user=current_user)

    query = (
        select(m.Issue, m.Project, User)
        .join(m.Project, m.Issue.project_id == m.Project.id)
        .outerjoin(User, m.Issue.assigned_to == User.id)
    )

    if current_user.company_id is not None and not getattr(current_user, "is_super_admin", False):
        query = query.where(m.Project.company_id == current_user.company_id)

    if project_id:
        query = query.where(m.Issue.project_id == project_id)
    if status:
        status_filter = _resolve_issue_enum_filter(status, IssueStatus)
        if status_filter is not None:
            query = query.where(m.Issue.status == status_filter)
    if priority:
        priority_filter = _resolve_issue_enum_filter(priority, IssuePriority)
        if priority_filter is not None:
            query = query.where(m.Issue.priority == priority_filter)
    if start_date:
        query = query.where(m.Issue.reported_date >= start_date)
    if end_date:
        query = query.where(m.Issue.reported_date <= end_date)

    query = query.order_by(m.Issue.reported_date.desc())
    if limit is not None:
        query = query.limit(limit)
    return (await db.execute(query)).all()


@router.get("/issues/excel")
async def export_issues_excel(
    project_id: Optional[int] = Query(None, description="Filter by project ID"),
    status: Optional[str] = Query(
        None, description="Filter by status (e.g., OPEN, RESOLVED)"
    ),
    priority: Optional[str] = Query(
        None, description="Filter by priority (e.g., HIGH, LOW)"
    ),
    start_date: Optional[date] = Query(None, description="Reported start date"),
    end_date: Optional[date] = Query(None, description="Reported end date"),
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    issues = await _fetch_filtered_issues(
        db,
        current_user=current_user,
        project_id=project_id,
        status=status,
        priority=priority,
        start_date=start_date,
        end_date=end_date,
    )

    headers = [
        "Issue ID",
        "Project Name",
        "Title",
        "Category",
        "Reported Date",
        "Priority",
        "Status",
        "Assigned To",
        "Description",
        "Resolution Notes",
    ]
    rows = []
    for issue, project, user in issues:
        assigned_name = user.full_name if user else "Unassigned"
        rows.append(
            [
                issue.business_id or str(issue.id),
                project.project_name,
                issue.title,
                str(
                    issue.category.value
                    if hasattr(issue.category, "value")
                    else issue.category
                ),
                str(issue.reported_date) if issue.reported_date else "N/A",
                str(
                    issue.priority.value
                    if hasattr(issue.priority, "value")
                    else issue.priority
                ),
                str(
                    issue.status.value
                    if hasattr(issue.status, "value")
                    else issue.status
                ),
                assigned_name,
                issue.description or "",
                issue.resolution or "",
            ]
        )

    open_count, resolved_count, high_priority_count = _compute_issue_summary_counts(issues)

    eb = ExcelReportBuilder("Site Issue Log")
    eb.add_summary_row("Total Issues", len(rows))
    eb.add_summary_row("Open Issues", open_count)
    eb.add_summary_row("Resolved Issues", resolved_count)
    eb.add_summary_row("High Priority Issues", high_priority_count)
    eb.build_summary_sheet()
    eb.add_data_sheet("Site Issue Log", headers, rows)

    stream = await run_in_threadpool(eb.build)

    return StreamingResponse(
        stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=site_issue_log.xlsx"},
    )


@router.get("/issues/pdf")
async def export_issues_pdf(
    project_id: Optional[int] = Query(None, description="Filter by project ID"),
    status: Optional[str] = Query(
        None, description="Filter by status (e.g., OPEN, RESOLVED)"
    ),
    priority: Optional[str] = Query(
        None, description="Filter by priority (e.g., HIGH, LOW)"
    ),
    start_date: Optional[date] = Query(None, description="Reported start date"),
    end_date: Optional[date] = Query(None, description="Reported end date"),
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    issues = await _fetch_filtered_issues(
        db,
        current_user=current_user,
        project_id=project_id,
        status=status,
        priority=priority,
        start_date=start_date,
        end_date=end_date,
        limit=1000,
    )

    total_issues = len(issues)
    open_count, resolved_count, critical_count = _compute_issue_summary_counts(issues)

    b = PdfReportBuilder("Executive Site Issue Report", landscape_mode=True)
    filters_applied = (
        "Yes" if (project_id or status or priority or start_date or end_date) else "No"
    )
    b.add_info_table(
        [("Generated", str(date.today()), "Filters Applied", filters_applied)]
    )
    b.add_summary_box(
        "SUMMARY",
        [
            f"<b>Total Issues:</b> {total_issues}",
            f"<b>Open Issues:</b> {open_count}",
            f"<b>Resolved Issues:</b> {resolved_count}",
            f"<b>High Priority:</b> {critical_count}",
        ],
    )

    headers = ["ID", "Date", "Project", "Title", "Priority", "Status", "Assigned To"]
    rows = []
    for issue, project, user in issues:
        proj_name = (
            project.project_name[:15] + "..."
            if len(project.project_name) > 15
            else project.project_name
        )
        title = issue.title[:25] + "..." if len(issue.title) > 25 else issue.title
        assigned_name = (
            user.full_name[:15] + "..."
            if user and len(user.full_name) > 15
            else (user.full_name if user else "Unassigned")
        )

        rows.append(
            [
                issue.business_id or str(issue.id),
                str(issue.reported_date) if issue.reported_date else "N/A",
                proj_name,
                title,
                str(getattr(issue.priority, "value", issue.priority)),
                str(getattr(issue.status, "value", issue.status)),
                assigned_name,
            ]
        )

    b.add_section_table("ISSUE DETAILS", headers, rows)

    stream = await run_in_threadpool(b.build)

    return StreamingResponse(
        stream,
        media_type="application/pdf",
        headers={
            "Content-Disposition": "attachment; filename=executive_issue_report.pdf"
        },
    )


# ===================== FINANCIAL REPORTS =====================


@router.get("/finance/excel")
async def export_finance_excel(
    project_id: Optional[int] = Query(None, description="Filter by project ID"),
    start_date: Optional[date] = Query(
        None, description="Start date for financial period"
    ),
    end_date: Optional[date] = Query(None, description="End date for financial period"),
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    # 1. Fetch Projects
    proj_query = select(m.Project)
    if project_id:
        proj_query = proj_query.where(m.Project.id == project_id)
    projects = (await db.execute(proj_query)).scalars().all()
    project_map = {p.id: p.project_name for p in projects}

    # 2. Fetch Expenses (grouped by project and category)
    exp_query = select(
        Expense.project_id, Expense.category, func.sum(Expense.amount)
    ).group_by(Expense.project_id, Expense.category)
    if project_id:
        exp_query = exp_query.where(Expense.project_id == project_id)
    if start_date:
        exp_query = exp_query.where(Expense.expense_date >= start_date)
    if end_date:
        exp_query = exp_query.where(Expense.expense_date <= end_date)

    exp_result = await db.execute(exp_query)

    project_expenses = defaultdict(lambda: defaultdict(float))
    all_categories = set()
    for pid, cat, amount in exp_result.all():
        if pid in project_map:
            project_expenses[pid][cat] += float(amount or 0)
            all_categories.add(cat)

    # 3. Fetch Invoices (grouped by project and status)
    inv_query = select(
        Invoice.project_id, Invoice.status, func.sum(Invoice.total_amount)
    ).group_by(Invoice.project_id, Invoice.status)
    if project_id:
        inv_query = inv_query.where(Invoice.project_id == project_id)
    if start_date:
        inv_query = inv_query.where(Invoice.created_at >= start_date)
    if end_date:
        # Cast created_at to Date for accurate comparison, or just add days
        inv_query = inv_query.where(Invoice.created_at <= end_date + timedelta(days=1))

    inv_result = await db.execute(inv_query)

    project_invoices = defaultdict(lambda: defaultdict(float))
    for pid, status, amount in inv_result.all():
        if pid in project_map:
            status_str = status.value if hasattr(status, "value") else str(status)
            project_invoices[pid][status_str] += float(amount or 0)

    # 4. Generate Excel
    sorted_categories = sorted(list(all_categories))

    headers = [
        "Project ID",
        "Project Name",
        "Total Invoiced",
        "Amount Paid",
        "Amount Pending",
        "Total Expenses",
    ]
    for cat in sorted_categories:
        headers.append(f"Exp: {cat}")
    headers.append("Net Profit / Loss")
    headers.append("Profit Margin (%)")

    rows = []
    grand_invoice = 0.0
    grand_expense = 0.0
    for pid, p_name in project_map.items():
        inv_totals = project_invoices[pid]
        total_inv = sum(inv_totals.values())
        paid_inv = inv_totals.get("PAID", 0.0) + inv_totals.get(
            "PARTIAL", 0.0
        )  # simplify
        pending_inv = inv_totals.get("PENDING", 0.0)

        exp_totals = project_expenses[pid]
        total_exp = sum(exp_totals.values())

        net_profit = total_inv - total_exp
        margin = (net_profit / total_inv * 100) if total_inv > 0 else 0.0

        grand_invoice += total_inv
        grand_expense += total_exp

        row = [pid, p_name, total_inv, paid_inv, pending_inv, total_exp]
        for cat in sorted_categories:
            row.append(exp_totals.get(cat, 0.0))
        row.append(net_profit)
        row.append(round(margin, 2))

        rows.append(row)

    eb = ExcelReportBuilder("Financial Ledger")
    eb.add_summary_row("Total Invoiced", round(grand_invoice, 2), is_currency=True)
    eb.add_summary_row("Total Expenses", round(grand_expense, 2), is_currency=True)
    eb.add_summary_row(
        "Net Profit / Loss", round(grand_invoice - grand_expense, 2), is_currency=True
    )
    eb.build_summary_sheet()
    eb.add_data_sheet("Financial Ledger", headers, rows)

    stream = await run_in_threadpool(eb.build)

    return StreamingResponse(
        stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": "attachment; filename=financial_ledger_report.xlsx"
        },
    )


@router.get("/finance/pdf")
async def export_finance_pdf(
    project_id: Optional[int] = Query(None, description="Filter by project ID"),
    start_date: Optional[date] = Query(
        None, description="Start date for financial period"
    ),
    end_date: Optional[date] = Query(None, description="End date for financial period"),
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    proj_query = select(m.Project)
    if project_id:
        proj_query = proj_query.where(m.Project.id == project_id)
    projects = (await db.execute(proj_query)).scalars().all()
    project_map = {p.id: p.project_name for p in projects}

    exp_query = select(Expense.project_id, func.sum(Expense.amount)).group_by(
        Expense.project_id
    )
    if project_id:
        exp_query = exp_query.where(Expense.project_id == project_id)
    if start_date:
        exp_query = exp_query.where(Expense.expense_date >= start_date)
    if end_date:
        exp_query = exp_query.where(Expense.expense_date <= end_date)

    exp_result = await db.execute(exp_query)
    project_expenses = {pid: float(amt or 0) for pid, amt in exp_result.all()}

    inv_query = select(
        Invoice.project_id, Invoice.status, func.sum(Invoice.total_amount)
    ).group_by(Invoice.project_id, Invoice.status)
    if project_id:
        inv_query = inv_query.where(Invoice.project_id == project_id)
    if start_date:
        inv_query = inv_query.where(Invoice.created_at >= start_date)
    if end_date:
        inv_query = inv_query.where(Invoice.created_at <= end_date + timedelta(days=1))

    inv_result = await db.execute(inv_query)
    project_invoices = defaultdict(lambda: defaultdict(float))
    for pid, status, amount in inv_result.all():
        status_str = status.value if hasattr(status, "value") else str(status)
        project_invoices[pid][status_str] += float(amount or 0)

    global_exp = sum(project_expenses.values())
    global_inv = sum(sum(inv.values()) for inv in project_invoices.values())
    global_profit = global_inv - global_exp
    global_margin = (global_profit / global_inv * 100) if global_inv > 0 else 0.0

    b = PdfReportBuilder("Executive Financial Summary", landscape_mode=True)
    filters_applied = "Yes" if (project_id or start_date or end_date) else "No"
    b.add_info_table(
        [("Generated", str(date.today()), "Filters Applied", filters_applied)]
    )
    b.add_summary_box(
        "SUMMARY",
        [
            f"<b>Total Company Expenses:</b> Rs. {global_exp:,.2f}",
            f"Total Company Invoiced: Rs. {global_inv:,.2f}",
            f"Total Net Profit: Rs. {global_profit:,.2f}",
            f"Overall Profit Margin: {global_margin:,.2f}%",
        ],
    )

    headers = [
        "Project",
        "Total Expenses",
        "Total Invoiced",
        "Pending",
        "Net Profit",
        "Margin",
    ]
    rows = []
    for pid, p_name in project_map.items():
        total_exp = project_expenses.get(pid, 0.0)
        inv_totals = project_invoices[pid]
        total_inv = sum(inv_totals.values())
        pending_inv = inv_totals.get("PENDING", 0.0)

        net_profit = total_inv - total_exp
        margin = (net_profit / total_inv * 100) if total_inv > 0 else 0.0

        p_name_short = p_name[:25] + "..." if len(p_name) > 25 else p_name

        rows.append(
            [
                p_name_short,
                f"Rs. {total_exp:,.2f}",
                f"Rs. {total_inv:,.2f}",
                f"Rs. {pending_inv:,.2f}",
                f"Rs. {net_profit:,.2f}",
                f"{margin:,.2f}%",
            ]
        )

    b.add_section_table("PROJECT FINANCIALS", headers, rows)

    stream = b.build()

    return StreamingResponse(
        stream,
        media_type="application/pdf",
        headers={
            "Content-Disposition": "attachment; filename=executive_financial_summary.pdf"
        },
    )


# ===================== PROFIT & LOSS REPORTS =====================


@router.get("/profit-loss/excel")
async def export_profit_loss_excel(
    project_id: Optional[int] = Query(None, description="Filter by project ID"),
    year: Optional[int] = Query(None, description="Financial Year"),
    quarter: Optional[int] = Query(None, description="Quarter (1-4)"),
    start_date: Optional[date] = Query(None, description="Start date"),
    end_date: Optional[date] = Query(None, description="End date"),
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    # Base queries
    inv_query = select(Invoice)
    exp_query = select(Expense)

    if project_id:
        inv_query = inv_query.where(Invoice.project_id == project_id)
        exp_query = exp_query.where(Expense.project_id == project_id)

    if year:
        inv_query = inv_query.where(extract("year", Invoice.created_at) == year)
        exp_query = exp_query.where(extract("year", Expense.expense_date) == year)
        if quarter:
            q_months = {1: (1, 3), 2: (4, 6), 3: (7, 9), 4: (10, 12)}
            sm, em = q_months[quarter]
            inv_query = inv_query.where(
                extract("month", Invoice.created_at).between(sm, em)
            )
            exp_query = exp_query.where(
                extract("month", Expense.expense_date).between(sm, em)
            )

    if start_date:
        inv_query = inv_query.where(Invoice.created_at >= start_date)
        exp_query = exp_query.where(Expense.expense_date >= start_date)
    if end_date:
        inv_query = inv_query.where(Invoice.created_at <= end_date + timedelta(days=1))
        exp_query = exp_query.where(Expense.expense_date <= end_date)

    invoices = (await db.execute(inv_query)).scalars().all()
    expenses = (await db.execute(exp_query)).scalars().all()

    # Group by YYYY-MM
    monthly_data = defaultdict(
        lambda: {
            "revenue": 0.0,
            "cogs_labour": 0.0,
            "cogs_material": 0.0,
            "overhead": defaultdict(float),
        }
    )
    all_months = set()

    for inv in invoices:
        month_key = inv.created_at.strftime("%Y-%m")
        all_months.add(month_key)
        amt = float(inv.total_amount or 0)

        # 'owner' invoices are revenue. others are COGS
        if inv.type == "owner":
            monthly_data[month_key]["revenue"] += amt
        elif inv.type == "labour":
            monthly_data[month_key]["cogs_labour"] += amt
        elif inv.type == "material":
            monthly_data[month_key]["cogs_material"] += amt

    for exp in expenses:
        month_key = exp.expense_date.strftime("%Y-%m")
        all_months.add(month_key)
        amt = float(exp.amount or 0)
        monthly_data[month_key]["overhead"][exp.category] += amt

    sorted_months = sorted(list(all_months))
    all_overhead_cats = set()
    for data in monthly_data.values():
        all_overhead_cats.update(data["overhead"].keys())
    sorted_overhead_cats = sorted(list(all_overhead_cats))

    headers = ["Category", "Total"] + sorted_months
    rows = []

    def append_row(name, data_dict, overhead_cat=None):
        total = 0.0
        month_vals = []
        for mth in sorted_months:
            if overhead_cat:
                val = data_dict[mth]["overhead"].get(overhead_cat, 0.0)
            elif name == "Revenue":
                val = data_dict[mth]["revenue"]
            elif name == "Labour Costs":
                val = data_dict[mth]["cogs_labour"]
            elif name == "Material Costs":
                val = data_dict[mth]["cogs_material"]
            else:
                val = 0.0
            total += val
            month_vals.append(val)
        rows.append([name, total] + month_vals)
        return total, month_vals

    def blank_row():
        rows.append([""] * len(headers))

    def divider_row(label):
        rows.append([label] + [""] * (len(headers) - 1))

    divider_row("--- REVENUE ---")
    total_rev, rev_months = append_row("Revenue", monthly_data)

    blank_row()
    divider_row("--- COST OF GOODS SOLD (COGS) ---")
    t_labour, m_labour = append_row("Labour Costs", monthly_data)
    t_material, m_material = append_row("Material Costs", monthly_data)

    total_cogs = t_labour + t_material
    cogs_months = [l + mt for l, mt in zip(m_labour, m_material)]

    gross_profit = total_rev - total_cogs
    gp_months = [r - c for r, c in zip(rev_months, cogs_months)]
    rows.append(["Gross Profit", gross_profit] + gp_months)

    blank_row()
    divider_row("--- OPERATING EXPENSES (OVERHEAD) ---")
    total_op_ex = 0.0
    op_ex_months = [0.0] * len(sorted_months)
    for cat in sorted_overhead_cats:
        t_cat, m_cat = append_row(cat, monthly_data, overhead_cat=cat)
        total_op_ex += t_cat
        op_ex_months = [o + c for o, c in zip(op_ex_months, m_cat)]

    rows.append(["Total Operating Expenses", total_op_ex] + op_ex_months)

    blank_row()
    divider_row("--- NET INCOME ---")
    net_income = gross_profit - total_op_ex
    ni_months = [g - o for g, o in zip(gp_months, op_ex_months)]
    rows.append(["Net Income", net_income] + ni_months)

    eb = ExcelReportBuilder("Profit and Loss")
    eb.add_summary_row("Total Revenue", round(total_rev, 2), is_currency=True)
    eb.add_summary_row("Total COGS", round(total_cogs, 2), is_currency=True)
    eb.add_summary_row("Gross Profit", round(gross_profit, 2), is_currency=True)
    eb.add_summary_row(
        "Total Operating Expenses", round(total_op_ex, 2), is_currency=True
    )
    eb.add_summary_row("Net Income", round(net_income, 2), is_currency=True)
    eb.build_summary_sheet()
    eb.add_data_sheet("Profit and Loss", headers, rows)

    stream = await run_in_threadpool(eb.build)

    return StreamingResponse(
        stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=profit_and_loss.xlsx"},
    )


@router.get("/profit-loss/pdf")
async def export_profit_loss_pdf(
    project_id: Optional[int] = Query(None, description="Filter by project ID"),
    year: Optional[int] = Query(None, description="Financial Year"),
    quarter: Optional[int] = Query(None, description="Quarter (1-4)"),
    start_date: Optional[date] = Query(None, description="Start date"),
    end_date: Optional[date] = Query(None, description="End date"),
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    project_name = "All Projects"
    if project_id:
        await assert_project_access(db, project_id=project_id, current_user=current_user)
        project = await db.get(m.Project, project_id)
        if not project or (current_user.company_id is not None and project.company_id != current_user.company_id):
            raise NotFoundError("Project not found")
        project_name = project.project_name

    inv_query = select(Invoice)
    exp_query = select(Expense)

    if project_id:
        inv_query = inv_query.where(Invoice.project_id == project_id)
        exp_query = exp_query.where(Expense.project_id == project_id)

    if year:
        inv_query = inv_query.where(extract("year", Invoice.created_at) == year)
        exp_query = exp_query.where(extract("year", Expense.expense_date) == year)
        if quarter:
            q_months = {1: (1, 3), 2: (4, 6), 3: (7, 9), 4: (10, 12)}
            sm, em = q_months[quarter]
            inv_query = inv_query.where(
                extract("month", Invoice.created_at).between(sm, em)
            )
            exp_query = exp_query.where(
                extract("month", Expense.expense_date).between(sm, em)
            )

    if start_date:
        inv_query = inv_query.where(Invoice.created_at >= start_date)
        exp_query = exp_query.where(Expense.expense_date >= start_date)
    if end_date:
        inv_query = inv_query.where(Invoice.created_at <= end_date + timedelta(days=1))
        exp_query = exp_query.where(Expense.expense_date <= end_date)

    invoices = (await db.execute(inv_query)).scalars().all()
    expenses = (await db.execute(exp_query)).scalars().all()

    revenue = 0.0
    cogs_labour = 0.0
    cogs_material = 0.0
    overhead = defaultdict(float)

    for inv in invoices:
        amt = float(inv.total_amount or 0)
        if inv.type == "owner":
            revenue += amt
        elif inv.type == "labour":
            cogs_labour += amt
        elif inv.type == "material":
            cogs_material += amt

    total_overhead = 0.0
    for exp in expenses:
        amt = float(exp.amount or 0)
        overhead[exp.category] += amt
        total_overhead += amt

    cogs = cogs_labour + cogs_material
    gross_profit = revenue - cogs
    net_income = gross_profit - total_overhead
    margin = (net_income / revenue * 100) if revenue > 0 else 0.0

    b = PdfReportBuilder("Profit & Loss Statement")
    info_bits = [
        (
            "Generated",
            str(date.today()),
            "Project",
            project_name,
        )
    ]
    b.add_info_table(info_bits)

    filter_bits = []
    if year:
        filter_bits.append(f"Year: {year}")
    if quarter:
        filter_bits.append(f"Quarter: {quarter}")
    if filter_bits:
        b.add_summary_box("FILTERS APPLIED", [" | ".join(filter_bits)])

    headers = ["Particulars", "Amount (Rs.)"]
    rows = [
        ["Revenue", f"Rs. {revenue:,.2f}"],
        ["Labour Costs", f"Rs. {cogs_labour:,.2f}"],
        ["Material Costs", f"Rs. {cogs_material:,.2f}"],
        ["Total COGS", f"Rs. {cogs:,.2f}"],
        ["Gross Profit", f"Rs. {gross_profit:,.2f}"],
    ]
    for cat, amt in overhead.items():
        rows.append([cat, f"Rs. {amt:,.2f}"])
    rows.append(["Total Operating Expenses", f"Rs. {total_overhead:,.2f}"])
    rows.append(["Net Income", f"Rs. {net_income:,.2f}"])
    rows.append(["Net Profit Margin", f"{margin:,.2f}%"])

    b.add_section_table("PROFIT & LOSS STATEMENT", headers, rows, col_widths=[300, 150])

    stream = b.build()

    return StreamingResponse(
        stream,
        media_type="application/pdf",
        headers={
            "Content-Disposition": "attachment; filename=profit_and_loss_statement.pdf"
        },
    )


# ===================== DAILY REPORT =====================


def _escape_pdf_text(val, max_len: int = 800) -> str:
    from xml.sax.saxutils import escape

    if val is None or val == "":
        return "-"
    s = str(val)
    if max_len and len(s) > max_len:
        s = s[: max_len - 3] + "..."
    return escape(s)


def _plain_pdf_text(val, max_len: int = 200) -> str:
    if val is None or val == "":
        return "-"
    s = str(val)
    if max_len and len(s) > max_len:
        s = s[: max_len - 3] + "..."
    return s


def _serialize_report_dsr(dsr_obj) -> Optional[dict]:
    if dsr_obj is None:
        return None
    from app.services.dpr_service import serialize_dsr_out

    return serialize_dsr_out(dsr_obj).model_dump()


@router.get("/daily")
async def daily_report(
    project_id: int,
    report_date: date,
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    from app.services.dpr_service import build_full_dpr_payload

    await assert_project_access(db, project_id=project_id, current_user=current_user)
    payload = await build_full_dpr_payload(db, project_id=project_id, report_date=report_date)
    if not payload:
        raise NotFoundError("Project not found")

    payload["dsr"] = _serialize_report_dsr(payload.get("dsr"))
    return payload


# ===================== DAILY REPORT PDF =====================


def _build_daily_pdf_document(payload: dict, report_date: date):
    e = _escape_pdf_text
    p = _plain_pdf_text
    comp = payload.get("company") or {}
    info = payload.get("project_info") or {}
    wp = payload.get("work_progress") or {}
    mat = payload.get("material_consumption") or {}
    lab = payload.get("labour_attendance") or {}
    mach = payload.get("machinery_equipment") or {}
    exp = payload.get("daily_expenses") or {}
    iss = payload.get("site_issues") or {}
    chk = payload.get("safety_checklist") or {}
    tmr = payload.get("tomorrow_planning") or {}
    appv = payload.get("approval_verification") or {}
    fin_sum = payload.get("final_summary") or {}

    logo_path = None
    raw_logo = comp.get("company_logo")
    if isinstance(raw_logo, str) and raw_logo.strip():
        candidate = raw_logo.lstrip("/")
        if os.path.exists(candidate):
            logo_path = candidate

    b = PdfReportBuilder(
        "DAILY PROGRESS REPORT (DPR)",
        subtitle=f"Report Date: {report_date} | Project: {e(info.get('project_name'))}",
        company_name=comp.get("company_name"),
        logo_path=logo_path,
    )
    w = b.usable_width

    # 1. Project Basic Information (add_info_table renders plain str cells, not XML Paragraphs)
    b.add_info_table(
        [
            ("Project Name", p(info.get("project_name")), "Project ID", p(info.get("project_id"))),
            ("Client Name", p(info.get("client_name")), "Contractor Name", p(info.get("contractor_name"))),
            ("Site Location", p(info.get("site_location")), "DPR Number", p(info.get("dpr_number"))),
            ("Report Date", p(info.get("report_date")), "Weather", p(info.get("weather"))),
            ("Site Engineer", p(info.get("site_engineer")), "Project Manager", p(info.get("project_manager"))),
            ("Working Hours", p(info.get("working_hours")), "Shift", p(info.get("shift"))),
        ],
        heading="Project Basic Information",
    )

    # 2. Daily Work Progress Report
    wp_rows = [
        [
            i["sr_no"],
            e(i["work_description"]),
            e(i["location"]),
            f"{i['planned_qty']:g}",
            f"{i['completed_qty']:g}",
            e(i["unit"]),
            f"{i['progress_percentage']:.2f}%",
        ]
        for i in wp.get("items", [])
    ]
    b.add_section_table(
        "Daily Work Progress Report",
        ["Sr.", "Work Description", "Location", "Planned Qty", "Completed Qty", "Unit", "Progress"],
        wp_rows,
        col_widths=[w * 0.06, w * 0.28, w * 0.16, w * 0.13, w * 0.14, w * 0.10, w * 0.13],
        empty_text=f"No structured work activities logged. Summary note: {e(info.get('work_done_note'))}",
    )

    # 3. Material Consumption Report
    mat_rows = [
        [
            e(m_item["material"]),
            f"{m_item['opening_stock']:g}",
            f"{m_item['received']:g}",
            f"{m_item['used']:g}",
            f"{m_item['closing_stock']:g}",
            e(m_item["unit"]),
        ]
        for m_item in mat.get("items", [])
    ]
    b.add_section_table(
        "Material Consumption Report",
        ["Material", "Opening Stock", "Received", "Used", "Closing Stock", "Unit"],
        mat_rows,
        col_widths=[w * 0.26, w * 0.16, w * 0.14, w * 0.14, w * 0.17, w * 0.13],
        empty_text="No material stock records available.",
    )

    # 4. Labour Attendance Report
    lab_sum = lab.get("summary") or {}
    lab_rows = [
        [
            e(l_item["labour_category"]),
            l_item["required"],
            l_item["present"],
            l_item["absent"],
            f"{l_item['attendance_percentage']:.2f}%",
        ]
        for l_item in lab.get("items", [])
    ]
    lab_total = (
        [
            "Total",
            lab_sum.get("total_required", 0),
            lab_sum.get("total_present", 0),
            lab_sum.get("total_absent", 0),
            f"{lab_sum.get('attendance_percentage', 0.0):.2f}%",
        ]
        if lab_rows
        else None
    )
    b.add_section_table(
        "Labour Attendance Report",
        ["Labour Category", "Required", "Present", "Absent", "Attendance"],
        lab_rows,
        col_widths=[w * 0.30, w * 0.17, w * 0.17, w * 0.17, w * 0.19],
        empty_text=f"No category-wise attendance recorded. Total Labour: {lab_sum.get('total_present', 0)}",
        total_row=lab_total,
    )

    # 5. Machinery & Equipment Report
    mach_sum = mach.get("summary") or {}
    mach_rows = [
        [
            e(eq_item["equipment"]),
            eq_item["available"],
            eq_item["working"],
            eq_item["breakdown"],
            f"{eq_item['hours']:g}",
        ]
        for eq_item in mach.get("items", [])
    ]
    mach_total = (
        [
            "Total",
            mach_sum.get("total_equipment", 0),
            mach_sum.get("working_equipment", 0),
            mach_sum.get("breakdown_equipment", 0),
            f"{mach_sum.get('total_hours', 0.0):g}",
        ]
        if mach_rows
        else None
    )
    b.add_section_table(
        "Machinery & Equipment Report",
        ["Equipment", "Available", "Working", "Breakdown", "Hours"],
        mach_rows,
        col_widths=[w * 0.30, w * 0.17, w * 0.17, w * 0.18, w * 0.18],
        empty_text="No machinery or equipment assigned to this project.",
        total_row=mach_total,
    )

    # 6. Daily Expense Report
    exp_rows = [
        [
            e(ex["expense_category"]),
            e(ex["description"]),
            f"Rs. {ex['amount']:,.2f}",
        ]
        for ex in exp.get("items", [])
    ]
    b.add_section_table(
        "Daily Expense Report",
        ["Expense Category", "Description", "Amount"],
        exp_rows,
        col_widths=[w * 0.30, w * 0.45, w * 0.25],
        total_row=["Total Daily Expenses", "", f"Rs. {exp.get('total_daily_expenses', 0.0):,.2f}"],
    )

    # 7. Site Issues & Remarks
    iss_rows = [
        [
            e(i["issue"]),
            e(i["responsible_person"]),
            e(i["priority"]),
            e(i["status"]),
        ]
        for i in iss.get("items", [])
    ]
    b.add_section_table(
        "Site Issues & Remarks",
        ["Issue", "Responsible Person", "Priority", "Status"],
        iss_rows,
        col_widths=[w * 0.38, w * 0.26, w * 0.18, w * 0.18],
        empty_text=f"No active issues. DSR Note: {e(iss.get('dsr_issues_note'))}",
    )

    # 8. Safety & Quality Checklist
    chk_rows = [
        [e(c["item"]), "[YES]" if c.get("status") else "[NO]"]
        for c in chk.get("items", [])
    ]
    b.add_section_table(
        "Safety & Quality Checklist",
        ["Safety / Quality Check", "Status"],
        chk_rows,
        col_widths=[w * 0.78, w * 0.22],
        empty_text="No safety checklist recorded.",
    )

    # 9. Tomorrow's Work Planning
    tmr_rows = [
        [
            e(t["activity"]),
            e(t["location"]),
            f"{t['target_quantity']:g}",
            e(t["unit"]),
            e(t["responsible_person"]),
        ]
        for t in tmr.get("items", [])
    ]
    b.add_section_table(
        "Tomorrow's Work Planning",
        ["Activity", "Location", "Target Qty", "Unit", "Responsible Person"],
        tmr_rows,
        col_widths=[w * 0.28, w * 0.18, w * 0.14, w * 0.12, w * 0.28],
        empty_text=f"Work Planned Note: {e(tmr.get('work_planned_text'))}",
    )

    # 10. Approval & Verification
    prep = appv.get("prepared_by") or {}
    chkd = appv.get("checked_by") or {}
    aprv = appv.get("approved_by") or {}
    appv_rows = [
        [
            f"Prepared By ({e(prep.get('role'))})",
            e(prep.get("name")),
            e(prep.get("date")),
            "Submitted" if info.get("status") != "Draft" else "Draft",
        ],
        [
            f"Checked By ({e(chkd.get('role'))})",
            e(chkd.get("name")),
            e(chkd.get("date")),
            "Verified" if chkd.get("verified") else "Pending",
        ],
        [
            f"Approved By ({e(aprv.get('role'))})",
            e(aprv.get("name")),
            e(aprv.get("date")),
            "Approved" if aprv.get("approved") else "Pending",
        ],
    ]
    b.add_section_table(
        "Approval & Verification",
        ["Stage", "Name", "Date", "Status"],
        appv_rows,
        col_widths=[w * 0.30, w * 0.30, w * 0.20, w * 0.20],
    )

    # 11. Final Calculation & Work Completion Summary (A - H)
    b.add_summary_box(
        "Final Calculation & Work Completion Summary",
        [
            "All calculations in the DPR are automated from project work activities, stock movements, attendance, equipment usage, and expense ledgers.",
        ],
    )

    # A. Work Completed & Pending Summary + Dashboard
    sec_a_rows = [
        [
            e(i["work_description"]),
            f"{i['planned_qty']:g}",
            f"{i['completed_qty']:g}",
            f"{i['pending_qty']:g}",
            f"{i['progress_percentage']:.2f}%",
        ]
        for i in fin_sum.get("work_completed_pending", [])
    ]
    b.add_section_table(
        "A. Work Completed & Pending Summary",
        ["Work", "Planned", "Completed", "Pending", "Progress"],
        sec_a_rows,
        col_widths=[w * 0.36, w * 0.16, w * 0.16, w * 0.16, w * 0.16],
        empty_text="No activities found.",
    )
    dash = fin_sum.get("work_status_dashboard") or {}
    b.add_summary_box(
        "Work Status Dashboard (Summary)",
        [
            f"<b>Total Activities:</b> {dash.get('total_activities', 0)} | "
            f"<b>Fully Completed:</b> {dash.get('fully_completed_activities', 0)} | "
            f"<b>In Progress:</b> {dash.get('in_progress_activities', 0)} | "
            f"<b>Not Started:</b> {dash.get('not_started_activities', 0)}",
        ],
    )

    # B. Material Stock Summary
    sec_b_rows = [
        [
            e(m_s["material"]),
            f"{m_s['closing_stock']:g} {e(m_s['unit'])}",
            e(m_s["stock_status"]),
        ]
        for m_s in fin_sum.get("material_stock_summary", [])
    ]
    b.add_section_table(
        "B. Material Stock Summary",
        ["Material", "Closing Stock", "Stock Status"],
        sec_b_rows,
        col_widths=[w * 0.40, w * 0.35, w * 0.25],
        empty_text="No stock items.",
    )

    # C & D: Labour & Machinery Summary
    b.add_summary_box(
        "C. Labour Summary & D. Machinery Summary",
        [
            f"<b>Labour:</b> Required: {lab_sum.get('total_required', 0)} | "
            f"Present: {lab_sum.get('total_present', 0)} | "
            f"Absent: {lab_sum.get('total_absent', 0)} | "
            f"Attendance: {lab_sum.get('attendance_percentage', 0.0):.2f}%",
            f"<b>Machinery:</b> Total: {mach_sum.get('total_equipment', 0)} | "
            f"Working: {mach_sum.get('working_equipment', 0)} | "
            f"Breakdown: {mach_sum.get('breakdown_equipment', 0)} | "
            f"Availability: {mach_sum.get('equipment_availability_percentage', 0.0):.2f}%",
        ],
    )

    # E. Financial Calculation
    f_calc = fin_sum.get("financial_calculation") or {}
    fin_rows = [
        ["Total Project Budget", f"Rs. {f_calc.get('total_project_budget', 0.0):,.2f}"],
        ["Previous Total Expenses", f"Rs. {f_calc.get('previous_total_expenses', 0.0):,.2f}"],
        ["Today's Total Expenses", f"Rs. {f_calc.get('today_total_expenses', 0.0):,.2f}"],
        ["Cumulative Expenses", f"Rs. {f_calc.get('cumulative_expenses', 0.0):,.2f}"],
        ["Remaining Budget", f"Rs. {f_calc.get('remaining_budget', 0.0):,.2f}"],
        ["Material Cost", f"Rs. {f_calc.get('material_cost', 0.0):,.2f}"],
        ["Labour Cost", f"Rs. {f_calc.get('labour_cost', 0.0):,.2f}"],
        ["Machinery Cost", f"Rs. {f_calc.get('machinery_cost', 0.0):,.2f}"],
    ]
    b.add_section_table(
        "E. Financial Calculation",
        ["Particulars", "Amount"],
        fin_rows,
        col_widths=[w * 0.60, w * 0.40],
    )

    # F. Final Calculation Formulas
    formula_rows = [[e(f["calculation"]), e(f["formula"])] for f in fin_sum.get("formulas", [])]
    b.add_section_table(
        "F. Final Calculation Formulas",
        ["Calculation", "Formula"],
        formula_rows,
        col_widths=[w * 0.40, w * 0.60],
    )

    # G. Final Site Status & Remarks
    fss = fin_sum.get("final_site_status") or {}
    fss_rows = [
        ["Total Activities", fss.get("total_activities", 0)],
        ["Completed Activities", fss.get("completed_activities", 0)],
        ["In Progress", fss.get("in_progress", 0)],
        ["Not Started", fss.get("not_started", 0)],
        ["Pending Work", e(fss.get("pending_work"))],
        ["Material Issues", e(fss.get("material_issues"))],
        ["Labour Issues", e(fss.get("labour_issues"))],
        ["Machinery Issues", e(fss.get("machinery_issues"))],
        ["Overall Site Status", e(fss.get("overall_site_status"))],
    ]
    b.add_section_table(
        "G. Final Site Status & Remarks",
        ["Particulars", "Details"],
        fss_rows,
        col_widths=[w * 0.35, w * 0.65],
    )

    # H. Site Engineer Final Remarks
    rem = fin_sum.get("site_engineer_final_remarks") or {}
    b.add_summary_box(
        "H. Site Engineer Final Remarks",
        [
            f"<b>1. Today's work completed:</b> {e(rem.get('today_work_completed'))}",
            f"<b>2. Pending work details:</b> {e(rem.get('pending_work_details'))}",
            f"<b>3. Reasons for delay:</b> {e(rem.get('reasons_for_delay'))}",
            f"<b>4. Additional material required:</b> {e(rem.get('additional_material_required'))}",
            f"<b>5. Additional labour required:</b> {e(rem.get('additional_labour_required'))}",
            f"<b>6. Tomorrow's priority work:</b> {e(rem.get('tomorrow_priority_work'))}",
            f"<b>7. Client / Project Manager remarks:</b> {e(rem.get('client_pm_remarks'))}",
        ],
    )

    footer_parts = [
        p
        for p in (
            comp.get("company_name"),
            comp.get("mobile_number"),
            comp.get("email"),
            comp.get("website"),
        )
        if p
    ]
    footer_note = " | ".join(footer_parts) if footer_parts else "Generated by InfraPilot Construction Management System"
    return b.build(footer_note=footer_note)


@router.get("/daily/export/pdf")
async def export_daily_pdf(
    project_id: int,
    report_date: date,
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    from app.services.dpr_service import build_full_dpr_payload

    await assert_project_access(db, project_id=project_id, current_user=current_user)
    payload = await build_full_dpr_payload(db, project_id=project_id, report_date=report_date)
    if not payload:
        raise NotFoundError("Project not found")

    stream = await run_in_threadpool(_build_daily_pdf_document, payload, report_date)

    return StreamingResponse(
        stream,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=dpr_{project_id}_{report_date}.pdf"},
    )


# ===================== WEEKLY PROGRESS =====================


@router.get("/weekly")
async def weekly_progress(
    project_id: int,
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    await assert_project_access(db, project_id=project_id, current_user=current_user)
    week_ago = datetime.utcnow() - timedelta(days=7)

    result = await db.execute(
        select(m.Task.id, func.max(m.TaskProgress.percentage))
        .join(m.TaskProgress, m.Task.id == m.TaskProgress.task_id)
        .where(
            m.Task.project_id == project_id,
            m.TaskProgress.created_at >= week_ago,
        )
        .group_by(m.Task.id)
    )

    rows = result.all()

    #  safe calculation
    progress = (
        sum(float(r[1]) for r in rows if r[1] is not None) / len(rows) if rows else 0
    )

    return {"weekly_progress_percent": round(progress, 2), "tasks_count": len(rows)}


# ===================== LABOUR REPORT =====================


@router.get("/labour")
async def labour_report(
    project_id: int,
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    await assert_project_access(db, project_id=project_id, current_user=current_user)
    from app.models.labour import Labour

    result = await db.execute(
        select(LabourType.skill_category, func.count(func.distinct(Labour.id)))
        .join(Labour, Labour.labour_type_id == LabourType.id)
        .join(UserAttendance, Labour.user_id == UserAttendance.user_id)
        .where(
            UserAttendance.project_id == project_id,
            Labour.status == LabourStatus.ACTIVE,
        )
        .group_by(LabourType.skill_category)
    )

    rows = result.all()

    return {"labour_summary": [{"skill_type": row[0], "count": row[1]} for row in rows]}


# ===================== LABOUR DISTRIBUTION REPORTS =====================


@router.get("/labour-distribution/excel")
async def export_labour_distribution_excel(
    project_id: Optional[int] = Query(None, description="Filter by project ID"),
    date: Optional[date] = Query(
        None, description="Specific date for attendance filter"
    ),
    skill_category: Optional[str] = Query(
        None, description="Filter by SKILLED, UNSKILLED, etc"
    ),
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    from app.models.labour import Labour, LabourProject

    query = (
        select(Labour, m.Project, LabourType)
        .join(LabourProject, Labour.id == LabourProject.labour_id)
        .join(m.Project, LabourProject.project_id == m.Project.id)
        .outerjoin(LabourType, Labour.labour_type_id == LabourType.id)
    )

    if project_id:
        query = query.where(m.Project.id == project_id)
    if skill_category:
        query = query.where(LabourType.skill_category == skill_category)

    query = query.where(Labour.status == LabourStatus.ACTIVE)
    results = (await db.execute(query)).all()

    attendance_map = {}
    if date:
        att_query = select(UserAttendance.user_id, UserAttendance.status).where(
            UserAttendance.date == date
        )
        if project_id:
            att_query = att_query.where(UserAttendance.project_id == project_id)
        att_results = (await db.execute(att_query)).all()
        attendance_map = {user_id: status for user_id, status in att_results}

    agg_headers = ["Project Name", "Skill Category", "Trade", "Total Count"]
    det_headers = [
        "Project Name",
        "Worker Code",
        "Worker Name",
        "Skill Category",
        "Trade",
        "Status",
    ]
    if date:
        det_headers.append(f"Attendance ({date})")

    agg_data = defaultdict(int)
    det_rows = []

    for labour, project, ltype in results:
        skill = (
            str(getattr(ltype.skill_category, "value", ltype.skill_category))
            if ltype and getattr(ltype, "skill_category", None)
            else "Unclassified"
        )
        trade = ltype.name if ltype else "N/A"

        att_status = "Not Logged"
        if date and labour.user_id:
            att_status_raw = attendance_map.get(labour.user_id)
            att_status = (
                str(getattr(att_status_raw, "value", att_status_raw))
                if att_status_raw
                else "Absent"
            )

        row = [
            project.project_name,
            labour.worker_code,
            labour.labour_name,
            skill,
            trade,
            str(getattr(labour.status, "value", labour.status)),
        ]
        if date:
            row.append(att_status)
        det_rows.append(row)

        agg_key = (project.project_name, skill, trade)
        agg_data[agg_key] += 1

    agg_rows = [
        [proj, skill, trade, count]
        for (proj, skill, trade), count in sorted(agg_data.items())
    ]

    eb = ExcelReportBuilder("Labour Distribution Report")
    eb.add_summary_row("Total Active Workers", len(det_rows))
    eb.build_summary_sheet()
    eb.add_data_sheet("Distribution Summary", agg_headers, agg_rows)
    eb.add_data_sheet("Detailed Roster", det_headers, det_rows)

    stream = await run_in_threadpool(eb.build)

    return StreamingResponse(
        stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": "attachment; filename=labour_distribution_report.xlsx"
        },
    )


@router.get("/labour-distribution/pdf")
async def export_labour_distribution_pdf(
    project_id: Optional[int] = Query(None, description="Filter by project ID"),
    skill_category: Optional[str] = Query(
        None, description="Filter by SKILLED, UNSKILLED, etc"
    ),
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    from app.models.labour import Labour, LabourProject

    query = (
        select(Labour, m.Project, LabourType)
        .join(LabourProject, Labour.id == LabourProject.labour_id)
        .join(m.Project, LabourProject.project_id == m.Project.id)
        .outerjoin(LabourType, Labour.labour_type_id == LabourType.id)
        .where(Labour.status == LabourStatus.ACTIVE)
    )

    if project_id:
        query = query.where(m.Project.id == project_id)
    if skill_category:
        query = query.where(LabourType.skill_category == skill_category)

    results = (await db.execute(query)).all()

    project_stats = defaultdict(
        lambda: {"SKILLED": 0, "UNSKILLED": 0, "SEMI_SKILLED": 0, "OTHER": 0}
    )
    total_workers = 0
    total_skilled = 0
    total_unskilled = 0

    for labour, project, ltype in results:
        skill = (
            str(getattr(ltype.skill_category, "value", ltype.skill_category)).upper()
            if ltype and getattr(ltype, "skill_category", None)
            else "OTHER"
        )
        if skill not in project_stats[project.project_name]:
            skill = "OTHER"

        project_stats[project.project_name][skill] += 1
        total_workers += 1
        if skill == "SKILLED":
            total_skilled += 1
        elif skill == "UNSKILLED":
            total_unskilled += 1

    b = PdfReportBuilder("Executive Labour Distribution Summary")
    filters_applied = "Yes" if project_id else "No"
    b.add_info_table(
        [
            (
                "Generated",
                datetime.now().strftime("%Y-%m-%d"),
                "Filters Applied",
                filters_applied,
            )
        ]
    )

    summary_lines = [f"<b>Total Active Workforce:</b> {total_workers}"]
    if total_workers > 0:
        summary_lines.append(
            f"Skilled: {total_skilled} ({total_skilled/total_workers*100:.1f}%) | "
            f"Unskilled: {total_unskilled} ({total_unskilled/total_workers*100:.1f}%)"
        )
    summary_lines.append(f"Total Active Projects: {len(project_stats)}")
    b.add_summary_box("SUMMARY", summary_lines)

    headers = [
        "Project Name",
        "Skilled",
        "Semi",
        "Unskilled",
        "Other",
        "Total",
        "% of Company",
    ]
    rows = []
    for proj, stats in sorted(project_stats.items()):
        p_total = sum(stats.values())
        pct = (p_total / total_workers * 100) if total_workers > 0 else 0
        rows.append(
            [
                proj[:25] + "..." if len(proj) > 25 else proj,
                stats["SKILLED"],
                stats["SEMI_SKILLED"],
                stats["UNSKILLED"],
                stats["OTHER"],
                p_total,
                f"{pct:.1f}%",
            ]
        )

    b.add_section_table("LABOUR DISTRIBUTION", headers, rows)

    stream = b.build()

    return StreamingResponse(
        stream,
        media_type="application/pdf",
        headers={
            "Content-Disposition": "attachment; filename=labour_distribution_summary.pdf"
        },
    )


# ===================== MATERIAL REPORT =====================


@router.get("/material")
async def material_report(
    project_id: int,
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    await assert_project_access(db, project_id=project_id, current_user=current_user)
    result = await db.execute(
        select(Material)
        .where(Material.project_id == project_id)
        .order_by(Material.created_at.desc())
    )

    materials = result.scalars().all()

    return {"materials": materials}


# ===================== MATERIAL EXCEL =====================


@router.get("/material/export/excel")
async def export_material_excel(
    project_id: int,
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    await assert_project_access(db, project_id=project_id, current_user=current_user)
    stmt = (
        select(Material)
        .options(joinedload(Material.material_master).joinedload(MaterialMaster.unit))
        .where(Material.project_id == project_id)
        .order_by(Material.created_at.desc())
    )

    result = await db.execute(stmt)
    materials = result.scalars().all()

    headers = [
        "Material Name",
        "Category",
        "Unit",
        "Purchased Qty",
        "Used Qty",
        "Remaining Stock",
        "Purchase Rate",
        "Total Amount",
    ]

    rows = []
    total_amount = 0.0
    for mat in materials:
        unit_name = ""
        if mat.material_master and mat.material_master.unit:
            unit_name = mat.material_master.unit.name

        amt = float(mat.total_amount or 0)
        total_amount += amt

        rows.append(
            [
                mat.material_name or "",
                mat.category or "",
                unit_name,
                float(mat.quantity_purchased or 0),
                float(mat.quantity_used or 0),
                float(mat.remaining_stock or 0),
                float(mat.purchase_rate or 0),
                amt,
            ]
        )

    eb = ExcelReportBuilder("Material Report")
    eb.add_summary_row("Total Materials", len(rows))
    eb.add_summary_row("Total Amount", round(total_amount, 2), is_currency=True)
    eb.build_summary_sheet()
    eb.add_data_sheet("Materials", headers, rows, currency_cols=[7, 8])

    stream = await run_in_threadpool(eb.build)

    return StreamingResponse(
        stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f"attachment; filename=material_report_{project_id}.xlsx"
        },
    )


# ===================== ISSUE REPORT =====================


@router.get("/issues")
async def issue_report(
    project_id: int,
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    await assert_project_access(db, project_id=project_id, current_user=current_user)
    open_issues = await db.scalar(
        select(func.count())
        .select_from(m.Issue)
        .where(
            m.Issue.project_id == project_id,
            m.Issue.status == IssueStatus.OPEN.value,
        )
    )

    closed_issues = await db.scalar(
        select(func.count())
        .select_from(m.Issue)
        .where(
            m.Issue.project_id == project_id,
            m.Issue.status == IssueStatus.CLOSED.value,
        )
    )

    return {"open": open_issues, "closed": closed_issues}


# ===================== ISSUE EXCEL =====================


@router.get("/issues/export/excel")
async def export_issue_excel(
    project_id: int,
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    await assert_project_access(db, project_id=project_id, current_user=current_user)
    result = await db.execute(
        select(m.Issue)
        .where(m.Issue.project_id == project_id)
        .order_by(m.Issue.created_at.desc())
    )
    issues = result.scalars().all()

    headers = [
        "Issue ID",
        "Title",
        "Category",
        "Priority",
        "Status",
        "Reported Date",
        "Description",
    ]
    rows = [
        [
            issue.business_id or str(issue.id),
            issue.title,
            str(getattr(issue.category, "value", issue.category)),
            str(getattr(issue.priority, "value", issue.priority)),
            str(getattr(issue.status, "value", issue.status)),
            str(issue.reported_date) if issue.reported_date else "N/A",
            issue.description or "",
        ]
        for issue in issues
    ]

    eb = ExcelReportBuilder("Project Issue Report")
    eb.add_summary_row("Total Issues", len(rows))
    eb.build_summary_sheet()
    eb.add_data_sheet("Issues", headers, rows)

    stream = eb.build()

    return StreamingResponse(
        stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f"attachment; filename=project_{project_id}_issues.xlsx"
        },
    )


# ===================== FILTERED REPORT DOWNLOAD =====================


@router.get("/download")
async def client_report_download(
    project_id: int,
    start_date: date,
    end_date: date,
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    await assert_project_access(db, project_id=project_id, current_user=current_user)
    result = await db.execute(
        select(m.DailySiteReport)
        .where(
            m.DailySiteReport.project_id == project_id,
            m.DailySiteReport.report_date >= start_date,
            m.DailySiteReport.report_date <= end_date,
        )
        .order_by(m.DailySiteReport.report_date.desc())
    )
    reports = result.scalars().all()

    b = PdfReportBuilder(f"Report ({start_date} to {end_date})")
    b.add_info_table(
        [("Project ID", str(project_id), "Period", f"{start_date} to {end_date}")]
    )

    headers = ["Date", "Work Done"]
    rows = [[str(r.report_date), _escape_pdf_text(r.work_done)] for r in reports]
    b.add_section_table(
        "DAILY SITE REPORTS", headers, rows, empty_text="No data available"
    )

    stream = await run_in_threadpool(b.build)

    return StreamingResponse(
        stream,
        media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=filtered_report.pdf"},
    )


@router.get("/combined")
async def combined_report(
    project_id: int,
    start_date: date,
    end_date: date,
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    await assert_project_access(db, project_id=project_id, current_user=current_user)

    #  Work Progress
    progress = await db.scalar(
        select(func.avg(m.Task.completion_percentage)).where(
            m.Task.project_id == project_id
        )
    )

    #  Financials
    total_paid = await db.scalar(
        select(func.sum(Invoice.total_amount)).where(
            Invoice.project_id == project_id, Invoice.status == InvoiceStatus.PAID
        )
    )

    total_pending = await db.scalar(
        select(func.sum(Invoice.total_amount)).where(
            Invoice.project_id == project_id, Invoice.status == InvoiceStatus.PENDING
        )
    )

    #  DSR (work summary)
    reports = await db.execute(
        select(m.DailySiteReport).where(
            m.DailySiteReport.project_id == project_id,
            m.DailySiteReport.report_date >= start_date,
            m.DailySiteReport.report_date <= end_date,
        )
    )
    dsr_list = reports.scalars().all()

    b = PdfReportBuilder("Combined Project Report")
    b.add_info_table(
        [("Project ID", str(project_id), "Period", f"{start_date} to {end_date}")]
    )
    b.add_summary_box(
        "PROGRESS & FINANCIAL SUMMARY",
        [
            f"<b>Progress:</b> {round(progress or 0, 2)}%",
            f"Total Paid: Rs. {float(total_paid or 0):,.2f}",
            f"Pending: Rs. {float(total_pending or 0):,.2f}",
        ],
    )

    headers = ["Date", "Work Done"]
    rows = [[str(r.report_date), _escape_pdf_text(r.work_done)] for r in dsr_list]
    b.add_section_table("WORK SUMMARY", headers, rows, empty_text="No data available")

    stream = b.build()

    return StreamingResponse(
        stream,
        media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=combined_report.pdf"},
    )


@router.get("/contractor-performance")
async def contractor_performance(
    project_id: int,
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    await assert_project_access(db, project_id=project_id, current_user=current_user)

    # 1. Total tasks
    total_tasks = await db.scalar(
        select(func.count(m.Task.id)).where(m.Task.project_id == project_id)
    )

    # 2. Avg progress
    avg_progress = await db.scalar(
        select(func.avg(m.Task.completion_percentage)).where(
            m.Task.project_id == project_id
        )
    )

    # 3. Total paid invoices
    total_paid = await db.scalar(
        select(func.sum(Invoice.total_amount)).where(
            Invoice.project_id == project_id,
            Invoice.status == InvoiceStatus.PAID,
        )
    )

    progress_val = float(avg_progress or 0)

    # 4. Performance logic
    if progress_val >= 75:
        rating = "Excellent"
    elif progress_val >= 50:
        rating = "Good"
    elif progress_val > 0:
        rating = "Average"
    else:
        rating = "Low"

    return {
        "project_id": project_id,
        "total_tasks": int(total_tasks or 0),
        "avg_progress": round(progress_val, 2),
        "total_paid": float(total_paid or 0),
        "performance": rating,
    }


@router.get("/profit-loss")
async def profit_loss(
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
):

    # Income (owner invoices)
    income = await db.scalar(
        select(func.sum(Invoice.total_amount)).where(Invoice.type == "owner")
    )

    # Expense (labour + material)
    expense = await db.scalar(
        select(func.sum(Invoice.total_amount)).where(
            Invoice.type.in_(["labour", "material"])
        )
    )

    income_val = float(income or 0)
    expense_val = float(expense or 0)

    return {
        "income": income_val,
        "expense": expense_val,
        "profit": income_val - expense_val,
    }


@router.get("/project/{project_id}")
async def project_financial_summary_by_id(
    project_id: int,
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    await assert_project_access(db, project_id=project_id, current_user=current_user)
    #  Revenue (owner invoices only)
    revenue = await db.scalar(
        select(func.sum(Invoice.total_amount)).where(
            Invoice.project_id == project_id, Invoice.type == "owner"
        )
    )

    #  Expense (labour + material invoices)
    expense = await db.scalar(
        select(func.sum(Invoice.total_amount)).where(
            Invoice.project_id == project_id, Invoice.type.in_(["labour", "material"])
        )
    )

    revenue_val = float(revenue or 0)
    expense_val = float(expense or 0)

    return {
        "project_id": project_id,
        "revenue": revenue_val,
        "expense": expense_val,
        "profit": revenue_val - expense_val,
    }


@router.get("/cashflow")
async def cashflow(
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
):
    inflow = await db.scalar(
        select(func.sum(Transaction.amount)).where(Transaction.type == "receipt")
    )

    outflow = await db.scalar(
        select(func.sum(Transaction.amount)).where(Transaction.type == "payment")
    )

    return {
        "inflow": float(inflow or 0),
        "outflow": float(outflow or 0),
        "balance": float((inflow or 0) - (outflow or 0)),
    }


@router.get("/assets")
async def asset_report(
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
):
    result = await db.execute(select(FixedAsset))
    assets = result.scalars().all()

    return assets


# ===================== FINANCIAL SUMMARY =====================
@router.get("/financial-summary")
async def financial_summary(
    project_id: int,
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    await assert_project_access(db, project_id=project_id, current_user=current_user)
    total_expense = await db.scalar(
        select(func.sum(Expense.amount)).where(Expense.project_id == project_id)
    )
    total_invoice = await db.scalar(
        select(func.sum(Invoice.total_amount)).where(Invoice.project_id == project_id)
    )
    paid_invoice = await db.scalar(
        select(func.sum(Invoice.total_amount)).where(
            Invoice.project_id == project_id, Invoice.status == InvoiceStatus.PAID
        )
    )
    pending_invoice = await db.scalar(
        select(func.sum(Invoice.total_amount)).where(
            Invoice.project_id == project_id, Invoice.status == InvoiceStatus.PENDING
        )
    )
    expense_val = round(float(total_expense or 0), 2)
    invoice_val = round(float(total_invoice or 0), 2)
    return {
        "project_id": project_id,
        "total_expense": expense_val,
        "total_invoice": invoice_val,
        "paid_invoice": round(float(paid_invoice or 0), 2),
        "pending_invoice": round(float(pending_invoice or 0), 2),
        "profit": round(invoice_val - expense_val, 2),
    }


# ===================== QUARTERLY AUDIT SUMMARY =====================
@router.get("/quarterly-audit-summary")
async def quarterly_financial_audit(
    project_id: int,
    year: int,
    quarter: int,
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    await assert_project_access(db, project_id=project_id, current_user=current_user)
    if quarter not in [1, 2, 3, 4]:
        raise HTTPException(status_code=400, detail="Quarter must be between 1 and 4")
    quarter_map = {
        1: (1, 3),
        2: (4, 6),
        3: (7, 9),
        4: (10, 12),
    }
    start_month, end_month = quarter_map[quarter]
    total_expense = await db.scalar(
        select(func.sum(Expense.amount)).where(
            Expense.project_id == project_id,
            func.extract("year", Expense.expense_date) == year,
            func.extract("month", Expense.expense_date).between(start_month, end_month),
        )
    )
    total_invoice = await db.scalar(
        select(func.sum(Invoice.total_amount)).where(
            Invoice.project_id == project_id,
            func.extract("year", Invoice.created_at) == year,
            func.extract("month", Invoice.created_at).between(start_month, end_month),
        )
    )
    completed_tasks = await db.scalar(
        select(func.count())
        .select_from(m.Task)
        .where(m.Task.project_id == project_id, m.Task.status == TaskStatus.COMPLETED)
    )
    delayed_tasks = await db.scalar(
        select(func.count())
        .select_from(m.Task)
        .where(
            m.Task.project_id == project_id,
            m.Task.end_date.isnot(None),
            m.Task.end_date < date.today(),
            m.Task.status != TaskStatus.COMPLETED,
        )
    )
    return {
        "project_id": project_id,
        "quarter": f"Q{quarter}",
        "year": year,
        "total_expense": round(float(total_expense or 0), 2),
        "total_invoice": round(float(total_invoice or 0), 2),
        "completed_tasks": int(completed_tasks or 0),
        "delayed_tasks": int(delayed_tasks or 0),
    }


# ===================== WORK SUMMARY =====================
@router.get("/work-summary")
async def work_summary(
    project_id: int,
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    await assert_project_access(db, project_id=project_id, current_user=current_user)
    result = await db.execute(select(m.Task).where(m.Task.project_id == project_id))
    tasks = result.scalars().all()
    summary = []
    for task in tasks:
        actual = round(float(task.completion_percentage or 0), 2)
        # Future ready
        planned = 100
        if actual >= 90:
            efficiency = "HIGH"
        elif actual >= 60:
            efficiency = "MEDIUM"
        else:
            efficiency = "LOW"
        summary.append(
            {
                "task_id": task.id,
                "category": task.title,
                "plan_percentage": planned,
                "actual_percentage": actual,
                "efficiency": efficiency,
                "status": task.status.value if task.status else None,
            }
        )
    return {
        "project_id": project_id,
        "total_tasks": len(summary),
        "work_summary": summary,
    }


# ===================== AUDIT PDF =====================
@router.get("/audit-pdf")
async def audit_pdf(
    project_id: int,
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    await assert_project_access(db, project_id=project_id, current_user=current_user)
    # ================= FINANCIAL =================
    total_expense = await db.scalar(
        select(func.sum(Expense.amount)).where(Expense.project_id == project_id)
    )
    total_invoice = await db.scalar(
        select(func.sum(Invoice.total_amount)).where(Invoice.project_id == project_id)
    )
    paid_invoice = await db.scalar(
        select(func.sum(Invoice.total_amount)).where(
            Invoice.project_id == project_id, Invoice.status == InvoiceStatus.PAID
        )
    )
    pending_invoice = await db.scalar(
        select(func.sum(Invoice.total_amount)).where(
            Invoice.project_id == project_id, Invoice.status == InvoiceStatus.PENDING
        )
    )
    # ================= TASKS =================
    total_tasks = await db.scalar(
        select(func.count()).select_from(m.Task).where(m.Task.project_id == project_id)
    )
    completed_tasks = await db.scalar(
        select(func.count())
        .select_from(m.Task)
        .where(m.Task.project_id == project_id, m.Task.status == TaskStatus.COMPLETED)
    )
    in_progress_tasks = await db.scalar(
        select(func.count())
        .select_from(m.Task)
        .where(m.Task.project_id == project_id, m.Task.status == TaskStatus.IN_PROGRESS)
    )
    # ================= ISSUES =================
    open_issues = await db.scalar(
        select(func.count())
        .select_from(m.Issue)
        .where(m.Issue.project_id == project_id, m.Issue.status == IssueStatus.OPEN)
    )
    closed_issues = await db.scalar(
        select(func.count())
        .select_from(m.Issue)
        .where(m.Issue.project_id == project_id, m.Issue.status == IssueStatus.CLOSED)
    )
    # ================= PROGRESS =================
    progress = await db.scalar(
        select(func.avg(m.Task.completion_percentage)).where(
            m.Task.project_id == project_id
        )
    )

    b = PdfReportBuilder("Detailed Audit Report")
    b.add_info_table(
        [
            (
                "Project ID",
                str(project_id),
                "Generated On",
                datetime.now().strftime("%d-%m-%Y %H:%M:%S"),
            )
        ]
    )
    b.add_summary_box(
        "FINANCIAL SUMMARY",
        [
            f"Total Expense: Rs. {round(float(total_expense or 0), 2)}",
            f"Total Invoice: Rs. {round(float(total_invoice or 0), 2)}",
            f"Paid Invoice: Rs. {round(float(paid_invoice or 0), 2)}",
            f"Pending Invoice: Rs. {round(float(pending_invoice or 0), 2)}",
            f"Profit: Rs. {round(float((total_invoice or 0) - (total_expense or 0)), 2)}",
        ],
    )
    b.add_summary_box(
        "WORK SUMMARY",
        [
            f"Total Tasks: {int(total_tasks or 0)}",
            f"Completed Tasks: {int(completed_tasks or 0)}",
            f"In Progress Tasks: {int(in_progress_tasks or 0)}",
        ],
    )
    b.add_summary_box(
        "ISSUE SUMMARY",
        [
            f"Open Issues: {int(open_issues or 0)}",
            f"Closed Issues: {int(closed_issues or 0)}",
        ],
    )
    b.add_summary_box(
        "PROJECT PROGRESS",
        [f"Overall Progress: {round(float(progress or 0), 2)} %"],
    )

    stream = b.build()

    return StreamingResponse(
        stream,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename=audit_report_{project_id}.pdf"
        },
    )


# =========================================================
# UNIFIED PROJECT REPORT
# =========================================================


async def _get_accessible_project_ids(
    db: AsyncSession, current_user: User
) -> list[int]:
    """Resolve accessible project IDs for the current user within tenant scope."""
    is_super_admin = getattr(current_user, "is_super_admin", False) is True
    role_str = str(current_user.role or "").strip().lower()

    if (
        is_super_admin
        or role_str.startswith("admin")
        or role_str.startswith("accountant")
        or current_user.role in [UserRole.ADMIN.value, UserRole.ACCOUNTANT.value]
    ):
        proj_q = select(m.Project.id)
        if not is_super_admin and current_user.company_id is not None:
            proj_q = proj_q.where(m.Project.company_id == current_user.company_id)
        return list((await db.execute(proj_q)).scalars().all())

    member_q = (
        select(m.ProjectMember.project_id)
        .join(m.Project, m.Project.id == m.ProjectMember.project_id)
        .where(m.ProjectMember.user_id == current_user.id)
    )
    if current_user.company_id is not None:
        member_q = member_q.where(m.Project.company_id == current_user.company_id)
    ids = set((await db.execute(member_q)).scalars().all())

    if current_user.role == UserRole.CLIENT.value:
        from app.models.quotation import QuotationMaster

        client_q = (
            select(QuotationMaster.project_id)
            .join(m.Project, m.Project.id == QuotationMaster.project_id)
            .where(QuotationMaster.client_user_id == current_user.id)
        )
        if current_user.company_id is not None:
            client_q = client_q.where(m.Project.company_id == current_user.company_id)
        ids.update((await db.execute(client_q)).scalars().all())

    if current_user.role == UserRole.LABOUR.value:
        from app.models.labour import Labour, LabourProject

        labour_q = (
            select(LabourProject.project_id)
            .join(Labour, Labour.id == LabourProject.labour_id)
            .join(m.Project, m.Project.id == LabourProject.project_id)
            .where(Labour.user_id == current_user.id)
        )
        if current_user.company_id is not None:
            labour_q = labour_q.where(m.Project.company_id == current_user.company_id)
        ids.update((await db.execute(labour_q)).scalars().all())

    return sorted(ids)


@router.get("/project")
async def project_report(
    type: str = Query(..., description="Report type: daily, weekly, monthly, or quarterly"),
    project_id: Optional[int] = Query(None, description="Optional Project ID"),
    report_date: date | None = Query(None, description="Required for type=daily (YYYY-MM-DD)"),
    start_date: date | None = Query(None, description="Required for type=weekly (YYYY-MM-DD)"),
    end_date: date | None = Query(None, description="Required for type=weekly (YYYY-MM-DD)"),
    month: int | None = Query(None, description="Required for type=monthly (1-12)"),
    year: int | None = Query(None, description="Required for type=monthly or quarterly (e.g. 2026)"),
    quarter: int | None = Query(None, description="Required for type=quarterly (1-4)"),
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    # =====================================================
    # VALIDATION
    # =====================================================
    report_type = (type or "").strip().lower()
    if report_type not in ["daily", "weekly", "monthly", "quarterly"]:
        raise HTTPException(
            status_code=400,
            detail="Invalid report type. Supported: daily, weekly, monthly, quarterly",
        )

    if report_type == "daily":
        if not report_date:
            raise HTTPException(
                status_code=400, detail="report_date is required for daily report"
            )
        start_date = report_date
        end_date = report_date

    elif report_type == "weekly":
        if not start_date or not end_date:
            raise HTTPException(
                status_code=400, detail="start_date and end_date required for weekly report"
            )
        if start_date > end_date:
            raise HTTPException(
                status_code=400, detail="start_date cannot be after end_date"
            )

    elif report_type == "monthly":
        if month is None or year is None:
            raise HTTPException(
                status_code=400, detail="month and year required for monthly report"
            )
        if month < 1 or month > 12:
            raise HTTPException(
                status_code=400, detail="month must be between 1 and 12"
            )
        if year < 1 or year > 9999:
            raise HTTPException(
                status_code=400, detail="year must be between 1 and 9999"
            )
        start_date = date(year, month, 1)
        end_date = date(year, month, monthrange(year, month)[1])

    elif report_type == "quarterly":
        if quarter is None or year is None:
            raise HTTPException(
                status_code=400, detail="quarter and year required for quarterly report"
            )
        if quarter not in [1, 2, 3, 4]:
            raise HTTPException(
                status_code=400, detail="quarter must be between 1 and 4"
            )
        if year < 1 or year > 9999:
            raise HTTPException(
                status_code=400, detail="year must be between 1 and 9999"
            )
        quarter_map = {
            1: (1, 3),
            2: (4, 6),
            3: (7, 9),
            4: (10, 12),
        }
        start_month, end_month = quarter_map[quarter]
        start_date = date(year, start_month, 1)
        end_date = date(year, end_month, monthrange(year, end_month)[1])

    # =====================================================
    # PROJECT ACCESS
    # =====================================================
    if project_id is not None:
        await assert_project_access(
            db, project_id=project_id, current_user=current_user
        )
        project = await db.scalar(select(m.Project).where(m.Project.id == project_id))
        if not project:
            raise NotFoundError("Project not found")
        project_ids = [project_id]
        project_data = {
            "id": project.id,
            "project_name": project.project_name,
            "company_id": project.company_id,
        }
    else:
        project_ids = await _get_accessible_project_ids(db, current_user)
        if not project_ids:
            raise HTTPException(status_code=403, detail="No accessible projects found")
        project_data = {
            "id": None,
            "project_name": "All Authorized Projects",
            "company_id": current_user.company_id,
        }

    # =====================================================
    # TASK SUMMARY
    # =====================================================

    total_tasks = await db.scalar(
        select(func.count())
        .select_from(m.Task)
        .where(m.Task.project_id.in_(project_ids))
    )

    completed_tasks = await db.scalar(
        select(func.count())
        .select_from(m.Task)
        .where(
            m.Task.project_id.in_(project_ids),
            (
                m.Task.status == TaskStatus.COMPLETED.value
                if hasattr(TaskStatus.COMPLETED, "value")
                else TaskStatus.COMPLETED
            ),
        )
    )

    progress = await db.scalar(
        select(func.avg(m.Task.completion_percentage)).where(
            m.Task.project_id.in_(project_ids)
        )
    )

    # =====================================================
    # FINANCIALS
    # =====================================================

    total_invoice = await db.scalar(
        select(func.sum(Invoice.total_amount)).where(
            Invoice.project_id.in_(project_ids)
        )
    )

    total_expense = await db.scalar(
        select(func.sum(Expense.amount)).where(Expense.project_id.in_(project_ids))
    )

    # =====================================================
    # ISSUES
    # =====================================================

    open_issues = await db.scalar(
        select(func.count())
        .select_from(m.Issue)
        .where(
            m.Issue.project_id.in_(project_ids),
            (
                m.Issue.status == IssueStatus.OPEN.value
                if hasattr(IssueStatus.OPEN, "value")
                else IssueStatus.OPEN
            ),
        )
    )

    # =====================================================
    # DSR
    # =====================================================

    dsr_result = await db.execute(
        select(m.DailySiteReport)
        .where(
            m.DailySiteReport.project_id.in_(project_ids),
            m.DailySiteReport.report_date >= start_date,
            m.DailySiteReport.report_date <= end_date,
        )
        .order_by(m.DailySiteReport.report_date.desc())
    )
    dsr_list = dsr_result.scalars().all()

    # =====================================================
    # RESPONSE
    # =====================================================

    return {
        "project": project_data,
        "report_type": report_type,
        "quarter": f"Q{quarter}" if report_type == "quarterly" else None,
        "date_range": {
            "start_date": start_date,
            "end_date": end_date,
        },
        "summary": {
            "total_tasks": int(total_tasks or 0),
            "completed_tasks": int(completed_tasks or 0),
            "open_issues": int(open_issues or 0),
            "overall_progress": round(float(progress or 0), 2),
        },
        "financials": {
            "total_invoice": round(float(total_invoice or 0), 2),
            "total_expense": round(float(total_expense or 0), 2),
            "profit": round(float((total_invoice or 0) - (total_expense or 0)), 2),
        },
        "daily_reports": [
            {
                "date": r.report_date,
                "work_done": r.work_done,
                "weather": getattr(r.weather, "value", r.weather),
                "remarks": r.remarks,
            }
            for r in dsr_list
        ],
        "generated_at": datetime.utcnow(),
    }


# =========================================================
# EXPORT PDF
# =========================================================


def _build_unified_project_pdf(
    response: dict,
    company_name: Optional[str] = None,
    logo_path: Optional[str] = None,
):
    report_type = response["report_type"]
    proj_name = response["project"]["project_name"]
    start_d = response["date_range"]["start_date"]
    end_d = response["date_range"]["end_date"]
    period_str = str(start_d) if start_d == end_d else f"{start_d} to {end_d}"

    b = PdfReportBuilder(
        f"{report_type.title()} Project Report",
        subtitle=f"Project: {_escape_pdf_text(proj_name)} | Period: {period_str}",
        company_name=company_name,
        logo_path=logo_path,
    )
    w = b.usable_width

    b.add_info_table(
        [
            (
                "Project",
                proj_name,
                "Report Type",
                f"{report_type.title()}"
                + (f" ({response['quarter']})" if response.get("quarter") else ""),
            ),
            (
                "Period",
                period_str,
                "Generated On",
                str(date.today()),
            ),
        ]
    )
    b.add_summary_box(
        "SUMMARY",
        [
            f"<b>Overall Progress:</b> {response['summary']['overall_progress']}%",
            f"<b>Tasks:</b> {response['summary']['completed_tasks']} / {response['summary']['total_tasks']} completed | <b>Open Issues:</b> {response['summary']['open_issues']}",
            f"<b>Financials:</b> Invoiced Rs. {response['financials']['total_invoice']:,.2f} | Expenses Rs. {response['financials']['total_expense']:,.2f} | Profit Rs. {response['financials']['profit']:,.2f}",
        ],
    )

    headers = ["Date", "Work Done", "Weather"]
    rows = [
        [
            str(r["date"]),
            _escape_pdf_text(r["work_done"]),
            _escape_pdf_text(r.get("weather")),
        ]
        for r in response["daily_reports"]
    ]
    b.add_section_table(
        "DAILY WORK LOGS",
        headers,
        rows,
        col_widths=[w * 0.16, w * 0.68, w * 0.16],
        col_alignments=["CENTER", "LEFT", "CENTER"],
        empty_text="No daily work logs found for the selected period.",
    )
    return b.build()


@router.get(
    "/project/export/pdf",
    responses={200: {"content": {"application/pdf": {}}}},
)
async def export_project_report_pdf(
    type: str = Query(..., description="Report type: daily, weekly, monthly, or quarterly"),
    project_id: Optional[int] = Query(None, description="Optional Project ID"),
    report_date: date | None = Query(None, description="Required for type=daily (YYYY-MM-DD)"),
    start_date: date | None = Query(None, description="Required for type=weekly (YYYY-MM-DD)"),
    end_date: date | None = Query(None, description="Required for type=weekly (YYYY-MM-DD)"),
    month: int | None = Query(None, description="Required for type=monthly (1-12)"),
    year: int | None = Query(None, description="Required for type=monthly or quarterly (e.g. 2026)"),
    quarter: int | None = Query(None, description="Required for type=quarterly (1-4)"),
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    response = await project_report(
        project_id=project_id,
        type=type,
        report_date=report_date,
        start_date=start_date,
        end_date=end_date,
        month=month,
        year=year,
        quarter=quarter,
        current_user=current_user,
        db=db,
    )

    company_id = response["project"].get("company_id") or current_user.company_id
    company_name, logo_path = await _resolve_company_branding(db, company_id)

    stream = await run_in_threadpool(
        _build_unified_project_pdf,
        response,
        company_name,
        logo_path,
    )

    report_type = response["report_type"]
    return StreamingResponse(
        stream,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename={report_type}_project_report.pdf"
        },
    )


# =========================================================
# EXPORT EXCEL
# =========================================================


@router.get("/project/export/excel")
async def export_project_report_excel(
    type: str,
    project_id: Optional[int] = None,
    report_date: date | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    month: int | None = None,
    year: int | None = None,
    quarter: int | None = None,
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    response = await project_report(
        project_id=project_id,
        type=type,
        report_date=report_date,
        start_date=start_date,
        end_date=end_date,
        month=month,
        year=year,
        quarter=quarter,
        current_user=current_user,
        db=db,
    )

    eb = ExcelReportBuilder(
        f"{type.title()} Project Report",
        project_line=response["project"]["project_name"],
    )
    eb.add_summary_row("Report Type", response["report_type"])
    eb.add_summary_row("Overall Progress (%)", response["summary"]["overall_progress"])
    eb.add_summary_row("Completed Tasks", response["summary"]["completed_tasks"])
    eb.add_summary_row("Open Issues", response["summary"]["open_issues"])
    eb.add_summary_row(
        "Total Invoice", response["financials"]["total_invoice"], is_currency=True
    )
    eb.add_summary_row(
        "Total Expense", response["financials"]["total_expense"], is_currency=True
    )
    eb.add_summary_row("Profit", response["financials"]["profit"], is_currency=True)
    eb.build_summary_sheet()

    headers = ["Date", "Work Done", "Weather", "Remarks"]
    rows = [
        [str(r["date"]), r["work_done"], r["weather"], r["remarks"]]
        for r in response["daily_reports"]
    ]
    eb.add_data_sheet("Daily Reports", headers, rows)

    stream = await run_in_threadpool(eb.build)

    return StreamingResponse(
        stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f"attachment; filename={type}_project_report.xlsx"
        },
    )


# ===================== BUSINESS INTELLIGENCE KPIs =====================
@router.get("/business-intelligence")
async def business_intelligence_kpis(
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    if current_user.company_id is None:
        raise HTTPException(
            status_code=403,
            detail="Super Admin cannot access company business intelligence",
        )

    # Revenue (owner invoices)
    revenue = await db.scalar(
        select(func.sum(Invoice.total_amount))
        .join(m.Project, m.Project.id == Invoice.project_id)
        .where(
            Invoice.type == "owner",
            Invoice.status == InvoiceStatus.PAID,
            m.Project.company_id == current_user.company_id,
        )
    )

    # Expenditure (all expenses)
    expense = await db.scalar(
        select(func.sum(Expense.amount))
        .join(m.Project, m.Project.id == Expense.project_id)
        .where(m.Project.company_id == current_user.company_id)
    )

    revenue_val = float(revenue or 0)
    expense_val = float(expense or 0)
    net_profit = revenue_val - expense_val

    # Activity Log
    documented_reports = await db.scalar(select(func.count(m.DailySiteReport.id)))

    # Efficiency (Active Sites)
    active_sites = await db.scalar(
        select(func.count(m.Project.id)).where(
            m.Project.status == ProjectStatus.ONGOING.value
        )
    )

    return {
        "revenue_focus": net_profit,
        "expenditure": expense_val,
        "activity_log": int(documented_reports or 0),
        "efficiency": f"Syncing from {active_sites or 0} sites",
    }


# ===================== WORK CATEGORY SUMMARY =====================
@router.get("/work-category")
async def work_category_summary(
    project_id: int,
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    await assert_project_access(db, project_id=project_id, current_user=current_user)

    result = await db.execute(
        select(
            m.Task.discipline,
            func.count(m.Task.id).label("total_tasks"),
            func.sum(case((m.Task.status == TaskStatus.COMPLETED, 1), else_=0)).label(
                "completed_tasks"
            ),
            func.avg(m.Task.completion_percentage).label("avg_progress"),
        )
        .where(m.Task.project_id == project_id)
        .group_by(m.Task.discipline)
    )

    categories = []
    for row in result.all():
        discipline, total_tasks, completed_tasks, avg_progress = row
        categories.append(
            {
                "category": discipline or "General",
                "total_tasks": int(total_tasks or 0),
                "completed_tasks": int(completed_tasks or 0),
                "avg_progress": round(float(avg_progress or 0), 2),
            }
        )

    return {"work_categories": categories}


# ===================== QUARTERLY AUDIT SUMMARY =====================
@router.get("/audit-summary")
async def quarterly_audit_summary(
    project_id: int,
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    await assert_project_access(db, project_id=project_id, current_user=current_user)

    # Calculate current quarter bounds
    today = date.today()
    current_quarter = (today.month - 1) // 3 + 1
    start_month = 3 * current_quarter - 2
    start_date = date(today.year, start_month, 1)

    # High Priority Issues in Quarter
    critical_issues = await db.scalar(
        select(func.count(m.Issue.id)).where(
            m.Issue.project_id == project_id,
            m.Issue.priority == IssuePriority.HIGH.value,
            m.Issue.created_at >= start_date,
        )
    )

    # Audit trail activities
    audit_logs = await db.scalar(
        select(func.count(ActivityLog.id)).where(
            ActivityLog.entity == "project",
            ActivityLog.entity_id == project_id,
            ActivityLog.created_at >= start_date,
        )
    )

    # Expense Audits
    quarterly_expenses = await db.scalar(
        select(func.sum(Expense.amount)).where(
            Expense.project_id == project_id, Expense.expense_date >= start_date
        )
    )

    return {
        "quarter": f"Q{current_quarter} {today.year}",
        "critical_issues_found": int(critical_issues or 0),
        "audit_activities_logged": int(audit_logs or 0),
        "quarterly_expenses_audited": float(quarterly_expenses or 0),
        "compliance_status": (
            "Passed" if (critical_issues or 0) < 5 else "Review Needed"
        ),
    }


# ===================== COMMERCIAL & BOQ EXECUTION ======================


@router.get("/commercial-execution")
async def commercial_execution_analytics(
    project_id: int,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
):
    await assert_project_access(db, project_id=project_id, current_user=current_user)
    from app.models.boq import BOQ

    # BOQ Items
    boq_items = (
        (await db.execute(select(BOQ).where(BOQ.project_id == project_id)))
        .scalars()
        .all()
    )

    # Planned Cost from BOQ
    boq_total_planned_cost = sum(float(item.total_cost or 0) for item in boq_items)

    # Final Measurements
    measurements = (
        (
            await db.execute(
                select(FinalMeasurement).where(
                    FinalMeasurement.project_id == project_id,
                    FinalMeasurement.status.in_(["VERIFIED", "APPROVED", "BILLED"]),
                )
            )
        )
        .scalars()
        .all()
    )

    # Actual Certified Amount
    actual_certified_amount = sum(
        float(getattr(meas, "total_amount", 0) or 0) for meas in measurements
    )

    variance = boq_total_planned_cost - actual_certified_amount

    billing_efficiency = round(
        (
            (actual_certified_amount / boq_total_planned_cost * 100)
            if boq_total_planned_cost > 0
            else 0
        ),
        2,
    )

    return {
        "project_id": project_id,
        "boq_items_count": len(boq_items),
        "measurements_count": len(measurements),
        "boq_total_planned_cost": boq_total_planned_cost,
        "actual_certified_amount": actual_certified_amount,
        "variance": variance,
        "billing_efficiency": billing_efficiency,
    }


# ===================== CONTRACTOR EXECUTION =====================
@router.get("/contractor-execution")
async def contractor_execution_analytics(
    project_id: int,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
):
    await assert_project_access(db, project_id=project_id, current_user=current_user)
    from app.models.billing import RABill

    bills = (
        (await db.execute(select(RABill).where(RABill.project_id == project_id)))
        .scalars()
        .all()
    )

    contractor_stats = {}
    for bill in bills:
        cid = bill.contractor_id
        if cid not in contractor_stats:
            contractor_stats[cid] = {
                "total_billed": 0,
                "paid_amount": 0,
                "bill_count": 0,
            }

        contractor_stats[cid]["total_billed"] += float(bill.gross_amount)
        contractor_stats[cid]["bill_count"] += 1
        if bill.status == "Paid":
            contractor_stats[cid]["paid_amount"] += float(bill.net_amount)

    return {"project_id": project_id, "contractor_stats": contractor_stats}


# NOTE: The following email/WhatsApp sharing endpoints were commented out in the
# original implementation and relied on send_email / send_report_template /
# BackgroundTasks. They are preserved here as-is (still disabled) for reference.
# Re-enable by uncommenting and restoring the relevant imports if needed.

# @router.post("/combined/share/email")
# async def share_combined_report_email(
#     project_id: int,
#     start_date: date,
#     end_date: date,
#     email: str,
#     background_tasks: BackgroundTasks,
#     current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
#     db: AsyncSession = Depends(get_db_session),
# ):
#     await assert_project_access(db, project_id=project_id, current_user=current_user)
#
#     progress = await db.scalar(
#         select(func.avg(m.Task.completion_percentage)).where(
#             m.Task.project_id == project_id
#         )
#     )
#
#     total_paid = await db.scalar(
#         select(func.sum(Invoice.total_amount)).where(
#             Invoice.project_id == project_id,
#             Invoice.status == InvoiceStatus.PAID
#         )
#     )
#
#     total_pending = await db.scalar(
#         select(func.sum(Invoice.total_amount)).where(
#             Invoice.project_id == project_id,
#             Invoice.status == InvoiceStatus.PENDING
#         )
#     )
#
#     reports = await db.execute(
#         select(m.DailySiteReport).where(
#             m.DailySiteReport.project_id == project_id,
#             m.DailySiteReport.report_date >= start_date,
#             m.DailySiteReport.report_date <= end_date,
#         )
#     )
#     dsr_list = reports.scalars().all()
#
#     b = PdfReportBuilder("Combined Project Report")
#     b.add_info_table([("Project ID", str(project_id), "Period", f"{start_date} to {end_date}")])
#     b.add_summary_box("SUMMARY", [
#         f"Progress: {round(progress or 0, 2)}%",
#         f"Paid: {float(total_paid or 0)}",
#         f"Pending: {float(total_pending or 0)}",
#     ])
#     headers = ["Date", "Work Done"]
#     rows = [[str(r.report_date), r.work_done] for r in dsr_list]
#     b.add_section_table("WORK SUMMARY", headers, rows)
#     buffer = b.build()
#
#     background_tasks.add_task(
#         send_email,
#         to_email=email,
#         subject="Combined Project Report",
#         body=f"Report from {start_date} to {end_date}",
#         attachment=buffer.read(),
#         filename="combined_report.pdf",
#     )
#
#     return {"message": "Email queued successfully"}


# @router.post("/combined/share/whatsapp")
# async def share_combined_whatsapp(
#     project_id: int,
#     start_date: date,
#     end_date: date,
#     phone: str,
#     current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
#     db: AsyncSession = Depends(get_db_session),
# ):
#     await assert_project_access(db, project_id=project_id, current_user=current_user)
#
#     report_url = f"http://localhost:8000/reports/combined?project_id={project_id}&start_date={start_date}&end_date={end_date}"
#
#     result = await send_report_template(
#         to=phone,
#         name="Client",
#         report_url=report_url
#     )
#
#     return {
#         "message": "WhatsApp message sent",
#         "response": result
#     }


# @router.post("/daily/share/email")
# async def share_daily_email(
#     project_id: int,
#     report_date: date,
#     email: str,
#     background_tasks: BackgroundTasks,
#     current_user: User = Depends(require_roles(REPORT_READ_ROLES)),
#     db: AsyncSession = Depends(get_db_session),
# ):
#     await assert_project_access(db, project_id=project_id, current_user=current_user)
#
#     dsr = await db.scalar(
#         select(m.DailySiteReport).where(
#             m.DailySiteReport.project_id == project_id,
#             m.DailySiteReport.report_date == report_date,
#         )
#     )
#
#     b = PdfReportBuilder(f"Daily Report - {report_date}")
#     if dsr:
#         b.add_summary_box("SITE DETAILS", [
#             f"Work Done: {dsr.work_done}",
#             f"Weather: {dsr.weather}",
#         ])
#     else:
#         b.add_summary_box("SITE DETAILS", ["No data available"])
#     buffer = b.build()
#
#     body = f"""
#     <html>
#     <body style="font-family: Arial, sans-serif;">
#         <h2>Daily Site Report</h2>
#         <p><b>Date:</b> {report_date}</p>
#         <p>Please find the attached report.</p>
#         <hr>
#         <p style="font-size:12px;color:gray;">Construction Management System</p>
#     </body>
#     </html>
#     """
#
#     background_tasks.add_task(
#         send_email,
#         to_email=email,
#         subject="Daily Report",
#         body=body,
#         attachment=buffer.read(),
#         filename="daily_report.pdf",
#     )
#
#     return {"message": "Email queued successfully"}
