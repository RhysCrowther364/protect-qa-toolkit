from __future__ import annotations

import io
from collections import defaultdict
from typing import Any, List
import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill

from .models import AnalysisResponse

# RWS 2025 Brand Palette (Galaxy Purple #3B006F, Hillier Pink #E50050)
HEADER_FILL = PatternFill(start_color="3B006F", end_color="3B006F", fill_type="solid")
HEADER_FONT = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
BODY_FONT = Font(name="Calibri", size=10, color="1E1B2E")
BOLD_FONT = Font(name="Calibri", size=10, bold=True, color="3B006F")
WARN_FILL = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
WARN_FONT = Font(name="Calibri", size=10, bold=True, color="92400E")

SEV_FILLS = {
    "error": PatternFill(start_color="FCE7F3", end_color="FCE7F3", fill_type="solid"),
    "warning": PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid"),
    "info": PatternFill(start_color="EDE9FE", end_color="EDE9FE", fill_type="solid"),
}

def _store_formulas_as_text(wb: openpyxl.Workbook) -> None:
    """openpyxl turns any string starting with '=' into a formula (<f>). Store those as plain text instead."""
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    cell.data_type = "s"


def build_excel_report(result: AnalysisResponse) -> bytes:
    """Generate a formatted multi-sheet Excel QA Report matching BET Toolkit conventions."""
    wb = openpyxl.Workbook()

    # 1. Summary & Governance Cover Sheet
    ws_sum = wb.active
    ws_sum.title = "Summary & Governance"
    ws_sum.sheet_properties.tabColor = "3B006F"

    warnings = [f.parse_warning for f in result.files if f.parse_warning]

    summary_rows = [
        ("RWS Protect — Quality Assessment Report", ""),
        ("App Version", result.app_version),
        ("Language Rule Profile", result.governance.rule_profile),
        ("Job Type", "PCT / EP" if result.governance.job_type.value == "PCT" else result.governance.job_type.value),
        ("Job Reference", result.governance.job_ref or ""),
        ("Reviewer", result.governance.user_email or ""),
        ("AI Pass 2 Policy", "Eligible (Governed PCT / EP)" if result.governance.ai_allowed_by_policy else "BLOCKED (Strict Local-Only)"),
        ("Total Segments Parsed", result.governance.total_segments_parsed),
        ("Segments Checked", result.governance.segments_checked),
        ("Total Issues Flagged", result.governance.total_issues),
        ("Pass 2 Eligible Token Hits", result.governance.ai_eligible_issues),
        ("Data Kept 100% Local (%)", f"{result.governance.data_minimization_pct}%"),
        ("Processing Time (ms)", result.elapsed_ms),
    ]
    for w in warnings:
        summary_rows.append(("XML PARSE WARNING", w))

    summary_rows.append(("", ""))
    cat_header_row = len(summary_rows) + 1
    summary_rows.append(("Category", "Issue Count"))

    for r_idx, (k, v) in enumerate(summary_rows, start=1):
        c1 = ws_sum.cell(row=r_idx, column=1, value=k)
        c2 = ws_sum.cell(row=r_idx, column=2, value=v)
        if r_idx in (1, cat_header_row):
            c1.font = HEADER_FONT
            c2.font = HEADER_FONT
            c1.fill = HEADER_FILL
            c2.fill = HEADER_FILL
        elif k == "XML PARSE WARNING":
            c1.font = WARN_FONT
            c2.font = WARN_FONT
            c1.fill = WARN_FILL
            c2.fill = WARN_FILL
            c2.alignment = Alignment(wrap_text=True)
        else:
            c1.font = BOLD_FONT
            c2.font = BODY_FONT

    for cat in result.categories:
        ws_sum.append([f"{cat.label} ({cat.sheet_name})", cat.issue_count])

    ws_sum.column_dimensions["A"].width = 44
    ws_sum.column_dimensions["B"].width = 64

    # 2. One Worksheet per Selected Category (@Basic@, @AllCaps@, @Abbreviations@, etc.)
    issues_by_cat = defaultdict(list)
    for iss in result.issues:
        issues_by_cat[iss.category].append(iss)

    for cat in result.categories:
        ws = wb.create_sheet(title=cat.sheet_name[:31])
        cat_issues = issues_by_cat.get(cat.key, [])
        ws.sheet_properties.tabColor = "E50050" if cat_issues else "16A34A"

        headers = [
            "SEG No.",
            "Group",
            "Source Segment",
            "Target Segment",
            "Rule Hit / Token",
            "Details",
            "Suggested Translation",
            "Severity",
            "AI Pass 2 Eligible",
            "AI Judgement",
            "AI Reason",
            "File Name",
        ]
        ws.append(headers)
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=col_idx)
            cell.fill = HEADER_FILL
            cell.font = HEADER_FONT
            cell.alignment = Alignment(horizontal="center", vertical="center")

        for iss in cat_issues:
            ws.append([
                iss.seg_id,
                iss.group_id or "",
                iss.source,
                iss.target,
                iss.rule_hit,
                iss.detail,
                iss.suggested_target or "",
                iss.severity.upper(),
                "Yes (PCT/EP)" if iss.ai_eligible else "No (Local Only)",
                iss.ai_judgement or "",
                iss.ai_reason or "",
                iss.file_name,
            ])
            row_num = ws.max_row
            sev_fill = SEV_FILLS.get(iss.severity)
            if sev_fill:
                ws.cell(row=row_num, column=1).fill = sev_fill
            for col_idx in range(1, len(headers) + 1):
                cell = ws.cell(row=row_num, column=col_idx)
                cell.font = BODY_FONT
                cell.alignment = Alignment(
                    horizontal="center" if col_idx in (1, 2, 8, 9, 10) else "left",
                    vertical="center",
                    wrap_text=(col_idx in (3, 4, 5, 6, 7, 11)),
                )

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:L{max(1, ws.max_row)}"
        ws.column_dimensions["A"].width = 11
        ws.column_dimensions["B"].width = 13
        ws.column_dimensions["C"].width = 48
        ws.column_dimensions["D"].width = 48
        ws.column_dimensions["E"].width = 24
        ws.column_dimensions["F"].width = 38
        ws.column_dimensions["G"].width = 48
        ws.column_dimensions["H"].width = 12
        ws.column_dimensions["I"].width = 18
        ws.column_dimensions["J"].width = 16
        ws.column_dimensions["K"].width = 32
        ws.column_dimensions["L"].width = 30

    _store_formulas_as_text(wb)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
